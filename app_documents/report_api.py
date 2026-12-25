"""API chỉ đọc cho báo cáo Chỉ tiêu chứng từ và dữ liệu chi tiết từng dòng.

Dùng lại token tích hợp sẵn có (chỉ lưu hash), với hai quyền riêng. Token cũ không tự có các quyền này.
Hướng dẫn: docs/report-api.md và tab "API báo cáo" trong Chỉ tiêu chứng từ.
"""
import csv
import hashlib
import secrets
from datetime import date, datetime, timedelta
from functools import wraps

from django.contrib import messages
from django.http import JsonResponse, StreamingHttpResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from .kpi_reports import REPORTS, build_report, parse_filters
from .master_data import admin_only
from .models import BorrowingDocument, DocumentsDetail, ExternalDocumentIntakeToken, Folder, FolderIssue

REPORT_READ = "reports:read"
ROWS_READ = "reports:rows:read"
TABLES_READ = "tables:read"
PERSONAL_READ = "tables:personal:read"
SCOPES = {
    REPORT_READ: "Đọc số liệu tổng hợp (các báo cáo)",
    ROWS_READ: "Đọc dữ liệu chi tiết từng dòng",
}
# Kéo cả bảng về database BI (bi_tables.py). Rộng hơn báo cáo nên chỉ Super Admin cấp và giữ được.
TABLE_SCOPES = {
    TABLES_READ: "Kéo các bảng về database BI",
    PERSONAL_READ: "Kèm cột cá nhân, ghi chú và JSON",
}
TOKEN_DAYS, DEFAULT_TOKEN_DAYS = (30, 90, 180, 365), 90
DEFAULT_LIMIT, MAX_LIMIT = 500, 1000
MAX_DAYS = 366
MAX_CSV_ROWS = 100_000


# Chỉ các cột liệt kê ở đây được trả ra. Không có tên khách hàng, email, ghi chú tự do hay thông tin tài khoản.
_ORG = {
    "shop_id": "{0}shop_id", "shop_code": "{0}shop_id__shop_code", "shop_name": "{0}shop_id__shop_name",
    "region_name": "{0}manager_id__regionManager__regionManager_name",
    "area_name": "{0}manager_id__areaManager__areaManager_name",
}


def _org(prefix=""):
    return {key: path.format(prefix) for key, path in _ORG.items()}


DATASETS = {
    "folders": {
        "title": "Quyển chứng từ", "model": Folder, "date": "folder_created_date", "date_label": "ngày phát sinh quyển",
        "shop": "shop_id", "region": "manager_id__regionManager", "folder_type": "folder_type_id",
        "fields": {
            "folder_id": "folder_id", "folder_code": "folder_code", "folder_created_date": "folder_created_date",
            "folder_type": "folder_type_id__folder_type_name", **_org(),
            "is_original": "is_original", "is_issue": "is_issue", "status": "folder_status_id__folder_status_name",
            "is_on_time": "is_on_time", "is_late": "is_late", "received_at": "lastest_received_date",
            "received_by": "lastest_received_by__username", "package_code": "package_id__package_code",
        },
    },
    "documents": {
        "title": "Chứng từ", "model": DocumentsDetail, "date": "documents_created_date", "date_label": "ngày phát sinh chứng từ",
        "shop": "shop_id", "region": "manager_id__regionManager", "folder_type": "folder_id__folder_type_id",
        "fields": {
            "document_id": "documents_id", "document_code": "documents_code", "document_created_date": "documents_created_date",
            "folder_code": "folder_id__folder_code", "folder_type": "folder_id__folder_type_id__folder_type_name", **_org(),
            "document_type": "document_type_id__document_type_name", "business_type": "business_type_id__business_type_name",
            "contract_code": "contract_id__contract_code", "loan_code": "loan_id__loan_code",
            "document_status": "document_status_id__documents_status_name",
            "check_status": "status_id__checking_status_name", "checked_at": "lastest_checked_date",
            "checked_by": "lastest_checked_by__username", "package_code": "package_id__package_code",
        },
    },
    "borrowings": {
        "title": "Lượt mượn chứng từ", "model": BorrowingDocument, "date": "borrow_date", "date_label": "ngày mượn",
        "shop": "borrower", "region": None, "folder_type": None,
        "fields": {
            "borrow_id": "borrow_id", "borrow_date": "borrow_date", "appointment_date": "appointment_date",
            "return_date": "return_date", "status": "borrow_status_id__borrow_status_name",
            "borrower_shop_code": "borrower__shop_code", "borrower_name": "borrower__shop_name", "ticket_code": "ticket_code",
            "document_code": "documents_id__documents_code", "contract_code": "documents_id__contract_id__contract_code",
            "loan_code": "documents_id__loan_id__loan_code",
        },
    },
    "folder-issues": {
        "title": "Lỗi quyển chứng từ", "model": FolderIssue, "date": "folder__folder_created_date", "date_label": "ngày phát sinh quyển",
        "shop": "folder__shop_id", "region": "folder__manager_id__regionManager", "folder_type": "folder__folder_type_id",
        "fields": {
            "issue_id": "issue_id", "folder_code": "folder__folder_code", "folder_created_date": "folder__folder_created_date",
            "folder_type": "folder__folder_type_id__folder_type_name", **_org("folder__"),
            "issue_type": "issue_type__issue_type_name", "is_no_issue": "issue_type__is_no_issue", "created_at": "created_at",
        },
    },
}


# ---------------------------------------------------------------- Xác thực

def _error(code, status, message="", **extra):
    response = JsonResponse({"error": code, "message": message, **extra}, status=status)
    response["Cache-Control"] = "no-store"
    if status == 401:
        response["WWW-Authenticate"] = "Bearer"
    return response


def _is_admin(user):
    return user.is_superuser or user.groups.filter(name="admin").exists()


def report_auth(scope):
    """Token Bearer (người tạo còn là admin) hoặc phiên admin đang đăng nhập. Có Authorization sai thì không dùng phiên."""
    def decorate(view):
        @require_GET
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            header = request.headers.get("Authorization", "")
            request.report_token_expires_at = None
            if header:
                kind, _space, raw = header.partition(" ")
                raw = raw.strip()
                token = None
                if kind.lower() == "bearer" and raw:
                    token = ExternalDocumentIntakeToken.objects.select_related("created_by").filter(
                        token_hash=hashlib.sha256(raw.encode()).hexdigest(), is_active=True).first()
                if not token or not token.created_by or not token.created_by.is_active:
                    return _error("invalid_token", 401, "Token không đúng hoặc đã bị thu hồi.")
                if not token.expires_at or token.is_expired:
                    return _error("token_expired", 401, "Token đã hết hạn. Hãy tạo token mới.")
                if not _is_admin(token.created_by):
                    return _error("token_owner_not_admin", 403, "Người tạo token không còn quyền admin.")
                granted = set(token.scopes)
                if scope in TABLE_SCOPES and not token.created_by.is_superuser:
                    return _error("token_owner_not_superuser", 403, "Người tạo token không còn là Super Admin.")
                if scope and scope not in granted or not granted & set(SCOPES | TABLE_SCOPES):
                    return _error("insufficient_scope", 403, "Token thiếu quyền.", required_scope=scope or REPORT_READ)
                ExternalDocumentIntakeToken.objects.filter(pk=token.pk).update(last_used_at=timezone.now())
                request.report_scopes = granted
                request.report_token_expires_at = token.expires_at
            elif not request.user.is_authenticated:
                return _error("authentication_required", 401, "Gửi header Authorization: Bearer <token>.")
            elif not _is_admin(request.user):
                return _error("admin_required", 403, "Chỉ admin được đọc báo cáo.")
            elif scope in TABLE_SCOPES and not request.user.is_superuser:
                return _error("superuser_required", 403, "Chỉ Super Admin được đọc dữ liệu bảng.")
            else:
                # Mở bằng trình duyệt chỉ để xem thử nên không kèm cột cá nhân.
                request.report_scopes = {*SCOPES, TABLES_READ}
            try:
                response = view(request, *args, **kwargs)
            except ValueError as exc:
                return _error("invalid_parameter", 400, str(exc))
            response["Cache-Control"] = "no-store"
            return response
        return wrapped
    return decorate


# ---------------------------------------------------------------- Endpoint

@report_auth(None)
def catalog(request):
    return JsonResponse({
        "version": "v1",
        "reports": [{"name": name, "title": title, "url": reverse("report_api_report", args=[name])}
                    for name, (title, _builder) in REPORTS.items()],
        "datasets": [{"name": name, "title": spec["title"], "url": reverse("report_api_dataset", args=[name]),
                      "date_filter": spec["date_label"], "fields": list(spec["fields"])} for name, spec in DATASETS.items()],
        "token_expires_at": request.report_token_expires_at,
        "limits": {"max_days": MAX_DAYS, "default_limit": DEFAULT_LIMIT, "max_limit": MAX_LIMIT, "max_csv_rows": MAX_CSV_ROWS},
    }, json_dumps_params={"ensure_ascii": False})


@report_auth(REPORT_READ)
def report(request, name):
    if name not in REPORTS:
        return _error("unknown_report", 404, "Không có báo cáo này.", available=list(REPORTS))
    payload = build_report(name, parse_filters(request.GET, strict=True))
    # Báo cáo chỉ trả số tổng hợp: bảng chi tiết lấy qua datasets, dữ liệu theo từng người cần quyền chi tiết.
    payload.pop("rows", None)
    if ROWS_READ not in request.report_scopes:
        payload.pop("users", None)
    payload["generated_at"] = timezone.now()
    return JsonResponse(payload, json_dumps_params={"ensure_ascii": False})


def _integer(params, key, default=None, low=0, high=2_147_483_647):
    raw = (params.get(key) or "").strip()
    if not raw:
        return default
    if not (raw.isascii() and raw.isdigit() and len(raw) < 11 and low <= int(raw) <= high):
        raise ValueError(f"{key}: phải là số nguyên từ {low} đến {high}.")
    return int(raw)


def _dataset_queryset(spec, params):
    if not params.get("month") and not (params.get("start_date") and params.get("end_date")):
        raise ValueError("Cần start_date và end_date (YYYY-MM-DD), hoặc month (YYYY-MM).")
    filters = parse_filters(params, strict=True)
    if (filters.end - filters.start) >= timedelta(days=MAX_DAYS):
        raise ValueError(f"Khoảng ngày tối đa {MAX_DAYS} ngày mỗi lần gọi.")
    queryset = spec["model"].objects.filter(**{f"{spec['date']}__range": (filters.start, filters.end)})
    shop_code = _integer(params, "shop_code")
    for key, value, path in (
        ("region_id", filters.region_id, spec["region"]), ("folder_type_id", filters.folder_type_id, spec["folder_type"]),
        ("shop_code", shop_code, f"{spec['shop']}__shop_code"),
    ):
        if value is None:
            continue
        if path is None:
            raise ValueError(f"{key}: không áp dụng cho bảng này.")
        queryset = queryset.filter(**{path: value})
    return queryset.order_by("pk")


class _Echo:
    def write(self, value):
        return value


def _csv_cell(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, datetime):
        return value.isoformat(sep=" ", timespec="seconds")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value  # Excel không được chạy nội dung ô như công thức.
    return "" if value is None else value


@report_auth(ROWS_READ)
def dataset(request, name):
    spec = DATASETS.get(name)
    if not spec:
        return _error("unknown_dataset", 404, "Không có bảng này.", available=list(DATASETS))
    output = request.GET.get("format", "json")
    if output not in ("json", "csv"):
        raise ValueError("format: chỉ nhận json hoặc csv.")
    names, paths = list(spec["fields"]), list(spec["fields"].values())
    queryset = _dataset_queryset(spec, request.GET)

    if output == "csv":
        total = queryset.count()
        if total > MAX_CSV_ROWS:
            raise ValueError(f"Có {total} dòng, vượt giới hạn {MAX_CSV_ROWS} dòng mỗi file CSV. Hãy thu hẹp khoảng ngày.")
        writer = csv.writer(_Echo())

        def lines():
            yield "\ufeff" + writer.writerow(names)
            for row in queryset.values_list(*paths).iterator(chunk_size=2000):
                yield writer.writerow([_csv_cell(cell) for cell in row])

        response = StreamingHttpResponse(lines(), content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="{name}.csv"'
        return response

    limit = _integer(request.GET, "limit", DEFAULT_LIMIT, 1, MAX_LIMIT)
    cursor = _integer(request.GET, "cursor")
    total = queryset.count() if cursor is None else None
    if cursor is not None:
        queryset = queryset.filter(pk__gt=cursor)
    # Lấy dư một dòng để biết còn trang sau. Cột đầu tiên luôn là khóa chính, dùng làm con trỏ.
    rows = list(queryset.values_list(*paths)[:limit + 1])
    has_more, rows = len(rows) > limit, rows[:limit]
    return JsonResponse({
        "dataset": name, "total": total, "count": len(rows), "next_cursor": rows[-1][0] if has_more else None,
        "results": [dict(zip(names, row)) for row in rows],
    }, json_dumps_params={"ensure_ascii": False})


# ---------------------------------------------------------------- Cấp token và hướng dẫn

@admin_only
@require_POST
def create_report_token(request):
    name = request.POST.get("name", "").strip()
    scopes = set(request.POST.getlist("scopes"))
    days = request.POST.get("days", "")
    allowed = {*SCOPES, *TABLE_SCOPES} if request.user.is_superuser else set(SCOPES)
    if not name or len(name) > 100 or not scopes or scopes - allowed:
        messages.error(request, "Nhập tên tối đa 100 ký tự và chọn ít nhất một quyền bạn được phép cấp.")
    elif days not in {str(item) for item in TOKEN_DAYS}:
        messages.error(request, "Chọn thời hạn token.")
    elif PERSONAL_READ in scopes and TABLES_READ not in scopes:
        messages.error(request, "Quyền đọc cột cá nhân phải đi cùng quyền kéo bảng.")
    elif ExternalDocumentIntakeToken.objects.filter(name=name).exists():
        messages.error(request, "Tên token đã tồn tại.")
    else:
        raw = "rp_" + secrets.token_urlsafe(40)
        ExternalDocumentIntakeToken.objects.create(
            name=name, token_prefix=raw[:12], token_hash=hashlib.sha256(raw.encode()).hexdigest(),
            scopes=sorted(scopes), created_by=request.user, expires_at=timezone.now() + timedelta(days=int(days)))
        request.session["master_data_new_token"] = raw
        messages.success(request, "Đã tạo token. Sao chép ngay; token chỉ hiển thị một lần.")
    return redirect("master_data_tokens")


def api_guide_context(request):
    return {
        "api_root": request.build_absolute_uri(reverse("report_api_catalog")),
        "api_reports": [{"name": name, "title": title} for name, (title, _builder) in REPORTS.items()],
        "api_datasets": [{"name": name, "title": spec["title"], "date_label": spec["date_label"], "fields": list(spec["fields"])}
                         for name, spec in DATASETS.items()],
        "api_limits": {"days": MAX_DAYS, "limit": MAX_LIMIT, "csv": MAX_CSV_ROWS},
        "api_scopes": SCOPES,
    }
