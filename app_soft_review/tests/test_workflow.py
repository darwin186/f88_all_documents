import io
from datetime import date, timedelta
from unittest.mock import patch

from django.contrib.auth.models import Group, Permission, User
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from openpyxl import Workbook, load_workbook

from app_documents.models import Manager, Region, Shop
from app_document_campaigns.models import Campaign, CampaignError, CampaignType
from app_soft_review.access import visible_contracts
from app_soft_review.models import AuditLog, BatchContract, BookEntry, ImportJob, Lane, Review, ReviewBatch, ReviewCriterion, ReviewGroup, ReviewOutcome, SoftContract
from app_soft_review.services.books import generate_book, unbooked_errors
from app_soft_review.services.catalog import snapshot_catalog
from app_soft_review.services.importing import HEADERS, normalize, run_import
from app_soft_review.services.sampling import choose_sample
from app_soft_review.services.workflow import (
    add_manual, assign_random, assign_reviewer, confirm_batch, pause_review, postcheck, preview_batch, reassign,
    release_contracts, save_review, set_batch_active, start_review,
)


class SamplingTests(SimpleTestCase):
    def test_one_per_shop_respects_priority_and_reproducibility(self):
        rows = [{"id": i, "shop_id": i, "asset_type": "motorbike"} for i in range(1, 6)]
        sample = choose_sample(rows, 2, 7, "seed", checked_shops=[1, 2, 3])
        self.assertEqual(sample["ids"], [4, 5])
        self.assertEqual(sample, choose_sample(list(reversed(rows)), 2, 7, "seed", [1, 2, 3]))

    def test_cars_always_taken_even_above_requested_size(self):
        rows = [{"id": i, "shop_id": 1, "asset_type": "car"} for i in range(5)]
        sample = choose_sample(rows, 2, 1, "s")
        self.assertEqual(sample["car_count"], 5)
        self.assertEqual(sample["motorbike_count"], 0)
        self.assertTrue(sample["warnings"])

    def test_proportional_caps_and_balancing_invariants(self):
        rows = [{"id": shop * 100 + i, "shop_id": shop, "asset_type": "motorbike"} for shop, count in enumerate([60, 30, 25, 20, 10, 5]) for i in range(count)]
        for size in range(7, 55):
            sample = choose_sample(rows, size, 7, "seed")
            self.assertEqual(len(sample["ids"]), min(size, sum(min(n, 7) for n in [60, 30, 25, 20, 10, 5])))
            self.assertEqual(len(sample["ids"]), len(set(sample["ids"])))
            self.assertTrue(all(1 <= n <= 7 for n in sample["quotas"].values()))


class WorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user("soft-admin", is_superuser=True)
        cls.checker = User.objects.create_user("soft-checker")
        cls.checker2 = User.objects.create_user("soft-checker2")
        cls.risk = User.objects.create_user("soft-risk")
        cls.stranger = User.objects.create_user("soft-stranger")
        for user, role in ((cls.checker, "checker"), (cls.checker2, "checker"), (cls.risk, "risk")):
            user.groups.add(Group.objects.get_or_create(name=role)[0])
        cls.region = Region.objects.create(region_code="SR", region_name="Soft review region")
        manager = Manager.objects.create(manager_code="SR", qlkv_code="A", qlkv_name="Area", qlv_code="R", qlv_name="Region")
        cls.shop = Shop.objects.create(shop_code=9988, shop_name="PGD Test", manager_id=manager, region_id=cls.region)
        cls.job = ImportJob.objects.create(filename="test.xlsx", checksum="abc", created_by=cls.admin, status="done")
        for lane in Lane.values:
            group = ReviewGroup.objects.create(code=lane, name=lane, lane=lane)
            ReviewCriterion.objects.create(code=f"{lane}-id", name="CCCD", group=group)
            ReviewOutcome.objects.create(lane=lane, code="1", label="Đã hợp lệ", is_error=False)
            ReviewOutcome.objects.create(lane=lane, code="4", label="Thiếu ảnh", is_error=True, supplement_by="shop", error_group="Ảnh")
        cls.contracts = [SoftContract.objects.create(loan_code=f"SOFT{i}", contract_code=f"CONTRACT{i}", customer_name="Test",
            business_date=date(2026, 10, 20), shop=cls.shop, asset_type="motorbike", customer_type="KHM", owner_type="CC",
            contract_type="paper", import_job=cls.job) for i in range(8)]

    def params(self):
        return {"name": "Đợt 1", "date_from": date(2026, 10, 1), "date_to": date(2026, 10, 31), "review_date": date(2026, 10, 21),
                "report_month": date(2026, 10, 1), "sample_size": 4, "motorbike_cap": 7, "seed": "abc"}

    def batch(self):
        params = self.params()
        return confirm_batch(self.admin, params, preview_batch(params))

    def review(self, batch=None, user=None):
        batch = batch or self.batch()
        assign_random(self.admin, batch.pk, Lane.OPERATIONS, [(user or self.checker).pk], 1, "s")
        return Review.objects.filter(member__batch=batch).get()

    def test_preview_does_not_create_rows_and_confirmation_checks_pool(self):
        params = self.params(); preview = preview_batch(params)
        self.assertFalse(ReviewBatch.objects.exists())
        self.contracts[0].asset_type = "car"; self.contracts[0].save()
        with self.assertRaises(ValidationError):
            confirm_batch(self.admin, params, preview)

    def test_membership_unique_and_catalog_frozen(self):
        batch = self.batch()
        old = batch.catalog_snapshot
        ReviewOutcome.objects.filter(code="4").update(label="Changed")
        batch.refresh_from_db()
        self.assertEqual(batch.catalog_snapshot, old)
        with self.assertRaises(ValidationError):
            add_manual(self.admin, batch.members.first().contract_id, batch.pk)

    def test_unconfirmed_or_missing_error_catalog_blocks_batch(self):
        ReviewOutcome.objects.filter(is_error=True).update(needs_confirmation=True)
        with self.assertRaises(ValidationError):
            self.batch()

    def test_random_assignment_balanced_and_lanes_independent(self):
        batch = self.batch()
        self.assertEqual(assign_random(self.admin, batch.pk, Lane.OPERATIONS, [self.checker.pk, self.checker2.pk], 4, "a"), 4)
        self.assertEqual(Review.objects.filter(assigned_to=self.checker).count(), 2)
        self.assertEqual(assign_random(self.admin, batch.pk, Lane.COMPLIANCE, [self.risk.pk], 4, "a"), 4)
        self.assertEqual(Review.objects.count(), 8)
        with self.assertRaises(ValidationError):
            assign_random(self.admin, batch.pk, Lane.COMPLIANCE, [self.checker.pk], 1, "a")

    def test_draft_pauses_timer_and_final_freezes_original_and_time(self):
        review = self.review()
        now = timezone.now()
        with patch("app_soft_review.services.workflow.timezone.now", return_value=now):
            start_review(self.checker, review.pk)
        with patch("app_soft_review.services.workflow.timezone.now", return_value=now + timedelta(seconds=20)):
            draft = save_review(self.checker, review.pk, 0, {"operations-id": "4"}, "draft", False)
        self.assertEqual(draft.elapsed_seconds, 20)
        self.assertIsNone(draft.running_since)
        self.assertIsNone(draft.first_completed_at)
        with patch("app_soft_review.services.workflow.timezone.now", return_value=now + timedelta(seconds=200)):
            start_review(self.checker, review.pk)
        with patch("app_soft_review.services.workflow.timezone.now", return_value=now + timedelta(seconds=210)):
            final = save_review(self.checker, review.pk, 1, {"operations-id": "4"}, "first", True)
        self.assertEqual(final.elapsed_seconds, 30)
        original = final.original_result
        edited = save_review(self.checker, review.pk, 2, {"operations-id": "1"}, "corrected", True)
        self.assertEqual(edited.original_result, original)
        self.assertEqual(edited.elapsed_seconds, 30)
        self.assertEqual(edited.revisions.count(), 3)

    def test_revision_conflict_does_not_overwrite_and_invalid_answers_rejected(self):
        review = self.review()
        save_review(self.checker, review.pk, 0, {"operations-id": "1"}, "", True)
        with self.assertRaises(ValidationError):
            save_review(self.checker, review.pk, 0, {"operations-id": "4"}, "stale", True)
        with self.assertRaises(ValidationError):
            save_review(self.checker, review.pk, 1, {"compliance-id": "1"}, "invalid lane", True)
        with self.assertRaises(ValidationError):
            save_review(self.checker, review.pk, 1, {}, "", True)

    def test_contract_and_review_scope_deny_unassigned_users(self):
        review = self.review()
        self.assertEqual(visible_contracts(self.checker).count(), 1)
        self.assertEqual(visible_contracts(self.stranger).count(), 0)
        with self.assertRaises(PermissionDenied):
            start_review(self.checker2, review.pk)
        with self.assertRaises(PermissionDenied):
            save_review(self.risk, review.pk, 0, {}, "", True)

    def test_reassignment_before_final_only_and_postcheck_after_final_only(self):
        review = self.review()
        with self.assertRaises(ValidationError):
            postcheck(self.admin, review.pk, [], "")
        reassign(self.admin, review.pk, self.checker2.pk)
        review.refresh_from_db()
        save_review(self.checker2, review.pk, review.revision, {"operations-id": "1"}, "", True)
        with self.assertRaises(ValidationError):
            reassign(self.admin, review.pk, self.checker.pk)
        check = postcheck(self.admin, review.pk, ["operations-id"], "Duyệt sai")
        self.assertEqual(check.incorrect_criteria, ["operations-id"])

    def test_weekly_book_is_idempotent_and_uses_existing_campaign_rows(self):
        review = self.review()
        save_review(self.checker, review.pk, 0, {"operations-id": "4"}, "", True)
        today = timezone.now().date(); week = today - timedelta(days=today.weekday())
        book = generate_book(self.admin, week)
        again = generate_book(self.admin, week)
        self.assertEqual(book.pk, again.pk)
        self.assertEqual(BookEntry.objects.count(), 1)
        self.assertEqual(CampaignError.objects.count(), 1)
        self.assertTrue(book.campaign.code.startswith("DEC-SC-"))
        self.assertEqual(book.campaign.status, Campaign.Status.READY)
        self.assertEqual(book.campaign.errors.get().document_id, None)

    def test_multiple_weekly_campaigns_in_month_and_monthly_uniqueness(self):
        kind = CampaignType.objects.create(code="weekly-test", code_prefix="TEST", name="Test")
        common = {"campaign_type": kind, "report_month": date(2026, 10, 1), "created_by": self.admin, "name": "Test"}
        Campaign.objects.create(**common, code="W1", period_key="2026-W40")
        Campaign.objects.create(**common, code="W2", period_key="2026-W41")
        Campaign.objects.create(**common, code="MONTH")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Campaign.objects.create(**common, code="DUPLICATE")

    def test_import_normalization_and_rejection_order(self):
        row = dict(zip(HEADERS, ["L", "C", "9988", "Name", "20/10/2026", " kdml ", "Mới", None, "CIMB", 0, "ĐKXM"]))
        result = normalize(row)
        self.assertEqual((result["customer_type"], result["contract_type"], result["owner_type"]), ("KHM", "electronic", "KCC"))
        with self.assertRaisesRegex(ValueError, "KDML"):
            normalize({**row, "is_tls": "Online", "customer_type": None})

    def test_import_duplicate_does_not_overwrite_and_rejections_download(self):
        workbook = Workbook(); sheet = workbook.active; sheet.append(HEADERS)
        for tls in ["KDML", "KDML", "Online"]:
            sheet.append(["NEW", "NEW-C", 9988, "Name", "20/10/2026", tls, "Mới", 0, "F88", 1, "ĐKXM"])
        stream = io.BytesIO(); workbook.save(stream)
        from app_soft_review.services.importing import create_import
        job = create_import(self.admin, SimpleUploadedFile("test.xlsx", stream.getvalue()))
        self.addCleanup(job.source_file.delete, save=False)
        run_import(job.pk); job.refresh_from_db()
        self.assertEqual((job.status, job.accepted, job.rejected), ("done", 1, 2))
        self.assertEqual(job.rejections.count(), 2)
        run_import(job.pk)
        self.assertEqual(SoftContract.objects.filter(loan_code="NEW").count(), 1)

    def test_workspace_pages_and_review_detail_render(self):
        review = self.review()
        self.client.force_login(self.admin)
        for name in ("contracts", "imports", "batches", "batch_create", "books", "catalog"):
            self.assertEqual(self.client.get(reverse(f"soft_review:{name}")).status_code, 200, name)
        for tab in ("overview", "review", "other", "history"):
            response = self.client.get(reverse("soft_review:contract_detail", args=[review.member.contract_id]), {"tab": tab})
            self.assertEqual(response.status_code, 200, tab)
            self.assertContains(response, "ui-workspace")
        self.assertEqual(self.client.get(reverse("soft_review:batch_detail", args=[review.member.batch_id])).status_code, 200)

    def test_export_all_matching_rows_not_page_and_formula_escaped(self):
        self.contracts[0].customer_name = '=HYPERLINK("https://example.org")'; self.contracts[0].save()
        self.client.force_login(self.admin)
        response = self.client.get(reverse("soft_review:contracts"), {"date_from": "", "date_to": "", "export": "xlsx"})
        rows = list(load_workbook(io.BytesIO(response.content)).active.values)
        self.assertEqual(len(rows), 9)
        self.assertTrue(rows[1][2].startswith("'="))

    def test_nonadmin_cannot_import_assign_or_view_unassigned_contract(self):
        review = self.review()
        self.client.force_login(self.checker2)
        self.assertEqual(self.client.get(reverse("soft_review:imports")).status_code, 403)
        self.assertEqual(self.client.get(reverse("soft_review:contract_detail", args=[review.member.contract_id])).status_code, 404)

    def test_get_start_is_not_allowed_and_csrf_is_required(self):
        review = self.review()
        self.client.force_login(self.checker)
        url = reverse("soft_review:review_start", args=[review.pk])
        self.assertEqual(self.client.get(url).status_code, 405)
        from django.test import Client
        csrf_client = Client(enforce_csrf_checks=True); csrf_client.force_login(self.checker)
        self.assertEqual(csrf_client.post(url).status_code, 403)

    def test_bulk_manual_add_is_atomic_on_already_member(self):
        batch = self.batch()
        assigned = batch.members.first().contract_id
        free = SoftContract.objects.filter(membership__isnull=True).first()
        self.client.force_login(self.admin)
        response = self.client.post(reverse("soft_review:manual_add_many"), {"batch": batch.pk, "contract_ids": [free.pk, assigned]})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(BatchContract.objects.filter(contract=free).exists())

    def test_weekly_new_errors_append_until_publication_then_block(self):
        batch = self.batch()
        assign_random(self.admin, batch.pk, Lane.OPERATIONS, [self.checker.pk], 4, "s")
        reviews = list(Review.objects.all())
        today = timezone.now().date(); week = today - timedelta(days=today.weekday())
        save_review(self.checker, reviews[0].pk, 0, {"operations-id": "4"}, "", True)
        book = generate_book(self.admin, week)
        save_review(self.checker, reviews[1].pk, 0, {"operations-id": "4"}, "", True)
        generate_book(self.admin, week)
        self.assertEqual(book.entries.count(), 2)
        book.campaign.status = Campaign.Status.ACTIVE; book.campaign.save()
        save_review(self.checker, reviews[2].pk, 0, {"operations-id": "4"}, "", True)
        with self.assertRaises(ValidationError):
            generate_book(self.admin, week)
        self.assertEqual(book.entries.count(), 2)

    def test_week_code_uses_iso_year_at_new_year_boundary(self):
        review = self.review()
        when = timezone.now().replace(year=2027, month=1, day=1)
        with patch("app_soft_review.services.workflow.timezone.now", return_value=when):
            save_review(self.checker, review.pk, 0, {"operations-id": "4"}, "", True)
        book = generate_book(self.admin, date(2026, 12, 28))
        self.assertEqual(book.campaign.code, "DEC-SC-2026W53")

    def test_catalog_checks_duplicate_label_and_missing_error_metadata(self):
        from app_soft_review.forms import OutcomeForm
        form = OutcomeForm({"lane": "operations", "code": "duplicate", "label": "THIẾU ẢNH", "is_error": True,
                            "active": True, "supplement_by": "shop", "error_group": "Ảnh", "order": 1})
        self.assertFalse(form.is_valid())
        incomplete = OutcomeForm({"lane": "operations", "code": "new", "label": "New error", "is_error": True, "active": True, "order": 1})
        self.assertFalse(incomplete.is_valid())

    def test_missing_suggestion_attributes_do_not_block_manual_review(self):
        from app_soft_review.services.catalog import suggested
        self.assertFalse(suggested({"conditions": {"package_name": "CIMB"}}, self.contracts[0]))
        self.assertFalse(suggested({"suggestion_enabled": False, "conditions": {}}, self.contracts[0]))

    def test_los_link_only_exposed_for_allowlisted_https_domain(self):
        contract = self.contracts[0]
        self.client.force_login(self.admin)
        contract.source_data = {"los_url": "javascript:alert(1)"}; contract.save()
        url = reverse("soft_review:contract_detail", args=[contract.pk])
        self.assertNotContains(self.client.get(url), 'href="javascript:')
        contract.source_data = {"los_url": "https://los.example.test/contracts/123"}; contract.save()
        with override_settings(SOFT_REVIEW_LOS_ALLOWED_HOSTS=["los.example.test"]):
            self.assertContains(self.client.get(url), 'href="https://los.example.test/contracts/123"')

    def test_preview_confirmation_through_http_uses_saved_parameters(self):
        self.client.force_login(self.admin)
        params = {key: value.isoformat() if isinstance(value, date) else value for key, value in self.params().items()}
        params["report_month"] = "2026-10"
        response = self.client.post(reverse("soft_review:batch_create"), {**params, "action": "preview"})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["preview_token"])
        self.assertFalse(ReviewBatch.objects.exists())
        response = self.client.post(reverse("soft_review:batch_create"), {
            "action": "confirm", "preview_token": response.context["preview_token"], "sample_size": 9999})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(ReviewBatch.objects.get().sample_size, 4)

    def test_draft_http_returns_paused_and_final_rejects_empty_answers(self):
        review = self.review()
        self.client.force_login(self.checker)
        url = reverse("soft_review:contract_detail", args=[review.member.contract_id]) + '?tab=review&lane=operations'
        response = self.client.post(url, {"action": "draft", "revision": 0, "note": ""})
        self.assertIn("paused=1", response.url)
        response = self.client.post(url, {"action": "final", "revision": 1, "note": ""})
        self.assertEqual(response.status_code, 200)
        review.refresh_from_db()
        self.assertIsNone(review.first_completed_at)

    def failed_review_in_book(self):
        """One failed review already in this week's unpublished book, plus a second criterion to use later."""
        ReviewCriterion.objects.create(code="operations-asset", name="Đăng ký xe", group=ReviewGroup.objects.get(code="operations"))
        ReviewOutcome.objects.create(lane="operations", code="5", label="Sai khay", is_error=True, supplement_by="shop", error_group="Ảnh")
        review = self.review()
        save_review(self.checker, review.pk, 0, {"operations-id": "4"}, "", True)
        today = timezone.now().date(); week = today - timedelta(days=today.weekday())
        return review, week, generate_book(self.admin, week)

    def test_unpublished_book_follows_corrected_result(self):
        review, week, book = self.failed_review_in_book()
        save_review(self.checker, review.pk, 1, {"operations-id": "5"}, "", True)
        self.assertEqual(book.campaign.errors.get().checking_issue, "5. Sai khay")
        save_review(self.checker, review.pk, 2, {"operations-id": "1"}, "", True)
        self.assertEqual(book.campaign.errors.get().status, CampaignError.Status.EXCLUDED)
        self.assertFalse(BookEntry.objects.exists())
        self.assertTrue(AuditLog.objects.filter(action="book.entry_removed", contract=review.member.contract).exists())
        # The same criterion fails again before publication: the row returns, without a duplicate.
        save_review(self.checker, review.pk, 3, {"operations-id": "4"}, "", True)
        generate_book(self.admin, week)
        error = book.campaign.errors.get()
        self.assertEqual((error.status, error.checking_issue), (CampaignError.Status.READY, "4. Thiếu ảnh"))
        self.assertEqual(BookEntry.objects.count(), 1)

    def test_generate_repairs_rows_that_became_stale_earlier(self):
        review, week, book = self.failed_review_in_book()
        Review.objects.filter(pk=review.pk).update(answers={"operations-id": "1"}, result="pass", error_count=0)
        generate_book(self.admin, week)
        self.assertFalse(book.entries.exists())
        self.assertEqual(book.campaign.errors.get().status, CampaignError.Status.EXCLUDED)

    def test_row_excluded_by_administrator_is_not_restored(self):
        review, week, book = self.failed_review_in_book()
        book.campaign.errors.update(status=CampaignError.Status.EXCLUDED)
        save_review(self.checker, review.pk, 1, {"operations-id": "5"}, "", True)
        generate_book(self.admin, week)
        self.assertEqual(book.campaign.errors.get().status, CampaignError.Status.EXCLUDED)

    def test_published_book_is_immutable_and_late_error_moves_to_next_week(self):
        review, week, book = self.failed_review_in_book()
        Campaign.objects.filter(pk=book.campaign_id).update(status=Campaign.Status.ACTIVE)
        save_review(self.checker, review.pk, 1, {"operations-id": "1", "operations-asset": "4"}, "", True)
        self.assertEqual(book.entries.get().criterion_code, "operations-id")
        self.assertEqual(book.campaign.errors.get().status, CampaignError.Status.READY)
        following = week + timedelta(days=7)
        self.assertEqual([item["week"] for item in unbooked_errors().values()], [following])
        with self.assertRaisesRegex(ValidationError, following.strftime("%d/%m/%Y")):
            generate_book(self.admin, week)
        late = generate_book(self.admin, following)
        self.assertEqual(late.entries.get().criterion_code, "operations-asset")
        self.assertEqual(unbooked_errors(), {})

    def test_late_error_uses_week_it_was_saved_and_skips_published_weeks(self):
        review, week, book = self.failed_review_in_book()
        Campaign.objects.filter(pk=book.campaign_id).update(status=Campaign.Status.ACTIVE)
        third = week + timedelta(days=21)
        with patch("app_soft_review.services.workflow.timezone.now", return_value=timezone.now() + timedelta(days=21)):
            save_review(self.checker, review.pk, 1, {"operations-id": "4", "operations-asset": "4"}, "", True)
        self.assertEqual([item["week"] for item in unbooked_errors().values()], [third])
        with self.assertRaises(ValidationError):
            generate_book(self.admin, week + timedelta(days=7))
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("soft_review:books")).context["waiting"], [(third, 1)])

    def test_postcheck_permission_keeps_own_open_assignments_visible(self):
        review = self.review()
        permission = Permission.objects.get(codename="add_postcheck")
        self.checker.user_permissions.add(permission); self.stranger.user_permissions.add(permission)
        self.assertEqual(visible_contracts(User.objects.get(pk=self.checker.pk)).get(), review.member.contract)
        self.assertFalse(visible_contracts(User.objects.get(pk=self.stranger.pk)).exists())
        save_review(self.checker, review.pk, 0, {"operations-id": "1"}, "", True)
        self.assertTrue(visible_contracts(User.objects.get(pk=self.stranger.pk)).exists())

    def test_pending_filter_keeps_contract_until_every_assigned_lane_is_done(self):
        review = self.review()
        other = Review.objects.create(member=review.member, lane=Lane.COMPLIANCE, assigned_to=self.risk)
        save_review(self.checker, review.pk, 0, {"operations-id": "1"}, "", True)
        def pending(user, **extra):
            self.client.force_login(user)
            page = self.client.get(reverse("soft_review:contracts"), {"date_from": "", "date_to": "", "result": "pending", **extra}).context["page"]
            return review.member.contract in page.object_list
        self.assertTrue(pending(self.risk))
        self.assertFalse(pending(self.checker))
        self.assertTrue(pending(self.admin))
        self.assertFalse(pending(self.admin, operations=self.checker.pk))
        save_review(self.risk, other.pk, 0, {"compliance-id": "1"}, "", True)
        self.assertFalse(pending(self.admin))

    def test_only_assignee_runs_timer_and_leaving_the_page_pauses_it(self):
        review = self.review(); now = timezone.now(); clock = "app_soft_review.services.workflow.timezone.now"
        self.assertIsNone(start_review(self.admin, review.pk).running_since)
        self.client.force_login(self.admin)
        url = reverse("soft_review:contract_detail", args=[review.member.contract_id]) + "?tab=review&lane=operations"
        self.assertNotContains(self.client.get(url), "data-start-url")
        self.client.force_login(self.checker)
        self.assertContains(self.client.get(url), "data-pause-url")
        with patch(clock, return_value=now):
            session = start_review(self.checker, review.pk).running_since.isoformat()
        with patch(clock, return_value=now + timedelta(seconds=30)):
            self.assertIsNotNone(pause_review(self.checker, review.pk, "older-page").running_since)
            self.assertIsNotNone(pause_review(self.admin, review.pk, session).running_since)
            response = self.client.post(reverse("soft_review:review_pause", args=[review.pk]), {"session": session})
        self.assertEqual(response.json(), {"elapsed_seconds": 30, "running": False})
        with patch(clock, return_value=now + timedelta(hours=16)):
            start_review(self.checker, review.pk)
        with patch(clock, return_value=now + timedelta(hours=16, seconds=20)):
            self.assertEqual(save_review(self.checker, review.pk, 0, {"operations-id": "1"}, "", True).elapsed_seconds, 50)
        with self.assertRaises(PermissionDenied):
            pause_review(self.checker2, review.pk, session)

    def test_whoever_saved_the_result_cannot_postcheck_it(self):
        review = self.review()
        save_review(self.admin, review.pk, 0, {"operations-id": "1"}, "", True)
        with self.assertRaises(ValidationError):
            postcheck(self.admin, review.pk, [], "")
        other = User.objects.create_user("soft-admin2", is_superuser=True)
        self.assertIsNotNone(postcheck(other, review.pk, [], "").pk)

    def detail(self, contract):
        return reverse("soft_review:contract_detail", args=[contract.pk])

    def outside(self, batch):
        return SoftContract.objects.exclude(membership__batch=batch).order_by("pk").first()

    def test_manual_add_can_choose_reviewers_and_is_atomic(self):
        batch = self.batch(); contract = self.outside(batch)
        with self.assertRaises(ValidationError):
            add_manual(self.admin, contract.pk, batch.pk, {"operations": self.risk.pk})
        self.assertFalse(BatchContract.objects.filter(contract=contract).exists())
        self.client.force_login(self.admin)
        self.client.post(self.detail(contract), {"action": "manual", "batch": batch.pk, "reviewer_operations": self.checker.pk, "reviewer_compliance": ""})
        self.assertEqual(list(Review.objects.filter(member__contract=contract).values_list("lane", "assigned_to")), [("operations", self.checker.pk)])
        self.client.post(self.detail(contract) + "?lane=compliance", {"action": "assign", "reviewer": self.risk.pk})
        self.assertEqual(Review.objects.get(member__contract=contract, lane="compliance").assigned_to, self.risk)
        with self.assertRaises(ValidationError):
            assign_reviewer(self.admin, contract.membership.pk, "compliance", self.risk.pk)
        with self.assertRaises(PermissionDenied):
            assign_reviewer(self.checker, contract.membership.pk, "compliance", self.risk.pk)

    def test_bad_manual_requests_show_an_error_instead_of_crashing(self):
        batch = self.batch(); contract = self.outside(batch)
        self.client.force_login(self.admin)
        for batch_id in ("", "x", "999999"):
            self.assertEqual(self.client.post(self.detail(contract), {"action": "manual", "batch": batch_id}).status_code, 200)
            self.assertLess(self.client.post(reverse("soft_review:manual_add_many"), {"batch": batch_id, "contract_ids": [contract.pk]}).status_code, 400)
        self.assertFalse(BatchContract.objects.filter(contract=contract).exists())

    def test_list_defaults_to_yesterday_and_reads_ranges_and_old_links(self):
        today = timezone.now().date()
        for index, days in enumerate((0, 1, 2)):
            SoftContract.objects.filter(pk=self.contracts[index].pk).update(business_date=today - timedelta(days=days))
        self.client.force_login(self.admin); url = reverse("soft_review:contracts")
        def ids(**params):
            return {item.pk for item in self.client.get(url, params).context["page"]}
        first, second, third = (item.pk for item in self.contracts[:3])
        yesterday, before = (today - timedelta(days=1)).isoformat(), (today - timedelta(days=2)).isoformat()
        self.assertEqual(ids(), {second})
        self.assertEqual(ids(dates=f"{before} to {yesterday}"), {second, third})
        self.assertEqual(ids(date_from=before, date_to=yesterday), {second, third})
        self.assertEqual(ids(date_from=yesterday), {first, second})
        self.assertEqual(len(ids(dates="")), 8)
        self.assertEqual(ids(dates="hôm qua"), set())
        self.assertEqual(ids(dates=f"{yesterday} to {before}"), set())

    def test_closed_batch_rejects_work_until_reopened(self):
        review = self.review(); batch = review.member.batch; now = timezone.now()
        clock = "app_soft_review.services.workflow.timezone.now"
        with patch(clock, return_value=now):
            start_review(self.checker, review.pk)
        with patch(clock, return_value=now + timedelta(seconds=12)):
            set_batch_active(self.admin, batch.pk, False)
        review.refresh_from_db()
        self.assertEqual((review.elapsed_seconds, review.running_since), (12, None))
        for work in (lambda: assign_random(self.admin, batch.pk, Lane.COMPLIANCE, [self.risk.pk], 1, "s"),
                     lambda: reassign(self.admin, review.pk, self.checker2.pk),
                     lambda: add_manual(self.admin, self.outside(batch).pk, batch.pk),
                     lambda: save_review(self.checker, review.pk, 0, {"operations-id": "1"}, "", True)):
            with self.assertRaises(ValidationError):
                work()
        with self.assertRaises(PermissionDenied):
            set_batch_active(self.checker, batch.pk, True)
        self.client.force_login(self.admin); url = reverse("soft_review:batch_detail", args=[batch.pk])
        self.assertContains(self.client.get(url), "Mở lại đợt")
        self.client.post(url, {"action": "reopen"})
        self.assertEqual(save_review(self.checker, review.pk, 0, {"operations-id": "1"}, "", True).result, "pass")

    def test_release_keeps_every_contract_somebody_has_worked_on(self):
        batch = self.batch()
        assign_random(self.admin, batch.pk, Lane.OPERATIONS, [self.checker.pk], 4, "s")
        draft, final = Review.objects.order_by("pk")[:2]
        save_review(self.checker, draft.pk, 0, {}, "đang xem", False)
        save_review(self.checker, final.pk, 0, {"operations-id": "1"}, "", True)
        with self.assertRaises(ValidationError):
            release_contracts(self.admin, batch.pk, draft.member.contract_id)
        with self.assertRaises(PermissionDenied):
            release_contracts(self.checker, batch.pk)
        self.client.force_login(self.admin); url = reverse("soft_review:batch_detail", args=[batch.pk])
        self.assertContains(self.client.get(url), "Gỡ 2 HĐ chưa duyệt")
        self.client.post(url, {"action": "release"})
        self.assertEqual(set(batch.members.values_list("contract_id", flat=True)), {draft.member.contract_id, final.member.contract_id})
        self.assertEqual(AuditLog.objects.filter(action="batch.contract_removed").count(), 2)
        freed = SoftContract.objects.filter(membership__isnull=True).first()
        self.assertEqual(add_manual(self.admin, freed.pk, batch.pk).contract, freed)
        self.client.post(self.detail(freed), {"action": "remove"})
        self.assertFalse(BatchContract.objects.filter(contract=freed).exists())

    def test_forms_use_kit_dates_and_week_choices(self):
        self.client.force_login(self.admin)
        for url in (reverse("soft_review:contracts"), reverse("soft_review:batch_create"), reverse("soft_review:books")):
            html = self.client.get(url).content.decode()
            self.assertNotIn("<input type=\"month\"", html)
        page = self.client.get(reverse("soft_review:batch_create"))
        self.assertContains(page, "data-ui-date", count=3)
        self.assertContains(page, 'data-link-min="id_date_from"')
        failed = self.review()
        save_review(self.checker, failed.pk, 0, {"operations-id": "4"}, "", True)
        self.assertContains(self.client.get(reverse("soft_review:books")), "1 lỗi chờ")
