import hashlib
import json
from datetime import date, timedelta
from unittest.mock import patch

from django.contrib.auth.models import Group, User
from django.db import IntegrityError, connection
from django.test import Client, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from app_documents.models import ExternalDocumentIntakeToken, Manager, Region, Shop, UserProfile
from app_soft_review import api
from app_soft_review.models import AuditLog, ImportJob, SoftContract
from app_soft_review.services import importing


class PushApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user("api-admin", is_superuser=True)
        cls.checker = User.objects.create_user("api-checker")
        cls.checker.groups.add(Group.objects.get_or_create(name="checker")[0])
        manager = Manager.objects.create(manager_code="AP", qlkv_code="A", qlkv_name="Area", qlv_code="R", qlv_name="Region")
        region = Region.objects.create(region_code="AP", region_name="API")
        UserProfile.objects.create(user=cls.admin, department="Vận hành", region=region)
        Shop.objects.create(shop_code=9304, shop_name="PGD API", manager_id=manager, region_id=region)
        cls.url = reverse("soft_review_api:contracts")

    def setUp(self):
        # Real integrations send no CSRF cookie, so the test client enforces the check.
        self.client = Client(enforce_csrf_checks=True)
        self.raw = self.token()

    def token(self, name="web-ops", owner=None, scopes=(api.CONTRACTS_WRITE,), **extra):
        raw = f"sr_{name}"
        ExternalDocumentIntakeToken.objects.create(name=name, token_prefix=raw[:12], token_hash=hashlib.sha256(raw.encode()).hexdigest(),
            scopes=list(scopes), created_by=owner or self.admin, **{"expires_at": timezone.now() + timedelta(days=30), **extra})
        return raw

    def row(self, number=1, **changes):
        return {**api.EXAMPLE, "loan_code": f"GNN{number}", "contract_code": f"HD{number}", **changes}

    def push(self, *records, raw=None, **body):
        return self.client.post(self.url, json.dumps({"records": list(records), **body}), content_type="application/json",
                                headers={"Authorization": f"Bearer {raw or self.raw}"})

    def get(self, name, *args):
        return self.client.get(reverse(f"soft_review_api:{name}", args=args), headers={"Authorization": f"Bearer {self.raw}"})

    def test_mixed_rows_are_reported_and_good_rows_saved(self):
        response = self.push(self.row(1, extra_column="giữ lại"), self.row(1), self.row(2, shop_code=1), self.row(3, is_tls="Online"),
                             self.row(4, business_date="31/02/2026"), "không phải object", self.row(5, customer_name={"a": 1}),
                             self.row(6, is_econtract=None, package_name="Gói CIMB", business_date="20/12/2026", asset_type_name="ĐK Ô tô", customer_name_flag=False),
                             request_id="run-1", source="web-ops")
        self.assertEqual(response.status_code, 201, response.content)
        data = response.json()
        self.assertEqual((data["received"], data["created"], data["duplicates"], data["rejected"]), (8, 2, 1, 5))
        self.assertEqual([(item["row"], item["code"]) for item in data["errors"]], [(2, "duplicate_loan_code"), (3, "unknown_shop"),
            (4, "out_of_scope"), (5, "invalid_field"), (6, "invalid_field"), (7, "invalid_field")])
        first, last = SoftContract.objects.get(loan_code="GNN1"), SoftContract.objects.get(loan_code="GNN6")
        self.assertEqual((first.source_data["extra_column"], first.manager_snapshot["qlv_name"]), ("giữ lại", "Region"))
        self.assertEqual((last.contract_type, last.business_date, last.asset_type, last.owner_type), ("electronic", date(2026, 12, 20), "car", "KCC"))
        self.assertEqual(AuditLog.objects.filter(action="contract.imported", actor=self.admin).count(), 2)
        self.assertEqual(self.get("import_result", "run-1").json(), data)
        self.assertEqual(self.get("import_result", "khac").status_code, 404)

    def test_same_request_is_replayed_and_changed_content_conflicts(self):
        first = self.push(self.row(), request_id="run-1").json()
        again = self.push(self.row(), request_id="run-1")
        self.assertEqual((again.status_code, again.json()), (200, {**first, "replayed": True}))
        self.assertEqual(self.push(self.row(2), request_id="run-1").status_code, 409)
        self.assertEqual((SoftContract.objects.count(), ImportJob.objects.count()), (1, 1))
        # Without the same request_id the loan code still protects existing data.
        other = self.push(self.row(customer_name="Tên khác")).json()
        self.assertEqual((other["created"], other["duplicates"]), (0, 1))
        self.assertTrue(other["request_id"])
        self.assertEqual(SoftContract.objects.get().customer_name, api.EXAMPLE["customer_name"])

    def test_dry_run_saves_nothing(self):
        data = self.push(self.row(), self.row(2, shop_code=1), request_id="run-1", dry_run=True)
        self.assertEqual((data.status_code, data.json()["created"], data.json()["rejected"], data.json()["request_id"]), (200, 1, 1, None))
        self.assertFalse(SoftContract.objects.exists() or ImportJob.objects.exists() or AuditLog.objects.exists())
        self.assertEqual(self.push(self.row(), request_id="run-1").status_code, 201)

    def test_unexpected_failure_leaves_nothing_so_the_request_can_be_retried(self):
        self.client.raise_request_exception = False
        with patch("app_soft_review.services.importing.AuditLog.objects.bulk_create", side_effect=RuntimeError):
            self.assertEqual(self.push(self.row(), request_id="run-1").status_code, 500)
        self.assertFalse(SoftContract.objects.exists() or ImportJob.objects.exists())
        self.assertEqual(self.push(self.row(), request_id="run-1").status_code, 201)

    def test_loan_code_stored_by_another_import_meanwhile_becomes_duplicate(self):
        self.push(self.row(1))
        real, calls = importing._import_rows, []

        def racing(job, rows, shops):
            calls.append(1)
            if len(calls) == 1:
                raise IntegrityError
            return real(job, rows, shops)

        with patch.object(importing, "_import_rows", racing):
            data = self.push(self.row(1), self.row(2)).json()
        self.assertEqual((len(calls), data["created"], data["duplicates"]), (2, 1, 1))

    def test_full_request_uses_a_bounded_number_of_queries(self):
        with CaptureQueriesContext(connection) as queries:
            self.assertEqual(self.push(*[self.row(number) for number in range(1000)]).json()["created"], 1000)
        self.assertLess(len(queries), 60)

    def test_authentication(self):
        denied = {
            "sr_sai": (401, "invalid_token"),
            self.token("het-han", expires_at=timezone.now() - timedelta(minutes=1)): (401, "token_expired"),
            self.token("thu-hoi", is_active=False): (401, "invalid_token"),
            self.token("scope-khac", scopes=["documents:write"]): (403, "insufficient_scope"),
            self.token("khong-admin", owner=self.checker): (403, "token_owner_not_admin"),
        }
        for raw, (status, code) in denied.items():
            response = self.push(self.row(), raw=raw)
            self.assertEqual((response.status_code, response.json()["error"]), (status, code))
        self.client.force_login(self.admin)
        response = self.client.post(self.url, json.dumps({"records": [self.row()]}), content_type="application/json")
        self.assertEqual((response.status_code, response.json()["error"]), (401, "authentication_required"))
        self.assertFalse(SoftContract.objects.exists())

    def test_bad_requests_return_json_errors(self):
        def send(content):
            return self.client.post(self.url, content, content_type="application/json", headers={"Authorization": f"Bearer {self.raw}"})
        for content in ("", "{", "[]", "{}", b"\xff", '{"records": []}', '{"records": {}}', '{"records": [NaN]}', '{"records": [{}], "dryrun": true}',
                        '{"records": [{}], "dry_run": "yes"}', '{"records": [{}], "request_id": "a/b"}', '{"records": [{}], "request_id": 5}',
                        '{"records": [{}], "source": ["x"]}', json.dumps({"records": [{}] * 1001}), "[" * 100000):
            response = send(content)
            self.assertEqual(response.status_code, 400, content[:60])
            self.assertIn("message", response.json())
        self.assertEqual(self.client.get(self.url).status_code, 405)
        with override_settings(DATA_UPLOAD_MAX_MEMORY_SIZE=100):
            self.assertEqual(self.push(self.row()).status_code, 413)
        self.assertFalse(ImportJob.objects.exists())

    def test_characters_the_database_cannot_store_reject_only_their_row(self):
        content = json.dumps({"records": [self.row(1, note="a\x00b"), self.row("\x00"), self.row(2, note="\ud800"), self.row("\ud800"), self.row(3)]})
        content = content.replace('"records": [', '"records": [{"loan_code": "X", "n": 1e999}, ')
        response = self.client.post(self.url, content, content_type="application/json", headers={"Authorization": f"Bearer {self.raw}"})
        self.assertEqual((response.status_code, response.json()["created"], response.json()["rejected"]), (201, 1, 5))

    def test_info_and_field_list_match_the_import_rules(self):
        data = self.get("info").json()
        self.assertEqual([field["name"] for field in data["fields"]], importing.HEADERS)
        self.assertIsNotNone(data["token_expires_at"])
        self.assertEqual(self.push({field["name"]: field["example"] for field in data["fields"]}).json()["created"], 1)

    def test_admin_creates_token_and_reads_docs(self):
        browser = Client()
        browser.force_login(self.admin)
        browser.post(reverse("soft_review:api_token_create"), {"name": "tu-ui", "days": "90"})
        page = browser.get(reverse("master_data_tokens"))
        raw = page.context["new_token"]
        self.assertEqual(self.push(self.row(), raw=raw).status_code, 201)
        token = ExternalDocumentIntakeToken.objects.get(name="tu-ui")
        self.assertEqual((token.scopes, token.token_hash == raw), ([api.CONTRACTS_WRITE], False))
        self.assertIsNotNone(token.expires_at)
        for days in ("", "9999"):
            browser.post(reverse("soft_review:api_token_create"), {"name": "xau", "days": days})
        self.assertFalse(ExternalDocumentIntakeToken.objects.filter(name="xau").exists())
        docs_url = reverse("master_data_api_doc", args=["soft-review"])
        docs = browser.get(docs_url)
        self.assertContains(docs, "/api/soft-review/v1/contracts/")
        imports = browser.get(reverse("soft_review:imports"))
        self.assertContains(imports, "API · tu-ui")
        self.assertContains(imports, docs_url)
        download = b"".join(browser.get(docs_url + "?download=1").streaming_content).decode()
        for name in [*importing.HEADERS, *importing.REJECTION_CODES]:
            self.assertIn(f"`{name}`", download)
        browser.force_login(self.checker)
        self.assertEqual(browser.get(docs_url).status_code, 403)
        self.assertEqual(browser.post(reverse("soft_review:api_token_create"), {"name": "x", "days": "90"}).status_code, 403)
