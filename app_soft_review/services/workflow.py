import hashlib
import json
import random
from datetime import date

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from ..access import assert_review_access, can_postcheck, can_review, require_admin, reviewers_for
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


def lock_active_batch(batch_id):
    batch = ReviewBatch.objects.select_for_update().filter(pk=batch_id, active=True).first()
    if not batch:
        raise ValidationError("Đợt kiểm không tồn tại hoặc đã đóng.")
    return batch


@transaction.atomic
def add_manual(user, contract_id, batch_id, reviewers=None):
    """Add one contract to a running batch; `reviewers` optionally maps a lane to the chosen reviewer id."""
    require_admin(user)
    contract = SoftContract.objects.select_for_update().get(pk=contract_id)
    batch = lock_active_batch(batch_id)
    if BatchContract.objects.filter(contract=contract).exists():
        raise ValidationError("Hợp đồng đã thuộc một đợt kiểm.")
    member = BatchContract.objects.create(contract=contract, batch=batch, manual=True)
    audit(user, "batch.manual_add", contract=contract, batch=batch)
    for lane, reviewer_id in (reviewers or {}).items():
        if reviewer_id:
            assign_reviewer(user, member.pk, lane, reviewer_id)
    return member


@transaction.atomic
def assign_reviewer(user, member_id, lane, reviewer_id):
    """Give one contract to a chosen reviewer, for a lane nobody has been assigned to yet."""
    require_admin(user)
    member = BatchContract.objects.select_related("contract").get(pk=member_id)
    batch = lock_active_batch(member.batch_id)
    person = reviewers_for(lane).filter(pk=reviewer_id).first() if lane in Lane.values else None
    if not person:
        raise ValidationError("Người được chọn phải có vai trò duyệt tương ứng và đang hoạt động.")
    if member.reviews.filter(lane=lane).exists():
        raise ValidationError("Luồng này đã có người duyệt. Dùng Chuyển giao để đổi người.")
    review = Review.objects.create(member=member, lane=lane, assigned_to=person)
    audit(user, "review.assigned", contract=member.contract, batch=batch, review_id=review.pk,
          lane=lane, assigned_to=person.pk, manual=True)
    return review


@transaction.atomic
def set_batch_active(user, batch_id, active):
    """A closed batch keeps its results readable but accepts no new contracts, assignments or saves."""
    require_admin(user)
    batch = ReviewBatch.objects.select_for_update().get(pk=batch_id)
    if batch.active == active:
        return batch
    batch.active = active
    batch.save(update_fields=["active"])
    if not active:
        for review in Review.objects.select_for_update(of=("self",)).filter(member__batch=batch, running_since__isnull=False).order_by("pk"):
            pause(review)
            review.save(update_fields=["elapsed_seconds", "running_since", "updated_at"])
    audit(user, "batch.reopened" if active else "batch.closed", batch=batch)
    return batch


def saved_member_ids(members):
    """Members where somebody has saved a draft or a result in either lane."""
    return ReviewRevision.objects.filter(review__member__in=members).values("review__member_id")


@transaction.atomic
def release_contracts(user, batch_id, contract_id=None):
    """Return contracts nobody has worked on to the sampling pool; saved drafts and results are never removed."""
    require_admin(user)
    batch = ReviewBatch.objects.select_for_update().get(pk=batch_id)
    members = BatchContract.objects.filter(batch=batch)
    if contract_id is not None:
        members = members.filter(contract_id=contract_id)
    # Wait for reviewers who are saving right now, then look at what has been saved.
    list(Review.objects.select_for_update(of=("self",)).filter(member__in=members).order_by("pk").values_list("pk", flat=True))
    removed = list(members.exclude(pk__in=saved_member_ids(members)).select_related("contract").prefetch_related("reviews"))
    if not removed:
        raise ValidationError("Không gỡ được: hợp đồng đã có người lưu nháp hoặc lưu kết quả.")
    logs = [AuditLog(actor=user, action="batch.contract_removed", contract=member.contract, batch=batch,
                     payload={"manual": member.manual, "assigned": {r.lane: r.assigned_to_id for r in member.reviews.all()}}) for member in removed]
    ids = [member.pk for member in removed]
    Review.objects.filter(member__in=ids).delete()
    BatchContract.objects.filter(pk__in=ids).delete()
    AuditLog.objects.bulk_create(logs)
    return len(removed)


@transaction.atomic
def assign_random(user, batch_id, lane, reviewer_ids, count, seed):
    require_admin(user)
    if lane not in Lane.values or not reviewer_ids or count < 1:
        raise ValidationError("Chọn luồng, người duyệt và số hợp đồng hợp lệ.")
    batch = lock_active_batch(batch_id)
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
    if not review.member.batch.active:
        raise ValidationError("Đợt kiểm đã đóng.")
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
    # Processing time belongs to the assignee; an administrator looking at the tab must not start it.
    if review.assigned_to_id == user.pk and not review.first_completed_at and not review.running_since:
        review.started_at = review.started_at or timezone.now()
        review.running_since = timezone.now()
        review.save(update_fields=["started_at", "running_since", "updated_at"])
    return review


@transaction.atomic
def pause_review(user, review_id, session):
    """Stop the timer when the assignee leaves the review tab without saving a draft.

    `session` is the running_since value the page received, so a late request from a closed page
    cannot stop a timer that a newer page has started.
    """
    review = Review.objects.select_for_update().get(pk=review_id)
    assert_review_access(user, review)
    if review.assigned_to_id == user.pk and review.running_since and review.running_since.isoformat() == session:
        pause(review)
        review.save(update_fields=["elapsed_seconds", "running_since", "updated_at"])
    return review


@transaction.atomic
def save_review(user, review_id, revision, answers, note, final):
    review = Review.objects.select_for_update(of=("self",)).select_related("member__batch", "member__contract").get(pk=review_id)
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
    if final:
        from .books import sync_review
        sync_review(user, review)
    return review


def is_own_result(user, review):
    """The assignee, or anyone who saved a version of the result, cannot post-check it."""
    return review.assigned_to_id == user.pk or review.revisions.filter(actor=user).exists()


@transaction.atomic
def postcheck(user, review_id, incorrect, note):
    if not can_postcheck(user):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied
    review = Review.objects.select_for_update().get(pk=review_id)
    if not review.first_completed_at:
        raise ValidationError("Hậu kiểm chỉ mở sau khi đã lưu kết quả.")
    if is_own_result(user, review):
        raise ValidationError("Người duyệt không được tự hậu kiểm kết quả của mình.")
    if set(incorrect) - review.answers.keys():
        raise ValidationError("Chỉ hậu kiểm các nội dung đã được duyệt.")
    check = PostCheck.objects.create(review=review, incorrect_criteria=sorted(set(incorrect)), note=note[:10000], actor=user)
    audit(user, "review.postcheck", contract=review.member.contract, review_id=review.pk, incorrect=check.incorrect_criteria, note=note[:10000])
    return check
