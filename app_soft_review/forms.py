import json
import secrets
import unicodedata

from django import forms
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db.models import Q

from app_documents.models import Region, Shop
from .models import Lane, ReviewBatch, ReviewCriterion, ReviewGroup, ReviewOutcome


class FiltersForm(forms.Form):
    date_from = forms.DateField(label="Từ ngày", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    date_to = forms.DateField(label="Đến ngày", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    q = forms.CharField(label="Hợp đồng / GNN / khách hàng", required=False)
    shop = forms.ModelChoiceField(label="PGD", queryset=Shop.objects.all().order_by("shop_name"), required=False)
    region = forms.ModelChoiceField(label="Vùng", queryset=Region.objects.all(), required=False)
    asset_type = forms.ChoiceField(label="Tài sản", choices=[("", "Tất cả"), ("car", "Ô tô"), ("motorbike", "Xe máy"), ("other", "Khác")], required=False)
    batch = forms.ModelChoiceField(label="Đợt kiểm", queryset=ReviewBatch.objects.all(), required=False)
    operations = forms.ModelChoiceField(label="Người duyệt VH", queryset=get_user_model().objects.filter(is_active=True).filter(Q(groups__name="checker") | Q(groups__name="admin") | Q(is_superuser=True)).distinct(), required=False)
    compliance = forms.ModelChoiceField(label="Người duyệt QTRR", queryset=get_user_model().objects.filter(is_active=True).filter(Q(groups__name="risk") | Q(groups__name="admin") | Q(is_superuser=True)).distinct(), required=False)
    result = forms.ChoiceField(label="Kết quả", choices=[("", "Tất cả"), ("pass", "Đạt"), ("fail", "Không đạt"), ("pending", "Chưa lưu kết quả")], required=False)

    def clean(self):
        data = super().clean()
        if data.get("date_from") and data.get("date_to") and data["date_to"] < data["date_from"]:
            raise ValidationError("Ngày kết thúc phải từ ngày bắt đầu trở đi.")
        return data


class BatchForm(forms.Form):
    name = forms.CharField(label="Tên đợt kiểm", max_length=255)
    date_from = forms.DateField(label="Data từ ngày", widget=forms.DateInput(attrs={"type": "date"}))
    date_to = forms.DateField(label="Data đến ngày", widget=forms.DateInput(attrs={"type": "date"}))
    review_date = forms.DateField(label="Ngày kiểm", widget=forms.DateInput(attrs={"type": "date"}))
    report_month = forms.DateField(label="Tháng kiểm", input_formats=["%Y-%m"], widget=forms.DateInput(format="%Y-%m", attrs={"type": "month"}))
    sample_size = forms.IntegerField(label="Cỡ mẫu", min_value=1, max_value=20000, initial=100)
    motorbike_cap = forms.IntegerField(label="Trần xe máy / PGD", min_value=1, max_value=20000, initial=7)
    seed = forms.CharField(label="Seed lấy mẫu (lưu để kiểm lại)", max_length=64, initial=secrets.token_hex)

    def clean(self):
        data = super().clean()
        if data.get("date_from") and data.get("date_to") and data["date_to"] < data["date_from"]:
            raise ValidationError("Khoảng ngày data không hợp lệ.")
        return data


class AssignmentForm(forms.Form):
    lane = forms.ChoiceField(label="Luồng duyệt", choices=Lane.choices)
    reviewers = forms.ModelMultipleChoiceField(label="Người duyệt trong ngày", queryset=get_user_model().objects.filter(is_active=True).filter(Q(groups__name__in=["checker", "risk", "admin"]) | Q(is_superuser=True)).distinct())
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
