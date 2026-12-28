from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from app_document_campaigns.models import Campaign, CampaignError, CampaignStatusHistory, CampaignType, CampaignVersion
from ..access import require_admin
from ..models import BookEntry, Review, ReviewBatch, ReviewRevision, WeeklyBook
from .workflow import audit

WEEK = timedelta(days=7)


def week_of(moment):
    day = timezone.localtime(moment).date() if timezone.is_aware(moment) else moment.date()
    return day - timedelta(days=day.weekday())


def current_errors(answers, lane, catalog):
    """Criterion code -> error outcome for the answers currently saved in one lane."""
    outcomes = {o["code"]: o for o in catalog["outcomes"] if o["lane"] == lane and o["is_error"]}
    return {code: outcomes[value] for code, value in answers.items() if value in outcomes}


def error_since(revisions, code, lane, catalog):
    """When the current uninterrupted run of errors on this criterion was first saved as a final result."""
    since = None
    for created_at, payload in revisions:
        if not payload.get("final"):
            continue
        since = (since or created_at) if code in current_errors(payload["answers"], lane, catalog) else None
    return since


def unbooked_errors(reviews=None):
    """Errors not in any book, as {(contract_id, criterion_code): {review_id, home, week}}.

    `home` is the week of the first failed result. Once that book has been published, a later error moves to
    `week`: the first unpublished week that is after `home` and not earlier than the week the error was saved.
    """
    reviews = Review.objects.all() if reviews is None else reviews
    rows = list(reviews.filter(result="fail").order_by("pk").values(
        "pk", "lane", "answers", "first_failed_at", "member__contract_id", "member__batch_id"))
    catalogs = dict(ReviewBatch.objects.filter(pk__in={row["member__batch_id"] for row in rows}).values_list("pk", "catalog_snapshot"))
    booked = set(BookEntry.objects.values_list("contract_id", "criterion_code"))
    locked = set(WeeklyBook.objects.exclude(campaign__status=Campaign.Status.READY).values_list("week_start", flat=True))
    found = {}
    for row in rows:
        catalog = catalogs[row["member__batch_id"]]
        codes = [code for code in current_errors(row["answers"], row["lane"], catalog)
                 if (row["member__contract_id"], code) not in booked]
        if not codes:
            continue
        home = week_of(row["first_failed_at"])
        revisions = list(ReviewRevision.objects.filter(review_id=row["pk"]).order_by("number").values_list(
            "created_at", "payload")) if home in locked else []
        for code in codes:
            week = home
            if home in locked:
                since = error_since(revisions, code, row["lane"], catalog) or row["first_failed_at"]
                week = max(home + WEEK, week_of(since))
                while week in locked:
                    week += WEEK
            found[(row["member__contract_id"], code)] = {"review_id": row["pk"], "home": home, "week": week}
    return found


def error_values(review, criterion, outcome, week_start):
    contract = review.member.contract
    return {"manager_snapshot": {**contract.manager_snapshot, "soft_review": {"loan_code": contract.loan_code,
                "lane": review.lane, "outcome": outcome, "reviewer_id": review.assigned_to_id,
                "batch_id": review.member.batch_id, "revision": review.revision, "week": str(week_start)}},
            "document_type_name": criterion["name"], "checking_issue": f'{outcome["code"]}. {outcome["label"]}'}


@transaction.atomic
def sync_review(user, review):
    """Mirror the saved result into books not yet published; a published book is never changed."""
    catalog = review.member.batch.catalog_snapshot
    criteria = {c["code"]: c for c in catalog["criteria"] if c["group__lane"] == review.lane}
    entries = BookEntry.objects.filter(contract_id=review.member.contract_id, criterion_code__in=criteria)
    campaign_ids = set(entries.values_list("book__campaign_id", flat=True))
    if not campaign_ids:
        return
    # Read the status only after locking: publication may have finished while waiting.
    ready = [campaign.pk for campaign in Campaign.objects.select_for_update().filter(pk__in=campaign_ids).order_by("pk")
             if campaign.status == Campaign.Status.READY]
    errors = current_errors(review.answers, review.lane, catalog) if review.result == "fail" else {}
    # Rows an administrator already excluded in Book lỗi keep that decision.
    for entry in entries.filter(book__campaign_id__in=ready, campaign_error__status=CampaignError.Status.READY).select_related("book", "campaign_error"):
        error, code = entry.campaign_error, entry.criterion_code
        if code not in errors:
            entry.delete()
            error.status = CampaignError.Status.EXCLUDED
            error.save(update_fields=["status", "updated_at"])
            audit(user, "book.entry_removed", contract=review.member.contract, week=str(entry.book.week_start),
                  criterion=code, issue=error.checking_issue, revision=review.revision)
            continue
        values = error_values(review, criteria[code], errors[code], entry.book.week_start)
        if error.checking_issue != values["checking_issue"]:
            audit(user, "book.entry_updated", contract=review.member.contract, week=str(entry.book.week_start),
                  criterion=code, previous=error.checking_issue, issue=values["checking_issue"], revision=review.revision)
            for field, value in values.items():
                setattr(error, field, value)
            error.save(update_fields=[*values, "updated_at"])


@transaction.atomic
def generate_book(user, week_start):
    require_admin(user)
    if week_start.weekday() != 0:
        raise ValidationError("Ngày bắt đầu tuần phải là thứ Hai.")
    review_ids = {item["review_id"] for item in unbooked_errors().values() if week_start in (item["home"], item["week"])}
    # Lock the reviews, then recompute: a result may have been corrected in the meantime.
    reviews = {review.pk: review for review in Review.objects.select_for_update(of=("self",)).filter(pk__in=review_ids).select_related(
        "member__contract__shop", "member__batch").order_by("pk")}
    book = WeeklyBook.objects.select_for_update().filter(week_start=week_start).first()
    unbooked = unbooked_errors(Review.objects.filter(pk__in=review_ids))
    pending = {key: item for key, item in unbooked.items() if item["week"] == week_start}
    if book and book.campaign.status != Campaign.Status.READY:
        moved = sorted({item["week"] for item in unbooked.values() if item["home"] == week_start})
        if moved:
            weeks = ", ".join(f"{week:%d/%m/%Y}" for week in moved)
            raise ValidationError(f"Kỳ đã phát hành hoặc đóng nên giữ nguyên dữ liệu. Lỗi phát sinh thêm sẽ vào Book lỗi tuần bắt đầu {weeks}.")
        return book
    if book:
        for review in Review.objects.filter(member__contract__bookentry__book=book).select_related("member__contract", "member__batch").distinct():
            sync_review(user, review)
    if not pending:
        if book:
            return book
        raise ValidationError("Tuần này chưa có lỗi mới đủ điều kiện tạo Book lỗi.")
    if not book:
        kind, _ = CampaignType.objects.get_or_create(code="soft-copy", defaults={"code_prefix": "DEC-SC", "name": "Chứng từ bản mềm"})
        # Serialize the check/create per type, including simultaneous runs for an empty week.
        CampaignType.objects.select_for_update().get(pk=kind.pk)
        book = WeeklyBook.objects.filter(week_start=week_start).first()
        if book:
            # A concurrent generator committed while waiting: recompute from persisted entries.
            return generate_book(user, week_start)
        iso_year, iso_week, _ = week_start.isocalendar()
        campaign = Campaign.objects.create(campaign_type=kind, report_month=week_start.replace(day=1),
            period_key=f"{iso_year}-W{iso_week:02d}", code=f"DEC-SC-{iso_year}W{iso_week:02d}",
            name=f"Kiểm bản mềm · tuần {iso_week:02d}/{iso_year}", status=Campaign.Status.READY, created_by=user)
        version = CampaignVersion.objects.create(campaign=campaign, version_number=1, source_type=CampaignVersion.SourceType.ADJUSTMENT,
            status=CampaignVersion.Status.PUBLISHED, published_at=timezone.now(), created_by=user)
        campaign.current_version = version
        campaign.save(update_fields=["current_version"])
        CampaignStatusHistory.objects.create(campaign=campaign, from_status=Campaign.Status.DRAFT, to_status=Campaign.Status.READY,
            reason="Sinh dữ liệu kiểm bản mềm theo tuần; chưa gửi PGD.", changed_by=user)
        book = WeeklyBook.objects.create(week_start=week_start, campaign=campaign, created_by=user)
    campaign = Campaign.objects.select_for_update().get(pk=book.campaign_id)
    if campaign.status != Campaign.Status.READY:
        raise ValidationError("Kỳ đã được phát hành trong lúc xử lý. Không thay đổi dữ liệu kỳ này.")
    # One contract × criterion has a single entry globally, including subsequent weeks.
    for (contract_id, code), item in pending.items():
        review = reviews[item["review_id"]]
        catalog, contract = review.member.batch.catalog_snapshot, review.member.contract
        criterion = next(c for c in catalog["criteria"] if c["code"] == code)
        outcome = current_errors(review.answers, review.lane, catalog)[code]
        # update_or_create restores the row when a corrected criterion becomes an error again before publication.
        error, _ = CampaignError.objects.update_or_create(campaign=campaign, source_key=f"soft:{contract_id}:{code}", defaults={
            "version": campaign.current_version, "source_object_id": contract_id, "status": CampaignError.Status.READY,
            "error_type": CampaignError.ErrorType.DOCUMENT, "shop": contract.shop,
            "region_id": contract.manager_snapshot.get("region_id"), "area_manager_id": contract.manager_snapshot.get("area_manager_id"),
            "code": contract.loan_code, "contract_code": contract.contract_code, "customer_name": contract.customer_name,
            "source_created_at": review.first_failed_at, "checklist_template": campaign.campaign_type.shop_checklist_template,
            **error_values(review, criterion, outcome, week_start)})
        BookEntry.objects.create(book=book, contract=contract, criterion_code=code, campaign_error=error)
    audit(user, "book.generated", week=str(week_start), campaign_id=campaign.pk, added=len(pending))
    return book
