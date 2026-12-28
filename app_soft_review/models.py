from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.db import models


def private_import_storage():
    return FileSystemStorage(location=settings.BASE_DIR / "private_uploads" / "soft_review")


class Lane(models.TextChoices):
    OPERATIONS = "operations", "Vận hành"
    COMPLIANCE = "compliance", "QTRR / TĐTD"


class ReviewGroup(models.Model):
    code = models.SlugField(max_length=60, unique=True)
    name = models.CharField(max_length=200)
    lane = models.CharField(max_length=20, choices=Lane.choices)
    order = models.PositiveIntegerField(default=0)
    package_names = models.JSONField(default=list, blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["lane", "order", "id"]

    def __str__(self):
        return self.name


class ReviewCriterion(models.Model):
    code = models.CharField(max_length=60, unique=True)
    name = models.CharField(max_length=255)
    group = models.ForeignKey(ReviewGroup, on_delete=models.PROTECT, related_name="criteria")
    tray_codes = models.CharField(max_length=60, blank=True)
    guidance = models.TextField(blank=True)
    # Declarative suggestions only; never blocks a reviewer from assessing a criterion.
    conditions = models.JSONField(default=dict, blank=True)
    suggestion_enabled = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["group__order", "order", "id"]

    def __str__(self):
        return self.name


class ReviewOutcome(models.Model):
    code = models.CharField(max_length=60)
    lane = models.CharField(max_length=20, choices=Lane.choices)
    label = models.CharField(max_length=500)
    is_error = models.BooleanField(default=True)
    supplement_by = models.CharField(max_length=20, choices=[("", "Chưa phân loại"), ("shop", "PGD"), ("customer", "Khách hàng")], blank=True)
    error_group = models.CharField(max_length=100, blank=True)
    active = models.BooleanField(default=True)
    needs_confirmation = models.BooleanField(default=False)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["lane", "order", "id"]
        constraints = [models.UniqueConstraint(fields=["lane", "code"], name="soft_outcome_lane_code")]


class ImportJob(models.Model):
    class Status(models.TextChoices):
        QUEUED = "queued", "Chờ xử lý"
        RUNNING = "running", "Đang chuẩn hóa"
        DONE = "done", "Hoàn thành"
        FAILED = "failed", "Thất bại"

    # Empty for imports pushed through the API, which have no file.
    source_file = models.FileField(storage=private_import_storage, upload_to="%Y/%m/", blank=True)
    filename = models.CharField(max_length=255)
    checksum = models.CharField(max_length=64)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.QUEUED)
    accepted = models.PositiveIntegerField(default=0)
    rejected = models.PositiveIntegerField(default=0)
    message = models.TextField(blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    # API only: the caller's request_id makes a retry return the first result instead of importing again.
    request_key = models.CharField(max_length=100, unique=True, null=True, blank=True)
    api_token = models.ForeignKey("app_documents.ExternalDocumentIntakeToken", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")

    class Meta:
        ordering = ["-id"]


class ImportRejection(models.Model):
    job = models.ForeignKey(ImportJob, on_delete=models.CASCADE, related_name="rejections")
    row_number = models.PositiveIntegerField()
    loan_code = models.CharField(max_length=100, blank=True)
    code = models.CharField(max_length=40, blank=True)
    reason = models.TextField()


class SoftContract(models.Model):
    loan_code = models.CharField(max_length=50, unique=True)
    contract_code = models.CharField(max_length=50, db_index=True)
    contract = models.ForeignKey("app_documents.ContractDetail", on_delete=models.PROTECT, null=True, blank=True)
    loan = models.ForeignKey("app_documents.LoanDetail", on_delete=models.PROTECT, null=True, blank=True)
    shop = models.ForeignKey("app_documents.Shop", on_delete=models.PROTECT)
    customer_name = models.CharField(max_length=255)
    business_date = models.DateField(db_index=True)
    asset_type = models.CharField(max_length=20, choices=[("motorbike", "Xe máy"), ("car", "Ô tô"), ("other", "Khác")])
    customer_type = models.CharField(max_length=3, choices=[("KHM", "Khách mới"), ("KHC", "Khách cũ")])
    contract_type = models.CharField(max_length=20, choices=[("electronic", "Ký HĐĐT"), ("paper", "Ký giấy")])
    owner_type = models.CharField(max_length=3, choices=[("CC", "Chính chủ"), ("KCC", "Không chính chủ")])
    package_name = models.CharField(max_length=255, blank=True)
    source_data = models.JSONField(default=dict)
    manager_snapshot = models.JSONField(default=dict)
    import_job = models.ForeignKey(ImportJob, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-business_date", "id"]


class ReviewBatch(models.Model):
    name = models.CharField(max_length=255)
    date_from = models.DateField()
    date_to = models.DateField()
    review_date = models.DateField()
    report_month = models.DateField()
    sample_size = models.PositiveIntegerField()
    motorbike_cap = models.PositiveIntegerField(default=7)
    seed = models.CharField(max_length=64)
    sampling_summary = models.JSONField(default=dict)
    catalog_snapshot = models.JSONField(default=dict)
    active = models.BooleanField(default=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return self.name


class BatchContract(models.Model):
    batch = models.ForeignKey(ReviewBatch, on_delete=models.PROTECT, related_name="members")
    # A loan can belong to one and only one inspection batch, including manual additions.
    contract = models.OneToOneField(SoftContract, on_delete=models.PROTECT, related_name="membership")
    manual = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)


class Review(models.Model):
    member = models.ForeignKey(BatchContract, on_delete=models.PROTECT, related_name="reviews")
    lane = models.CharField(max_length=20, choices=Lane.choices)
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="soft_reviews")
    assigned_at = models.DateTimeField(auto_now_add=True)
    answers = models.JSONField(default=dict, blank=True)
    note = models.TextField(blank=True)
    result = models.CharField(max_length=12, choices=[("", "Chưa lưu kết quả"), ("pass", "Đạt"), ("fail", "Không đạt")], blank=True)
    error_count = models.PositiveIntegerField(default=0)
    revision = models.PositiveIntegerField(default=0)
    started_at = models.DateTimeField(null=True, blank=True)
    running_since = models.DateTimeField(null=True, blank=True)
    elapsed_seconds = models.PositiveIntegerField(default=0)
    first_completed_at = models.DateTimeField(null=True, blank=True)
    first_failed_at = models.DateTimeField(null=True, blank=True)
    original_result = models.JSONField(default=dict, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["member", "lane"], name="soft_review_member_lane")]


class ReviewRevision(models.Model):
    review = models.ForeignKey(Review, on_delete=models.PROTECT, related_name="revisions")
    number = models.PositiveIntegerField()
    payload = models.JSONField()
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["review", "number"], name="soft_revision_number")]
        ordering = ["-id"]


class PostCheck(models.Model):
    review = models.ForeignKey(Review, on_delete=models.PROTECT, related_name="post_checks")
    incorrect_criteria = models.JSONField(default=list)
    note = models.TextField(blank=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)


class AuditLog(models.Model):
    contract = models.ForeignKey(SoftContract, on_delete=models.PROTECT, null=True, blank=True, related_name="history")
    batch = models.ForeignKey(ReviewBatch, on_delete=models.PROTECT, null=True, blank=True)
    action = models.CharField(max_length=80)
    payload = models.JSONField(default=dict)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]


class WeeklyBook(models.Model):
    week_start = models.DateField(unique=True)
    campaign = models.OneToOneField("app_document_campaigns.Campaign", on_delete=models.PROTECT)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)


class BookEntry(models.Model):
    book = models.ForeignKey(WeeklyBook, on_delete=models.PROTECT, related_name="entries")
    contract = models.ForeignKey(SoftContract, on_delete=models.PROTECT)
    criterion_code = models.CharField(max_length=60)
    campaign_error = models.OneToOneField("app_document_campaigns.CampaignError", on_delete=models.PROTECT)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["contract", "criterion_code"], name="soft_book_contract_criterion")]
