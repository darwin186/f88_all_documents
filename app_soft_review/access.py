from django.core.exceptions import PermissionDenied

from .models import Lane, SoftContract


def is_admin(user):
    return user.is_authenticated and user.is_active and (user.is_superuser or user.groups.filter(name="admin").exists())


def require_admin(user):
    if not is_admin(user):
        raise PermissionDenied("Chỉ quản trị PVH được thực hiện thao tác này.")


def can_review(user, lane):
    role = "checker" if lane == Lane.OPERATIONS else "risk"
    return is_admin(user) or user.groups.filter(name=role).exists()


def can_postcheck(user):
    return is_admin(user) or user.has_perm("app_soft_review.add_postcheck")


def visible_contracts(user):
    qs = SoftContract.objects.select_related("shop", "shop__region_id", "membership__batch")
    if is_admin(user):
        return qs
    if can_postcheck(user):
        return qs.filter(membership__reviews__first_completed_at__isnull=False).distinct()
    # PGD responds through Book lỗi, not this inspection workspace.
    return qs.filter(membership__reviews__assigned_to=user).distinct()


def assert_review_access(user, review):
    if not is_admin(user) and (review.assigned_to_id != user.pk or not can_review(user, review.lane)):
        raise PermissionDenied("Bạn không được giao duyệt luồng này.")
