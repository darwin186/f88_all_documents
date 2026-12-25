import hashlib
import json
from datetime import date, timedelta

from django.contrib.auth.models import Group, User
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from app_documents.kpi_reports import REPORTS, ReportFilters, build_report, parse_filters, rate
from app_documents.models import (
    AreaManager, BorrowingDocument, BorrowingStatus, BusinessType, CheckingStatusType, CheckingTransactionStatus,
    DocumentKpiSetting, DocumentsDetail, DocumentStatus, ExternalDocumentIntakeToken, Folder, FolderIssue,
    FolderIssueType, FolderStatus, FolderType, Manager, Region, RegionManager, Shop, UserProfile,
)


class FilterTests(SimpleTestCase):
    def test_full_month_compares_with_whole_previous_month(self):
        filters = parse_filters({"month": "2026-03"}, strict=True)
        self.assertEqual((filters.start, filters.end), (date(2026, 3, 1), date(2026, 3, 31)))
        self.assertEqual((filters.previous.start, filters.previous.end), (date(2026, 2, 1), date(2026, 2, 28)))

    def test_other_ranges_compare_with_equal_length_window(self):
        previous = ReportFilters(date(2026, 3, 11), date(2026, 3, 20)).previous
        self.assertEqual((previous.start, previous.end), (date(2026, 3, 1), date(2026, 3, 10)))

    def test_trend_is_twelve_months_across_year_boundary(self):
        self.assertEqual(ReportFilters(date(2026, 3, 1), date(2026, 3, 9)).trend.start, date(2025, 4, 1))
        self.assertEqual(ReportFilters(date(2026, 12, 1), date(2026, 12, 9)).trend.start, date(2026, 1, 1))

    def test_strict_rejects_what_page_tolerates(self):
        for params in ({"start_date": "2026-02-30"}, {"start_date": "2026-02-02", "end_date": "2026-02-01"},
                       {"month": "2026-13"}, {"region_id": "abc"}, {"folder_type_id": "²"},
                       {"start_date": "0001-01-01", "end_date": "0001-01-02"}):
            with self.subTest(params=params):
                with self.assertRaises(ValueError):
                    parse_filters(params, strict=True)
                self.assertLessEqual(parse_filters(params).start, parse_filters(params).end)

    def test_rate_without_denominator_is_not_zero(self):
        self.assertIsNone(rate(0, 0))
        self.assertEqual(rate(0, 5), 0)


class ReportDataMixin:
    @classmethod
    def setUpTestData(cls):
        cls.today = timezone.now().date()
        cls.admin = User.objects.create_user("report_admin", password="x")
        cls.admin.groups.add(Group.objects.get_or_create(name="admin")[0])
        region = Region.objects.create(region_code="R1", region_name="Miền Nam")
        UserProfile.objects.create(user=cls.admin, department="Vận hành", region=region)
        cls.checker = User.objects.create_user("report_checker", password="x")
        UserProfile.objects.create(user=cls.checker, department="Vận hành", region=region)
        cls.managers = []
        for index in (1, 2):
            cls.managers.append(Manager.objects.create(
                manager_code=f"M{index}", qlkv_name=f"KV{index}", qlv_name=f"V{index}", qlv_code=f"V{index}",
                regionManager=RegionManager.objects.create(regionManager_code=f"RM{index}", regionManager_name=f"Vùng {index}"),
                areaManager=AreaManager.objects.create(areaManager_code=f"AM{index}", areaManager_name=f"Khu vực {index}"),
            ))
        cls.shops = [Shop.objects.create(shop_code=1000 + i, shop_name=f"PGD {i}", manager_id=m) for i, m in enumerate(cls.managers, 1)]
        cls.folder_type = FolderType.objects.create(folder_type_name="Vận hành", folder_type_code="VH", created_by=cls.admin)
        received = FolderStatus.objects.create(folder_status_code="R", folder_status_name="Đã nhận", is_received=True, created_by=cls.admin)
        waiting = FolderStatus.objects.create(folder_status_code="N", folder_status_name="Chưa nhận", is_not_received_yet=True, created_by=cls.admin)
        borrowed = FolderStatus.objects.create(folder_status_code="B", folder_status_name="Đang mượn", is_borrow=True, created_by=cls.admin)
        lost = FolderStatus.objects.create(folder_status_code="L", folder_status_name="Thất lạc", is_lost=True, created_by=cls.admin)
        now = timezone.now()
        cls.folders = [cls.folder(*row) for row in (
            # shop, trạng thái, đúng hạn, trễ hạn, ngày nhận, số ngày trước
            (0, received, True, False, now, 3), (0, received, True, None, now, 3), (0, received, False, True, now, 3),
            (0, borrowed, True, False, now, 3),       # đã nhận đúng hạn rồi cho mượn: vẫn tính đúng hạn
            (0, received, None, None, now, 3),        # đã nhận nhưng chưa chấm hạn
            (1, waiting, None, None, None, 3), (1, waiting, False, False, None, 20), (1, None, None, None, None, 3),
            (1, lost, None, None, None, 3),
        )]
        cls.folder(0, received, True, False, now, 3, is_original=False)  # quyển bổ sung: ngoài tập KPI
        business = BusinessType.objects.create(business_type_name="Cầm cố", business_type_code="CC", allow_checking=True, created_by=cls.admin)
        good = CheckingStatusType.objects.create(status_type_code=101, status_type_name="Hợp lệ")
        bad = CheckingStatusType.objects.create(status_type_code=102, status_type_name="Không hợp lệ")
        make = lambda name, kind, more=False: CheckingTransactionStatus.objects.create(
            checking_status_name=name, checking_status_code=name[:3], checking_status_type=kind, is_request_additional=more, created_by=cls.admin)
        cls.checks = [make("Đủ", good), make("Thiếu chữ ký", bad), make("Bổ sung", bad, True)]
        cls.lost_status = DocumentStatus.objects.create(documents_status_name="Thất lạc", documents_status_code="L", is_lost=True, created_by=cls.admin)
        cls.documents = [DocumentsDetail.objects.create(
            documents_code=f"D{i}", shop_id=cls.shops[0], manager_id=cls.managers[0], business_type_id=business,
            documents_created_date=cls.today - timedelta(days=3), folder_id=folder, status_id=status,
            document_status_id=cls.lost_status if i == 0 else None, note="=cmd()",
        ) for i, (folder, status) in enumerate([
            (cls.folders[0], cls.checks[0]), (cls.folders[0], cls.checks[0]), (cls.folders[0], cls.checks[1]),
            (cls.folders[0], cls.checks[2]), (cls.folders[0], None), (cls.folders[5], None)])]
        none = FolderIssueType.objects.create(issue_type_name="Không lỗi", is_no_issue=True)
        errors = [FolderIssueType.objects.create(issue_type_name=name) for name in ("Thiếu bìa", "Sai thứ tự")]
        for folder, kind in ((0, none), (1, errors[0]), (2, errors[0]), (2, errors[1])):
            FolderIssue.objects.create(folder=cls.folders[folder], issue_type=kind, created_by=cls.admin)
        borrowing = BorrowingStatus.objects.create(borrow_status_code="B", borrow_status_name="Đang mượn", flag_is_borrowing=True)
        returned = BorrowingStatus.objects.create(borrow_status_code="R", borrow_status_name="Đã trả", flag_return=True)
        ago = lambda days: cls.today - timedelta(days=days)
        for status, due, back in ((borrowing, ago(5), None), (borrowing, ago(-5), None), (returned, ago(5), ago(6)),
                                  (returned, ago(5), ago(2)), (returned, None, ago(2))):
            BorrowingDocument.objects.create(documents_id=cls.documents[1], borrow_date=ago(10), appointment_date=due, return_date=back,
                                             lender=cls.admin, borrower=cls.shops[0], borrow_status_id=status, note="<script>alert(1)</script>")
        cls.filters = ReportFilters(cls.today - timedelta(days=30), cls.today)

    @classmethod
    def folder(cls, shop, status, on_time, late, received_at, days, is_original=True):
        return Folder.objects.create(
            folder_code=f"F{Folder.objects.count():03d}", shop_id=cls.shops[shop], manager_id=cls.managers[shop],
            folder_type_id=cls.folder_type, folder_status_id=status, folder_created_date=cls.today - timedelta(days=days),
            is_on_time=on_time, is_late=late, lastest_received_date=received_at, is_original=is_original, is_issue=True)


class ReportNumberTests(ReportDataMixin, TestCase):
    def test_receive_groups_add_up_and_rates_share_one_denominator(self):
        report = build_report("receive", self.filters)
        totals = report["totals"]
        self.assertEqual({k: totals[k] for k in ("total", "on_time", "late", "unrated", "pending", "other", "received")},
                         {"total": 9, "on_time": 3, "late": 1, "unrated": 1, "pending": 3, "other": 1, "received": 5})
        self.assertEqual(totals["on_time_rate"], 60)
        shop = next(row for row in report["shops"] if row["name"] == "PGD 1")
        region = next(row for row in report["regions"] if row["name"] == "Vùng 1")
        self.assertEqual(shop["on_time_rate"], 60)
        self.assertEqual(region["areas"][0]["shops"][0]["on_time_rate"], 60)
        for rows in (report["regions"], report["shops"], report["trend"]):
            self.assertEqual(sum(row["total"] for row in rows), 9)
        self.assertEqual([row["count"] for row in report["pending_aging"]], [2, 0, 1, 0])
        self.assertIsNone(next(row for row in report["regions"] if row["name"] == "Vùng 2")["on_time_rate"])

    def test_region_filter(self):
        filters = ReportFilters(self.filters.start, self.filters.end, region_id=self.managers[1].regionManager_id)
        self.assertEqual(build_report("receive", filters)["totals"]["total"], 4)

    def test_quality_feedback_borrow_and_lost(self):
        quality = build_report("quality", self.filters)["totals"]
        self.assertEqual({k: quality[k] for k in ("total", "checked", "passed", "failed", "additional", "waiting", "not_received")},
                         {"total": 6, "checked": 4, "passed": 2, "failed": 1, "additional": 1, "waiting": 1, "not_received": 1})
        feedback = build_report("feedback", self.filters)
        self.assertEqual((feedback["totals"]["reviewed"], feedback["totals"]["with_issue"], feedback["totals"]["issues"]), (3, 2, 3))
        self.assertEqual(feedback["types"][0], {"name": "Thiếu bìa", "count": 2})
        borrow = build_report("borrow", self.filters)
        self.assertEqual((borrow["totals"]["overdue"], borrow["totals"]["active"], borrow["totals"]["sla_rate"]), (1, 2, 50))
        self.assertEqual([row["count"] for row in borrow["overdue_aging"]], [1, 0, 0, 0])
        self.assertEqual(len(borrow["rows"]), 5)
        self.assertEqual((borrow["rows"][0]["state"], borrow["rows"][0]["days_late"]), ("overdue", 5))
        self.assertEqual(build_report("lost", self.filters)["totals"], {"documents": 1, "folders": 1, "all_documents": 1, "all_folders": 1})

    def test_empty_period(self):
        filters = ReportFilters(date(2010, 1, 1), date(2010, 1, 31))
        for name in REPORTS:
            with self.subTest(report=name):
                self.assertTrue(build_report(name, filters)["headline"])


class DashboardPageTests(ReportDataMixin, TestCase):
    def setUp(self):
        self.client.force_login(self.admin)
        self.url = reverse("document_kpi_v2")

    def test_every_tab_renders_and_escapes_free_text(self):
        for tab in [*REPORTS, "config", "api"]:
            with self.subTest(tab=tab):
                response = self.client.get(self.url, {"tab": tab})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.context["active_tab"], tab)
                self.assertNotContains(response, "<script>alert(1)")

    def test_unknown_tab_and_bad_filters_fall_back(self):
        response = self.client.get(self.url, {"tab": "x", "start_date": "bad", "region_id": "x"})
        self.assertEqual(response.context["active_tab"], "overview")

    def test_non_admin_is_redirected(self):
        self.client.force_login(self.checker)
        self.assertRedirects(self.client.get(self.url), reverse("home"), fetch_redirect_response=False)

    def test_config_saves_valid_targets_only(self):
        self.client.post(self.url + "?tab=config", {"action": "update_kpi", "target_rate_on_time_rate": "95", "target_rate_late_rate": "nan"})
        values = dict(DocumentKpiSetting.objects.values_list("metric_code", "target_rate"))
        self.assertEqual((float(values["on_time_rate"]), float(values["late_rate"])), (95, 90))
        self.assertEqual(build_report("receive", self.filters)["target"], 95)

    def test_shop_csv_export(self):
        response = self.client.get(reverse("document_kpi_shop_export"), {
            "shop_id": self.shops[0].pk, "start_date": self.filters.start, "end_date": self.filters.end, "folder_type_id": self.folder_type.pk})
        self.assertEqual(len(response.content.decode("utf-8-sig").strip().splitlines()), 6)


class ReportApiTests(ReportDataMixin, TestCase):
    def token(self, *scopes, owner=None, active=True, raw="rp_test"):
        ExternalDocumentIntakeToken.objects.create(name=raw, token_prefix=raw[:12], token_hash=hashlib.sha256(raw.encode()).hexdigest(),
                                                   scopes=list(scopes), created_by=owner or self.admin, is_active=active,
                                                   expires_at=timezone.now() + timedelta(days=30))
        return {"HTTP_AUTHORIZATION": f"Bearer {raw}"}

    def report(self, name="receive", params=None, **headers):
        return self.client.get(reverse("report_api_report", args=[name]), params or {}, **headers)

    def rows(self, name="folders", params=None, **headers):
        period = {"start_date": self.filters.start.isoformat(), "end_date": self.filters.end.isoformat()}
        return self.client.get(reverse("report_api_dataset", args=[name]), {**period, **(params or {})}, **headers)

    def test_authentication_and_scopes(self):
        self.assertEqual(self.report().status_code, 401)
        self.assertEqual(self.report(HTTP_AUTHORIZATION="Bearer wrong").status_code, 401)
        self.assertEqual(self.report(**self.token("reports:read", active=False, raw="revoked")).status_code, 401)
        self.assertEqual(self.report(**self.token("documents:write", "master_data:shops:read", raw="old")).status_code, 403)
        self.assertEqual(self.client.get(reverse("report_api_catalog"), HTTP_AUTHORIZATION="Bearer old").status_code, 403)
        self.assertEqual(self.report(**self.token("reports:read", owner=self.checker, raw="demoted")).status_code, 403)
        summary = self.token("reports:read")
        self.assertEqual(self.report(**summary).status_code, 200)
        self.assertEqual(self.rows(**summary).status_code, 403)
        self.assertIsNotNone(ExternalDocumentIntakeToken.objects.get(name="rp_test").last_used_at)
        self.assertEqual(self.client.post(reverse("report_api_report", args=["receive"]), **summary).status_code, 405)

    def test_bad_token_does_not_fall_back_to_session(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.report().status_code, 200)
        self.assertEqual(self.report(HTTP_AUTHORIZATION="Bearer wrong").status_code, 401)
        self.client.force_login(self.checker)
        self.assertEqual(self.report().status_code, 403)

    def test_report_matches_dashboard_and_hides_row_level_data(self):
        headers = self.token("reports:read")
        params = {"start_date": self.filters.start.isoformat(), "end_date": self.filters.end.isoformat()}
        body = self.report("receive", params, **headers).json()
        self.assertEqual(body["totals"], json.loads(json.dumps(build_report("receive", self.filters)["totals"])))
        for name in REPORTS:
            with self.subTest(report=name):
                body = self.report(name, params, **headers).json()
                self.assertNotIn("rows", body)
                self.assertNotIn("users", body)
        self.assertEqual(self.report("receive", {"start_date": "bad"}, **headers).status_code, 400)
        self.assertEqual(self.report("nope", **headers).status_code, 404)

    def test_dataset_cursor_reads_every_row_once(self):
        headers, cursor, seen, calls = self.token("reports:rows:read"), None, [], 0
        while True:
            body = self.rows(params={"limit": 4, **({"cursor": cursor} if cursor else {})}, **headers).json()
            seen += [row["folder_id"] for row in body["results"]]
            cursor, calls = body["next_cursor"], calls + 1
            if cursor is None:
                break
        self.assertEqual((calls, sorted(seen)), (3, sorted(Folder.objects.values_list("pk", flat=True))))

    def test_every_dataset_returns_only_listed_fields(self):
        headers = self.token("reports:rows:read")
        catalog = self.client.get(reverse("report_api_catalog"), **headers).json()
        for spec in catalog["datasets"]:
            with self.subTest(dataset=spec["name"]):
                response = self.rows(spec["name"], **headers)
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.json()["results"])
                self.assertEqual(list(response.json()["results"][0]), spec["fields"])
                self.assertNotContains(response, "cmd()")
                self.assertFalse({"customer_name", "note", "email"} & set(spec["fields"]))

    def test_dataset_limits_and_filters(self):
        headers = self.token("reports:rows:read")
        self.assertEqual(self.client.get(reverse("report_api_dataset", args=["folders"]), **headers).status_code, 400)
        for params in ({"start_date": "2024-01-01"}, {"limit": "0"}, {"limit": "1001"}, {"cursor": "-1"}, {"format": "xml"}):
            with self.subTest(params=params):
                self.assertEqual(self.rows(params=params, **headers).status_code, 400)
        self.assertEqual(self.rows("borrowings", {"region_id": 1}, **headers).status_code, 400)
        self.assertEqual(self.rows(params={"shop_code": 1002}, **headers).json()["total"], 4)

    def test_csv_neutralises_formulas(self):
        Folder.objects.filter(pk=self.folders[0].pk).update(folder_code="=1+1")
        response = self.rows(params={"format": "csv"}, **self.token("reports:rows:read"))
        lines = b"".join(response.streaming_content).decode("utf-8-sig").strip().splitlines()
        self.assertEqual(len(lines), 11)
        self.assertIn("'=1+1", lines[1])

    def test_token_creation_is_admin_only_and_limited_to_report_scopes(self):
        url = reverse("report_token_create")
        self.client.force_login(self.checker)
        self.assertEqual(self.client.post(url, {"name": "a", "scopes": ["reports:read"], "days": "90"}).status_code, 403)
        self.client.force_login(self.admin)
        self.client.post(url, {"name": "bad", "scopes": ["documents:write"], "days": "90"})
        self.client.post(url, {"name": "bi", "scopes": ["reports:read"], "days": "90"})
        self.assertEqual(list(ExternalDocumentIntakeToken.objects.values_list("name", "scopes")), [("bi", ["reports:read"])])
        self.assertContains(self.client.get(reverse("master_data_tokens")), "rp_")
