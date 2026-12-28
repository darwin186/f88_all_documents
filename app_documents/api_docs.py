"""Mục APIs của Master Data: hiển thị tài liệu API lưu trong thư mục docs/.

Mỗi API chỉ có một tài liệu là file Markdown trong docs/. Thêm API mới thì viết file rồi khai báo ở DOCS;
test_api_docs.py báo lỗi nếu có đường dẫn API chưa được nhắc tới trong tài liệu nào.
"""
import re
from collections import namedtuple

from django.conf import settings
from django.http import FileResponse, Http404
from django.shortcuts import render
from django.urls import reverse
from django.utils.html import escape
from django.utils.safestring import mark_safe
from django.utils.text import slugify
from django.views.decorators.http import require_GET

from .master_data import admin_only
from .utils import get_user_context

Doc = namedtuple("Doc", "slug title filename path auth summary")
DOCS = [
    Doc("master-data", "Danh mục PGD", "master-data-api.md", "/api/master-data/v1/", "Token", "Đọc và cập nhật PGD, trưởng PGD, quản lý"),
    Doc("intake", "Intake chứng từ", "document-intake-api.md", "/api/integrations/v1/", "Token", "Prefect đẩy chứng từ và orgchart theo lô"),
    Doc("soft-review", "Hợp đồng bản mềm", "soft-review-api.md", "/api/soft-review/v1/", "Token", "Đẩy hợp đồng vào Kiểm chứng từ bản mềm"),
    Doc("reports", "Báo cáo chứng từ", "report-api.md", "/api/reports/v1/", "Token", "Số liệu báo cáo và dữ liệu từng dòng, chỉ đọc"),
    Doc("bi-tables", "Kéo bảng về BI", "bi-table-sync.md", "/api/reports/v1/tables/", "Token", "Đồng bộ bảng sang database BI"),
    Doc("gddb", "Giao dịch bảo đảm", "gddb-intake-api.md", "/api/gddb/intake/", "Token GDĐB", "Đẩy hồ sơ giao dịch bảo đảm"),
    Doc("borrow-requests", "Yêu cầu mượn", "borrow-request-api.md", "/api/borrow-requests/", "API key", "Hệ thống khác tạo yêu cầu mượn chứng từ"),
    Doc("gapo", "Webhook Gapo", "gapo-webhook-relay.md", "/integrations/gapo/", "Token riêng", "Nhận sự kiện Gapo và chuyển cho Project Ops"),
    Doc("internal", "Nội bộ giao diện", "internal-api.md", "/api/…", "Đăng nhập", "Các API do màn hình gọi, không dành cho tích hợp"),
]
BY_SLUG = {doc.slug: doc for doc in DOCS}

INLINE = re.compile(r"`([^`]+)`|\*\*(.+?)\*\*|\[([^\]]+)\]\(([^)\s]+)\)")
LIST_ITEM = re.compile(r"(?:[-*]|\d+\.) +")


def source(doc):
    return settings.BASE_DIR / "docs" / doc.filename


def _link(label, target):
    doc = next((item for item in DOCS if item.filename == target.split("#")[0]), None)
    if doc:
        target = reverse("master_data_api_doc", args=[doc.slug])
    elif not re.match(r"https?://|/(?!/)", target):
        return _inline(label)  # Tài liệu kỹ thuật khác trong docs/ không có trên web.
    return f'<a href="{escape(target)}">{_inline(label)}</a>'


def _inline(text):
    parts, end = [], 0
    for match in INLINE.finditer(text):
        parts.append(escape(text[end:match.start()]))
        code, bold, label, target = match.groups()
        parts.append(f"<code>{escape(code)}</code>" if code else f"<strong>{_inline(bold)}</strong>" if bold else _link(label, target))
        end = match.end()
    return "".join(parts) + escape(text[end:])


def _cells(line):
    return [cell.strip().replace("\\|", "|") for cell in re.split(r"(?<!\\)\|", line.strip().strip("|"))]


def _table(lines):
    head = "".join(f'<th scope="col">{_inline(cell)}</th>' for cell in _cells(lines[0]))
    rows = "".join("<tr>" + "".join(f"<td>{_inline(cell)}</td>" for cell in _cells(line)) + "</tr>" for line in lines[2:])
    return f'<div class="ui-table-scroll"><table class="ui-table"><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table></div>'


def render_markdown(text):
    """Phần Markdown mà docs/ dùng: tiêu đề, đoạn, danh sách một cấp, bảng, khối mã. Mọi nội dung đều được escape.

    Trả về (HTML, mục lục các tiêu đề cấp 2).
    """
    lines, html, toc, index = text.replace("\r\n", "\n").split("\n"), [], [], 0

    def starts_block(line):
        return not line.strip() or line.startswith(("```", "|")) or re.match(r"#{1,4} ", line) or LIST_ITEM.match(line)

    while index < len(lines):
        line = lines[index]
        heading = re.match(r"(#{1,4}) +(.+)", line)
        if not line.strip():
            index += 1
        elif line.startswith("```"):
            end = next((n for n in range(index + 1, len(lines)) if lines[n].startswith("```")), len(lines))
            html.append(f'<pre class="ui-code-block" tabindex="0">{escape(chr(10).join(lines[index + 1:end]))}</pre>')
            index = end + 1
        elif heading:
            level, title = len(heading[1]), heading[2].strip()
            if level > 1:  # Trang đã có tiêu đề riêng.
                anchor = f"{slugify(title.replace('đ', 'd').replace('Đ', 'D')) or 'muc'}-{len(html)}"
                html.append(f'<h{level} id="{anchor}">{_inline(title)}</h{level}>')
                if level == 2:
                    toc.append((anchor, title.replace("`", "")))
            index += 1
        elif line.startswith("|"):
            end = next((n for n in range(index, len(lines)) if not lines[n].startswith("|")), len(lines))
            html.append(_table(lines[index:end]))
            index = end
        elif LIST_ITEM.match(line):
            tag, items = "ol" if line[0].isdigit() else "ul", []
            while index < len(lines) and lines[index].strip():
                current = lines[index]
                if LIST_ITEM.match(current):
                    if (tag == "ol") != current[0].isdigit():
                        break
                    items.append(LIST_ITEM.sub("", current, count=1))
                elif current.startswith(" "):
                    items[-1] += " " + current.strip()
                else:
                    break
                index += 1
            html.append(f"<{tag}>" + "".join(f"<li>{_inline(item)}</li>" for item in items) + f"</{tag}>")
        else:
            end = index + 1
            while end < len(lines) and not starts_block(lines[end]):
                end += 1
            html.append(f"<p>{_inline(' '.join(part.strip() for part in lines[index:end]))}</p>")
            index = end
    return mark_safe("\n".join(html)), toc


@admin_only
@require_GET
def index(request):
    return render(request, "app_documents/master_data_api_index.html", {**get_user_context(request.user), "docs": DOCS})


@admin_only
@require_GET
def detail(request, slug):
    doc = BY_SLUG.get(slug)
    if not doc:
        raise Http404("Không có tài liệu này.")
    if request.GET.get("download"):
        return FileResponse(open(source(doc), "rb"), as_attachment=True, filename=doc.filename, content_type="text/markdown; charset=utf-8")
    body, toc = render_markdown(source(doc).read_text(encoding="utf-8"))
    return render(request, "app_documents/master_data_api_doc.html", {**get_user_context(request.user), "doc": doc, "body": body, "toc": toc})
