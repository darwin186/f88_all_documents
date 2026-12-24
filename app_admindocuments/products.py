"""Mã sản phẩm PTSP: chuẩn hoá, kiểm tra trùng và cấp số văn bản.

Mã chuẩn có dạng ``<nhóm>.<2 chữ số>`` với nhóm trong PRODUCT_CODE_GROUPS,
ví dụ ``QD.SP.01``. Các cách viết khác (``qđ.sp.1``, ``QD-SP-01``, ``QĐ/SP.01``)
được đưa về mã chuẩn; mã ngoài các nhóm này (``QĐ-PTSP-01``) bị từ chối.
"""

import difflib
import re
import unicodedata

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

PRODUCT_CODE_GROUPS = ("QD.SP", "QD.CP", "CT.SP")
PRODUCT_CODE_EXAMPLES = ", ".join(f"{group}.01" for group in PRODUCT_CODE_GROUPS)
_CODE_RE = re.compile(r"^(?P<group>[A-Z]+\.[A-Z]+)\.(?P<num>\d{1,3})$")
SIMILAR_NAME_RATIO = 0.82


def _fold(raw):
    text = unicodedata.normalize("NFC", str(raw or "")).upper().replace("Đ", "D")
    return text.strip()


def code_key(raw):
    """Khoá so sánh cho mọi cách viết mã: Đ→D, khoảng trắng và dấu phân cách → '.'."""
    text = re.sub(r"[-_/\\.\s]+", ".", _fold(raw))
    return text.strip(".")


def normalize_product_code(raw):
    """Mã chuẩn (``QD.SP.01``) hoặc None nếu không khớp nhóm mã chuẩn."""
    match = _CODE_RE.match(code_key(raw))
    if not match or match.group("group") not in PRODUCT_CODE_GROUPS:
        return None
    return f"{match.group('group')}.{int(match.group('num')):02d}"


def name_key(raw):
    """Tên sản phẩm bỏ dấu, chữ thường, gộp khoảng trắng: dùng để cảnh báo trùng tên."""
    text = unicodedata.normalize("NFD", str(raw or "")).replace("đ", "d").replace("Đ", "D")
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")
    text = re.sub(r"[^a-z0-9]+", " ", text.lower())
    return " ".join(text.split())


def similar_products(name, exclude_id=None, limit=3, candidates=None):
    """Sản phẩm có tên trùng hoặc gần giống ``name``.

    ``candidates``: danh sách sản phẩm đã tải sẵn (khi kiểm tra nhiều tên một lúc).
    """
    from .models import AdmProduct

    key = name_key(name)
    if len(key) < 3:
        return []
    if candidates is None:
        candidates = AdmProduct.objects.filter(deleted_at=None).exclude(pk=exclude_id).only("id", "code", "name", "name_key")
    scored = []
    for product in candidates:
        other = product.name_key
        if not other:
            continue
        ratio = difflib.SequenceMatcher(None, key, other).ratio()
        if key == other or ratio >= SIMILAR_NAME_RATIO:
            scored.append((ratio if key != other else 2, product))
    scored.sort(key=lambda item: -item[0])
    return [product for _ratio, product in scored[:limit]]


def check_code(raw, exclude_id=None):
    """Kết quả kiểm tra một mã người dùng gõ.

    status: empty | ok | duplicate | invalid
    """
    from .models import AdmProduct

    raw = (raw or "").strip()
    if not raw:
        return {"status": "empty"}
    canonical = normalize_product_code(raw)
    if canonical:
        clash = AdmProduct.objects.filter(code=canonical).exclude(pk=exclude_id).first()
        if clash:
            return {"status": "duplicate", "code": canonical, "product": _product_json(clash)}
        return {"status": "ok", "code": canonical, "changed": canonical != raw}
    return {"status": "invalid"}


def _product_json(product):
    return {"id": product.pk, "code": product.code, "name": product.name, "is_active": product.is_active,
            "is_deleted": bool(product.deleted_at)}


def next_sequence(kind, product=None, parent=None):
    """Số thứ tự kế tiếp cho phụ lục / điều chỉnh."""
    from .models import AdmProductDocument as Doc

    if kind in (Doc.KIND_APPENDIX, Doc.KIND_AMEND):
        if not product:
            return None
        current = Doc.objects.filter(product=product, kind=kind, deleted_at=None).aggregate(m=Max("sequence"))["m"]
    elif kind == Doc.KIND_AMEND_APPENDIX:
        if not parent:
            return None
        current = Doc.objects.filter(parent=parent, kind=kind, deleted_at=None).aggregate(m=Max("sequence"))["m"]
    else:
        return None
    return (current or 0) + 1


def build_number(kind, sequence, product=None, parent=None):
    """Số hiệu theo quy ước PTSP: PL01/QD.SP.01, DC01/QD.SP.01, DC01/PL01/QD.SP.01."""
    from .models import AdmProductDocument as Doc

    if not sequence:
        return ""
    if kind == Doc.KIND_APPENDIX and product:
        return f"PL{sequence:02d}/{product.code}"
    if kind == Doc.KIND_AMEND and product:
        return f"DC{sequence:02d}/{product.code}"
    if kind == Doc.KIND_AMEND_APPENDIX and parent:
        return f"DC{sequence:02d}/{parent.number}"
    return ""


def allowed_parent_kinds(kind):
    from .models import AdmProductDocument as Doc

    return {
        Doc.KIND_APPENDIX: {Doc.KIND_NEW, Doc.KIND_REISSUE},
        Doc.KIND_AMEND: {Doc.KIND_NEW, Doc.KIND_REISSUE},
        Doc.KIND_AMEND_APPENDIX: {Doc.KIND_APPENDIX},
        Doc.KIND_REISSUE: {Doc.KIND_NEW, Doc.KIND_REISSUE},
        Doc.KIND_NEW: set(),
    }[kind]


def origin_titles(doc):
    """Tên các văn bản cấp trên, từ quy định gốc tới văn bản cha trực tiếp."""
    out, parent = [], doc.parent
    while parent:
        out.insert(0, parent.title)
        parent = None if parent.is_root else parent.parent
    return out


def branch_ids(doc):
    """``doc`` cùng mọi phụ lục / điều chỉnh bên dưới (không gồm bản ban hành lần 2)."""
    from .models import AdmProductDocument as Doc

    ids, level = [doc.pk], [doc.pk]
    while level:
        level = list(
            Doc.objects.filter(parent_id__in=level).exclude(kind__in=[Doc.KIND_NEW, Doc.KIND_REISSUE])
            .values_list("pk", flat=True)
        )
        ids += level
    return ids


def delete_targets(item):
    """Các văn bản sẽ bị xóa cùng ``item`` (sản phẩm hoặc văn bản), không tính chính nó.

    Quy định còn áp dụng cho sản phẩm khác thì ở lại khi xóa sản phẩm.
    """
    from .models import AdmProduct, AdmProductDocument as Doc

    if isinstance(item, AdmProduct):
        ids = []
        roots = item.documents.filter(kind__in=[Doc.KIND_NEW, Doc.KIND_REISSUE], deleted_at=None)
        for root in roots:
            if not root.extra_products.filter(deleted_at=None).exclude(pk=item.pk).exists():
                ids += branch_ids(root)
    else:
        ids = branch_ids(item)[1:]
    return Doc.objects.filter(pk__in=ids, deleted_at=None)


def soft_delete(item, user, reason, note=""):
    """Xóa mềm ``item`` và các văn bản bên dưới; cả đợt dùng chung một ``deleted_at``."""
    with transaction.atomic():
        now = timezone.now()
        count = delete_targets(item).update(
            deleted_at=now, deleted_by=user, delete_reason=item.REASON_CASCADE, delete_note="",
        )
        type(item).objects.filter(pk=item.pk).update(
            deleted_at=now, deleted_by=user, delete_reason=reason, delete_note=note,
        )
    return count


def restore(item):
    """Khôi phục ``item`` cùng đợt xóa. Trả về số hiệu bị trùng (không khôi phục gì) hoặc ''."""
    from .models import AdmProduct, AdmProductDocument as Doc

    batch = Doc.objects.filter(deleted_at=item.deleted_at)
    if isinstance(item, AdmProduct):
        batch = batch.filter(product=item, delete_reason=item.REASON_CASCADE)
    else:
        batch = batch.filter(pk__in=branch_ids(item))
    clear = {"deleted_at": None, "deleted_by": None, "delete_reason": "", "delete_note": ""}
    with transaction.atomic():
        numbers = list(batch.values_list("number", flat=True))
        clash = Doc.objects.filter(number__in=numbers, deleted_at=None).values_list("number", flat=True).first()
        if clash:
            return clash
        batch.update(**clear)
        type(item).objects.filter(pk=item.pk).update(**clear)
    return ""


def document_rows():
    """Mỗi quy định gốc một dòng, kèm sản phẩm áp dụng và các phụ lục / điều chỉnh của nó.

    Bản "ban hành lần 2" là dòng riêng, không nằm trong quy định cũ mà nó thay thế.
    """
    from .models import AdmProductDocument as Doc

    docs = list(
        Doc.objects.select_related("product", "parent__parent", "administrative_document", "deleted_by")
        .prefetch_related("extra_products")
        .order_by("created_at", "id")
    )
    children, replaced = {}, {}
    for doc in docs:
        doc.origins = origin_titles(doc)
        if not doc.is_root:
            children.setdefault(doc.parent_id, []).append(doc)
        elif doc.parent_id and not doc.deleted_at:
            replaced[doc.parent_id] = doc

    def walk(parent_id, depth):
        for child in children.get(parent_id, []):
            yield child, depth
            yield from walk(child.pk, depth + 1)

    rows = []
    for doc in sorted(reversed(docs), key=lambda d: bool(d.deleted_at)):
        if not doc.is_root:
            continue
        kids = list(walk(doc.pk, 0))
        text = []
        for item in [doc, *(kid for kid, _depth in kids)]:
            text += [item.number, item.title]
            if item.administrative_document:
                text.append(item.administrative_document.title)
            text += [f"{p.code} {p.name}" for p in item.extra_products.all()]
        text.append(f"{doc.product.code} {doc.product.name}")
        rows.append({
            "doc": doc,
            "products": [doc.product, *doc.extra_products.all()],
            "children": kids,
            "child_count": sum(1 for kid, _depth in kids if not kid.deleted_at),
            "replaced_by": replaced.get(doc.pk),
            "search": " ".join(text).lower(),
        })
    return rows


def document_tree(product):
    """Danh sách phẳng (doc, depth) theo thứ tự cây cho trang chi tiết sản phẩm."""
    from .models import AdmProductDocument as Doc

    docs = list(
        Doc.objects.filter(product=product)
        .select_related("product", "parent__parent", "administrative_document", "deleted_by")
        .prefetch_related("extra_products")
        .order_by("created_at", "id")
    )
    shared = list(
        product.shared_documents.filter(deleted_at=None).select_related("product", "parent__parent", "administrative_document").order_by("created_at", "id")
    )
    for doc in docs + shared:
        doc.origins = origin_titles(doc)
    children = {}
    for doc in docs:
        children.setdefault(doc.parent_id, []).append(doc)
    ids = {doc.pk for doc in docs}
    out = []

    def walk(doc, depth):
        out.append((doc, depth))
        for child in children.get(doc.pk, []):
            walk(child, depth + 1)

    for doc in docs:
        if doc.parent_id is None or doc.parent_id not in ids:
            walk(doc, 0)
    return out, shared
