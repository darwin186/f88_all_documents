from datetime import datetime, time, timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from app_document_campaigns.models import Campaign, CampaignError, CampaignStatusHistory, CampaignType, CampaignVersion
from ..access import require_admin
from ..models import BookEntry, Review, WeeklyBook
from .workflow import audit


@transaction.atomic
def generate_book(user, week_start):
    require_admin(user)
    if week_start.weekday() != 0:
        raise ValidationError("Ngày bắt đầu tuần phải là thứ Hai.")
    start = datetime.combine(week_start, time.min)
    if timezone.is_aware(timezone.now()):
        start = timezone.make_aware(start)
    reviews = list(Review.objects.select_for_update().filter(result="fail", first_failed_at__gte=start,
        first_failed_at__lt=start + timedelta(days=7)).select_related("member__contract__shop", "member__batch").order_by("pk"))
    pending = {}
    for review in reviews:
        catalog = review.member.batch.catalog_snapshot
        outcomes = {o["code"]: o for o in catalog["outcomes"] if o["lane"] == review.lane}
        criteria = {c["code"]: c for c in catalog["criteria"]}
        for code, value in review.answers.items():
            outcome = outcomes[value]
            if outcome["is_error"]:
                pending[(review.member.contract_id, code)] = (review, criteria[code], outcome)
    existing = set(BookEntry.objects.filter(contract_id__in=[key[0] for key in pending]).values_list("contract_id", "criterion_code"))
    pending = {key: value for key, value in pending.items() if key not in existing}
    book = WeeklyBook.objects.select_for_update().filter(week_start=week_start).first()
    # Recheck after taking the week lock: another run may have inserted these entries.
    if book:
        existing = set(BookEntry.objects.filter(contract_id__in=[key[0] for key in pending]).values_list("contract_id", "criterion_code"))
        pending = {key: value for key, value in pending.items() if key not in existing}
    if not pending:
        if book:
            return book
        raise ValidationError("Tuần này chưa có lỗi mới đủ điều kiện tạo Book lỗi.")
    if book and book.campaign.status != Campaign.Status.READY:
        raise ValidationError("Kỳ đã phát hành hoặc đóng; không tự bổ sung dữ liệu. Cần xử lý điều chỉnh trên Book lỗi.")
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
    for (contract_id, code), (review, criterion, outcome) in pending.items():
        contract = review.member.contract
        error = CampaignError.objects.create(campaign=campaign, version=campaign.current_version,
            source_key=f"soft:{contract_id}:{code}", source_object_id=contract_id,
            error_type=CampaignError.ErrorType.DOCUMENT, shop=contract.shop,
            region_id=contract.manager_snapshot.get("region_id"), area_manager_id=contract.manager_snapshot.get("area_manager_id"),
            manager_snapshot={**contract.manager_snapshot, "soft_review": {"loan_code": contract.loan_code,
                "lane": review.lane, "outcome": outcome, "reviewer_id": review.assigned_to_id,
                "batch_id": review.member.batch_id, "revision": review.revision, "week": str(week_start)}},
            code=contract.loan_code, contract_code=contract.contract_code, customer_name=contract.customer_name,
            document_type_name=criterion["name"], checking_issue=f'{outcome["code"]}. {outcome["label"]}',
            source_created_at=review.first_failed_at, checklist_template=campaign.campaign_type.shop_checklist_template)
        BookEntry.objects.create(book=book, contract=contract, criterion_code=code, campaign_error=error)
    audit(user, "book.generated", week=str(week_start), campaign_id=campaign.pk, added=len(pending))
    return book
