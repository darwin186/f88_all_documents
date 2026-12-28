import re

from django.contrib.auth.models import Group, User
from django.test import SimpleTestCase, TestCase
from django.urls import URLPattern, get_resolver, reverse

from app_documents.api_docs import DOCS, render_markdown, source
from app_documents.models import Region, UserProfile


def api_paths():
    """Every URL under /api/ or the Gapo webhooks, written the way the documents write it: {name}."""
    def walk(patterns, prefix=""):
        for item in patterns:
            route = prefix + str(item.pattern)
            if isinstance(item, URLPattern):
                yield "/" + re.sub(r"<(?:\w+:)?(\w+)>", r"{\1}", route)
            else:
                yield from walk(item.url_patterns, route)
    return [path for path in walk(get_resolver().url_patterns)
            if re.search(r"(^|/)api/", path) and not path.startswith(("/admin/", "/kiem-ban-mem/", "/master-data/"))
            or "gapo/" in path and ("webhook" in path or path.startswith("/integrations/"))]


class ApiDocsCoverageTests(SimpleTestCase):
    def test_every_api_url_is_documented(self):
        text = "\n".join(source(doc).read_text(encoding="utf-8") for doc in DOCS)
        paths = api_paths()
        self.assertGreater(len(paths), 40)
        self.assertEqual([path for path in paths if not re.search(rf"`(?:[A-Z]+ )?{re.escape(path)}`", text)], [])

    def test_documents_name_only_existing_api_urls(self):
        known = set(api_paths())
        for doc in DOCS:
            for path in re.findall(r"^\| (?:GET|POST|PATCH) \| `(/[^`]+)`", source(doc).read_text(encoding="utf-8"), re.M):
                if "/master-data/jobs/" not in path:
                    self.assertIn(path, known | {"/api/soft-review/v1/"}, doc.filename)

    def test_markdown_is_converted_and_escaped(self):
        html, toc = render_markdown("# Bỏ\n\n## Đầu `x`\n\nMột <b>\nhai **đậm `a|b`** [t](report-api.md) [k](kpi-reports.md) [x](javascript:alert)\n\n"
                                    "- một\n  tiếp\n- hai\n\n1. a\n2. b\n\n| A | B |\n|---|---|\n| `<i>` | c |\n\n```bash\n# <not> **bold**\n```\n")
        self.assertEqual([title for _anchor, title in toc], ["Đầu x"])
        for part in ("<p>Một &lt;b&gt; hai <strong>đậm <code>a|b</code></strong>", reverse("master_data_api_doc", args=["reports"]),
                     "<ul><li>một tiếp</li><li>hai</li></ul>", "<ol><li>a</li><li>b</li></ol>", "<td><code>&lt;i&gt;</code></td><td>c</td>",
                     "# &lt;not&gt; **bold**</pre>"):
            self.assertIn(part, html)
        self.assertNotIn("javascript", html)
        self.assertNotIn("kpi-reports", html)


class ApiDocsPageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        region = Region.objects.create(region_code="R-DOCS", region_name="Toàn quốc")
        cls.admin = User.objects.create_user("docs_admin")
        cls.admin.groups.add(Group.objects.get_or_create(name="admin")[0])
        cls.checker = User.objects.create_user("docs_checker")
        cls.checker.groups.add(Group.objects.get_or_create(name="checker")[0])
        for user in (cls.admin, cls.checker):
            UserProfile.objects.create(user=user, department="Vận hành", region=region)

    def test_admin_reads_and_downloads_every_document(self):
        self.client.force_login(self.admin)
        index = self.client.get(reverse("master_data_api_docs"))
        for doc in DOCS:
            url = reverse("master_data_api_doc", args=[doc.slug])
            self.assertContains(index, url)
            response = self.client.get(url)
            self.assertContains(response, doc.title)
            prose = re.sub(r"<(pre|code)\b.*?</\1>", "", response.context["body"], flags=re.S)
            self.assertNotRegex(prose, r"\*\*|`|\]\(|\|---", doc.filename)
            self.assertEqual(b"".join(self.client.get(url, {"download": 1}).streaming_content), source(doc).read_bytes())
        self.assertEqual(self.client.get(reverse("master_data_api_doc", args=["khac"])).status_code, 404)

    def test_old_entry_points_lead_to_the_shared_pages(self):
        self.client.force_login(self.admin)
        self.assertRedirects(self.client.get(reverse("document_intake_documentation")), reverse("master_data_api_doc", args=["intake"]))
        self.assertRedirects(self.client.get(reverse("gddb_registration_v2"), {"tab": "api_docs"}), reverse("master_data_api_doc", args=["gddb"]))

    def test_only_admin_can_read(self):
        for url in (reverse("master_data_api_docs"), reverse("master_data_api_doc", args=["gddb"])):
            self.assertEqual(self.client.get(url).status_code, 401)
        self.client.force_login(self.checker)
        self.assertEqual(self.client.get(reverse("master_data_api_doc", args=["gddb"])).status_code, 403)
