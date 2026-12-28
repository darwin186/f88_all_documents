from django import template

from app_documents.api_docs import DOCS

register = template.Library()


@register.simple_tag
def api_docs_menu():
    """Danh sách tài liệu cho menu APIs của Master Data."""
    return DOCS
