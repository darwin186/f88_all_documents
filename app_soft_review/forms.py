import json
import secrets
import unicodedata
from datetime import date

from django import forms
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.utils import timezone

from app_documents.models import Region, Shop
from .access import reviewers_for
from .models import Lane, ReviewBatch, ReviewCriterion, ReviewGroup, ReviewOutcome


def person_label(user):
    name = user.get_full_name()
    return f"{name} · {user.username}" if name else user.username


class PersonField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return person_label(obj)


class PeopleField(forms.ModelMultipleChoiceField):
    def label_from_instance(self, obj):
        return person_label(obj)


def date_widget():
    # ISO value for the kit Date component, whatever the active locale is.
    return forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"})


class FiltersForm(forms.Form):
    # One kit Date range field: "YYYY-MM-DD to YYYY-MM-DD", or one date when both ends are the same day.
    dates = forms.CharField(label="Ngày phát sinh", required=False)
    q = forms.CharField(label="Hợp đồng / GNN / khách hàng", required=False)
    result = forms.ChoiceField(label="Kết quả", choices=[("", "Tất cả kết quả"), ("pass", "Đạt"), ("fail", "Không đạt"), ("pending", "Chưa lưu kết quả")], required=False)
    shop = forms.ModelChoiceField(label="PGD", empty_label="Tất cả PGD", queryset=Shop.objects.all().order_by("shop_name"), required=False)
    region = forms.ModelChoiceField(label="Vùng", empty_label="Tất cả vùng", queryset=Region.objects.all(), required=False)
    asset_type = forms.ChoiceField(label="Tài sản", choices=[("", "Tất cả tài sản"), ("car", "Ô tô"), ("motorbike", "Xe máy"), ("other", "Khác")], required=False)
    batch = forms.ModelChoiceField(label="Đợt kiểm", empty_label="Tất cả đợt kiểm", queryset=ReviewBatch.objects.all(), required=False)
    operations = PersonField(label="Người duyệt Vận hành", empty_label="Người duyệt Vận hành", queryset=reviewers_for(Lane.OPERATIONS), required=False)
    compliance = PersonField(label="Người duyệt QTRR", empty_label="Người duyệt QTRR", queryset=reviewers_for(Lane.COMPLIANCE), required=False)

    def clean_dates(self):
        value = (self.cleaned_data["dates"] or "").strip()
        if not value:
            return None, None
        parts = [part.strip() for part in value.split("to")]
        try:
            days = [date.fromisoformat(part) if part else None for part in parts]
        except ValueError:
            raise ValidationError("Khoảng ngày không hợp lệ.")
        if len(days) > 2:
            raise ValidationError("Khoảng ngày không hợp lệ.")
        first, last = days[0], days[-1]
        if first and last and last < first:
            raise ValidationError("Ngày kết thúc phải từ ngày bắt đầu trở đi.")
        return first, last


def month_choices(today=None, before=12, after=1):
    today = today or timezone.now().date()
    index = today.year * 12 + today.month - 1
    months = [divmod(number, 12) for number in range(index + after, index - before - 1, -1)]
    return [("", "Theo ngày bắt đầu data")] + [(f"{year}-{month + 1:02d}", f"Tháng {month + 1:02d}/{year}") for year, month in months]


class BatchForm(forms.Form):
    name = forms.CharField(label="Tên đợt kiểm", max_length=255)
    date_from = forms.DateField(label="Data từ ngày", widget=date_widget())
    date_to = forms.DateField(label="Data đến ngày", widget=date_widget())
    review_date = forms.DateField(label="Ngày kiểm", widget=date_widget())
    report_month = forms.DateField(label="Tháng kiểm", input_formats=["%Y-%m"], required=False, widget=forms.Select)
    sample_size = forms.IntegerField(label="Cỡ mẫu", min_value=1, max_value=20000, initial=100)
    motorbike_cap = forms.IntegerField(label="Trần xe máy / PGD", min_value=1, max_value=20000, initial=7)
    seed = forms.CharField(label="Seed lấy mẫu (lưu để kiểm lại)", max_length=64, initial=secrets.token_hex)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        choices = month_choices()
        chosen = self.data.get("report_month") if self.is_bound else ""
        if chosen and chosen not in dict(choices):
            choices.append((chosen, chosen))
        self.fields["report_month"].widget.choices = choices
        self.fields["date_to"].link_min = "id_date_from"

    def clean(self):
        data = super().clean()
        if data.get("date_from") and data.get("date_to") and data["date_to"] < data["date_from"]:
            raise ValidationError("Khoảng ngày data không hợp lệ.")
        if data.get("date_from") and not data.get("report_month") and "report_month" not in self.errors:
            data["report_month"] = data["date_from"].replace(day=1)
        return data


class AssignmentForm(forms.Form):
    lane = forms.ChoiceField(label="Luồng duyệt", choices=Lane.choices)
    reviewers = PeopleField(label="Người duyệt trong ngày", queryset=get_user_model().objects.filter(is_active=True).filter(Q(groups__name__in=["checker", "risk", "admin"]) | Q(is_superuser=True)).distinct())
    count = forms.IntegerField(label="Số HĐ cần phân công", min_value=1, max_value=20000)


class OutcomeForm(forms.ModelForm):
    class Meta:
        model = ReviewOutcome
        fields = ["lane", "code", "label", "is_error", "supplement_by", "error_group", "active", "needs_confirmation", "order"]
        labels = {"lane": "Luồng", "code": "Mã", "label": "Tên kết quả / lỗi", "is_error": "Là lỗi", "supplement_by": "Người bổ sung", "error_group": "Nhóm lỗi", "active": "Đang dùng", "needs_confirmation": "Chờ xác nhận danh mục", "order": "Thứ tự"}

    def clean(self):
        data = super().clean()
        fold = lambda label: " ".join(unicodedata.normalize("NFC", label).casefold().split())
        labels = ReviewOutcome.objects.filter(lane=data.get("lane")).exclude(pk=self.instance.pk).values_list("label", flat=True)
        if any(fold(label) == fold(data.get("label") or "") for label in labels):
            raise ValidationError("Nội dung đã tồn tại trong luồng này; nên sửa mục cũ hoặc ẩn mục trùng.")
        if data.get("is_error") and not data.get("needs_confirmation") and (not data.get("supplement_by") or not data.get("error_group")):
            raise ValidationError("Lỗi đã xác nhận phải có người bổ sung và nhóm lỗi theo danh mục chuẩn.")
        return data


class GroupForm(forms.ModelForm):
    class Meta:
        model = ReviewGroup
        fields = ["code", "name", "lane", "order", "package_names", "active"]
        labels = {"code": "Mã nhóm", "name": "Tên nhóm", "lane": "Luồng", "order": "Thứ tự", "package_names": "Gói vay áp dụng (mảng JSON; [] = tất cả)", "active": "Đang dùng"}

    def clean_package_names(self):
        value = self.cleaned_data.get("package_names") or []
        if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
            raise ValidationError("Nhập mảng tên gói vay dạng [\"CIMB\"].")
        return value


class CriterionForm(forms.ModelForm):
    class Meta:
        model = ReviewCriterion
        fields = ["code", "name", "group", "tray_codes", "guidance", "conditions", "suggestion_enabled", "order", "active"]
        labels = {"code": "Mã nội dung", "name": "Nội dung kiểm", "group": "Nhóm", "tray_codes": "Mã khay LOS", "guidance": "Hướng dẫn kiểm", "conditions": "Điều kiện gợi ý (JSON)", "suggestion_enabled": "Bật gợi ý tự động (khi đủ thuộc tính nguồn)", "order": "Thứ tự", "active": "Đang dùng"}

    def clean_conditions(self):
        value = self.cleaned_data.get("conditions") or {}
        allowed = {"asset_type", "customer_type", "owner_type", "contract_type", "package_name", "disbursement_method", "funding_source"}
        if not isinstance(value, dict) or set(value) - allowed or any(not isinstance(v, (str, list)) or (isinstance(v, list) and any(not isinstance(item, str) for item in v)) for v in value.values()):
            raise ValidationError("Điều kiện là object gồm thuộc tính HĐ và giá trị chuỗi hoặc mảng chuỗi.")
        return value
