import hashlib
import json
import random
from datetime import date

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from ..access import assert_review_access, can_postcheck, can_review, require_admin
from ..models import AuditLog, BatchContract, Lane, PostCheck, Review, ReviewBatch, ReviewRevision, SoftContract
from .catalog import snapshot_catalog
from .sampling import choose_sample


def audit(user, action, contract=None, batch=None, **payload):
    return AuditLog.objects.create(actor=user, action=action, contract=contract, batch=batch, payload=payload)


def pool(date_from, date_to):
    return SoftContract.objects.filter(business_date__range=(date_from, date_to), membership__isnull=True).order_by("id")


def preview_batch(params):
    rows = list(pool(params["date_from"], params["date_to"]).values("id", "shop_id", "asset_type"))
    month = params["report_month"]
    checked = BatchContract.objects.filter(batch__report_month=month).values_list("contract__shop_id", flat=True)
    result = choose_sample(rows, params["sample_size"], params["motorbike_cap"], params["seed"], checked)
    result["pool_hash"] = hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()
    return result


@transaction.atomic
def confirm_batch(user, params, preview):
    require_admin(user)
    # Lock the actual rows before checking membership; the DB one-to-one is the final guard.
    contracts = list(SoftContract.objects.select_for_update().filter(pk__in=preview["ids"]).order_by("id"))
    current = preview_batch(params)
    if current != preview or not contracts:
        raise ValidationError("Pool đã thay đổi hoặc mẫu rỗng. Hãy xem trước lại trước khi xác nhận.")
    catalog = snapshot_catalog()
    batch = ReviewBatch.objects.create(**params, catalog_snapshot=catalog, sampling_summary=preview, created_by=user)
    BatchContract.objects.bulk_create([BatchContract(batch=batch, contract=contract) for contract in contracts])
    audit(user, "batch.created", batch=batch, ids=preview["ids"], seed=params["seed"])
    return batch


@transaction.atomic
def add_manual(user, contract_id, batch_id):
    require_admin(user)
    contract = SoftContract.objects.select_for_update().get(pk=contract_id)
    batch = ReviewBatch.objects.select_for_update().get(pk=batch_id, active=True)
    if BatchContract.objects.filter(contract=contract).exists():
        raise ValidationError("Hợp đồng đã thuộc một đợt kiểm.")
    member = BatchContract.objects.create(contract=contract, batch=batch, manual=True)
    audit(user, "batch.manual_add", contract=contract, batch=batch)
    return member


@transaction.atomic
def assign_random(user, batch_id, lane, reviewer_ids, count, seed):
    require_admin(user)
    if lane not in Lane.values or not reviewer_ids or count < 1:
        raise ValidationError("Chọn luồng, người duyệt và số hợp đồng hợp lệ.")
    batch = ReviewBatch.objects.select_for_update().get(pk=batch_id, active=True)
    reviewers = list(get_user_model().objects.filter(pk__in=set(reviewer_ids), is_active=True).order_by("pk"))
    if len(reviewers) != len(set(reviewer_ids)) or any(not can_review(person, lane) for person in reviewers):
        raise ValidationError("Người được chọn phải có vai trò duyệt tương ứng và đang hoạt động.")
    members = list(batch.members.exclude(reviews__lane=lane).order_by("pk"))
    rng = random.Random(str(seed)); rng.shuffle(members); rng.shuffle(reviewers)
    members = members[:count]
    if not members:
        raise ValidationError("Không còn hợp đồng chưa phân công ở luồng này.")
    for index, member in enumerate(members):
        review = Review.objects.create(member=member, lane=lane, assigned_to=reviewers[index % len(reviewers)])
        audit(user, "review.assigned", contract=member.contract, batch=batch, review_id=review.pk,
              lane=lane, assigned_to=review.assigned_to_id, seed=str(seed))
    return len(members)


@transaction.atomic
def reassign(user, review_id, new_user_id):
    require_admin(user)
    review = Review.objects.select_for_update().get(pk=review_id)
    person = get_user_model().objects.get(pk=new_user_id, is_active=True)
    if review.first_completed_at or not can_review(person, review.lane):
        raise ValidationError("Chỉ đổi người duyệt khi chưa có kết quả và đúng vai trò.")
    previous = review.assigned_to_id
    pause(review)
    review.assigned_to = person
    review.revision += 1
    review.save()
    audit(user, "review.reassigned", contract=review.member.contract, previous=previous, assigned_to=person.pk)


def pause(review):
    if review.running_since and not review.first_completed_at:
        review.elapsed_seconds += max(0, int((timezone.now() - review.running_since).total_seconds()))
    review.running_since = None


@transaction.atomic
def start_review(user, review_id):
    review = Review.objects.select_for_update().get(pk=review_id)
    assert_review_access(user, review)
    if not review.first_completed_at and not review.running_since:
        review.started_at = review.started_at or timezone.now()
        review.running_since = timezone.now()
        review.save(update_fields=["started_at", "running_since", "updated_at"])
    return review


@transaction.atomic
def save_review(user, review_id, revision, answers, note, final):
    review = Review.objects.select_for_update().select_related("member__batch", "member__contract").get(pk=review_id)
    assert_review_access(user, review)
    if not review.member.batch.active:
        raise ValidationError("Đợt kiểm đã đóng.")
    if review.revision != revision:
        raise ValidationError("Kết quả đã thay đổi ở phiên khác. Tải lại trang để tránh ghi đè.")
    catalog = review.member.batch.catalog_snapshot
    criteria = {c["code"] for c in catalog["criteria"] if c["group__lane"] == review.lane}
    outcomes = {o["code"]: o for o in catalog["outcomes"] if o["lane"] == review.lane}
    answers = {key: value for key, value in answers.items() if value}
    if answers.keys() - criteria or any(value not in outcomes for value in answers.values()):
        raise ValidationError("Nội dung hoặc kết quả không thuộc phiên bản danh mục của đợt.")
    if len(note) > 10000:
        raise ValidationError("Ghi chú tối đa 10.000 ký tự.")
    if final and not answers:
        raise ValidationError("Cần đánh giá ít nhất một nội dung trước khi lưu kết quả.")
    if not final and review.first_completed_at:
        raise ValidationError("Kết quả đã hoàn tất; dùng Lưu kết quả để ghi một bản sửa có lịch sử.")
    count = sum(outcomes[value]["is_error"] for value in answers.values())
    pause(review)
    review.answers, review.note, review.error_count = answers, note, count
    if final:
        review.result = "fail" if count else "pass"
        if not review.first_completed_at:
            review.first_completed_at = timezone.now()
            review.original_result = {"answers": answers, "note": note, "result": review.result, "actor_id": user.pk}
        if count and not review.first_failed_at:
            review.first_failed_at = timezone.now()
    review.revision += 1
    review.save()
    payload = {"answers": answers, "note": note, "result": review.result, "final": final, "elapsed_seconds": review.elapsed_seconds}
    ReviewRevision.objects.create(review=review, number=review.revision, payload=payload, actor=user)
    audit(user, "review.completed" if final else "review.draft", contract=review.member.contract,
          review_id=review.pk, revision=review.revision, **payload)
    return review


@transaction.atomic
def postcheck(user, review_id, incorrect, note):
    if not can_postcheck(user):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied
    review = Review.objects.select_for_update().get(pk=review_id)
    if not review.first_completed_at:
        raise ValidationError("Hậu kiểm chỉ mở sau khi đã lưu kết quả.")
    if review.assigned_to_id == user.pk:
        raise ValidationError("Người duyệt không được tự hậu kiểm kết quả của mình.")
    if set(incorrect) - review.answers.keys():
        raise ValidationError("Chỉ hậu kiểm các nội dung đã được duyệt.")
    check = PostCheck.objects.create(review=review, incorrect_criteria=sorted(set(incorrect)), note=note[:10000], actor=user)
    audit(user, "review.postcheck", contract=review.member.contract, review_id=review.pk, incorrect=check.incorrect_criteria, note=note[:10000])
    return check
