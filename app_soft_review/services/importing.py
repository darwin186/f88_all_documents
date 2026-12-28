import hashlib
import json
from datetime import date, datetime
from pathlib import Path

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from openpyxl import load_workbook

from app_documents.models import ContractDetail, LoanDetail, Shop
from ..access import require_admin
from ..models import AuditLog, ImportJob, ImportRejection, SoftContract

HEADERS = ["loan_code", "contract_code", "shop_code", "customer_name", "business_date", "is_tls",
           "customer_type", "is_econtract", "package_name", "customer_name_flag", "asset_type_name"]
REQUIRED = set(HEADERS) - {"is_econtract", "package_name"}
MAX_ROWS = 20000
MAX_COLUMNS = 200
CHUNK = 1000
DUPLICATE = "duplicate_loan_code"
REJECTION_CODES = {
    "out_of_scope": "Dòng nằm ngoài phạm vi kiểm: is_tls khác KDML hoặc customer_type khác Mới / Quay lại",
    "invalid_field": "Thiếu trường bắt buộc, quá độ dài hoặc sai định dạng",
    "unknown_shop": "shop_code không có trong danh mục PGD",
    DUPLICATE: "loan_code đã có trên hệ thống hoặc lặp trong cùng lần gửi; dữ liệu cũ được giữ nguyên",
}


class RowError(ValueError):
    """One source row is not imported; `code` is a key of REJECTION_CODES."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def text(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def parse_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text(value), fmt).date()
        except ValueError:
            pass
    raise RowError("invalid_field", "business_date không hợp lệ (dd/mm/yyyy hoặc yyyy-mm-dd).")


def normalize(row):
    # BRD 6.1: preserve order so each rejected row has a deterministic reason.
    if text(row.get("is_tls")).casefold() != "kdml":
        raise RowError("out_of_scope", "Loại hình khác KDML hoặc trống.")
    customer = {"mới": "KHM", "quay lại": "KHC"}.get(text(row.get("customer_type")).casefold())
    if not customer:
        raise RowError("out_of_scope", "customer_type không phải Mới / Quay lại.")
    electronic = text(row.get("is_econtract")) == "1" or (not text(row.get("is_econtract")) and "cimb" in text(row.get("package_name")).casefold())
    owner = {"0": "KCC", "1": "CC"}.get(text(row.get("customer_name_flag")))
    if not owner:
        raise RowError("invalid_field", "customer_name_flag phải là 0 hoặc 1.")
    business_date = parse_date(row.get("business_date"))
    asset = {"đkxm": "motorbike", "đk ô tô": "car"}.get(text(row.get("asset_type_name")).casefold(), "other")
    for name, limit in (("loan_code", 50), ("contract_code", 50), ("customer_name", 255)):
        if not text(row.get(name)) or len(text(row.get(name))) > limit:
            raise RowError("invalid_field", f"{name} bắt buộc và tối đa {limit} ký tự.")
    if len(text(row.get("package_name"))) > 255:
        raise RowError("invalid_field", "package_name tối đa 255 ký tự.")
    return {"loan_code": text(row["loan_code"]), "contract_code": text(row["contract_code"]),
            "customer_name": text(row["customer_name"]), "business_date": business_date,
            "asset_type": asset, "customer_type": customer, "owner_type": owner,
            "contract_type": "electronic" if electronic else "paper", "package_name": text(row.get("package_name"))}


def create_import(user, uploaded):
    require_admin(user)
    if Path(uploaded.name).suffix.lower() != ".xlsx" or uploaded.size > 10 * 1024 * 1024:
        raise ValidationError("Chỉ nhận tệp .xlsx tối đa 10 MB.")
    checksum = hashlib.sha256()
    for chunk in uploaded.chunks():
        checksum.update(chunk)
    uploaded.seek(0)
    return ImportJob.objects.create(source_file=uploaded, filename=Path(uploaded.name).name[:255],
                                    checksum=checksum.hexdigest(), created_by=user)


def source_copy(row):
    """JSON copy of the source row that PostgreSQL can store."""
    try:
        dumped = json.dumps(row, ensure_ascii=False, allow_nan=False,
                            default=lambda value: value.isoformat() if hasattr(value, "isoformat") else str(value))
        dumped.encode("utf-8")
    except ValueError:
        raise RowError("invalid_field", "Dòng có số hoặc ký tự không hợp lệ.")
    if "\\u0000" in dumped:
        raise RowError("invalid_field", "Dòng có ký tự NUL.")
    return json.loads(dumped)


def prepare(row, shops):
    if not isinstance(row, dict):
        raise RowError("invalid_field", "Mỗi dòng phải là một object JSON.")
    if len(row) > MAX_COLUMNS:
        raise RowError("invalid_field", f"Mỗi dòng tối đa {MAX_COLUMNS} trường.")
    nested = [name for name in HEADERS if isinstance(row.get(name), (dict, list))]
    if nested:
        raise RowError("invalid_field", f"{nested[0]} phải là một giá trị đơn.")
    normalized = normalize(row)
    shop = shops.get(text(row.get("shop_code")))
    if not shop:
        raise RowError("unknown_shop", "Mã PGD không có trong danh mục dùng chung.")
    manager = shop.manager_id
    return {**normalized, "shop": shop, "source_data": source_copy(row),
            "manager_snapshot": {"qlv_code": manager.qlv_code, "qlv_name": manager.qlv_name,
                                 "qlkv_code": manager.qlkv_code, "qlkv_name": manager.qlkv_name,
                                 "area_manager_id": manager.areaManager_id, "region_id": shop.region_id_id}}


def shop_lookup():
    return {str(shop.shop_code): shop for shop in Shop.objects.select_related("manager_id", "region_id")}


def import_rows(job, rows, shops):
    """Shared by Excel and API. `rows` holds up to CHUNK pairs (row number, source row); returns (accepted, rejected)."""
    for attempt in range(3):
        try:
            with transaction.atomic():
                return _import_rows(job, rows, shops)
        except IntegrityError:
            # Another import stored one of these loan codes after our check: check again and report it as a duplicate.
            if attempt == 2:
                raise


def _import_rows(job, rows, shops):
    ready, rejections = [], []

    def reject(number, row, error):
        loan_code = text(row.get("loan_code")) if isinstance(row, dict) else ""
        rejections.append(ImportRejection(job=job, row_number=number, code=error.code, reason=str(error),
                                          loan_code=loan_code.replace("\x00", "").encode("utf-8", "replace").decode()[:100]))

    for number, row in rows:
        try:
            ready.append((number, row, prepare(row, shops)))
        except RowError as error:
            reject(number, row, error)
    taken = set(SoftContract.objects.filter(loan_code__in=[values["loan_code"] for _, _, values in ready]).values_list("loan_code", flat=True))
    contracts = dict(ContractDetail.objects.filter(contract_code__in={values["contract_code"] for _, _, values in ready}).values_list("contract_code", "pk"))
    loans = dict(LoanDetail.objects.filter(loan_code__in={values["loan_code"] for _, _, values in ready}).values_list("loan_code", "pk"))
    new, numbers = [], []
    for number, row, values in ready:
        if values["loan_code"] in taken:
            reject(number, row, RowError(DUPLICATE, "loan_code đã tồn tại, không ghi đè dữ liệu cũ."))
            continue
        taken.add(values["loan_code"])
        numbers.append(number)
        new.append(SoftContract(**values, import_job=job, contract_id=contracts.get(values["contract_code"]), loan_id=loans.get(values["loan_code"])))
    SoftContract.objects.bulk_create(new)
    AuditLog.objects.bulk_create([AuditLog(actor=job.created_by, contract=contract, action="contract.imported",
                                           payload={"job_id": job.pk, "row_number": number}) for number, contract in zip(numbers, new)])
    ImportRejection.objects.bulk_create(sorted(rejections, key=lambda item: item.row_number))
    return len(new), len(rejections)


def finish(job, accepted, rejected):
    job.status = ImportJob.Status.DONE
    job.accepted, job.rejected = accepted, rejected
    job.message = f"Đã nhập {accepted} hợp đồng; loại {rejected} dòng."
    job.finished_at = timezone.now()


def run_import(job_id):
    if not ImportJob.objects.filter(pk=job_id, status=ImportJob.Status.QUEUED).update(status=ImportJob.Status.RUNNING):
        return
    job = ImportJob.objects.get(pk=job_id)
    accepted = rejected = 0
    workbook = None
    try:
        workbook = load_workbook(job.source_file.path, read_only=True, data_only=True)
        sheet = workbook.active
        iterator = sheet.iter_rows(values_only=True)
        headers = [text(value) for value in next(iterator, ())]
        if REQUIRED - set(headers) or len(set(headers)) != len(headers):
            raise ValueError("Thiếu hoặc trùng cột nguồn. Tải file mẫu để đối chiếu tên cột.")
        if len(headers) > MAX_COLUMNS or (sheet.max_row or 0) > MAX_ROWS + 1:
            raise ValueError("Tệp tối đa 20.000 dòng dữ liệu và 200 cột.")
        # Whole-job transaction prevents partial loads on an invalid workbook.
        with transaction.atomic():
            shops = shop_lookup()

            def store(rows):
                nonlocal accepted, rejected
                added, refused = import_rows(job, rows, shops)
                accepted, rejected = accepted + added, rejected + refused

            rows = []
            for index, values in enumerate(iterator, 2):
                if index > MAX_ROWS + 1:
                    raise ValueError("Tệp vượt 20.000 dòng dữ liệu.")
                if all(value is None for value in values):
                    continue
                rows.append((index, dict(zip(headers, values))))
                if len(rows) == CHUNK:
                    store(rows)
                    rows = []
            store(rows)
            finish(job, accepted, rejected)
    except Exception as exc:
        job.status = ImportJob.Status.FAILED
        job.message = str(exc)[:1000]
        job.accepted = job.rejected = 0
    finally:
        if workbook:
            workbook.close()
        job.finished_at = timezone.now()
        job.save()
