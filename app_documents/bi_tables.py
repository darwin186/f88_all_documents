"""API chỉ đọc để một database BI khác kéo các bảng về và tự cập nhật.

Mỗi lần gọi có `since` chỉ trả dòng được thêm hoặc sửa kể từ lần trước, dựa vào cột hệ thống `xmin` của
PostgreSQL (mã giao dịch ghi dòng đó). Nhờ vậy bắt được cả `.update()`, bulk và SQL chạy tay mà không cần
trigger hay thêm cột. Dòng bị xóa: bên nhận so số dòng, nếu lệch thì lấy danh sách khóa để đối chiếu.
Hướng dẫn: docs/bi-table-sync.md. Script bên nhận: scripts/bi_sync.py.
"""
import hashlib
import json
import re
from contextlib import contextmanager
from functools import lru_cache

from django.apps import apps
from django.core.exceptions import ValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.db import connection, transaction
from django.http import HttpResponse
from django.urls import reverse
from django.views.decorators.gzip import gzip_page

from .report_api import PERSONAL_READ, TABLES_READ, _error, _integer, report_auth

DEFAULT_LIMIT, MAX_LIMIT = 5_000, 10_000
KEYS_LIMIT = 50_000
TIMEOUT_MS = 120_000

# Không bao giờ trả ra: đăng nhập, phân quyền kỹ thuật, token, link truy cập, dữ liệu tạm và tin nhắn thô.
EXCLUDED_TABLES = {
    "django_admin_log", "django_content_type", "django_session",
    "auth_permission", "auth_group_permissions", "auth_user_user_permissions",
    "d_ExternalDocumentIntakeToken", "f_CollateralRegistrationApiToken",
    "dec_shop_access_link", "dec_shop_access_link_token", "dec_area_manager_access_link",
    "gapo_relay_events", "gapo_relay_credentials", "f_GapoWebhookEvent", "f_GapoScheduledMessage",
    "f_ExternalDocumentIntakeChunk", "f_ExternalDocumentIntakeRejection",
    "dec_campaign_staging_row", "dec_campaign_email_webhook_event",
}
# Cột không bao giờ trả ra, kể cả ở bảng tạo sau này. message_text có thể chứa link xác nhận kèm token.
SECRET = re.compile(r"password|token|secret|digest|encrypted|session|api_?key|otp|^message_text$", re.I)
# Cột chữ cần quyền tables:personal:read. Cột JSON luôn thuộc nhóm này vì không biết trước nội dung.
PERSONAL = re.compile(
    r"email|phone|birth|customer_name|contact_name|gapo_user|license_plate|chassis|engine_number"
    r"|note|reason|message|address|^content$|^raw_", re.I)

TYPES = {
    "AutoField": "integer", "BigAutoField": "integer", "SmallAutoField": "integer", "IntegerField": "integer",
    "BigIntegerField": "integer", "SmallIntegerField": "integer", "PositiveIntegerField": "integer",
    "PositiveBigIntegerField": "integer", "PositiveSmallIntegerField": "integer",
    "BooleanField": "boolean", "DecimalField": "decimal", "FloatField": "float", "DateField": "date",
    "DateTimeField": "datetime", "TimeField": "time", "UUIDField": "uuid", "JSONField": "json",
}


class _Encoder(DjangoJSONEncoder):
    """Bản gốc cắt giờ xuống mili giây; ở đây giữ đủ micro giây để dữ liệu giống hệt nguồn."""
    def default(self, value):
        return value.isoformat() if hasattr(value, "isoformat") else super().default(value)


def _json(payload):
    return HttpResponse(json.dumps(payload, cls=_Encoder, ensure_ascii=False, separators=(",", ":")),
                        content_type="application/json; charset=utf-8")


# ---------------------------------------------------------------- Bảng và cột được phép

@lru_cache(maxsize=None)
def _real_columns(table):
    """Cột đang có thật trong database: model có thể đi trước migration."""
    with connection.cursor() as cursor:
        return frozenset(item.name for item in connection.introspection.get_table_description(cursor, table))


@lru_cache(maxsize=1)
def _real_tables():
    return frozenset(connection.introspection.table_names())


def _kind(field):
    while field.is_relation:
        field = field.target_field
    return field.get_internal_type()


def _access(field):
    """'open', 'personal' hoặc 'never'."""
    kind = _kind(field)
    if SECRET.search(field.column) or kind == "BinaryField":
        return "never"
    if kind == "JSONField":
        return "personal"
    textual = kind not in TYPES or kind == "DateField"
    return "personal" if textual and not field.is_relation and PERSONAL.search(field.column) else "open"


def table_models():
    return {
        model._meta.db_table: model for model in apps.get_models(include_auto_created=True)
        if model._meta.managed and not model._meta.proxy
        and model._meta.db_table not in EXCLUDED_TABLES and model._meta.db_table in _real_tables()
    }


def table_fields(model, personal):
    real = _real_columns(model._meta.db_table)
    allowed = ("open", "personal") if personal else ("open",)
    return [field for field in model._meta.concrete_fields if field.column in real and _access(field) in allowed]


def _describe(model, personal):
    fields = table_fields(model, personal)
    shown = {field.column for field in fields}
    return {
        "name": model._meta.db_table, "primary_key": model._meta.pk.column,
        "columns": [{"name": field.column, "type": TYPES.get(_kind(field), "text")} for field in fields],
        "omitted_columns": sorted(field.column for field in model._meta.concrete_fields if field.column not in shown),
    }


def _signature(columns):
    return hashlib.sha256(json.dumps(columns).encode()).hexdigest()[:10]


# ---------------------------------------------------------------- Mốc thay đổi

def _snapshot():
    """(giao dịch cũ nhất còn mở, giao dịch kế tiếp), số 64 bit. None nếu không phải PostgreSQL."""
    if connection.vendor != "postgresql":
        return None
    with connection.cursor() as cursor:
        cursor.execute("SELECT txid_snapshot_xmin(s), txid_snapshot_xmax(s) FROM txid_current_snapshot() s")
        return cursor.fetchone()


def _parse_since(raw, signature, snapshot):
    """Trả mốc xmin 32 bit, hoặc None khi phải tải lại toàn bộ."""
    if not raw:
        return None
    match = re.fullmatch(r"(\d{1,19})-([0-9a-f]{10})", raw)
    if not match:
        raise ValueError("since: dùng nguyên giá trị next_since của lần gọi trước.")
    mark = int(match[1])
    # Đổi cột, khôi phục database hoặc hết vòng mã giao dịch: mốc cũ không còn tin được.
    if not snapshot or match[2] != signature or mark > snapshot[1] or mark >> 32 != snapshot[1] >> 32:
        return None
    return mark & 0xFFFFFFFF


@contextmanager
def _reading():
    with transaction.atomic():
        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute(f"SET LOCAL statement_timeout = {TIMEOUT_MS}")
        yield


# ---------------------------------------------------------------- Endpoint

def _personal(request):
    return PERSONAL_READ in request.report_scopes


def _find(name):
    return table_models().get(name)


def _after(queryset, request, model):
    raw = request.GET.get("after")
    if raw is None:
        return queryset
    try:
        return queryset.filter(pk__gt=model._meta.pk.to_python(raw))
    except (ValidationError, TypeError, OverflowError):
        raise ValueError("after: không đúng kiểu khóa chính của bảng.") from None


@gzip_page
@report_auth(TABLES_READ)
def tables(request):
    personal = _personal(request)
    return _json({
        "tables": [{**_describe(model, personal), "url": reverse("bi_table_rows", args=[name])}
                   for name, model in sorted(table_models().items())],
        "token_expires_at": request.report_token_expires_at,
        "limits": {"default_limit": DEFAULT_LIMIT, "max_limit": MAX_LIMIT, "keys_limit": KEYS_LIMIT},
        "incremental": connection.vendor == "postgresql",
    })


@gzip_page
@report_auth(TABLES_READ)
def table_rows(request, name):
    model = _find(name)
    if model is None:
        return _error("unknown_table", 404, "Không có bảng này hoặc bảng không được phép đọc.")
    description = _describe(model, _personal(request))
    signature = _signature(description["columns"])
    limit = _integer(request.GET, "limit", DEFAULT_LIMIT, 1, MAX_LIMIT)
    first_page = "after" not in request.GET
    with _reading():
        # Lấy mốc TRƯỚC khi đọc dòng: thay đổi xảy ra trong lúc đọc sẽ được trả lại ở lần sau, không bị sót.
        snapshot = _snapshot()
        mark = _parse_since(request.GET.get("since"), signature, snapshot)
        everything = model._base_manager.order_by("pk")
        queryset = everything
        if mark is not None:
            table = connection.ops.quote_name(name)
            queryset = queryset.extra(where=[f"{table}.xmin::text::bigint >= %s"], params=[mark])
        queryset = _after(queryset, request, model)
        fields = table_fields(model, _personal(request))
        rows = list(queryset.values_list("pk", *(field.attname for field in fields))[:limit + 1])
        total = everything.count() if first_page else None
    has_more, rows = len(rows) > limit, rows[:limit]
    payload = {
        **description, "mode": "full" if mark is None else "changes", "count": len(rows),
        "next_after": rows[-1][0] if has_more else None, "rows": [row[1:] for row in rows],
    }
    if first_page:
        payload["total"] = total
        payload["next_since"] = f"{snapshot[0]}-{signature}" if snapshot else None
    return _json(payload)


@gzip_page
@report_auth(TABLES_READ)
def table_keys(request, name):
    """Toàn bộ khóa chính đang có, để bên nhận xóa những dòng nguồn đã xóa."""
    model = _find(name)
    if model is None:
        return _error("unknown_table", 404, "Không có bảng này hoặc bảng không được phép đọc.")
    limit = _integer(request.GET, "limit", KEYS_LIMIT, 1, KEYS_LIMIT)
    with _reading():
        keys = list(_after(model._base_manager.order_by("pk"), request, model).values_list("pk", flat=True)[:limit + 1])
    has_more, keys = len(keys) > limit, keys[:limit]
    return _json({"name": name, "keys": keys, "next_after": keys[-1] if has_more else None})


