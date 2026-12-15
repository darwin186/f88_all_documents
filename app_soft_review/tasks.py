from celery import shared_task


@shared_task(soft_time_limit=600, time_limit=660)
def process_import(job_id):
    from .services.importing import run_import
    run_import(job_id)


@shared_task
def generate_previous_week(user_id):
    """Opt-in task: configure scheduler and actor explicitly, never auto-publish/email."""
    from datetime import timedelta
    from django.contrib.auth import get_user_model
    from django.utils import timezone
    from .services.books import generate_book
    today = timezone.localdate() if timezone.is_aware(timezone.now()) else timezone.now().date()
    week = today - timedelta(days=today.weekday() + 7)
    return generate_book(get_user_model().objects.get(pk=user_id), week).pk
