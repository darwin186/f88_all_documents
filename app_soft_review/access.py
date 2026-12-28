from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db.models import Q

from .models import Lane, SoftContract


def is_admin(user):
    return user.is_authenticated and user.is_active and (user.is_superuser or user.groups.filter(name="admin").exists())


def require_admin(user):
    if not is_admin(user):
        raise PermissionDenied("Chỉ quản trị PVH được thực hiện thao tác này.")


def can_review(user, lane):
    role = "checker" if lane == Lane.OPERATIONS else "risk"
    return is_admin(user) or user.groups.filter(name=role).exists()


def reviewers_for(lane):
    """Active accounts that can_review() accepts for this lane."""
    role = "checker" if lane == Lane.OPERATIONS else "risk"
    return get_user_model().objects.filter(is_active=True).filter(
        Q(groups__name__in=[role, "admin"]) | Q(is_superuser=True)).distinct().order_by("username")


def can_postcheck(user):
    return is_admin(user) or user.has_perm("app_soft_review.add_postcheck")


def visible_contracts(user):
    qs = SoftContract.objects.select_related("shop", "shop__region_id", "membership__batch")
    if is_admin(user):
        return qs
    # PGD responds through Book lỗi, not this inspection workspace.
    scope = Q(membership__reviews__assigned_to=user)
    if can_postcheck(user):
        # Post-check adds completed contracts; it never hides the user's own open assignments.
        scope |= Q(membership__reviews__first_completed_at__isnull=False)
    return qs.filter(scope).distinct()


def assert_review_access(user, review):
    if not is_admin(user) and (review.assigned_to_id != user.pk or not can_review(user, review.lane)):
        raise PermissionDenied("Bạn không được giao duyệt luồng này.")
