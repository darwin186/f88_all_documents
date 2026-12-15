from datetime import date
from unittest.mock import patch

from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from .models import (
    AdmAdministrativeDocument, AdmAdministrativeDocumentHistory, AdmCompany, AdmContentType,
    AdmDepartment, AdmDocumentCounter, AdmDocumentStatus, AdmDocumentType, AdmSignerRole,
)
from .services import allocate_running_number, create_split_document
from .views import _document_history


class SignerChangeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_superuser("signer-admin", "signer@example.com", "test")
        cls.company = AdmCompany.objects.create(code="F88", name="F88")
        cls.department = AdmDepartment.objects.create(code="HC", name="Hành chính", company=cls.company)
        cls.content_type = AdmContentType.objects.create(code="NEW", name="Mới")
        cls.doc_type = AdmDocumentType.objects.create(code="QD", name="Quyết định")
        cls.gd = AdmSignerRole.objects.create(code="GD", title="Giám đốc")
        cls.pgd = AdmSignerRole.objects.create(code="PGD", title="Phó giám đốc")
        cls.status = AdmDocumentStatus.objects.create(code="REVIEW", name="Chờ duyệt")

    def setUp(self):
        self.client.force_login(self.user)

    def make(self, title="Văn bản", **extra):
        fields = dict(title=title, created_by=self.user, status=self.status, doc_type=self.doc_type,
                      content_type=self.content_type, issuing_company=self.company,
                      issuing_department=self.department, signer_role=self.gd, number_year=2025,
                      issue_date=date(2025, 4, 1))
        fields.update(extra)
        return AdmAdministrativeDocument.objects.create(**fields)

    def form_data(self, signer):
        return {"title": "Nội dung đã sửa", "content_type": self.content_type.pk, "signer_role": signer.pk,
                "issuing_department": self.department.pk, "status": self.status.pk, "issue_date": "15/04/2025"}

    def popup_save(self, doc, signer):
        return self.client.post(reverse("admindocuments:admindocuments_update", args=[doc.pk]),
                                self.form_data(signer), HTTP_X_REQUESTED_WITH="XMLHttpRequest")

    def live_signer(self, doc, signer):
        return self.client.post(reverse("admindocuments:admindocuments_update_field", args=[doc.pk]),
                                {"field": "signer_role", "value": signer.pk}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")

    def test_only_the_signer_tail_changes(self):
        doc = self.make(running_number=101)
        self.assertEqual(doc.document_number_full, "101/2025/QD-F88/GD")
        doc.signer_role = self.pgd
        doc.save()
        doc.refresh_from_db()
        self.assertEqual(doc.document_number_full, "101/2025/QD-F88/PGD")
        self.assertEqual((doc.running_number, doc.number_year, doc.number_suffix), (101, 2025, ""))

    def test_saving_with_the_same_signer_keeps_number(self):
        doc = self.make(running_number=102)
        doc.title = "Đổi tiêu đề"
        doc.save()
        doc.refresh_from_db()
        self.assertEqual(doc.document_number_full, "102/2025/QD-F88/GD")

    def test_update_fields_save_also_persists_the_number(self):
        doc = self.make(running_number=103)
        doc.signer_role = self.pgd
        doc.save(update_fields=["signer_role", "updated_at"])
        doc.refresh_from_db()
        self.assertEqual((doc.signer_role_id, doc.document_number_full), (self.pgd.pk, "103/2025/QD-F88/PGD"))

    def test_popup_form_changes_signer_and_number(self):
        doc = self.make(running_number=104)
        response = self.popup_save(doc, self.pgd)
        self.assertEqual(response.json(), {"ok": True, "document_id": doc.pk})
        doc.refresh_from_db()
        self.assertEqual((doc.signer_role_id, doc.document_number_full), (self.pgd.pk, "104/2025/QD-F88/PGD"))

    def test_live_edit_changes_signer_and_number(self):
        doc = self.make(running_number=105)
        response = self.live_signer(doc, self.pgd)
        self.assertTrue(response.json()["ok"])
        doc.refresh_from_db()
        self.assertEqual((doc.signer_role_id, doc.document_number_full), (self.pgd.pk, "105/2025/QD-F88/PGD"))

    def test_history_records_signer_and_number_change(self):
        doc = self.make(running_number=106)
        self.live_signer(doc, self.pgd)
        change = doc.history.filter(change_type=AdmAdministrativeDocumentHistory.CHANGE_UPDATED).first().changes
        self.assertEqual(change["document_number_full"], {"old": "106/2025/QD-F88/GD", "new": "106/2025/QD-F88/PGD"})
        self.assertIn("signer_role", change)

    def test_head_ignores_master_data_changed_after_issue(self):
        doc = self.make(running_number=107)
        self.company.code = "NEW"
        self.company.save()
        self.doc_type.code = "TB"
        self.doc_type.save()
        self.live_signer(doc, self.pgd)
        doc.refresh_from_db()
        self.assertEqual(doc.document_number_full, "107/2025/QD-F88/PGD")

    def test_other_documents_and_counter_are_unaffected(self):
        counter = AdmDocumentCounter.objects.create(doc_type=self.doc_type, company=self.company, year=2025, next_number=300)
        first, other = self.make("A", running_number=201), self.make("B", running_number=202)
        self.live_signer(first, self.pgd)
        other.refresh_from_db()
        counter.refresh_from_db()
        self.assertEqual(other.document_number_full, "202/2025/QD-F88/GD")
        self.assertEqual(counter.next_number, 300)
        self.assertEqual(allocate_running_number(self.doc_type.pk, self.company.pk, 2025)[0], 300)

    def test_split_branch_keeps_suffix_and_siblings(self):
        parent = self.make("Gốc", running_number=100)
        child = AdmAdministrativeDocument(title="Tách", created_by=self.user, status=self.status, doc_type=self.doc_type,
                                          content_type=self.content_type, issuing_company=self.company,
                                          issuing_department=self.department, signer_role=self.gd)
        child, _ = create_split_document(parent=parent, document=child, expected_suffix="A",
                                         request_key=__import__("uuid").uuid4(), user=self.user)
        self.assertEqual(child.document_number_full, "100A/2025/QD-F88/GD")
        self.live_signer(child, self.pgd)
        child.refresh_from_db()
        parent.refresh_from_db()
        self.assertEqual((child.document_number_full, child.number_suffix), ("100A/2025/QD-F88/PGD", "A"))
        self.assertEqual(parent.document_number_full, "100/2025/QD-F88/GD")

    def test_changing_signer_back_restores_the_original_number(self):
        doc = self.make(running_number=108)
        self.live_signer(doc, self.pgd)
        self.live_signer(doc, self.gd)
        doc.refresh_from_db()
        self.assertEqual(doc.document_number_full, "108/2025/QD-F88/GD")

    def test_void_document_keeps_its_number(self):
        doc = self.make(running_number=109)
        number = doc.document_number_full
        doc.is_void = True
        doc.document_number_full = f"{number}-VOID"
        doc.save()
        doc.signer_role = self.pgd
        doc.save()
        doc.refresh_from_db()
        self.assertEqual(doc.document_number_full, f"{number}-VOID")

    def test_documents_citing_the_changed_one_follow_the_new_number(self):
        target = self.make("Được tham chiếu", running_number=110)
        citing = self.make("Tham chiếu", running_number=111, reference_document=target,
                           reference_number=target.document_number_full, is_reference_document=True)
        typed = self.make("Tự nhập", running_number=112, reference_document=target, reference_number="Công văn 5/2025")
        self.live_signer(target, self.pgd)
        citing.refresh_from_db()
        typed.refresh_from_db()
        self.assertEqual(citing.reference_number, "110/2025/QD-F88/PGD")
        self.assertEqual(typed.reference_number, "Công văn 5/2025")

    def test_number_already_taken_blocks_the_change_without_writing(self):
        doc = self.make(running_number=113)
        blocker = self.make("Chiếm số", running_number=114)
        AdmAdministrativeDocument.objects.filter(pk=blocker.pk).update(document_number_full="113/2025/QD-F88/PGD")
        response = self.live_signer(doc, self.pgd)
        body = response.json()
        self.assertEqual(response.status_code, 409)
        self.assertTrue(body["warning"])
        self.assertIn("113/2025/QD-F88/PGD", body["error"])
        self.assertIn("Chiếm số", body["error"])
        doc.refresh_from_db()
        self.assertEqual((doc.signer_role_id, doc.document_number_full), (self.gd.pk, "113/2025/QD-F88/GD"))
        response = self.popup_save(doc, self.pgd)
        self.assertEqual(response.status_code, 422)
        self.assertTrue(response.context["form"].has_error("signer_role", code="number_conflict"))

    def test_race_on_the_unique_number_becomes_a_warning_not_a_500(self):
        doc = self.make(running_number=118)
        with patch.object(AdmAdministrativeDocument, "save", side_effect=IntegrityError("duplicate")):
            response = self.live_signer(doc, self.pgd)
            self.assertEqual((response.status_code, response.json()["warning"]), (409, True))
            response = self.popup_save(doc, self.pgd)
            self.assertEqual(response.status_code, 422)
            self.assertIn("signer_role", response.context["form"].errors)
        doc.refresh_from_db()
        self.assertEqual(doc.document_number_full, "118/2025/QD-F88/GD")

    def test_live_edit_reports_the_new_number(self):
        doc = self.make(running_number=119)
        self.assertEqual(self.live_signer(doc, self.pgd).json()["number"], "119/2025/QD-F88/PGD")

    def test_change_shows_in_the_visible_history(self):
        doc = self.make(running_number=120)
        self.live_signer(doc, self.pgd)
        entry = _document_history(doc)[0]
        shown = {field["label"]: (field["old"], field["new"]) for field in entry["fields"]}
        self.assertEqual(shown["Số hiệu"], ("120/2025/QD-F88/GD", "120/2025/QD-F88/PGD"))
        self.assertEqual(entry["user"], self.user)
        self.assertTrue(any("Giám đốc" in str(old) and "Phó giám đốc" in str(new) for old, new in shown.values()))

    def test_database_still_rejects_a_duplicate_number(self):
        doc = self.make(running_number=115)
        blocker = self.make("Chiếm số", running_number=116)
        AdmAdministrativeDocument.objects.filter(pk=blocker.pk).update(document_number_full="115/2025/QD-F88/PGD")
        doc.signer_role = self.pgd
        with self.assertRaises(IntegrityError), transaction.atomic():
            doc.save()

    def test_signer_code_with_slash_is_rejected(self):
        bad = AdmSignerRole.objects.create(code="A/B", title="Mã lỗi")
        doc = self.make(running_number=117)
        response = self.live_signer(doc, bad)
        self.assertEqual(response.status_code, 400)
        doc.refresh_from_db()
        self.assertEqual(doc.document_number_full, "117/2025/QD-F88/GD")
