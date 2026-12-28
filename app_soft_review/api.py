"""API đẩy hợp đồng bản mềm vào hệ thống, dùng chung quy tắc chuẩn hóa với nhập Excel.

Dùng token tích hợp sẵn có (chỉ lưu hash) với quyền riêng CONTRACTS_WRITE; token cũ không tự có quyền này.
Tài liệu: docs/soft-review-api.md, hiển thị ở Master Data → APIs.
"""
import hashlib
import json
import re
import secrets
import uuid
from datetime import timedelta
from functools import wraps

from django.contrib import messages
from django.core.exceptions import RequestDataTooBig
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from app_documents.master_data import admin_only
from app_documents.models import ExternalDocumentIntakeToken
from app_documents.report_api import TOKEN_DAYS
from .access import is_admin
from .models import ImportJob
from .services.importing import DUPLICATE, HEADERS, REJECTION_CODES, REQUIRED, finish, import_rows, shop_lookup

CONTRACTS_WRITE = "soft_review:contracts:write"
MAX_RECORDS = 1000
REQUEST_ID = re.compile(r"[A-Za-z0-9._:-]{1,100}")
FIELD_NOTES = {
    "loan_code": ("Mã GNN, tối đa 50 ký tự. Khóa chống trùng: mỗi mã chỉ nhập một lần", "GNN2612240001"),
    "contract_code": ("Mã hợp đồng, tối đa 50 ký tự", "HD2612240001"),
    "shop_code": ("Mã số PGD trong danh mục dùng chung, chỉ phần số", 9304),
    "customer_name": ("Tên khách hàng, tối đa 255 ký tự", "Nguyễn Văn A"),
    "business_date": ("Ngày phát sinh, yyyy-mm-dd hoặc dd/mm/yyyy", "2026-12-24"),
    "is_tls": ("Loại hình. Chỉ nhận KDML, giá trị khác bị loại", "KDML"),
    "customer_type": ("Mới hoặc Quay lại, giá trị khác bị loại", "Mới"),
    "is_econtract": ("1 là ký HĐ điện tử. Trống và gói vay có CIMB cũng tính là điện tử; còn lại là ký giấy", 1),
    "package_name": ("Gói vay, tối đa 255 ký tự", "Vay đăng ký xe máy"),
    "customer_name_flag": ("1 là chính chủ, 0 là không chính chủ", 1),
    "asset_type_name": ("ĐKXM là xe máy, ĐK Ô tô là ô tô; giá trị khác xếp vào Khác", "ĐKXM"),
}
FIELDS = [{"name": name, "required": name in REQUIRED, "description": FIELD_NOTES[name][0], "example": FIELD_NOTES[name][1]} for name in HEADERS]
EXAMPLE = {field["name"]: field["example"] for field in FIELDS}


class ApiError(Exception):
    def __init__(self, code, status, message, **extra):
        super().__init__(message)
        self.body, self.status = {"error": code, "message": message, **extra}, status


def authenticate(request):
    kind, _space, raw = request.headers.get("Authorization", "").partition(" ")
    raw = raw.strip()
    if kind.lower() != "bearer" or not raw:
        raise ApiError("authentication_required", 401, "Gửi header Authorization: Bearer <token>.")
    token = ExternalDocumentIntakeToken.objects.select_related("created_by").filter(
        token_hash=hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest(), is_active=True).first()
    if not token or not token.created_by or not token.created_by.is_active:
        raise ApiError("invalid_token", 401, "Token không đúng hoặc đã bị thu hồi.")
    if token.is_expired:
        raise ApiError("token_expired", 401, "Token đã hết hạn. Hãy tạo token mới.")
    if CONTRACTS_WRITE not in token.scopes:
        raise ApiError("insufficient_scope", 403, "Token thiếu quyền.", required_scope=CONTRACTS_WRITE)
    if not is_admin(token.created_by):
        raise ApiError("token_owner_not_admin", 403, "Người tạo token không còn quyền admin.")
    ExternalDocumentIntakeToken.objects.filter(pk=token.pk).update(last_used_at=timezone.now())
    return token


def endpoint(method):
    """Bearer token only. A browser session is never accepted, so CSRF does not apply."""
    def decorate(view):
        @csrf_exempt
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            try:
                if request.method != method:
                    raise ApiError("method_not_allowed", 405, f"Chỉ nhận {method}.")
                request.api_token = authenticate(request)
                response = view(request, *args, **kwargs)
            except ApiError as error:
                response = JsonResponse(error.body, status=error.status, json_dumps_params={"ensure_ascii": False})
                if error.status == 401:
                    response["WWW-Authenticate"] = "Bearer"
                if error.status == 405:
                    response["Allow"] = method
            response["Cache-Control"] = "no-store"
            return response
        return wrapped
    return decorate


def reply(body, status=200):
    return JsonResponse(body, status=status, json_dumps_params={"ensure_ascii": False})


def result(job, dry_run=False, replayed=False):
    errors = [{"row": item.row_number, "loan_code": item.loan_code, "code": item.code, "message": item.reason}
              for item in job.rejections.order_by("row_number")]
    duplicates = sum(item["code"] == DUPLICATE for item in errors)
    return {"request_id": job.request_key, "dry_run": dry_run, "replayed": replayed,
            "received": job.accepted + job.rejected, "created": job.accepted, "duplicates": duplicates,
            "rejected": job.rejected - duplicates, "errors": errors}


def read_body(request):
    def constant(name):
        raise ValueError(name)

    try:
        body = json.loads(request.body.decode("utf-8-sig"), parse_constant=constant)
    except RequestDataTooBig:
        raise ApiError("payload_too_large", 413, "Nội dung quá lớn. Hãy chia thành các lần gửi nhỏ hơn.")
    except (ValueError, RecursionError):
        raise ApiError("invalid_json", 400, "Body phải là JSON UTF-8 hợp lệ.")
    if not isinstance(body, dict):
        raise ApiError("invalid_request", 400, "Body phải là một object JSON.")
    unknown = sorted(set(body) - {"request_id", "source", "dry_run", "records"})
    if unknown:
        raise ApiError("invalid_request", 400, "Body có trường không hỗ trợ.", unknown_fields=unknown[:20])
    records = body.get("records")
    if not isinstance(records, list) or not 1 <= len(records) <= MAX_RECORDS:
        raise ApiError("invalid_request", 400, f"records phải là mảng từ 1 đến {MAX_RECORDS} hợp đồng.")
    if not isinstance(body.get("dry_run", False), bool):
        raise ApiError("invalid_request", 400, "dry_run phải là true hoặc false.")
    request_id = body.get("request_id")
    if request_id is not None and not (isinstance(request_id, str) and REQUEST_ID.fullmatch(request_id)):
        raise ApiError("invalid_request", 400, "request_id tối đa 100 ký tự, chỉ gồm chữ không dấu, số và . _ : -")
    source = body.get("source") or ""
    if not isinstance(source, str) or len(source) > 100 or not source.isprintable():
        raise ApiError("invalid_request", 400, "source là chuỗi tối đa 100 ký tự.")
    return body


def replay(job, checksum):
    if job.checksum != checksum:
        raise ApiError("request_id_conflict", 409, "request_id này đã dùng cho dữ liệu khác. Hãy dùng request_id mới.")
    return reply(result(job, replayed=True))


@endpoint("GET")
def info(request):
    expires = request.api_token.expires_at
    return reply({"version": "v1", "contracts_url": reverse("soft_review_api:contracts"),
                  "token_expires_at": expires.isoformat() if expires else None,
                  "limits": {"max_records": MAX_RECORDS}, "fields": FIELDS, "row_error_codes": REJECTION_CODES})


@endpoint("POST")
def contracts(request):
    body = read_body(request)
    dry_run = body.get("dry_run", False)
    checksum = hashlib.sha256(json.dumps(body["records"], sort_keys=True).encode()).hexdigest()
    key = None if dry_run else body.get("request_id") or uuid.uuid4().hex
    previous = ImportJob.objects.filter(request_key=key).first() if key else None
    if previous:
        return replay(previous, checksum)
    token = request.api_token
    # Everything commits together: a failed request leaves nothing behind and can be sent again as is.
    with transaction.atomic():
        try:
            with transaction.atomic():
                job = ImportJob.objects.create(request_key=key, checksum=checksum, api_token=token, created_by=token.created_by,
                                               filename=f"API · {body.get('source') or token.name}", status=ImportJob.Status.RUNNING)
        except IntegrityError:
            # The same request_id was being processed at the same moment and has just been committed.
            return replay(ImportJob.objects.get(request_key=key), checksum)
        finish(job, *import_rows(job, list(enumerate(body["records"], 1)), shop_lookup()))
        job.save()
        payload = result(job, dry_run=dry_run)
        if dry_run:
            transaction.set_rollback(True)
    return reply(payload, status=200 if dry_run else 201)


@endpoint("GET")
def import_result(request, request_id):
    job = ImportJob.objects.filter(request_key=request_id).first()
    if not job:
        raise ApiError("not_found", 404, "Không có lần gửi nào với request_id này. Dữ liệu chưa được lưu, có thể gửi lại.")
    return reply(result(job))


@admin_only
@require_POST
def create_token(request):
    name, days = request.POST.get("name", "").strip(), request.POST.get("days", "")
    if not name or len(name) > 100:
        messages.error(request, "Nhập tên token tối đa 100 ký tự.")
    elif days not in {str(item) for item in TOKEN_DAYS}:
        messages.error(request, "Chọn thời hạn token.")
    elif ExternalDocumentIntakeToken.objects.filter(name=name).exists():
        messages.error(request, "Tên token đã tồn tại.")
    else:
        raw = "sr_" + secrets.token_urlsafe(40)
        ExternalDocumentIntakeToken.objects.create(
            name=name, token_prefix=raw[:12], token_hash=hashlib.sha256(raw.encode()).hexdigest(),
            scopes=[CONTRACTS_WRITE], created_by=request.user, expires_at=timezone.now() + timedelta(days=int(days)))
        request.session["master_data_new_token"] = raw
        messages.success(request, "Đã tạo token. Sao chép ngay; token chỉ hiển thị một lần.")
    return redirect("master_data_tokens")
