"""Màn hình Văn bản phát triển sản phẩm (PTSP): danh mục mã sản phẩm và cây văn bản."""

import json
from pathlib import PurePath

from django import forms
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import UploadedFile
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.db.models import Count, Exists, F, OuterRef, Q, Subquery
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .models import (
    AdmAdministrativeDocument,
    AdmProduct,
    AdmProductDocument as Doc,
    AdmProductDocumentFile,
)
from .product_import import (
    COLUMNS as IMPORT_COLUMNS,
    MAX_ROWS as IMPORT_MAX_ROWS,
    ImportFileError,
    clean_rows,
    commit_rows,
    parse_upload,
    summarize,
    template_workbook,
    validate_rows,
)
from .products import (
    PRODUCT_CODE_EXAMPLES,
    allowed_parent_kinds,
    build_number,
    check_code,
    delete_targets,
    document_rows,
    document_tree,
    next_sequence,
    restore,
    similar_products,
    soft_delete,
)
from .views import admin_staff_required

PRODUCT_COMPANY_CODE = "F88"


def code_error(result):
    status = result["status"]
    if status == "invalid":
        return f"Mã chưa đúng định dạng. Mẫu: {PRODUCT_CODE_EXAMPLES}."
    if status == "duplicate":
        p = result["product"]
        if p["is_deleted"]:
            return f"Mã {p['code']} (“{p['name']}”) đã bị xóa. Khôi phục ở danh mục thay vì tạo lại."
        return f"Mã {p['code']} đã dùng cho “{p['name']}”. Kiểm tra lại với PTSP."
    return ""


class ProductForm(forms.ModelForm):
    confirm_similar = forms.BooleanField(required=False)

    class Meta:
        model = AdmProduct
        fields = ["code", "name", "is_active", "note"]
        labels = {"code": "Mã sản phẩm", "name": "Tên sản phẩm", "is_active": "Đang sử dụng", "note": "Ghi chú"}
        widgets = {
            "code": forms.TextInput(attrs={"placeholder": "VD: QD.SP.26", "autocomplete": "off", "spellcheck": "false"}),
            "name": forms.TextInput(attrs={"placeholder": "VD: Cho vay cầm cố", "autocomplete": "off"}),
            "note": forms.Textarea(attrs={"rows": 2}),
        }

    def clean_code(self):
        result = check_code(self.cleaned_data.get("code"), exclude_id=self.instance.pk)
        if result["status"] == "empty":
            raise forms.ValidationError("Nhập mã sản phẩm.")
        if result["status"] != "ok":
            raise forms.ValidationError(code_error(result))
        return result["code"]

    def clean(self):
        cleaned = super().clean()
        name = cleaned.get("name")
        name_changed = not self.instance.pk or "name" in self.changed_data
        if name and name_changed and not cleaned.get("confirm_similar"):
            self.similar = similar_products(name, exclude_id=self.instance.pk)
            if self.similar:
                names = "; ".join(str(p) for p in self.similar)
                self.add_error("name", f"Đã có sản phẩm tên gần giống: {names}. Tích “Vẫn tạo” nếu đây là sản phẩm khác.")
        return cleaned


FILE_MAX_MB = 25
FILE_EXTENSIONS = (".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".jpg", ".jpeg", ".png")


class ProductDocumentForm(forms.ModelForm):
    file = forms.FileField(
        label="Tệp văn bản", required=False, max_length=255,
        widget=forms.FileInput(attrs={"accept": ",".join(FILE_EXTENSIONS)}),
        error_messages={"max_length": "Tên tệp quá dài (tối đa 255 ký tự).", "empty": "Tệp rỗng, chọn tệp khác."},
    )

    class Meta:
        model = Doc
        fields = [
            "kind", "product", "parent", "sequence", "administrative_document",
            "title", "extra_products", "issue_date", "effective_date", "expiry_date", "status", "link", "file", "note",
        ]
        labels = {
            "kind": "Loại văn bản sản phẩm",
            "product": "Mã sản phẩm chính",
            "parent": "Văn bản gốc",
            "sequence": "Số thứ tự",
            "administrative_document": "Văn bản đã vào sổ (F88)",
            "title": "Tên văn bản",
            "extra_products": "Sản phẩm cùng áp dụng",
            "issue_date": "Ngày ban hành",
            "effective_date": "Ngày hiệu lực",
            "expiry_date": "Ngày hết hiệu lực",
            "status": "Trạng thái",
            "link": "Đường dẫn văn bản",
            "note": "Ghi chú",
        }
        widgets = {
            "title": forms.TextInput(attrs={"placeholder": "VD: Sửa đổi LTV ký gửi"}),
            "sequence": forms.NumberInput(attrs={"min": 1}),
            "link": forms.URLInput(attrs={"placeholder": "https://…"}),
            "note": forms.Textarea(attrs={"rows": 2}),
            "issue_date": forms.DateInput(format="%Y-%m-%d"),
            "effective_date": forms.DateInput(format="%Y-%m-%d"),
            "expiry_date": forms.DateInput(format="%Y-%m-%d"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        editing = bool(self.instance.pk)
        self.fields["product"].queryset = AdmProduct.objects.filter(
            Q(is_active=True, deleted_at=None) | Q(pk=self.instance.product_id)
        )
        self.fields["product"].label_from_instance = lambda p: f"{p.code} – {p.name}"
        # Sản phẩm đã gắn sẵn thì giữ trong danh sách, kể cả khi đã ngừng dùng hoặc đã xóa.
        chosen = self.instance.extra_products.values_list("pk", flat=True) if editing else []
        self.fields["extra_products"].queryset = AdmProduct.objects.filter(
            Q(is_active=True, deleted_at=None) | Q(pk__in=list(chosen))
        )
        self.fields["extra_products"].label_from_instance = lambda p: f"{p.code} – {p.name}"
        self.fields["parent"].queryset = Doc.objects.filter(
            Q(deleted_at=None) | Q(pk=self.instance.parent_id)
        ).select_related("product").order_by("product__code", "created_at")
        self.fields["parent"].label_from_instance = lambda d: f"{d.number} – {d.title}"
        self.fields["administrative_document"].queryset = AdmAdministrativeDocument.objects.filter(
            Q(issuing_company__code=PRODUCT_COMPANY_CODE, is_void=False) | Q(pk=self.instance.administrative_document_id)
        ).order_by("-created_at")
        self.fields["administrative_document"].label_from_instance = lambda d: f"{d.document_number_full} – {d.title}"
        for name in ("issue_date", "effective_date", "expiry_date"):
            self.fields[name].input_formats = ["%Y-%m-%d"]
        if editing:
            # Vị trí trong cây và số hiệu đã cấp thì không đổi được nữa.
            for name in ("kind", "product", "parent", "sequence"):
                self.fields[name].disabled = True

    def clean_file(self):
        upload = self.cleaned_data.get("file")
        if isinstance(upload, UploadedFile):
            if PurePath(upload.name).suffix.lower() not in FILE_EXTENSIONS:
                raise ValidationError("Chỉ nhận PDF, Word, Excel, PowerPoint hoặc ảnh JPG, PNG.")
            if upload.size > FILE_MAX_MB * 1024 * 1024:
                raise ValidationError(f"Tệp vượt quá {FILE_MAX_MB} MB.")
        return upload

    def clean(self):
        cleaned = super().clean()
        kind = cleaned.get("kind")
        product = cleaned.get("product")
        parent = cleaned.get("parent")
        if not kind or not product:
            return cleaned
        number = self.instance.number if self.instance.pk else None
        # Quy định gốc luôn lấy số hiệu từ văn bản đã vào sổ, không nhập tay.
        admin_doc = cleaned.get("administrative_document")
        allowed = allowed_parent_kinds(kind)
        if not self.instance.pk:
            if allowed and not parent:
                self.add_error("parent", "Chọn văn bản gốc mà văn bản này sửa đổi hoặc kèm theo.")
                return cleaned
            if not allowed:
                parent = cleaned["parent"] = None
            elif parent.kind not in allowed:
                self.add_error("parent", "Văn bản gốc không đúng loại cho văn bản này.")
                return cleaned
            elif parent.product_id != product.pk:
                self.add_error("parent", f"Văn bản gốc thuộc sản phẩm {parent.product.code}, không phải {product.code}.")
                return cleaned
            if kind in (Doc.KIND_APPENDIX, Doc.KIND_AMEND, Doc.KIND_AMEND_APPENDIX):
                sequence = cleaned.get("sequence") or next_sequence(kind, product=product, parent=parent)
                cleaned["sequence"] = sequence
                number = build_number(kind, sequence, product=product, parent=parent)
            else:
                cleaned["sequence"] = None
                number = admin_doc.document_number_full if admin_doc else None
        elif self.instance.is_root:
            if admin_doc:
                number = admin_doc.document_number_full
            elif self.instance.administrative_document_id:
                number = None
            # Văn bản cũ chưa từng liên kết sổ: giữ số hiệu đang có.
        if not number:
            if "administrative_document" not in self.errors:
                self.add_error("administrative_document", "Chọn văn bản đã vào sổ để lấy số hiệu.")
        else:
            clash = Doc.objects.filter(number__iexact=number, deleted_at=None).exclude(pk=self.instance.pk).first()
            if clash:
                field = "sequence" if kind in (Doc.KIND_APPENDIX, Doc.KIND_AMEND, Doc.KIND_AMEND_APPENDIX) else "administrative_document"
                self.add_error(field, f"Số hiệu {number} đã dùng cho “{clash.title}”.")
        cleaned["number"] = number
        extra = cleaned.get("extra_products")
        if extra is not None:
            cleaned["extra_products"] = [p for p in extra if p.pk != product.pk]
        effective, expiry = cleaned.get("effective_date"), cleaned.get("expiry_date")
        if effective and expiry and expiry < effective:
            self.add_error("expiry_date", "Ngày hết hiệu lực phải sau ngày hiệu lực.")
        return cleaned


def _product_url(product_id, doc_id=None):
    """Danh mục với sản phẩm đã sổ xuống (và cuộn tới văn bản nếu có)."""
    anchor = f"#doc-{doc_id}" if doc_id else ""
    return f"{reverse('admindocuments:product_list')}?open={product_id}{anchor}"


def _document_url(doc):
    """Chiều xem theo văn bản, mở quy định gốc của ``doc`` và cuộn tới nó."""
    root = doc
    while not root.is_root and root.parent_id:
        root = root.parent
    return f"{reverse('admindocuments:product_list')}?view=documents&open={root.pk}#doc-{doc.pk}"


def _panel_context(product):
    tree, shared = document_tree(product)
    return {
        "product": product,
        "tree": tree,
        "shared": shared,
    }


PRODUCT_DELETE_REASONS = (Doc.REASON_WRONG, Doc.REASON_DUPLICATE, Doc.REASON_DISCONTINUED, Doc.REASON_OTHER)
DOCUMENT_DELETE_REASONS = (
    Doc.REASON_WRONG, Doc.REASON_DUPLICATE, Doc.REASON_CANCELLED, Doc.REASON_REPLACED, Doc.REASON_OTHER,
)


def _delete_reasons(item):
    codes = DOCUMENT_DELETE_REASONS if isinstance(item, Doc) else PRODUCT_DELETE_REASONS
    labels = dict(Doc.REASON_CHOICES)
    return [(code, labels[code]) for code in codes]


def _delete_context(item):
    """Dữ liệu cho hộp chọn lý do xóa."""
    return {"delete_reasons": _delete_reasons(item), "delete_count": delete_targets(item).count()}


def _list_context(request, form, editing):
    q = (request.GET.get("q") or "").strip()
    own_docs = Doc.objects.filter(product=OuterRef("pk"), deleted_at=None)
    products = AdmProduct.objects.annotate(
        doc_count=Count("documents", filter=Q(documents__deleted_at=None), distinct=True),
        # Cho menu "Thêm văn bản" trên từng dòng: văn bản gốc mới nhất và đã có phụ lục chưa.
        latest_root_id=Subquery(
            own_docs.filter(kind__in=[Doc.KIND_NEW, Doc.KIND_REISSUE]).order_by("-created_at", "-id").values("pk")[:1]
        ),
        has_appendix=Exists(own_docs.filter(kind=Doc.KIND_APPENDIX)),
    ).select_related("deleted_by").order_by(F("deleted_at").asc(nulls_first=True), "code")
    open_raw = request.GET.get("open", "")
    opened = AdmProduct.objects.filter(pk=int(open_raw)).first() if open_raw.isdecimal() else None
    return {
        "products": products,
        "open_id": opened.pk if opened else None,
        "panel": _panel_context(opened) if opened else None,
        "dialog_open": bool(editing or form.is_bound or request.GET.get("create")),
        "form": form,
        "editing": editing,
        **(_delete_context(editing) if editing else {}),
        "q": q,
        "code_examples": PRODUCT_CODE_EXAMPLES,
        "similar": getattr(form, "similar", []),
    }


@login_required
@admin_staff_required
@require_http_methods(["GET", "POST"])
def product_list(request):
    if request.method == "GET" and request.GET.get("view") == "documents":
        open_raw = request.GET.get("open", "")
        return render(request, "admindocuments/products/document_list.html", {
            "rows": document_rows(),
            "open_id": int(open_raw) if open_raw.isdecimal() else None,
            "q": (request.GET.get("q") or "").strip(),
            "doc_view": True,
        })
    selected = request.POST.get("product_id") if request.method == "POST" else request.GET.get("edit")
    editing = None
    if selected:
        if not str(selected).isdigit():
            return JsonResponse({"error": "invalid"}, status=400)
        editing = get_object_or_404(AdmProduct, pk=int(selected))
        if editing.deleted_at:
            messages.error(request, f"{editing.code} đã bị xóa. Khôi phục trước khi sửa.")
            return redirect(_product_url(editing.pk))
    form = ProductForm(request.POST or None, instance=editing)
    if request.method == "POST" and form.is_valid():
        product = form.save(commit=False)
        if not product.pk:
            product.created_by = request.user
        product.updated_by = request.user
        try:
            with transaction.atomic():
                product.save()
        except IntegrityError:
            form.add_error("code", "Mã này vừa được tạo bởi người khác. Tải lại trang để kiểm tra.")
        else:
            messages.success(request, f"Đã lưu sản phẩm {product.code}.")
            return redirect(_product_url(product.pk))
    status = 400 if request.method == "POST" else 200
    return render(request, "admindocuments/products/product_list.html", _list_context(request, form, editing), status=status)


@login_required
@admin_staff_required
@require_GET
def product_detail(request, product_id):
    """Phần sổ xuống của một sản phẩm (``?partial=1``); mở thẳng thì về danh mục."""
    product = get_object_or_404(AdmProduct, pk=product_id)
    if request.GET.get("partial"):
        return render(request, "admindocuments/products/_product_panel.html", _panel_context(product))
    return redirect(_product_url(product.pk))


@login_required
@admin_staff_required
@require_http_methods(["GET", "POST"])
def product_document_form(request, doc_id=None):
    instance = get_object_or_404(Doc.objects.select_related("product", "parent"), pk=doc_id) if doc_id else None
    by_document = request.GET.get("view") == "documents"
    if instance and instance.deleted_at:
        messages.error(request, f"{instance.number} đã bị xóa. Khôi phục trước khi sửa.")
        return redirect(_document_url(instance) if by_document else _product_url(instance.product_id, instance.pk))
    initial = {}
    if not instance:
        for key in ("product", "parent", "kind"):
            value = request.GET.get(key, "")
            if key != "kind" and not value.isdigit():
                continue
            initial[key] = value
        initial.setdefault("kind", Doc.KIND_NEW)
    form = ProductDocumentForm(request.POST or None, request.FILES or None, instance=instance, initial=initial)
    if request.method == "POST" and form.is_valid():
        doc = form.save(commit=False)
        doc.number = form.cleaned_data["number"]
        if not instance:
            doc.sequence = form.cleaned_data.get("sequence")
            doc.parent = form.cleaned_data.get("parent")
            doc.created_by = request.user
        doc.updated_by = request.user
        if request.FILES.get("file"):
            doc.file_name = request.FILES["file"].name
        try:
            with transaction.atomic():
                doc.save()
                doc.extra_products.set(form.cleaned_data.get("extra_products") or [])
                if request.FILES.get("file"):
                    AdmProductDocumentFile.objects.create(
                        document=doc, file=doc.file.name, file_name=doc.file_name, created_by=request.user,
                    )
                if not instance and doc.kind == Doc.KIND_REISSUE and doc.parent_id:
                    old = Doc.objects.select_for_update().get(pk=doc.parent_id)
                    old.status = Doc.STATUS_EXPIRED
                    if not old.expiry_date and doc.effective_date:
                        old.expiry_date = doc.effective_date
                    old.updated_by = request.user
                    old.save(update_fields=["status", "expiry_date", "updated_by", "updated_at"])
        except IntegrityError:
            form.add_error(None, "Số hiệu hoặc số thứ tự vừa được người khác dùng. Kiểm tra lại rồi lưu.")
        else:
            note = " Văn bản cũ đã chuyển Hết hiệu lực." if not instance and doc.kind == Doc.KIND_REISSUE else ""
            messages.success(request, f"Đã lưu {doc.number}.{note}")
            return redirect(_document_url(doc) if by_document else _product_url(doc.product_id, doc.pk))
    product = instance.product if instance else None
    if not product:
        product_id = form.data.get("product") if form.is_bound else initial.get("product")
        if product_id and str(product_id).isdigit():
            product = AdmProduct.objects.filter(pk=int(product_id)).first()
    if by_document:
        back_url = _document_url(instance) if instance else f"{reverse('admindocuments:product_list')}?view=documents"
    else:
        back_url = _product_url(product.pk, instance.pk if instance else None) if product else reverse("admindocuments:product_list")
    parents = Doc.objects.filter(
        Q(deleted_at=None) | Q(pk=instance.parent_id if instance else None)
    ).select_related("product").order_by("product__code", "created_at")
    return render(request, "admindocuments/products/product_document_form.html", {
        "form": form,
        "doc": instance,
        "back_url": back_url,
        **(_delete_context(instance) if instance else {}),
        "file_versions": list(instance.file_versions.select_related("created_by")) if instance else [],
        "file_max_mb": FILE_MAX_MB,
        "file_lost": bool(request.FILES.get("file")) and "file" not in form.errors,
        "product": product,
        "parent_options": [
            {"id": d.pk, "product": d.product_id, "kind": d.kind, "number": d.number, "title": d.title}
            for d in parents
        ],
        "allowed_parents": {k: sorted(allowed_parent_kinds(k)) for k, _label in Doc.KIND_CHOICES},
    }, status=400 if request.method == "POST" else 200)


@login_required
@admin_staff_required
@require_GET
def product_document_file(request, doc_id, version_id=None):
    """Mở tệp của văn bản sản phẩm với tên gốc (PDF, ảnh xem ngay; loại khác tải về)."""
    if version_id:
        item = get_object_or_404(AdmProductDocumentFile, pk=version_id, document_id=doc_id)
    else:
        item = get_object_or_404(Doc.objects.exclude(file=""), pk=doc_id)
    try:
        handle = item.file.open("rb")
    except OSError:
        raise Http404("Không tìm thấy tệp.")
    inline = PurePath(item.file_name).suffix.lower() in {".pdf", ".jpg", ".jpeg", ".png"}
    response = FileResponse(handle, as_attachment=not inline, filename=item.file_name)
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@login_required
@admin_staff_required
@require_GET
def product_code_check(request):
    exclude = request.GET.get("exclude", "")
    exclude_id = int(exclude) if exclude.isdigit() else None
    result = check_code(request.GET.get("code", ""), exclude_id=exclude_id)
    result["message"] = code_error(result)
    name = request.GET.get("name", "")
    if name:
        result["similar"] = [
            {"id": p.pk, "code": p.code, "name": p.name}
            for p in similar_products(name, exclude_id=exclude_id)
        ]
    return JsonResponse(result)


@login_required
@admin_staff_required
@require_GET
def product_next_number(request):
    kind = request.GET.get("kind", "")
    product_id = request.GET.get("product", "")
    parent_id = request.GET.get("parent", "")
    product = AdmProduct.objects.filter(pk=int(product_id)).first() if product_id.isdigit() else None
    parent = Doc.objects.filter(pk=int(parent_id)).first() if parent_id.isdigit() else None
    if kind not in dict(Doc.KIND_CHOICES):
        return JsonResponse({"number": ""})
    sequence_raw = request.GET.get("sequence", "")
    sequence = int(sequence_raw) if sequence_raw.isdigit() and int(sequence_raw) > 0 else next_sequence(kind, product=product, parent=parent)
    number = build_number(kind, sequence, product=product, parent=parent)
    taken = bool(number) and Doc.objects.filter(number__iexact=number, deleted_at=None).exists()
    return JsonResponse({"sequence": sequence, "number": number, "taken": taken})


# ---- Xóa mềm / khôi phục ----

def _trash_item(request, product_id, doc_id):
    """(đối tượng, tên hiển thị, địa chỉ quay lại) cho sản phẩm hoặc văn bản."""
    if doc_id:
        doc = get_object_or_404(Doc.objects.select_related("product", "parent"), pk=doc_id)
        by_document = request.GET.get("view") == "documents"
        return doc, doc.number, _document_url(doc) if by_document else _product_url(doc.product_id, doc.pk)
    product = get_object_or_404(AdmProduct, pk=product_id)
    return product, product.code, _product_url(product.pk)


@login_required
@admin_staff_required
@require_POST
def product_trash(request, product_id=None, doc_id=None):
    item, label, back = _trash_item(request, product_id, doc_id)
    reason = request.POST.get("reason", "")
    note = " ".join(request.POST.get("note", "").split())[:500]
    if item.deleted_at:
        messages.info(request, f"{label} đã được xóa trước đó.")
    elif reason not in dict(_delete_reasons(item)):
        messages.error(request, "Chọn lý do xóa.")
    elif reason == item.REASON_OTHER and not note:
        messages.error(request, "Ghi rõ lý do xóa.")
    else:
        count = soft_delete(item, request.user, reason, note)
        messages.success(request, f"Đã xóa {label}{f' và {count} văn bản kèm theo' if count else ''}.")
    return redirect(back)


@login_required
@admin_staff_required
@require_POST
def product_restore(request, product_id=None, doc_id=None):
    item, label, back = _trash_item(request, product_id, doc_id)
    if not item.deleted_at:
        messages.info(request, f"{label} đang được sử dụng.")
    elif doc_id and not item.can_restore:
        messages.error(request, "Khôi phục sản phẩm hoặc văn bản gốc trước.")
    else:
        try:
            clash = restore(item)
        except IntegrityError:
            clash = label
        if clash:
            messages.error(request, f"Chưa khôi phục được: số hiệu {clash} đang được văn bản khác dùng.")
        else:
            messages.success(request, f"Đã khôi phục {label}.")
    return redirect(back)


# ---- Nhập danh mục từ Excel / bảng dán ----

def _import_payload(rows):
    results = validate_rows(rows)
    return {"rows": rows, "results": results, "summary": summarize(results)}


def _json_rows(request):
    try:
        data = json.loads(request.body or b"{}")
    except (ValueError, UnicodeDecodeError):
        return None, {}
    return clean_rows(data.get("rows")), data


@login_required
@admin_staff_required
@require_GET
def product_import(request):
    return render(request, "admindocuments/products/product_import.html", {
        "columns": [{"key": k, "label": label, "required": req} for k, label, req, _max in IMPORT_COLUMNS],
        "max_rows": IMPORT_MAX_ROWS,
        "code_examples": PRODUCT_CODE_EXAMPLES,
    })


@login_required
@admin_staff_required
@require_GET
def product_import_template(request):
    response = HttpResponse(
        template_workbook(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = 'attachment; filename="mau_danh_muc_san_pham.xlsx"'
    return response


@login_required
@admin_staff_required
@require_POST
def product_import_parse(request):
    upload = request.FILES.get("file")
    if not upload:
        return JsonResponse({"error": "Chọn file .xlsx hoặc .csv để tải lên."}, status=400)
    try:
        parsed = parse_upload(upload)
    except ImportFileError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    rows = clean_rows(parsed["rows"])
    payload = _import_payload(rows)
    payload.update(template_errors=parsed["template_errors"], notices=parsed["notices"], filename=upload.name)
    return JsonResponse(payload)


@login_required
@admin_staff_required
@require_POST
def product_import_validate(request):
    rows, _data = _json_rows(request)
    if rows is None:
        return JsonResponse({"error": "Dữ liệu gửi lên không hợp lệ."}, status=400)
    return JsonResponse(_import_payload(rows))


@login_required
@admin_staff_required
@require_POST
def product_import_commit(request):
    rows, data = _json_rows(request)
    if rows is None:
        return JsonResponse({"error": "Dữ liệu gửi lên không hợp lệ."}, status=400)
    payload = _import_payload(rows)
    summary = payload["summary"]
    if not summary["total"]:
        return JsonResponse({**payload, "error": "Chưa có dòng nào để lưu."}, status=400)
    if summary["error"]:
        return JsonResponse({**payload, "error": f"Còn {summary['error']} dòng lỗi. Sửa hoặc xoá các dòng đó trước khi lưu."}, status=400)
    if summary["warn"] and not data.get("accept_warnings"):
        return JsonResponse({**payload, "error": "Có dòng cảnh báo: xem lại và tích xác nhận trước khi lưu."}, status=400)
    try:
        created = commit_rows(rows, payload["results"], request.user)
    except (IntegrityError, ValidationError):
        return JsonResponse({**_import_payload(rows), "error": "Dữ liệu vừa bị thay đổi bởi người khác. Đã kiểm tra lại, xem các dòng lỗi."}, status=409)
    messages.success(request, f"Đã nhập {len(created)} sản phẩm.")
    return JsonResponse({"created": len(created), "redirect": reverse("admindocuments:product_list")})
