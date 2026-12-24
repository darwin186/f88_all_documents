import tempfile
from datetime import date

from django.contrib.auth.models import Group, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import (
    AdmAdministrativeDocument,
    AdmCompany,
    AdmContentType,
    AdmDepartment,
    AdmDocumentStatus,
    AdmDocumentType,
    AdmProduct,
    AdmProductDocument as Doc,
    AdmSignerRole,
)
from .products import check_code, code_key, name_key, normalize_product_code


class ProductCodeNormalizeTests(TestCase):
    def test_variants_fold_to_canonical_code(self):
        for raw in ["QD.SP.01", "qđ.sp.1", " QD-SP-01 ", "QĐ/SP.01", "qd sp 01", "QĐ.SP.001"]:
            with self.subTest(raw=raw):
                self.assertEqual(normalize_product_code(raw), "QD.SP.01")
        self.assertEqual(normalize_product_code("ct.sp.5"), "CT.SP.05")
        self.assertEqual(normalize_product_code("QD.CP.02"), "QD.CP.02")

    def test_legacy_and_invalid_codes_are_not_canonical(self):
        for raw in ["QĐ-PTSP-01", "SP01", "QD.XX.01", "QD.SP.1A", "", None]:
            with self.subTest(raw=raw):
                self.assertIsNone(normalize_product_code(raw))
        self.assertEqual(code_key(" QĐ-PTSP-01 "), "QD.PTSP.01")

    def test_name_key_ignores_accents_and_spacing(self):
        self.assertEqual(name_key("  Hưởng   lương F88 "), name_key("huong luong f88"))


class ProductCodeCheckTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.product = AdmProduct.objects.create(code="qd.sp.15", name="Hưởng lương F88")

    def test_model_saves_canonical_code(self):
        self.assertEqual(self.product.code, "QD.SP.15")

    def test_statuses(self):
        self.assertEqual(check_code("QĐ.SP.15")["status"], "duplicate")
        self.assertEqual(check_code("QD.SP.15", exclude_id=self.product.pk)["status"], "ok")
        self.assertEqual(check_code("qd-sp-16"), {"status": "ok", "code": "QD.SP.16", "changed": True})
        self.assertEqual(check_code("QĐ-PTSP-99")["status"], "invalid")
        self.assertEqual(check_code("@@")["status"], "invalid")
        self.assertEqual(check_code("  ")["status"], "empty")


class ProductPagesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.staff = User.objects.create_user("pp-staff")
        cls.staff.groups.add(Group.objects.get_or_create(name="administrative staff")[0])
        cls.employee = User.objects.create_user("pp-employee")
        cls.product = AdmProduct.objects.create(code="QD.SP.01", name="Cho vay cầm cố")
        cls.other = AdmProduct.objects.create(code="QD.SP.15", name="Hưởng lương F88")
        company = AdmCompany.objects.create(code="F88", name="F88")
        cls.register = dict(
            issuing_company=company,
            issuing_department=AdmDepartment.objects.create(code="HC", name="Hành chính", company=company),
            content_type=AdmContentType.objects.create(code="NEW", name="Mới"),
            doc_type=AdmDocumentType.objects.create(code="QD", name="Quyết định"),
            signer_role=AdmSignerRole.objects.create(code="GD", title="Giám đốc"),
            status=AdmDocumentStatus.objects.create(code="REVIEW", name="Chờ duyệt"),
        )

    def setUp(self):
        self.client.force_login(self.staff)

    def registered(self, number):
        """Văn bản đã vào sổ với số hiệu cho trước (bulk_create để không tự cấp số)."""
        AdmAdministrativeDocument.objects.bulk_create([AdmAdministrativeDocument(
            title=f"Sổ {number}", running_number=1, document_number_full=number, **self.register)])
        return AdmAdministrativeDocument.objects.get(document_number_full=number)

    def create_doc(self, number=None, **data):
        if number:
            data["administrative_document"] = self.registered(number).pk
        payload = {"status": Doc.STATUS_EFFECTIVE, "title": "Văn bản", **data}
        return self.client.post(reverse("admindocuments:product_document_create"), payload)

    def test_employee_cannot_open_products(self):
        self.client.force_login(self.employee)
        self.assertEqual(self.client.get(reverse("admindocuments:product_list")).status_code, 403)

    def test_dialog_opens_for_create_edit_and_errors(self):
        url = reverse("admindocuments:product_list")
        self.assertFalse(self.client.get(url).context["dialog_open"])
        for params in ({"create": 1}, {"edit": self.product.pk}):
            self.assertTrue(self.client.get(url, params).context["dialog_open"])
        self.assertTrue(self.client.post(url, {"code": "@@", "name": "X"}).context["dialog_open"])
        self.assertContains(self.client.get(url), 'title="Văn bản phát triển sản phẩm">Văn bản PTSP</a>')

    def test_create_product_normalizes_and_blocks_duplicates(self):
        url = reverse("admindocuments:product_list")
        response = self.client.post(url, {"code": "ct-sp-2", "name": "Chương trình ưu đãi KHQL", "is_active": "on"})
        created = AdmProduct.objects.get(code="CT.SP.02")
        self.assertRedirects(response, f"{url}?open={created.pk}")
        response = self.client.post(url, {"code": "QĐ.SP.01", "name": "Khác hẳn", "is_active": "on"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("đã dùng cho", response.context["form"].errors["code"][0])
        response = self.client.post(url, {"code": "QĐ-PTSP-01", "name": "Khác hẳn", "is_active": "on"})
        self.assertIn("chưa đúng định dạng", response.context["form"].errors["code"][0])

    def test_similar_name_needs_confirmation(self):
        url = reverse("admindocuments:product_list")
        response = self.client.post(url, {"code": "QD.SP.30", "name": "Huong luong  F88", "is_active": "on"})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(AdmProduct.objects.filter(code="QD.SP.30").exists())
        self.client.post(url, {"code": "QD.SP.30", "name": "Huong luong  F88", "is_active": "on", "confirm_similar": "on"})
        self.assertTrue(AdmProduct.objects.filter(code="QD.SP.30").exists())

    def test_document_tree_numbering(self):
        self.create_doc(kind="new", product=self.product.pk, number="153/2026/QĐ-F88/TGĐ", title="Quy định cho vay cầm cố",
                        extra_products=[self.other.pk, self.product.pk])
        root = Doc.objects.get(kind="new")
        self.assertEqual(list(root.extra_products.all()), [self.other])
        self.create_doc(kind="appendix", product=self.product.pk, parent=root.pk, title="Phụ lục 01")
        self.create_doc(kind="appendix", product=self.product.pk, parent=root.pk, title="Phụ lục 02")
        self.create_doc(kind="amend", product=self.product.pk, parent=root.pk, title="Sửa đối tượng vay")
        pl1 = Doc.objects.get(number="PL01/QD.SP.01")
        self.create_doc(kind="amend_appendix", product=self.product.pk, parent=pl1.pk, title="Điều chỉnh tỷ lệ")
        self.assertEqual(
            sorted(Doc.objects.values_list("number", flat=True)),
            ["153/2026/QĐ-F88/TGĐ", "DC01/PL01/QD.SP.01", "DC01/QD.SP.01", "PL01/QD.SP.01", "PL02/QD.SP.01"],
        )
        # Mỗi văn bản con hiện kèm tên văn bản gốc.
        panel = self.client.get(reverse("admindocuments:product_detail", args=[self.product.pk]), {"partial": 1})
        self.assertContains(panel, "Văn bản gốc: Quy định cho vay cầm cố</span>", count=3)
        self.assertContains(panel, "Văn bản gốc: Quy định cho vay cầm cố › Phụ lục 01</span>", count=1)
        # Số thứ tự trùng bị chặn.
        response = self.create_doc(kind="appendix", product=self.product.pk, parent=root.pk, sequence=2, title="Trùng")
        self.assertEqual(response.status_code, 400)
        self.assertIn("đã dùng", response.context["form"].errors["sequence"][0])
        # Văn bản gốc phải cùng sản phẩm và đúng loại.
        response = self.create_doc(kind="amend_appendix", product=self.product.pk, parent=root.pk, title="Sai gốc")
        self.assertIn("không đúng loại", response.context["form"].errors["parent"][0])
        response = self.create_doc(kind="appendix", product=self.other.pk, parent=root.pk, title="Sai sản phẩm")
        self.assertIn("thuộc sản phẩm", response.context["form"].errors["parent"][0])
        # Sản phẩm cùng áp dụng thấy văn bản trên trang của mình.
        detail = reverse("admindocuments:product_detail", args=[self.other.pk])
        self.assertContains(self.client.get(detail, {"partial": 1}), "153/2026/QĐ-F88/TGĐ")
        self.assertContains(self.client.get(detail, follow=True), "153/2026/QĐ-F88/TGĐ")

    def test_list_row_has_edit_and_add_actions(self):
        url = reverse("admindocuments:product_list")
        new = reverse("admindocuments:product_document_create")
        response = self.client.get(url)
        self.assertContains(response, f'aria-label="Sửa sản phẩm {self.product.code}"')
        self.assertContains(response, f"{new}?product={self.product.pk}&kind=new")
        self.create_doc(kind="new", product=self.product.pk, number="A/1", title="Gốc")
        root = Doc.objects.get(number="A/1")
        response = self.client.get(url)
        self.assertContains(response, f"{new}?product={self.product.pk}&kind=appendix&parent={root.pk}")
        self.assertNotContains(response, f"{new}?product={self.product.pk}&kind=amend_appendix")
        self.create_doc(kind="appendix", product=self.product.pk, parent=root.pk, title="PL")
        self.assertContains(self.client.get(url), f"{new}?product={self.product.pk}&kind=amend_appendix")

    def test_reissue_expires_previous_regulation(self):
        self.create_doc(kind="new", product=self.product.pk, number="001/2026/QĐ-F88/TGĐ", title="Quy định")
        root = Doc.objects.get(kind="new")
        self.create_doc(kind="reissue", product=self.product.pk, parent=root.pk, number="020/2026/QĐ-F88/TGĐ",
                        title="Quy định lần 2", effective_date="2026-12-20")
        root.refresh_from_db()
        self.assertEqual(root.status, Doc.STATUS_EXPIRED)
        self.assertEqual(root.expiry_date, date(2026, 12, 20))

    def test_root_document_needs_number_and_edit_keeps_position(self):
        response = self.create_doc(kind="new", product=self.product.pk, title="Thiếu số")
        self.assertIn("Chọn văn bản đã vào sổ", response.context["form"].errors["administrative_document"][0])
        self.assertNotContains(response, 'name="number"', status_code=400)
        self.assertNotContains(response, 'name="printed_code"', status_code=400)
        self.create_doc(kind="new", product=self.product.pk, number="A/1", title="Gốc")
        root = Doc.objects.get(number="A/1")
        self.create_doc(kind="appendix", product=self.product.pk, parent=root.pk, title="PL")
        pl = Doc.objects.get(kind="appendix")
        response = self.client.post(reverse("admindocuments:product_document_edit", args=[pl.pk]), {
            "kind": "amend", "product": self.other.pk, "sequence": 9, "title": "PL đã sửa", "status": "effective",
        })
        self.assertEqual(response.status_code, 302)
        pl.refresh_from_db()
        self.assertEqual((pl.kind, pl.product_id, pl.number, pl.title), ("appendix", self.product.pk, "PL01/QD.SP.01", "PL đã sửa"))

    def test_document_view_groups_by_root(self):
        self.create_doc(kind="new", product=self.product.pk, number="A/1", title="Gốc", extra_products=[self.other.pk])
        root = Doc.objects.get(number="A/1")
        self.create_doc(kind="appendix", product=self.product.pk, parent=root.pk, title="PL")
        pl = Doc.objects.get(kind="appendix")
        self.create_doc(kind="amend_appendix", product=self.product.pk, parent=pl.pk, title="DC")
        self.create_doc(kind="reissue", product=self.product.pk, parent=root.pk, number="A/2", title="Lần 2")
        url = reverse("admindocuments:product_list")
        response = self.client.get(url, {"view": "documents", "open": root.pk})
        new, old = response.context["rows"]
        self.assertEqual((new["doc"].number, new["children"], old["doc"].number), ("A/2", [], "A/1"))
        self.assertEqual([(d.title, depth) for d, depth in old["children"]], [("PL", 0), ("DC", 1)])
        self.assertEqual(old["products"], [self.product, self.other])
        self.assertEqual(old["replaced_by"], new["doc"])
        self.assertIn("pl01/qd.sp.01", old["search"])
        self.assertContains(response, 'aria-expanded="true"', count=1)
        # Sửa từ chiều văn bản thì quay lại đúng chiều đó; từ chiều sản phẩm thì về sản phẩm.
        edit = reverse("admindocuments:product_document_edit", args=[pl.pk])
        data = {"title": "PL", "status": "effective"}
        back = f"{url}?view=documents&open={root.pk}#doc-{pl.pk}"
        self.assertEqual(self.client.get(f"{edit}?view=documents").context["back_url"], back)
        self.assertEqual(self.client.post(f"{edit}?view=documents", data).url, back)
        self.assertEqual(self.client.post(edit, data).url, f"{url}?open={self.product.pk}#doc-{pl.pk}")
        self.client.force_login(self.employee)
        self.assertEqual(self.client.get(url, {"view": "documents"}).status_code, 403)

    def trash(self, name, pk, **data):
        return self.client.post(reverse(f"admindocuments:{name}", args=[pk]), data, follow=True)

    def test_soft_delete_document_branch_and_restore(self):
        self.create_doc(kind="new", product=self.product.pk, number="A/1", title="Gốc")
        root = Doc.objects.get(number="A/1")
        self.create_doc(kind="appendix", product=self.product.pk, parent=root.pk, title="PL")
        pl = Doc.objects.get(kind="appendix")
        self.create_doc(kind="amend_appendix", product=self.product.pk, parent=pl.pk, title="DC")
        self.create_doc(kind="reissue", product=self.product.pk, parent=root.pk, number="A/2", title="Lần 2")
        # Thiếu lý do, lý do lạ hoặc "Lý do khác" không ghi chú thì chưa xóa.
        for bad in ({}, {"reason": "cascade"}, {"reason": "other", "note": " "}):
            self.trash("product_document_delete", root.pk, **bad)
        self.assertFalse(Doc.objects.exclude(deleted_at=None).exists())
        response = self.trash("product_document_delete", root.pk, reason="wrong_info", note="Nhầm số")
        self.assertContains(response, "is-deleted")
        self.assertContains(response, "Nhập sai thông tin – Nhầm số")
        reasons = dict(Doc.objects.values_list("title", "delete_reason"))
        self.assertEqual(reasons, {"Gốc": "wrong_info", "PL": "cascade", "DC": "cascade", "Lần 2": ""})
        # Đã xóa thì không sửa được, không làm văn bản gốc được, và nhả số hiệu.
        edit = reverse("admindocuments:product_document_edit", args=[pl.pk])
        self.assertEqual(self.client.get(edit).status_code, 302)
        response = self.create_doc(kind="appendix", product=self.product.pk, parent=root.pk, title="X")
        self.assertIn("parent", response.context["form"].errors)
        self.trash("product_document_restore", pl.pk)
        pl.refresh_from_db()
        self.assertIsNotNone(pl.deleted_at)
        reg = root.administrative_document_id
        self.create_doc(kind="new", product=self.other.pk, administrative_document=reg, title="Đúng")
        again = Doc.objects.get(title="Đúng")
        self.assertContains(self.trash("product_document_restore", root.pk), "Chưa khôi phục được")
        self.trash("product_document_delete", again.pk, reason="duplicate")
        self.trash("product_document_restore", root.pk)
        self.assertEqual(set(Doc.objects.exclude(deleted_at=None).values_list("title", flat=True)), {"Đúng"})
        root.refresh_from_db()
        self.assertEqual((root.delete_reason, root.delete_note, root.deleted_by), ("", "", None))

    def test_soft_delete_product_keeps_shared_document(self):
        self.create_doc(kind="new", product=self.product.pk, number="A/1", title="Riêng")
        self.create_doc(kind="new", product=self.product.pk, number="A/2", title="Chung", extra_products=[self.other.pk])
        self.trash("product_delete", self.product.pk, reason="discontinued")
        self.assertEqual(list(Doc.objects.exclude(deleted_at=None).values_list("title", flat=True)), ["Riêng"])
        listing = self.client.get(reverse("admindocuments:product_list"))
        self.assertEqual([p.code for p in listing.context["products"]], ["QD.SP.15", "QD.SP.01"])
        self.assertContains(listing, 'class="is-deleted"', count=1)
        self.assertContains(self.client.get(reverse("admindocuments:product_list"), {"view": "documents"}), 'class="is-deleted"', count=1)
        self.assertEqual(self.client.get(reverse("admindocuments:product_list"), {"edit": self.product.pk}).status_code, 302)
        code = self.client.get(reverse("admindocuments:product_code_check"), {"code": "QD.SP.01"}).json()
        self.assertIn("đã bị xóa", code["message"])
        response = self.create_doc(kind="new", product=self.product.pk, number="A/3", title="X")
        self.assertIn("product", response.context["form"].errors)
        self.trash("product_restore", self.product.pk)
        self.assertFalse(Doc.objects.exclude(deleted_at=None).exists())
        self.assertFalse(AdmProduct.objects.exclude(deleted_at=None).exists())
        self.client.force_login(self.employee)
        url = reverse("admindocuments:product_delete", args=[self.product.pk])
        self.assertEqual(self.client.post(url, {"reason": "duplicate"}).status_code, 403)

    def test_number_links_to_register(self):
        self.create_doc(kind="new", product=self.product.pk, number="A/1", title="Gốc")
        root = Doc.objects.get(number="A/1")
        self.create_doc(kind="appendix", product=self.product.pk, parent=root.pk, title="PL")
        href = f'href="{reverse("admindocuments:admindocuments_detail", args=[root.administrative_document_id])}"'
        for params in ({"view": "documents"}, {"open": self.product.pk}):
            # Số của quy định và của phụ lục đều mở văn bản đã vào sổ.
            self.assertContains(self.client.get(reverse("admindocuments:product_list"), params), href, count=2)
        Doc.objects.filter(pk=root.pk).update(administrative_document=None)
        response = self.client.get(reverse("admindocuments:product_list"), {"view": "documents"})
        self.assertNotContains(response, "pp-doc-link")

    def test_upload_replace_and_open_file(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as media, override_settings(MEDIA_ROOT=media):
            self.create_doc(kind="new", product=self.product.pk, number="A/1", title="Gốc",
                            file=SimpleUploadedFile("Quy định 01.pdf", b"%PDF-1"))
            root = Doc.objects.get(number="A/1")
            url = reverse("admindocuments:product_document_edit", args=[root.pk])
            data = {"title": "Gốc", "status": "effective", "administrative_document": root.administrative_document_id}
            self.client.post(url, data)  # lưu không kèm tệp thì giữ nguyên tệp
            root.refresh_from_db()
            self.assertEqual(root.file_name, "Quy định 01.pdf")
            file_url = reverse("admindocuments:product_document_file", args=[root.pk])
            opened = self.client.get(file_url)
            self.assertEqual(b"".join(opened.streaming_content), b"%PDF-1")
            self.assertTrue(opened["Content-Disposition"].startswith("inline"))
            opened.close()
            self.client.post(url, {**data, "file": SimpleUploadedFile("Bản mới.docx", b"moi")})
            self.assertContains(self.client.get(url), "Bản mới.docx")
            opened = self.client.get(file_url)
            self.assertEqual(b"".join(opened.streaming_content), b"moi")
            opened.close()
            # Bản tải nhầm vẫn xem lại được, kèm người tải.
            self.assertEqual([v.file_name for v in root.file_versions.all()], ["Bản mới.docx", "Quy định 01.pdf"])
            old = root.file_versions.last()
            self.assertEqual(old.created_by, self.staff)
            self.assertContains(self.client.get(url), "Bản trước (1)")
            old_url = reverse("admindocuments:product_document_file_version", args=[root.pk, old.pk])
            opened = self.client.get(old_url)
            self.assertEqual(b"".join(opened.streaming_content), b"%PDF-1")
            opened.close()
            wrong = reverse("admindocuments:product_document_file_version", args=[root.pk + 1, old.pk])
            self.assertEqual(self.client.get(wrong).status_code, 404)
            listing = self.client.get(reverse("admindocuments:product_list"), {"view": "documents"})
            self.assertContains(listing, file_url)
            for bad in (SimpleUploadedFile("x.html", b"<script>"), SimpleUploadedFile("x.pdf", b"")):
                response = self.client.post(url, {**data, "file": bad})
                self.assertIn("file", response.context["form"].errors)
            response = self.client.post(url, {**data, "title": "", "file": SimpleUploadedFile("y.pdf", b"y")})
            self.assertContains(response, "Chọn lại tệp", status_code=400)
            root.refresh_from_db()
            self.assertEqual(root.file_name, "Bản mới.docx")
            self.assertEqual(root.file_versions.count(), 2)
            self.client.force_login(self.employee)
            self.assertEqual(self.client.get(file_url).status_code, 403)
            self.assertEqual(self.client.get(old_url).status_code, 403)

    def test_root_number_follows_register(self):
        self.create_doc(kind="new", product=self.product.pk, number="A/1", title="Gốc")
        root = Doc.objects.get(number="A/1")
        url = reverse("admindocuments:product_document_edit", args=[root.pk])
        data = {"title": "Gốc", "status": "effective"}
        # Số nhập sai trước đây được sửa lại theo sổ khi lưu; số gửi kèm bị bỏ qua.
        Doc.objects.filter(pk=root.pk).update(number="gõ nhầm")
        self.client.post(url, {**data, "administrative_document": root.administrative_document_id, "number": "X"})
        root.refresh_from_db()
        self.assertEqual(root.number, "A/1")
        response = self.client.post(url, data)
        self.assertIn("administrative_document", response.context["form"].errors)
        # Văn bản cũ chưa liên kết sổ vẫn sửa được và giữ số hiệu.
        Doc.objects.filter(pk=root.pk).update(number="CU/9", administrative_document=None)
        self.assertEqual(self.client.post(url, {**data, "title": "Gốc mới"}).status_code, 302)
        root.refresh_from_db()
        self.assertEqual((root.number, root.title), ("CU/9", "Gốc mới"))
        # Một văn bản trong sổ chỉ gắn một lần.
        Doc.objects.filter(pk=root.pk).update(number="A/1")
        reg = AdmAdministrativeDocument.objects.get(document_number_full="A/1")
        response = self.create_doc(kind="new", product=self.other.pk, administrative_document=reg.pk, title="Trùng")
        self.assertIn("đã dùng", response.context["form"].errors["administrative_document"][0])

    def test_json_endpoints(self):
        r = self.client.get(reverse("admindocuments:product_code_check"), {"code": "qđ.sp.1", "name": "cho vay cam co"}).json()
        self.assertEqual(r["status"], "duplicate")
        self.assertEqual(r["similar"][0]["code"], "QD.SP.01")
        self.create_doc(kind="new", product=self.product.pk, number="A/1", title="Gốc")
        root = Doc.objects.get(number="A/1")
        r = self.client.get(reverse("admindocuments:product_next_number"), {"kind": "amend", "product": self.product.pk, "parent": root.pk}).json()
        self.assertEqual(r, {"sequence": 1, "number": "DC01/QD.SP.01", "taken": False})


class ProductImportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.staff = User.objects.create_user("pi-staff")
        cls.staff.groups.add(Group.objects.get_or_create(name="administrative staff")[0])
        cls.product = AdmProduct.objects.create(code="QD.SP.01", name="Cho vay cầm cố")

    def setUp(self):
        self.client.force_login(self.staff)

    def xlsx(self, rows, name="ds.xlsx"):
        import io

        from django.core.files.uploadedfile import SimpleUploadedFile
        from openpyxl import Workbook

        book = Workbook()
        for row in rows:
            book.active.append(row)
        buf = io.BytesIO()
        book.save(buf)
        return SimpleUploadedFile(name, buf.getvalue())

    def post_json(self, name, payload):
        import json

        return self.client.post(reverse(f"admindocuments:{name}"), json.dumps(payload), content_type="application/json")

    def test_template_download_is_readable_by_parser(self):
        response = self.client.get(reverse("admindocuments:product_import_template"))
        self.assertEqual(response.status_code, 200)
        from django.core.files.uploadedfile import SimpleUploadedFile

        data = self.client.post(reverse("admindocuments:product_import_parse"),
                                {"file": SimpleUploadedFile("mau.xlsx", response.content)}).json()
        self.assertEqual(data["template_errors"], [])
        self.assertEqual([r["code"] for r in data["rows"]], ["QD.SP.30", "CT.SP.05"])
        self.assertEqual((data["summary"]["total"], data["summary"]["error"]), (2, 0))

    def test_parse_rejects_whole_file_over_row_limit(self):
        url = reverse("admindocuments:product_import_parse")
        header = ["Mã sản phẩm", "Tên sản phẩm"]
        rows = [[f"QD.SP.{100 + i}", f"SP {i}"] for i in range(501)]
        data = self.client.post(url, {"file": self.xlsx([header, *rows])}).json()
        self.assertIn("501 dòng", data["template_errors"][0])
        self.assertEqual((data["rows"], data["summary"]["total"]), ([], 0))
        data = self.client.post(url, {"file": self.xlsx([header, *rows[:500]])}).json()
        self.assertEqual((data["template_errors"], data["summary"]["ok"]), ([], 500))

    def test_parse_reports_wrong_template(self):
        url = reverse("admindocuments:product_import_parse")
        data = self.client.post(url, {"file": self.xlsx([["Cột A", "Cột B"], ["x", "y"]])}).json()
        self.assertIn("Không tìm thấy dòng tiêu đề", data["template_errors"][0])
        data = self.client.post(url, {"file": self.xlsx([["Mã sản phẩm", "Lạ"], ["QD.SP.40", "y"]])}).json()
        self.assertIn("thiếu cột “Tên sản phẩm”", data["template_errors"][0])
        self.assertIn("“Lạ”", data["notices"][0])
        response = self.client.post(url, {"file": self.xlsx([], name="old.xls")})
        self.assertEqual(response.status_code, 400)
        self.assertIn(".xls", response.json()["error"])

    def test_validation_messages_per_field(self):
        rows = [
            {"code": "qđ.sp.1", "name": "Trùng DB"},                   # trùng mã đã có
            {"code": "QD.SP.50", "name": "", "status": "abc"},        # thiếu tên, trạng thái sai
            {"code": "QĐ-PTSP-77", "name": "Mã kiểu cũ"},             # ngoài nhóm mã chuẩn
            {"code": "@@", "name": "Sai cú pháp"},                    # sai định dạng
            {"code": "qd-sp-61", "name": "Sản phẩm mới"},
            {"code": "QD.SP.61", "name": "Sản phẩm mới"},             # lặp mã + tên trong file
            {"code": "", "name": ""},                                   # dòng trống
            {"code": "QD.SP.62", "name": "cho vay cam co"},            # tên gần giống: cảnh báo
        ]
        data = self.post_json("product_import_validate", {"rows": rows}).json()
        res = data["results"]
        self.assertIn("Trùng mã đã có", res[0]["errors"]["code"][0])
        self.assertIn("Thiếu tên", res[1]["errors"]["name"][0])
        self.assertIn("Trạng thái", res[1]["errors"]["status"][0])
        self.assertIn("Sai định dạng", res[2]["errors"]["code"][0])
        self.assertIn("Sai định dạng", res[3]["errors"]["code"][0])
        self.assertIn("lặp lại ở dòng 6", res[4]["errors"]["code"][0])
        self.assertIn("Sẽ lưu thành QD.SP.61", res[4]["info"]["code"][0])
        self.assertIn("Tên trùng với dòng 5", res[5]["warnings"]["name"][0])
        self.assertEqual(res[6]["state"], "empty")
        self.assertEqual(res[7]["state"], "warn")
        self.assertEqual(data["summary"], {"total": 7, "ok": 0, "warn": 1, "error": 6})

    def test_commit_blocks_errors_and_needs_warning_ack(self):
        bad = [{"code": "QD.SP.70", "name": "Ok"}, {"code": "@@", "name": "Lỗi"}]
        response = self.post_json("product_import_commit", {"rows": bad})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(AdmProduct.objects.filter(code="QD.SP.70").exists())
        warn = [{"code": "QD.SP.71", "name": "Cho vay cầm cố"}]
        self.assertEqual(self.post_json("product_import_commit", {"rows": warn}).status_code, 400)
        response = self.post_json("product_import_commit", {"rows": warn, "accept_warnings": True})
        self.assertEqual(response.json()["created"], 1)

    def test_commit_creates_products(self):
        rows = [
            {"code": "ct-sp-9", "name": "Ưu đãi KHQL", "status": "Ngừng dùng", "note": "n"},
            {"code": "QD.CP.03", "name": "Phí dịch vụ"},
        ]
        response = self.post_json("product_import_commit", {"rows": rows})
        self.assertEqual(response.status_code, 200)
        p = AdmProduct.objects.get(code="CT.SP.09")
        self.assertFalse(p.is_active)
        self.assertEqual(p.created_by, self.staff)
        self.assertTrue(AdmProduct.objects.get(code="QD.CP.03").is_active)
        self.assertEqual(self.client.get(reverse("admindocuments:product_import")).status_code, 200)
