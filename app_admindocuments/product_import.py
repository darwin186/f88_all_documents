"""Nhập danh mục sản phẩm hàng loạt từ Excel / CSV / bảng dán: đọc file, kiểm tra từng dòng, lưu.

Không lưu gì khi đọc hay kiểm tra; chỉ ``commit_rows`` mới ghi, và chỉ khi không còn dòng lỗi.
"""

import csv
import io

from django.db import transaction

from .products import PRODUCT_CODE_EXAMPLES, check_code, name_key, similar_products

MAX_ROWS = 500
MAX_FILE_BYTES = 2 * 1024 * 1024
HEADER_SCAN_ROWS = 15

# (khoá, tiêu đề trong file mẫu, bắt buộc, độ dài tối đa)
COLUMNS = [
    ("code", "Mã sản phẩm", True, 40),
    ("name", "Tên sản phẩm", True, 255),
    ("status", "Trạng thái", False, 30),
    ("note", "Ghi chú", False, 2000),
]
FIELDS = [key for key, *_ in COLUMNS]
LABELS = {key: label for key, label, *_ in COLUMNS}

# Tiêu đề cột chấp nhận (đã qua name_key). Cụm nhiều từ khớp cả khi có chú thích phía sau.
HEADER_SYNONYMS = {
    "code": ["ma san pham", "ma sp", "ma chuan", "ma", "product code", "code"],
    "name": ["ten san pham", "ten sp", "ten", "san pham", "product name", "name"],
    "status": ["trang thai", "tinh trang", "status"],
    "note": ["ghi chu", "mo ta", "note"],
}
STATUS_ON = {"", "dang dung", "dang su dung", "su dung", "hoat dong", "co", "x", "1", "active", "true", "yes"}
STATUS_OFF = {"ngung dung", "ngung su dung", "ngung", "khong", "khong dung", "0", "inactive", "false", "no"}


class ImportFileError(Exception):
    """File không đọc được (sai định dạng, quá lớn…)."""


def _cell(value):
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = str(value)
    return text.strip() if "\n" in text else " ".join(text.split())


def match_header(raw):
    key = name_key(raw)
    if not key:
        return None
    for field, synonyms in HEADER_SYNONYMS.items():
        for syn in synonyms:
            if key == syn or (" " in syn and key.startswith(syn + " ")):
                return field
    return None


def _read_table(upload):
    """Danh sách bảng (mỗi bảng là list các dòng, mỗi dòng list ô) theo từng sheet."""
    name = (upload.name or "").lower()
    if upload.size and upload.size > MAX_FILE_BYTES:
        raise ImportFileError("File lớn hơn 2 MB. Chia nhỏ file rồi tải lên lại.")
    data = upload.read()
    if name.endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook

        try:
            book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        except Exception as exc:  # noqa: BLE001 - openpyxl ném nhiều loại lỗi khác nhau
            raise ImportFileError("Không mở được file Excel. Kiểm tra file có bị hỏng hoặc đặt mật khẩu không.") from exc
        try:
            return [
                (sheet.title, [[_cell(v) for v in row] for row in sheet.iter_rows(values_only=True)])
                for sheet in book.worksheets
            ]
        finally:
            book.close()
    if name.endswith((".csv", ".txt", ".tsv")):
        for encoding in ("utf-8-sig", "cp1258", "cp1252"):
            try:
                text = data.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        else:
            raise ImportFileError("Không đọc được bảng mã của file CSV. Lưu lại dạng CSV UTF-8.")
        sample = text[:4096]
        delimiter = "\t" if sample.count("\t") > sample.count(",") and sample.count("\t") > sample.count(";") else (
            ";" if sample.count(";") > sample.count(",") else ","
        )
        return [("CSV", [[_cell(v) for v in row] for row in csv.reader(io.StringIO(text), delimiter=delimiter)])]
    if name.endswith(".xls"):
        raise ImportFileError("File .xls (Excel 97-2003) chưa hỗ trợ. Mở file và Lưu thành .xlsx rồi tải lên lại.")
    raise ImportFileError("Chỉ nhận file .xlsx hoặc .csv.")


def _find_header(rows):
    """(chỉ số dòng tiêu đề, {cột: field}, cột trùng) hoặc None."""
    for index, row in enumerate(rows[:HEADER_SCAN_ROWS]):
        mapping, dupes = {}, []
        for col, value in enumerate(row):
            field = match_header(value)
            if not field:
                continue
            if field in mapping.values():
                dupes.append(value)
                continue
            mapping[col] = field
        if "code" in mapping.values() or "name" in mapping.values():
            return index, mapping, dupes
    return None


def parse_upload(upload):
    """Đọc file tải lên thành các dòng thô, kèm lỗi mẫu (template) và ghi chú."""
    sheets = _read_table(upload)
    found = None
    for title, rows in sheets:
        header = _find_header(rows)
        if header:
            found = (title, rows, header)
            break
    if not found:
        return {
            "rows": [],
            "template_errors": [
                "Không tìm thấy dòng tiêu đề. File phải có cột “Mã sản phẩm” và “Tên sản phẩm” "
                "(xem file mẫu).",
            ],
            "notices": [],
        }
    title, rows, (header_index, mapping, dupes) = found
    template_errors, notices = [], []
    present = set(mapping.values())
    missing = [LABELS[key] for key, _label, required, _max in COLUMNS if required and key not in present]
    if missing:
        template_errors.append(
            "File không đúng mẫu: thiếu cột " + ", ".join(f"“{m}”" for m in missing) + ". Tải file mẫu để xem."
        )
    header_row = rows[header_index]
    unknown = [v for col, v in enumerate(header_row) if v and col not in mapping and v not in dupes]
    if unknown:
        notices.append("Bỏ qua cột không có trong mẫu: " + ", ".join(f"“{u}”" for u in unknown) + ".")
    if dupes:
        notices.append("Cột bị lặp, chỉ lấy cột đầu tiên: " + ", ".join(f"“{d}”" for d in dupes) + ".")
    if len(sheets) > 1:
        notices.append(f"Đọc sheet “{title}”.")
    out = []
    for offset, row in enumerate(rows[header_index + 1:], start=header_index + 2):
        item = {field: "" for field in FIELDS}
        for col, field in mapping.items():
            item[field] = row[col] if col < len(row) else ""
        if not any(item.values()):
            continue
        item["source_row"] = offset
        out.append(item)
    if len(out) > MAX_ROWS:
        # Không trả về một phần: lưu 500 dòng đầu dễ bị hiểu nhầm là đã nhập đủ file.
        template_errors.append(
            f"File có {len(out)} dòng, tối đa {MAX_ROWS} dòng mỗi lần. Chưa đọc dòng nào, chia nhỏ file rồi tải lại."
        )
        out = []
    if not out and not template_errors:
        template_errors.append("File có tiêu đề nhưng không có dòng dữ liệu nào.")
    return {"rows": out, "template_errors": template_errors, "notices": notices}


def clean_rows(raw_rows):
    """Chuẩn hoá dữ liệu do trình duyệt gửi lên: chỉ giữ các cột đã biết, bỏ dòng trống."""
    rows = []
    for raw in raw_rows if isinstance(raw_rows, list) else []:
        if not isinstance(raw, dict):
            continue
        row = {}
        for field in FIELDS:
            value = raw.get(field, "")
            value = "" if value is None else str(value)
            row[field] = value.strip() if field == "note" else " ".join(value.split())
        source = raw.get("source_row")
        row["source_row"] = source if isinstance(source, int) else None
        rows.append(row)
    return rows[:MAX_ROWS]


def validate_rows(rows):
    """Kiểm tra từng dòng. Trả về danh sách kết quả cùng thứ tự với ``rows``.

    Mỗi kết quả: {"state": ok|warn|error|empty, "errors": {field: [..]}, "warnings": {...},
    "info": {...}, "code": mã chuẩn hoặc ""}. Dòng hoàn toàn trống được bỏ qua (state=empty).
    """
    from .models import AdmProduct

    results = []
    code_rows, name_rows = {}, {}
    existing = list(AdmProduct.objects.filter(deleted_at=None).only("id", "code", "name", "name_key"))
    for index, row in enumerate(rows):
        res = {"state": "ok", "errors": {}, "warnings": {}, "info": {}, "code": "", "is_active": True}
        results.append(res)
        if not any(row.get(f) for f in FIELDS):
            res["state"] = "empty"
            continue
        err = lambda f, m: res["errors"].setdefault(f, []).append(m)  # noqa: E731
        warn = lambda f, m: res["warnings"].setdefault(f, []).append(m)  # noqa: E731
        for key, label, required, max_len in COLUMNS:
            value = row.get(key, "")
            if required and not value:
                err(key, f"Thiếu {label.lower()}.")
            elif len(value) > max_len:
                err(key, f"{label} dài quá {max_len} ký tự.")

        code_raw = row.get("code", "")
        if code_raw and "code" not in res["errors"]:
            result = check_code(code_raw)
            status = result["status"]
            if status == "ok":
                res["code"] = result["code"]
                if result.get("changed"):
                    res["info"]["code"] = [f"Sẽ lưu thành {result['code']}."]
                code_rows.setdefault(result["code"], []).append(index)
            elif status == "duplicate":
                p = result["product"]
                if p["is_deleted"]:
                    err("code", f"Mã {p['code']} – {p['name']} đã bị xóa. Khôi phục ở danh mục thay vì tạo lại.")
                else:
                    err("code", f"Trùng mã đã có: {p['code']} – {p['name']}.")
            else:
                err("code", f"Sai định dạng mã. Mẫu: {PRODUCT_CODE_EXAMPLES}.")

        name = row.get("name", "")
        if name and "name" not in res["errors"]:
            key = name_key(name)
            if key:
                name_rows.setdefault(key, []).append(index)
            similar = similar_products(name, candidates=existing)
            if similar:
                warn("name", "Tên gần giống sản phẩm đã có: " + "; ".join(str(p) for p in similar) + ".")

        status_raw = row.get("status", "")
        status_key = name_key(status_raw)
        if status_key in STATUS_ON:
            res["is_active"] = True
        elif status_key in STATUS_OFF:
            res["is_active"] = False
        elif "status" not in res["errors"]:
            err("status", "Trạng thái chỉ nhận “Đang dùng” hoặc “Ngừng dùng” (để trống = Đang dùng).")


    def row_list(indexes, me):
        return ", ".join(str(i + 1) for i in indexes if i != me)

    # Trùng trong chính file.
    for code, indexes in code_rows.items():
        if len(indexes) > 1:
            for i in indexes:
                results[i]["errors"].setdefault("code", []).append(f"Mã {code} lặp lại ở dòng {row_list(indexes, i)}.")
    for key, indexes in name_rows.items():
        if len(indexes) > 1:
            for i in indexes:
                results[i]["warnings"].setdefault("name", []).append(f"Tên trùng với dòng {row_list(indexes, i)}.")

    for res in results:
        if res["state"] == "empty":
            continue
        res["state"] = "error" if res["errors"] else ("warn" if res["warnings"] else "ok")
    return results


def summarize(results):
    counts = {"total": 0, "ok": 0, "warn": 0, "error": 0}
    for res in results:
        if res["state"] == "empty":
            continue
        counts["total"] += 1
        counts[res["state"]] += 1
    return counts


def commit_rows(rows, results, user):
    """Tạo sản phẩm trong một giao dịch. Gọi sau khi validate_rows không còn lỗi."""
    from .models import AdmProduct

    created = []
    with transaction.atomic():
        for row, res in zip(rows, results):
            if res["state"] == "empty":
                continue
            product = AdmProduct(
                code=res["code"],
                name=row["name"],
                is_active=res["is_active"],
                note=row.get("note", ""),
                created_by=user,
                updated_by=user,
            )
            product.save()
            created.append(product)
    return created


def template_workbook():
    """File mẫu .xlsx: sheet nhập liệu + sheet hướng dẫn."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation

    book = Workbook()
    sheet = book.active
    sheet.title = "San pham"
    headers = [label + (" *" if required else "") for _key, label, required, _max in COLUMNS]
    sheet.append(headers)
    sheet.append(["QD.SP.30", "Cho vay cầm cố ô tô", "Đang dùng", ""])
    sheet.append(["CT.SP.05", "Chương trình ưu đãi khách hàng cũ", "Ngừng dùng", "Ví dụ, xoá trước khi tải lên"])
    fill = PatternFill("solid", fgColor="E8F5EE")
    for cell in sheet[1]:
        cell.font = Font(bold=True)
        cell.fill = fill
    for col, width in zip("ABCD", (16, 44, 14, 36)):
        sheet.column_dimensions[col].width = width
    sheet.freeze_panes = "A2"
    status = DataValidation(type="list", formula1='"Đang dùng,Ngừng dùng"', allow_blank=True)
    sheet.add_data_validation(status)
    status.add("C2:C1000")

    guide = book.create_sheet("Huong dan")
    lines = [
        ("Cột", "Cách điền"),
        ("Mã sản phẩm *", f"Mã chuẩn, không trùng. Mẫu: {PRODUCT_CODE_EXAMPLES}. Gõ qđ.sp.1 hay QD-SP-01 đều được đưa về QD.SP.01."),
        ("Tên sản phẩm *", "Tên đầy đủ của sản phẩm."),
        ("Trạng thái", "Đang dùng hoặc Ngừng dùng. Để trống = Đang dùng."),
        ("Ghi chú", "Tuỳ chọn."),
        ("", f"Tối đa {MAX_ROWS} dòng mỗi lần. Hệ thống kiểm tra và cho xem lại trước khi lưu."),
    ]
    for line in lines:
        guide.append(line)
    guide["A1"].font = guide["B1"].font = Font(bold=True)
    guide.column_dimensions["A"].width = 18
    guide.column_dimensions["B"].width = 100
    for row in guide.iter_rows():
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()
