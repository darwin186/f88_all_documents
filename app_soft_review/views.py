import hashlib
import io
import json
import secrets
import statistics
from datetime import date, timedelta
from functools import wraps
from urllib.parse import urlparse

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST
from openpyxl import Workbook

from app_documents.models import Shop
from app_documents.utils import get_allowed_screens
from .access import can_postcheck, can_review, is_admin, require_admin, visible_contracts
from .forms import AssignmentForm, BatchForm, CriterionForm, FiltersForm, GroupForm, OutcomeForm
from .models import AuditLog, BatchContract, ImportJob, Lane, Review, ReviewBatch, ReviewCriterion, ReviewGroup, ReviewOutcome, SoftContract, WeeklyBook
from .services.books import generate_book
from .services.catalog import suggested
from .services.importing import HEADERS, create_import, parse_date
from .services.workflow import add_manual, assign_random, audit, confirm_batch, postcheck, preview_batch, reassign, save_review, start_review


def workspace(view):
    @login_required
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if "soft_review" not in get_allowed_screens(request.user) and not can_postcheck(request.user):
            raise PermissionDenied("Bạn chưa được cấp quyền Kiểm bản mềm.")
        return view(request, *args, **kwargs)
    return wrapped


def context(request, **extra):
    return {"is_admin": is_admin(request.user), "can_manage": is_admin(request.user),
            "is_super_admin": request.user.is_superuser, "allowed_screens": get_allowed_screens(request.user),
            "soft_review_nav": True, **extra}


def error_message(exc):
    return " ".join(exc.messages) if isinstance(exc, ValidationError) else "Dữ liệu đã thay đổi hoặc bị trùng. Hãy tải lại trang."


def filtered(request, batch=None):
    data = request.GET.copy()
    if not any(key in data for key in ("date_from", "date_to")) and batch is None:
        today = timezone.now().date().isoformat()
        data["date_from"] = data["date_to"] = today
    form = FiltersForm(data)
    qs = visible_contracts(request.user)
    # Filter menus reveal only organizations, batches and assignees already in the user's scope.
    form.fields["shop"].queryset = Shop.objects.filter(pk__in=qs.values("shop_id")).order_by("shop_name")
    form.fields["region"].queryset = form.fields["region"].queryset.filter(pk__in=qs.values("shop__region_id"))
    form.fields["batch"].queryset = ReviewBatch.objects.filter(members__contract__in=qs).distinct()
    for lane in Lane.values:
        form.fields[lane].queryset = form.fields[lane].queryset.filter(soft_reviews__member__contract__in=qs, soft_reviews__lane=lane).distinct()
    if batch:
        qs = qs.filter(membership__batch=batch)
    if not form.is_valid():
        return qs.none(), form
    values = form.cleaned_data
    for key, lookup in (("date_from", "business_date__gte"), ("date_to", "business_date__lte"), ("shop", "shop"), ("region", "shop__region_id"), ("asset_type", "asset_type"), ("batch", "membership__batch")):
        if values.get(key):
            qs = qs.filter(**{lookup: values[key]})
    if values.get("q"):
        q = values["q"]
        qs = qs.filter(Q(loan_code__icontains=q) | Q(contract_code__icontains=q) | Q(customer_name__icontains=q))
    for lane in Lane.values:
        if values.get(lane):
            qs = qs.filter(membership__reviews__lane=lane, membership__reviews__assigned_to=values[lane])
    result = values.get("result")
    if result == "fail":
        qs = qs.filter(membership__reviews__result="fail")
    elif result == "pass":
        qs = qs.filter(membership__reviews__result="pass").exclude(membership__reviews__result="fail")
    elif result == "pending":
        qs = qs.exclude(membership__reviews__first_completed_at__isnull=False)
    return qs.distinct(), form


def rows_context(request, qs, form):
    stats = qs.aggregate(total=Count("pk", distinct=True), cars=Count("pk", filter=Q(asset_type="car"), distinct=True),
                         motorbikes=Count("pk", filter=Q(asset_type="motorbike"), distinct=True))
    page = Paginator(qs.prefetch_related("membership__reviews__assigned_to"), 50).get_page(request.GET.get("page"))
    params = request.GET.copy(); params.pop("page", None)
    return {"page": page, "filter_form": form, "stats": stats, "filter_query": params.urlencode(),
            "manual_batches": ReviewBatch.objects.filter(active=True) if is_admin(request.user) else []}


@workspace
@require_POST
def manual_add_many(request):
    require_admin(request.user)
    try:
        ids = request.POST.getlist("contract_ids")
        if not ids or len(ids) > 500 or any(not value.isdecimal() for value in ids):
            raise ValidationError("Chọn từ 1 đến 500 hợp đồng để thêm vào đợt.")
        batch = get_object_or_404(ReviewBatch, pk=request.POST.get("batch"), active=True)
        with transaction.atomic():
            contracts = list(SoftContract.objects.select_for_update().filter(pk__in=sorted(set(map(int, ids)))).order_by("pk"))
            if len(contracts) != len(set(ids)):
                raise ValidationError("Có hợp đồng không còn tồn tại. Hãy tải lại danh sách.")
            for contract in contracts:
                add_manual(request.user, contract.pk, batch.pk)
        messages.success(request, f"Đã thêm {len(contracts)} hợp đồng vào đợt.")
        return redirect("soft_review:batch_detail", pk=batch.pk)
    except (ValidationError, ValueError, IntegrityError) as exc:
        messages.error(request, error_message(exc))
        return redirect("soft_review:contracts")


@workspace
def contract_list(request):
    qs, form = filtered(request)
    if request.GET.get("export") == "xlsx":
        return export_contracts(qs)
    return render(request, "app_soft_review/contracts.html", context(request, section="contracts", **rows_context(request, qs, form)))


def excel_response(headers, rows, filename):
    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet("Data")
    def safe(value):
        if isinstance(value, (dict, list)):
            value = json.dumps(value, ensure_ascii=False, default=str)
        if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
            return "'" + value
        return value
    sheet.append(headers)
    for row in rows:
        sheet.append([safe(value) for value in row])
    output = io.BytesIO(); workbook.save(output)
    response = HttpResponse(output.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


def export_contracts(qs):
    contracts = qs.prefetch_related("membership__reviews__assigned_to")
    raw_keys = sorted({key for raw in qs.values_list("source_data", flat=True) for key in raw})
    manager_keys = sorted({key for raw in qs.values_list("manager_snapshot", flat=True) for key in raw})
    headers = ["loan_code", "contract_code", "customer_name", "business_date", "shop_code", "shop_name", "asset_type", "customer_type", "contract_type", "owner_type", "package_name", "batch"]
    for lane in Lane.values:
        headers.extend(f"{lane}_{field}" for field in ("reviewer", "result", "error_count", "elapsed_seconds", "note", "answers"))
    headers.extend("manager." + key for key in manager_keys)
    headers.extend("source." + key for key in raw_keys)
    def rows():
        for contract in contracts.iterator(chunk_size=500):
            member = getattr(contract, "membership", None)
            reviews = {r.lane: r for r in member.reviews.all()} if member else {}
            row = [contract.loan_code, contract.contract_code, contract.customer_name, contract.business_date,
                   contract.shop.shop_code, contract.shop.shop_name, contract.get_asset_type_display(), contract.customer_type,
                   contract.get_contract_type_display(), contract.owner_type, contract.package_name, member.batch.name if member else ""]
            for lane in Lane.values:
                review = reviews.get(lane)
                row.extend([review.assigned_to.username, review.get_result_display(), review.error_count, review.elapsed_seconds, review.note, review.answers] if review else [""] * 6)
            yield [*row, *(contract.manager_snapshot.get(key) for key in manager_keys), *(contract.source_data.get(key) for key in raw_keys)]
    return excel_response(headers, rows(), "soft-contracts.xlsx")


@workspace
def imports(request):
    require_admin(request.user)
    if request.GET.get("template"):
        return excel_response(HEADERS, [], "soft-review-import-template.xlsx")
    if request.method == "POST":
        try:
            upload = request.FILES.get("source_file")
            if not upload:
                raise ValidationError("Hãy chọn tệp Excel.")
            job = create_import(request.user, upload)
            from .tasks import process_import
            try:
                process_import.delay(job.pk)
                messages.success(request, "Đã xếp hàng nhập dữ liệu. Xem kết quả chuẩn hóa bên dưới.")
            except Exception:
                messages.warning(request, "File đã được lưu vào hàng đợi; worker chưa sẵn sàng. Quản trị có thể chạy lệnh xử lý import.")
            return redirect("soft_review:imports")
        except ValidationError as exc:
            messages.error(request, error_message(exc))
    if request.GET.get("rejections"):
        job = get_object_or_404(ImportJob, pk=request.GET["rejections"])
        return excel_response(["row_number", "loan_code", "reason"], job.rejections.values_list("row_number", "loan_code", "reason"), f"rejections-{job.pk}.xlsx")
    return render(request, "app_soft_review/imports.html", context(request, section="imports", jobs=ImportJob.objects.all()[:50]))


@workspace
def batches(request):
    qs = ReviewBatch.objects.all() if is_admin(request.user) else ReviewBatch.objects.filter(members__contract__in=visible_contracts(request.user)).distinct()
    return render(request, "app_soft_review/batches.html", context(request, section="batches", batches=qs.annotate(total=Count("members"))))


@workspace
def batch_create(request):
    require_admin(request.user)
    form = BatchForm(request.POST or None)
    preview = None
    params = None
    token = ""
    if request.method == "POST":
        if request.POST.get("action") == "confirm":
            try:
                saved = request.session.get("soft_review_preview")
                if not saved or signing.loads(request.POST.get("preview_token", ""), salt="soft-preview", max_age=3600) != saved["digest"]:
                    raise ValidationError("Bản xem trước hết hạn. Hãy tính lại mẫu.")
                params = saved["params"].copy()
                for key in ("date_from", "date_to", "review_date", "report_month"):
                    params[key] = date.fromisoformat(params[key])
                batch = confirm_batch(request.user, params, saved["preview"])
                request.session.pop("soft_review_preview", None)
                messages.success(request, "Đã tạo đợt kiểm và chốt phiên bản danh mục.")
                return redirect("soft_review:batch_detail", pk=batch.pk)
            except (ValidationError, IntegrityError, signing.BadSignature) as exc:
                messages.error(request, error_message(exc))
        elif form.is_valid():
            params = form.cleaned_data
            preview = preview_batch(params)
            stored = {key: value.isoformat() if isinstance(value, date) else value for key, value in params.items()}
            digest = hashlib.sha256(json.dumps({"params": stored, "preview": preview}, sort_keys=True).encode()).hexdigest()
            request.session["soft_review_preview"] = {"params": stored, "preview": preview, "digest": digest}
            token = signing.dumps(digest, salt="soft-preview")
    preview_contracts = SoftContract.objects.filter(pk__in=preview["ids"]).select_related("shop") if preview else SoftContract.objects.none()
    quotas = []
    if preview:
        for shop in Shop.objects.filter(pk__in=preview["quotas"]):
            quotas.append({"shop": shop, "count": preview["quotas"][str(shop.pk)]})
    return render(request, "app_soft_review/batch_form.html", context(request, section="batches", form=form,
        preview=preview, preview_token=token, preview_contracts=preview_contracts, quotas=quotas))


def reviewer_stats(batch):
    groups = {}
    for review in Review.objects.filter(member__batch=batch).select_related("assigned_to", "member__contract").prefetch_related("post_checks"):
        key = (review.assigned_to_id, review.lane)
        row = groups.setdefault(key, {"user": review.assigned_to, "lane": review.get_lane_display(), "assigned": 0, "cars": 0,
            "motorbikes": 0, "done": 0, "fail": 0, "times": [], "postchecks": 0})
        row["assigned"] += 1
        row["cars"] += review.member.contract.asset_type == "car"
        row["motorbikes"] += review.member.contract.asset_type == "motorbike"
        row["done"] += bool(review.first_completed_at)
        row["fail"] += review.result == "fail"
        row["postchecks"] += len(review.post_checks.all())
        if review.first_completed_at:
            row["times"].append(review.elapsed_seconds)
    for row in groups.values():
        row["remaining"] = row["assigned"] - row["done"]
        row["progress"] = round(row["done"] * 100 / row["assigned"])
        row["average"] = round(statistics.mean(row["times"])) if row["times"] else 0
        row["median"] = round(statistics.median(row["times"])) if row["times"] else 0
        row["per_hour"] = round(3600 * len(row["times"]) / sum(row["times"]), 1) if sum(row["times"]) else 0
        row["outliers"] = sum(t < getattr(settings, "SOFT_REVIEW_SLA_MIN_SECONDS", 0) or t > getattr(settings, "SOFT_REVIEW_SLA_MAX_SECONDS", 3600) for t in row["times"])
    return list(groups.values())


@workspace
def batch_detail(request, pk):
    batch = get_object_or_404(ReviewBatch, pk=pk)
    if not is_admin(request.user) and not visible_contracts(request.user).filter(membership__batch=batch).exists():
        raise PermissionDenied
    form = AssignmentForm(request.POST or None)
    if request.method == "POST":
        require_admin(request.user)
        if form.is_valid():
            try:
                count = assign_random(request.user, batch.pk, form.cleaned_data["lane"], list(form.cleaned_data["reviewers"].values_list("pk", flat=True)), form.cleaned_data["count"], secrets.token_hex(16))
                messages.success(request, f"Đã phân công {count} hợp đồng; số giao trong lần này chênh tối đa 1.")
                return redirect("soft_review:batch_detail", pk=pk)
            except ValidationError as exc:
                form.add_error(None, exc)
    qs, filters = filtered(request, batch)
    if request.GET.get("export") == "xlsx":
        return export_contracts(qs)
    return render(request, "app_soft_review/batch_detail.html", context(request, section="batches", batch=batch,
        assignment_form=form, reviewers=reviewer_stats(batch) if is_admin(request.user) else [], **rows_context(request, qs, filters)))


@workspace
def contract_detail(request, pk):
    contract = get_object_or_404(visible_contracts(request.user), pk=pk)
    member = getattr(contract, "membership", None)
    tab = request.GET.get("tab", "overview")
    lane = request.GET.get("lane", Lane.OPERATIONS)
    if lane not in Lane.values:
        lane = Lane.OPERATIONS
    review = member.reviews.filter(lane=lane).first() if member else None
    if request.method == "POST":
        try:
            action = request.POST.get("action")
            if action == "manual":
                add_manual(request.user, contract.pk, request.POST.get("batch"))
            elif action == "reassign" and review:
                reassign(request.user, review.pk, request.POST.get("reviewer"))
            elif action == "postcheck" and review:
                postcheck(request.user, review.pk, request.POST.getlist("incorrect"), request.POST.get("note", ""))
            elif action in ("draft", "final") and review:
                answers = {key.removeprefix("answer:"): value for key, value in request.POST.items() if key.startswith("answer:")}
                save_review(request.user, review.pk, int(request.POST.get("revision", "-1")), answers, request.POST.get("note", ""), action == "final")
            else:
                raise ValidationError("Thao tác không hợp lệ.")
            messages.success(request, "Đã lưu và ghi lịch sử thay đổi.")
            paused = "&paused=1" if action == "draft" else ""
            return redirect(f'{reverse("soft_review:contract_detail", args=[pk])}?tab={tab}&lane={lane}{paused}')
        except (ValidationError, IntegrityError, ValueError, ReviewBatch.DoesNotExist, get_user_model().DoesNotExist) as exc:
            messages.error(request, error_message(exc))
        if member:
            review = member.reviews.filter(lane=lane).first()
    criteria = []
    outcomes = []
    if member:
        for criterion in member.batch.catalog_snapshot["criteria"]:
            if criterion["group__lane"] == lane:
                value = review.answers.get(criterion["code"], "") if review else ""
                if request.method == "POST" and request.POST.get("action") in ("draft", "final"):
                    value = request.POST.get("answer:" + criterion["code"], value)
                criteria.append({**criterion, "suggested": suggested(criterion, contract), "value": value})
        outcomes = [o for o in member.batch.catalog_snapshot["outcomes"] if o["lane"] == lane]
    los_url = str(contract.source_data.get("los_url") or "")
    parsed = urlparse(los_url)
    allowed_hosts = getattr(settings, "SOFT_REVIEW_LOS_ALLOWED_HOSTS", [])
    if parsed.scheme != "https" or parsed.hostname not in allowed_hosts or parsed.username or parsed.password:
        los_url = ""
    return render(request, "app_soft_review/detail.html", context(request, section="contracts", contract=contract, member=member,
        tab=tab, lane=lane, review=review, criteria=criteria, outcomes=outcomes, los_url=los_url,
        form_revision=request.POST.get("revision", review.revision if review else 0),
        review_note=request.POST.get("note", review.note if review else "") if request.POST.get("action") in ("draft", "final") else (review.note if review else ""),
        editable=bool(review and member.batch.active and (is_admin(request.user) or (review.assigned_to_id == request.user.pk and can_review(request.user, lane)))),
        can_postcheck=can_postcheck(request.user), history=contract.history.select_related("actor")[:200],
        reviews=member.reviews.select_related("assigned_to") if member else [],
        available_batches=ReviewBatch.objects.filter(active=True) if is_admin(request.user) else [],
        users=get_user_model().objects.filter(is_active=True).filter(Q(groups__name__in=["checker", "risk", "admin"]) | Q(is_superuser=True)).distinct() if is_admin(request.user) else [],
        postchecks=review.post_checks.select_related("actor") if review else []))


@workspace
@require_POST
def review_start(request, pk):
    review = get_object_or_404(Review, pk=pk)
    if not review.member.batch.active:
        return JsonResponse({"error": "Đợt kiểm đã đóng."}, status=400)
    review = start_review(request.user, pk)
    return JsonResponse({"elapsed_seconds": review.elapsed_seconds, "running": bool(review.running_since), "revision": review.revision})


@workspace
def books(request):
    require_admin(request.user)
    today = timezone.now().date()
    if request.method == "POST":
        try:
            book = generate_book(request.user, parse_date(request.POST.get("week_start")))
            messages.success(request, "Đã tạo/cập nhật dữ liệu Book lỗi. Phát hành và phản hồi PGD tiếp tục tại module Book lỗi.")
            return redirect("document_campaigns:campaign_detail", campaign_id=book.campaign_id)
        except (ValidationError, ValueError, IntegrityError) as exc:
            messages.error(request, error_message(exc))
    weekly = WeeklyBook.objects.select_related("campaign").annotate(
        error_count=Count("entries", distinct=True), contracts=Count("entries__contract", distinct=True),
        shops=Count("entries__contract__shop", distinct=True))
    from app_document_campaigns.models import ShopSubmission
    for book in weekly:
        submitted = ShopSubmission.objects.filter(campaign=book.campaign, shop_id__in=book.entries.values("contract__shop_id")).values("shop_id").distinct().count()
        book.response_percent = round(submitted * 100 / book.shops) if book.shops else 0
    return render(request, "app_soft_review/books.html", context(request, section="books", books=weekly,
        default_week=(today - timedelta(days=today.weekday() + 7)).isoformat()))


@workspace
def catalog(request):
    require_admin(request.user)
    kind = request.GET.get("kind", "outcome")
    model, form_class = {"outcome": (ReviewOutcome, OutcomeForm), "criterion": (ReviewCriterion, CriterionForm), "group": (ReviewGroup, GroupForm)}.get(kind, (ReviewOutcome, OutcomeForm))
    instance = get_object_or_404(model, pk=request.GET["edit"]) if request.GET.get("edit") else None
    form = form_class(request.POST or None, instance=instance)
    if request.method == "POST" and form.is_valid():
        obj = form.save()
        audit(request.user, "catalog.changed", kind=kind, object_id=obj.pk, values={key: str(value) for key, value in form.cleaned_data.items()})
        messages.success(request, "Đã lưu danh mục. Các đợt kiểm đã tạo vẫn giữ phiên bản cũ.")
        return redirect(f'{reverse("soft_review:catalog")}?kind={kind}')
    return render(request, "app_soft_review/catalog.html", context(request, section="catalog", kind=kind, form=form, items=model.objects.all(), editing=instance))
