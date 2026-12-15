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


def text(value):
    if value is None:
        return ""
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
    raise ValueError("business_date không hợp lệ (dd/mm/yyyy hoặc yyyy-mm-dd).")


def normalize(row):
    # BRD 6.1: preserve order so each rejected row has a deterministic reason.
    if text(row.get("is_tls")).casefold() != "kdml":
        raise ValueError("Loại hình khác KDML hoặc trống.")
    customer = {"mới": "KHM", "quay lại": "KHC"}.get(text(row.get("customer_type")).casefold())
    if not customer:
        raise ValueError("customer_type không phải Mới / Quay lại.")
    electronic = text(row.get("is_econtract")) == "1" or (not text(row.get("is_econtract")) and "cimb" in text(row.get("package_name")).casefold())
    owner = {"0": "KCC", "1": "CC"}.get(text(row.get("customer_name_flag")))
    if not owner:
        raise ValueError("customer_name_flag phải là 0 hoặc 1.")
    business_date = parse_date(row.get("business_date"))
    asset = {"đkxm": "motorbike", "đk ô tô": "car"}.get(text(row.get("asset_type_name")).casefold(), "other")
    for name, limit in (("loan_code", 50), ("contract_code", 50), ("customer_name", 255)):
        if not text(row.get(name)) or len(text(row.get(name))) > limit:
            raise ValueError(f"{name} bắt buộc và tối đa {limit} ký tự.")
    if len(text(row.get("package_name"))) > 255:
        raise ValueError("package_name tối đa 255 ký tự.")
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
        if len(headers) > 200 or (sheet.max_row or 0) > MAX_ROWS + 1:
            raise ValueError("Tệp tối đa 20.000 dòng dữ liệu và 200 cột.")
        # Whole-job transaction prevents partial loads on an invalid workbook.
        with transaction.atomic():
            shops = {str(shop.shop_code): shop for shop in Shop.objects.select_related("manager_id", "region_id")}
            contracts = dict(ContractDetail.objects.values_list("contract_code", "pk"))
            loans = dict(LoanDetail.objects.values_list("loan_code", "pk"))
            for index, values in enumerate(iterator, 2):
                if index > MAX_ROWS + 1:
                    raise ValueError("Tệp vượt 20.000 dòng dữ liệu.")
                if all(value is None for value in values):
                    continue
                row = dict(zip(headers, values))
                try:
                    normalized = normalize(row)
                    shop = shops.get(text(row.get("shop_code")))
                    if not shop:
                        raise ValueError("Mã PGD không có trong danh mục dùng chung.")
                    manager = shop.manager_id
                    raw = json.loads(json.dumps(row, default=lambda value: value.isoformat() if hasattr(value, "isoformat") else str(value)))
                    # Each savepoint isolates a duplicate row without breaking the import transaction.
                    with transaction.atomic():
                        contract = SoftContract.objects.create(**normalized, shop=shop, import_job=job, source_data=raw,
                            contract_id=contracts.get(normalized["contract_code"]), loan_id=loans.get(normalized["loan_code"]),
                            manager_snapshot={"qlv_code": manager.qlv_code, "qlv_name": manager.qlv_name,
                                "qlkv_code": manager.qlkv_code, "qlkv_name": manager.qlkv_name,
                                "area_manager_id": manager.areaManager_id, "region_id": shop.region_id_id})
                        AuditLog.objects.create(actor=job.created_by, contract=contract, action="contract.imported",
                                                payload={"job_id": job.pk, "row_number": index})
                    accepted += 1
                except (ValueError, IntegrityError) as exc:
                    reason = "loan_code đã tồn tại, không ghi đè dữ liệu cũ." if isinstance(exc, IntegrityError) else str(exc)
                    ImportRejection.objects.create(job=job, row_number=index, loan_code=text(row.get("loan_code"))[:100], reason=reason)
                    rejected += 1
            job.status = ImportJob.Status.DONE
            job.accepted, job.rejected = accepted, rejected
            job.message = f"Đã nhập {accepted} hợp đồng; loại {rejected} dòng."
    except Exception as exc:
        job.status = ImportJob.Status.FAILED
        job.message = str(exc)[:1000]
        job.accepted = job.rejected = 0
    finally:
        if workbook:
            workbook.close()
        job.finished_at = timezone.now()
        job.save()
