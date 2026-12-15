from django.core.exceptions import ValidationError

from ..models import ReviewCriterion, ReviewOutcome


def snapshot_catalog():
    criteria = list(ReviewCriterion.objects.filter(active=True, group__active=True).order_by("group__lane", "group__order", "group_id", "order", "id").values(
        "code", "name", "tray_codes", "guidance", "conditions", "suggestion_enabled", "group__name", "group__lane", "group__package_names"))
    outcomes = list(ReviewOutcome.objects.filter(active=True, needs_confirmation=False).values(
        "code", "lane", "label", "is_error", "supplement_by", "error_group"))
    for lane in {row["group__lane"] for row in criteria}:
        lane_outcomes = [row for row in outcomes if row["lane"] == lane]
        if not any(not row["is_error"] for row in lane_outcomes) or not any(row["is_error"] for row in lane_outcomes):
            raise ValidationError("Cần danh mục kết quả hợp lệ và lỗi đã xác nhận cho cả hai luồng trước khi tạo đợt.")
    if {row["group__lane"] for row in criteria} != {"operations", "compliance"}:
        raise ValidationError("Cần nội dung kiểm cho cả Vận hành và QTRR trước khi tạo đợt.")
    return {"criteria": criteria, "outcomes": outcomes}


def suggested(criterion, contract):
    """Conditions are flat allowed attributes, exact match or membership, AND together."""
    attrs = {**contract.source_data, "asset_type": contract.asset_type, "customer_type": contract.customer_type,
             "owner_type": contract.owner_type, "contract_type": contract.contract_type,
             "package_name": contract.package_name}
    packages = criterion.get("group__package_names") or []
    return criterion.get("suggestion_enabled", True) and (not packages or contract.package_name in packages) and all(
        attrs.get(key) in expected if isinstance(expected, list) else attrs.get(key) == expected
        for key, expected in criterion.get("conditions", {}).items())
