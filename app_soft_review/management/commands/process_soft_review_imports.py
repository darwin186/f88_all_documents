from django.core.management.base import BaseCommand
from app_soft_review.models import ImportJob
from app_soft_review.services.importing import run_import


class Command(BaseCommand):
    help = "Xử lý các file bản mềm đang chờ khi không dùng Celery worker."

    def handle(self, *args, **options):
        for job_id in ImportJob.objects.filter(status=ImportJob.Status.QUEUED).values_list("pk", flat=True):
            run_import(job_id)
            self.stdout.write(f"Đã xử lý job {job_id}")
