import hashlib
import importlib.util
import io
import json
from contextlib import redirect_stderr, redirect_stdout
from datetime import timedelta
from pathlib import Path
from unittest import skipUnless

from django.conf import settings
from django.contrib.auth.models import Group, User
from django.db import connection, transaction
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from app_documents.bi_tables import EXCLUDED_TABLES, _access, table_models
from app_documents.models import ExternalDocumentIntakeToken, LoanCustomer, Region

SHOPS_URL = "/api/master-data/v1/shops/"
INTAKE_URL = "/api/integrations/v1/catalog/"


def make_token(owner, *scopes, name="bi", expires_at=None):
    raw = f"rp_test_{name}"
    ExternalDocumentIntakeToken.objects.create(
        name=name, token_prefix=raw[:12], token_hash=hashlib.sha256(raw.encode()).hexdigest(), scopes=list(scopes), created_by=owner,
        expires_at=expires_at or timezone.now() + timedelta(days=30))
    return {"HTTP_AUTHORIZATION": f"Bearer {raw}"}


class TableApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.root = User.objects.create_superuser("bi_root", password="x")
        cls.admin = User.objects.create_user("bi_admin", password="x")
        cls.admin.groups.add(Group.objects.get_or_create(name="admin")[0])
        cls.open = make_token(cls.root, "tables:read", name="open")
        cls.personal = make_token(cls.root, "tables:read", "tables:personal:read", name="personal")
        Region.objects.bulk_create([Region(region_code=f"R{index}", region_name=f"Miền {index}") for index in range(7)])

    def read(self, path, headers, **params):
        response = self.client.get(f"/api/reports/v1/tables/{path}", params, **headers)
        return response.status_code, json.loads(response.content)

    def test_only_superuser_tokens_with_the_scope(self):
        url = reverse("bi_tables")
        self.assertEqual(self.client.get(url).status_code, 401)
        self.assertEqual(self.read("", make_token(self.root, "reports:read", "reports:rows:read", name="report"))[0], 403)
        self.assertEqual(self.read("", make_token(self.admin, "tables:read", name="admin"))[1]["error"], "token_owner_not_superuser")
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url, **self.open).status_code, 405)

    def test_only_superuser_can_issue_table_tokens(self):
        for user, scopes, created in ((self.admin, ["tables:read"], False), (self.root, ["tables:personal:read"], False),
                                      (self.root, ["tables:read"], True)):
            with self.subTest(user=user.username, scopes=scopes):
                self.client.force_login(user)
                self.client.post(reverse("report_token_create"), {"name": "new", "scopes": scopes, "days": "90"})
                self.assertEqual(ExternalDocumentIntakeToken.objects.filter(name="new").exists(), created)

    def test_expired_token_is_rejected_by_every_api(self):
        past = timezone.now() - timedelta(seconds=1)
        report = make_token(self.root, "tables:read", "reports:read", name="old", expires_at=past)
        for path in ("", "tables/", "reports/overview/"):
            response = self.client.get(f"/api/reports/v1/{path}", **report)
            self.assertEqual((response.status_code, response.json()["error"]), (401, "token_expired"), path)
        ExternalDocumentIntakeToken.objects.filter(name="old").update(expires_at=None)
        self.assertEqual(self.read("", report)[0], 401)  # token báo cáo bắt buộc có hạn

        shops = make_token(self.root, "master_data:shops:read", name="shops", expires_at=past)
        intake = make_token(self.root, "documents:write", name="intake", expires_at=past)
        for url, headers in ((SHOPS_URL, shops), (INTAKE_URL, intake)):
            self.assertEqual(self.client.get(url, **headers).status_code, 401, url)
        ExternalDocumentIntakeToken.objects.filter(name__in=("shops", "intake")).update(expires_at=None)
        for url, headers in ((SHOPS_URL, shops), (INTAKE_URL, intake)):  # token cũ không có hạn vẫn chạy
            self.assertEqual(self.client.get(url, **headers).status_code, 200, url)

    def test_new_token_needs_a_listed_duration(self):
        self.client.force_login(self.root)
        for days in (None, "", "0", "9999", "abc"):
            self.client.post(reverse("report_token_create"), {"name": "new", "scopes": ["tables:read"], **({} if days is None else {"days": days})})
            self.assertFalse(ExternalDocumentIntakeToken.objects.filter(name="new").exists(), days)
        self.client.post(reverse("report_token_create"), {"name": "new", "scopes": ["tables:read"], "days": "30"})
        expires = ExternalDocumentIntakeToken.objects.get(name="new").expires_at
        self.assertAlmostEqual(expires, timezone.now() + timedelta(days=30), delta=timedelta(minutes=1))

    def test_secrets_are_never_listed(self):
        _status, payload = self.read("", self.personal)
        listed = {table["name"]: {column["name"] for column in table["columns"]} for table in payload["tables"]}
        self.assertGreater(len(listed), 120)
        self.assertFalse(EXCLUDED_TABLES & set(listed))
        self.assertNotIn("password", listed["auth_user"])
        self.assertFalse({"confirmation_token", "proxy_qr_token"} & listed["adm_parcel_receipt"])
        self.assertFalse({"token", "message_text"} & listed["adm_parcel_notification_batch"])
        for name in ("d_ExternalDocumentIntakeToken", "django_session", "khong_co"):
            self.assertEqual(self.read(f"{name}/", self.personal)[0], 404)
            self.assertEqual(self.read(f"{name}/keys/", self.personal)[0], 404)

    def test_personal_columns_need_their_own_scope(self):
        LoanCustomer.objects.create(customer_code="KH1", customer_name="Nguyễn Văn A")
        _status, basic = self.read("d_LoanCustomer/", self.open)
        self.assertIn("customer_name", basic["omitted_columns"])
        self.assertNotIn("Nguyễn Văn A", json.dumps(basic, ensure_ascii=False))
        self.assertIn("Nguyễn Văn A", json.dumps(self.read("d_LoanCustomer/", self.personal)[1], ensure_ascii=False))

    def test_json_columns_are_personal_everywhere(self):
        for model in table_models().values():
            for field in model._meta.concrete_fields:
                if field.get_internal_type() == "JSONField":
                    self.assertIn(_access(field), ("personal", "never"), field)

    def test_paging_reads_every_row_once(self):
        seen, after, pages = [], None, 0
        while True:
            _status, page = self.read("d_Region/", self.open, limit=3, **({"after": after} if after else {}))
            seen += [row[0] for row in page["rows"]]
            pages, after = pages + 1, page["next_after"]
            if after is None:
                break
        self.assertEqual((pages, seen), (3, list(Region.objects.order_by("pk").values_list("pk", flat=True))))
        self.assertEqual(self.read("d_Region/keys/", self.open)[1]["keys"], seen)

    def test_bad_parameters(self):
        for params in ({"limit": 0}, {"limit": 10_001}, {"after": "abc"}, {"since": "1; drop"}):
            with self.subTest(params=params):
                self.assertEqual(self.read("d_Region/", self.open, **params)[0], 400)

    def test_every_table_can_be_read(self):
        for name in table_models():
            with self.subTest(table=name):
                self.assertEqual(self.read(f"{name}/", self.personal, limit=1)[0], 200)


@skipUnless(connection.vendor == "postgresql", "Mốc thay đổi chỉ có trên PostgreSQL")
class SyncTests(TransactionTestCase):
    """Chạy đúng scripts/bi_sync.py, ghi sang schema khác của database test."""
    schema = "bi_copy"

    def setUp(self):
        spec = importlib.util.spec_from_file_location("bi_sync", Path(settings.BASE_DIR) / "scripts" / "bi_sync.py")
        self.sync = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.sync)
        self.headers = make_token(User.objects.create_superuser("bi_root", password="x"), "tables:read", "tables:personal:read")
        config = connection.settings_dict
        self.dsn = f"postgresql://{config['USER']}:{config['PASSWORD']}@{config['HOST']}:{config['PORT']}/{config['NAME']}"
        client, headers = Client(), self.headers

        class LocalSource(self.sync.Source):
            calls = []

            def __init__(self):
                pass

            def get(self, path, **params):
                self.calls.append(path)
                response = client.get("/api/reports/v1/" + path, {k: v for k, v in params.items() if v is not None}, **headers)
                if response.status_code != 200:
                    raise RuntimeError(response.content)
                return json.loads(response.content)

        self.source = LocalSource()
        self.source.calls = []
        self.addCleanup(self.execute, f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE')
        Region.objects.bulk_create([Region(region_code=f"R{index}", region_name=f"Miền {index}") for index in range(5)])

    def execute(self, statement):
        with connection.cursor() as cursor:
            cursor.execute(statement)
            return cursor.fetchall() if cursor.description else None

    def run_sync(self, *tables, full=False):
        with redirect_stdout(io.StringIO()):
            failed = self.sync.run(self.source, self.dsn, self.schema, list(tables) or None, full)
        self.assertEqual(failed, [])

    def region_page(self, **params):
        return json.loads(Client().get("/api/reports/v1/tables/d_Region/", params, **self.headers).content)

    def assertSame(self, table="d_Region"):
        pk = table_models()[table]._meta.pk.column
        columns = ", ".join(f'"{column[0]}"' for column in self.execute(
            f"SELECT column_name FROM information_schema.columns WHERE table_schema = '{self.schema}' AND table_name = '{table}' ORDER BY 1"))
        source = self.execute(f'SELECT {columns} FROM public."{table}" ORDER BY "{pk}"')
        self.assertEqual(self.execute(f'SELECT {columns} FROM "{self.schema}"."{table}" ORDER BY "{pk}"'), source)

    def test_insert_update_raw_sql_and_delete_reach_the_copy(self):
        self.run_sync("d_Region")
        self.assertSame()
        Region.objects.filter(region_code="R1").update(region_name="Sửa bằng update()")
        self.execute("""UPDATE "d_Region" SET region_name = 'Sửa bằng SQL' WHERE region_code = 'R2'""")
        Region.objects.filter(region_code="R3").delete()
        with transaction.atomic():
            with transaction.atomic():  # savepoint có mã giao dịch con riêng
                Region.objects.create(region_code="R9", region_name="Mới")
        self.run_sync("d_Region")
        self.assertSame()

    def test_second_run_only_sends_changes_and_skips_keys(self):
        self.run_sync("d_Region")
        since = self.execute(f'SELECT since FROM "{self.schema}"."_sync_state"')[0][0]
        self.source.calls.clear()
        self.run_sync("d_Region")
        self.assertNotIn("tables/d_Region/keys/", self.source.calls)
        page = self.region_page(since=since)
        self.assertEqual((page["mode"], page["count"], page["total"]), ("changes", 0, 5))

    def test_transaction_open_during_sync_is_not_lost(self):
        import psycopg2
        self.run_sync("d_Region")
        other = psycopg2.connect(self.dsn)
        try:
            with other.cursor() as cursor:
                cursor.execute("""INSERT INTO "d_Region" (region_code, region_name) VALUES ('LATE', 'Commit sau')""")
                Region.objects.filter(region_code="R0").update(region_name="Commit trước")
                self.run_sync("d_Region")
                other.commit()
        finally:
            other.close()
        self.run_sync("d_Region")
        self.assertSame()
        self.assertEqual(self.execute(f"""SELECT count(*) FROM "{self.schema}"."d_Region" WHERE region_code = 'LATE'""")[0][0], 1)

    def test_equal_counts_after_insert_and_delete(self):
        self.run_sync("d_Region")
        Region.objects.filter(region_code="R0").delete()
        Region.objects.create(region_code="R8", region_name="Thay thế")
        self.run_sync("d_Region")
        self.assertSame()

    def test_untrusted_marks_force_full_reload(self):
        since = self.region_page()["next_since"]
        mark, signature = since.split("-")
        for value in (f"{mark}-0000000000", f"{int(mark) + 10**6}-{signature}", f"{int(mark) + 2**32}-{signature}"):
            with self.subTest(value=value):
                self.assertEqual(self.region_page(since=value)["mode"], "full")

    def test_microseconds_and_new_columns(self):
        self.run_sync("auth_user")
        User.objects.update(last_login=timezone.now().replace(microsecond=123457))
        self.execute(f'ALTER TABLE "{self.schema}"."auth_user" DROP COLUMN "last_login"')
        self.run_sync("auth_user", full=True)
        self.assertSame("auth_user")

    def test_script_warns_before_expiry_and_explains_after(self):
        def errors():
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as output:
                self.sync.run(self.source, self.dsn, self.schema, ["d_Region"])
            return output.getvalue()

        self.assertEqual(errors(), "")
        ExternalDocumentIntakeToken.objects.update(expires_at=timezone.now() + timedelta(days=5))
        self.assertIn("token hết hạn", errors())

    def test_every_table_syncs(self):
        self.run_sync()
        copied = {row[0] for row in self.execute(f'SELECT table_name FROM "{self.schema}"."_sync_state"')}
        self.assertEqual(copied, set(table_models()))
        self.assertFalse(EXCLUDED_TABLES & copied)
