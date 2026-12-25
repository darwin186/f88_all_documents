"""Số liệu Chỉ tiêu chứng từ: nguồn duy nhất cho cả trang dashboard và API báo cáo.

Mỗi hàm `*_report` nhận `ReportFilters`, trả dict thuần (JSON được), chỉ đọc dữ liệu.
Định nghĩa công thức: docs/kpi-reports.md. Đổi công thức ở đây thì sửa file đó cùng commit.
"""
import calendar
from dataclasses import dataclass
from datetime import date, timedelta

from django.db.models import Count, F, Q, Sum
from django.db.models.functions import TruncMonth
from django.utils import timezone

from .models import (
    BorrowingDocument, BorrowRequest, BorrowRequestStatus, DocumentKpiSetting, DocumentsDetail,
    Folder, FolderIssue, UserPresenceDaily, UserPresenceHourly,
)

DEFAULT_DAYS = 30
TREND_MONTHS = 12
KPI_DEFAULTS = [
    {"code": "on_time_rate", "name": "KPI nhận đúng hạn", "target_rate": 90.0},
    {"code": "late_rate", "name": "KPI nhận trễ hạn", "target_rate": 90.0},
    {"code": "not_received_rate", "name": "KPI chưa nhận", "target_rate": 90.0},
]
UNKNOWN_REGION, UNKNOWN_AREA, UNKNOWN = "Chưa phân vùng", "Chưa phân khu vực", "Không xác định"


# ---------------------------------------------------------------- Bộ lọc

@dataclass(frozen=True)
class ReportFilters:
    start: date
    end: date
    folder_type_id: int | None = None
    region_id: int | None = None

    @property
    def previous(self):
        """Kỳ so sánh: tháng trước nếu đang lọc trọn một tháng, còn lại là khoảng liền trước cùng số ngày."""
        last_day = calendar.monthrange(self.start.year, self.start.month)[1]
        before = self.start - timedelta(days=1)
        if self.start.day == 1 and self.end == self.start.replace(day=last_day):
            start = before.replace(day=1)
        else:
            start = before - (self.end - self.start)
        return ReportFilters(start, before, self.folder_type_id, self.region_id)

    @property
    def trend(self):
        """12 tháng tính đến tháng của ngày cuối kỳ, không vượt quá ngày cuối kỳ."""
        year, month = self.end.year, self.end.month - (TREND_MONTHS - 1)
        if month < 1:
            year, month = year - 1, month + 12
        return ReportFilters(date(year, month, 1), self.end, self.folder_type_id, self.region_id)

    def as_dict(self):
        previous = self.previous
        return {
            "start_date": self.start.isoformat(), "end_date": self.end.isoformat(),
            "folder_type_id": self.folder_type_id, "region_id": self.region_id,
            "previous_start_date": previous.start.isoformat(), "previous_end_date": previous.end.isoformat(),
        }


def parse_filters(params, strict=False):
    """Đọc start_date/end_date/month/folder_type_id/region_id.

    strict=True (API): giá trị sai thì ValueError. strict=False (trang): bỏ qua giá trị sai.
    """
    today = timezone.now().date()

    def fail(message):
        if strict:
            raise ValueError(message)

    def read_date(key):
        raw = (params.get(key) or "").strip()
        if raw:
            try:
                return date.fromisoformat(raw)
            except ValueError:
                fail(f"{key}: dùng định dạng YYYY-MM-DD.")
        return None

    def read_id(key):
        raw = (params.get(key) or "").strip()
        if raw and not (raw.isascii() and raw.isdigit() and len(raw) < 10):
            fail(f"{key}: phải là số nguyên.")
            return None
        return int(raw) if raw else None

    start, end = read_date("start_date"), read_date("end_date")
    month = (params.get("month") or "").strip()
    if month:
        try:
            first = date.fromisoformat(f"{month}-01")
            start, end = first, first.replace(day=calendar.monthrange(first.year, first.month)[1])
        except ValueError:
            fail("month: dùng định dạng YYYY-MM.")
    end = end or (max(today, start) if start else today)
    start = start or end - timedelta(days=DEFAULT_DAYS)
    if start > end:
        fail("start_date phải nhỏ hơn hoặc bằng end_date.")
        start, end = end, start
    if start.year < 2000 or end.year > 2100:
        fail("Khoảng ngày nằm ngoài phạm vi 2000–2100.")
        start, end = today - timedelta(days=DEFAULT_DAYS), today
    return ReportFilters(start, end, read_id("folder_type_id"), read_id("region_id"))


# ---------------------------------------------------------------- Tiện ích

def rate(part, whole):
    """Phần trăm 2 chữ số; None khi mẫu số bằng 0 (khác với 0%)."""
    return round(part * 100 / whole, 2) if whole else None


def month_keys(filters):
    year, month, keys = filters.start.year, filters.start.month, []
    while (year, month) <= (filters.end.year, filters.end.month):
        keys.append(f"{year}-{month:02d}")
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return keys


def monthly(queryset, date_field, filters, counts):
    """Đếm theo tháng, tháng không có dữ liệu trả 0 để trục thời gian liền mạch."""
    found = {
        row["bucket"].strftime("%Y-%m"): row
        for row in queryset.annotate(bucket=TruncMonth(date_field)).values("bucket").annotate(**counts).order_by("bucket")
        if row["bucket"]
    }
    return [{"month": key, **{name: found.get(key, {}).get(name) or 0 for name in counts}} for key in month_keys(filters)]


def metric(key, label, value, previous=None, unit="count", good=None, target=None, note=""):
    """good: 'up' nếu tăng là tốt, 'down' nếu giảm là tốt, None nếu trung tính."""
    change = None
    if value is not None and previous is not None:
        # Tỉ lệ so bằng điểm phần trăm; số lượng so bằng % thay đổi.
        change = round(value - previous, 2) if unit == "percent" else rate(value - previous, previous)
    return {"key": key, "label": label, "value": value, "previous": previous, "change": change,
            "unit": unit, "good": good, "target": target, "note": note}


def format_vi(value, digits=1):
    return f"{value:,.{digits}f}".replace(",", "\u00a0").replace(".", ",").replace("\u00a0", ".")


def add_counts(target, row, keys):
    for key in keys:
        target[key] = target.get(key, 0) + (row[key] or 0)


def get_targets():
    targets = {item["code"]: item["target_rate"] for item in KPI_DEFAULTS}
    for setting in DocumentKpiSetting.objects.filter(metric_code__in=list(targets), is_active=True):
        targets[setting.metric_code] = float(setting.target_rate)
    return targets


# ---------------------------------------------------------------- Nhận chứng từ

_RATED = Q(is_on_time=True) | Q(is_late=True)
_NO_STATUS_NOT_RECEIVED = Q(folder_status_id__isnull=True, lastest_received_date__isnull=True)
# Bốn nhóm không chồng nhau; phần còn lại (thất lạc, luân chuyển...) là "other".
RECEIVE_STATES = {
    "on_time": Q(is_on_time=True),
    "late": Q(is_late=True) & ~Q(is_on_time=True),
    "pending": (Q(folder_status_id__is_not_received_yet=True) | _NO_STATUS_NOT_RECEIVED) & ~_RATED,
    "unrated": Q(folder_status_id__is_received=True, folder_status_id__is_not_received_yet=False) & ~_RATED,
}
RECEIVE_COUNTS = {
    "total": Count("folder_id"),
    **{key: Count("folder_id", filter=condition) for key, condition in RECEIVE_STATES.items()},
}


def receive_queryset(filters):
    queryset = Folder.objects.filter(
        is_original=True, is_issue=True, folder_created_date__range=(filters.start, filters.end),
    )
    if filters.folder_type_id:
        queryset = queryset.filter(folder_type_id=filters.folder_type_id)
    if filters.region_id:
        queryset = queryset.filter(manager_id__regionManager=filters.region_id)
    return queryset.order_by()


def finish_receive(row):
    row["received"] = row["on_time"] + row["late"] + row["unrated"]
    row["other"] = row["total"] - row["received"] - row["pending"]
    row["on_time_rate"] = rate(row["on_time"], row["received"])
    row["late_rate"] = rate(row["late"], row["received"])
    row["pending_rate"] = rate(row["pending"], row["total"])
    return row


def receive_summary(filters):
    targets = get_targets()
    now = finish_receive(receive_queryset(filters).aggregate(**RECEIVE_COUNTS))
    old = finish_receive(receive_queryset(filters.previous).aggregate(**RECEIVE_COUNTS))
    return now, [
        metric("on_time_rate", "Nhận đúng hạn", now["on_time_rate"], old["on_time_rate"], "percent", "up",
               targets["on_time_rate"], "Trên số quyển đã nhận"),
        metric("total", "Quyển phát sinh", now["total"], old["total"], note="Quyển gốc có phát sinh chứng từ"),
        # Đã nhận/chưa nhận thay đổi theo thời gian: kỳ cũ luôn nhận được nhiều hơn, so sánh sẽ gây hiểu sai.
        metric("received", "Đã nhận", now["received"], note="Tính đến hôm nay"),
        metric("late", "Nhận trễ hạn", now["late"], good="down", note="Tính đến hôm nay"),
        metric("late_rate", "Tỉ lệ trễ hạn", now["late_rate"], old["late_rate"], "percent", "down",
               targets["late_rate"], "Trên số quyển đã nhận"),
        metric("pending", "Chưa nhận", now["pending"], good="down", note="Tính đến hôm nay"),
        metric("pending_rate", "Tỉ lệ chưa nhận", now["pending_rate"], None, "percent", "down",
               targets["not_received_rate"], "Trên số quyển phát sinh"),
    ]


def receive_trend(filters):
    return [finish_receive(row) for row in
            monthly(receive_queryset(filters.trend), "folder_created_date", filters.trend, RECEIVE_COUNTS)]


def receive_report(filters):
    now, summary = receive_summary(filters)
    today = timezone.now().date()
    keys = list(RECEIVE_COUNTS)

    regions, shops = {}, {}
    grouped = receive_queryset(filters).values(
        "shop_id", region=F("manager_id__regionManager"), region_name=F("manager_id__regionManager__regionManager_name"),
        region_code=F("manager_id__regionManager__regionManager_code"), area=F("manager_id__areaManager"),
        area_name=F("manager_id__areaManager__areaManager_name"), area_code=F("manager_id__areaManager__areaManager_code"),
        name=F("shop_id__shop_name"), code=F("shop_id__shop_code"),
    ).annotate(**RECEIVE_COUNTS)
    for row in grouped:
        region = regions.setdefault(row["region"], {
            "id": row["region"], "name": row["region_name"] or UNKNOWN_REGION, "code": row["region_code"] or "", "areas": {}})
        area = region["areas"].setdefault(row["area"], {
            "id": row["area"], "name": row["area_name"] or UNKNOWN_AREA, "code": row["area_code"] or "", "shops": []})
        identity = {"id": row["shop_id"], "name": row["name"] or UNKNOWN, "code": row["code"]}
        shop = shops.setdefault(row["shop_id"], {**identity, "region": region["name"]})
        for target in (region, area, shop):
            add_counts(target, row, keys)
        area["shops"].append(finish_receive({**identity, **{key: row[key] or 0 for key in keys}}))

    # Xếp theo tỉ lệ thấp trước; đơn vị chưa nhận quyển nào (None) xuống cuối.
    def worst_first(row):
        return (row["on_time_rate"] is None, row["on_time_rate"] or 0, -row["total"], row["name"])

    region_rows = []
    for region in regions.values():
        for area in region["areas"].values():
            area["shops"].sort(key=worst_first)
        region["areas"] = sorted((finish_receive(area) for area in region["areas"].values()), key=worst_first)
        region_rows.append(finish_receive(region))
    region_rows.sort(key=worst_first)
    shop_rows = sorted((finish_receive(shop) for shop in shops.values()),
                       key=lambda row: (-(row["late"] + row["pending"]), row["name"]))

    edges = [("0–7 ngày", 0, 7), ("8–15 ngày", 8, 15), ("16–30 ngày", 16, 30), ("Trên 30 ngày", 31, None)]
    aging = {}
    for index, (_label, low, high) in enumerate(edges):
        window = Q(folder_created_date__lte=today - timedelta(days=low)) if low else Q()
        if high is not None:
            window &= Q(folder_created_date__gte=today - timedelta(days=high))
        aging[f"b{index}"] = Count("folder_id", filter=RECEIVE_STATES["pending"] & window)
    aging = receive_queryset(filters).aggregate(**aging)

    target = get_targets()["on_time_rate"]
    return {
        "headline": receive_headline(now, region_rows, target), "summary": summary, "totals": now,
        "target": target, "trend": receive_trend(filters), "regions": region_rows, "shops": shop_rows,
        "pending_aging": [{"label": label, "count": aging[f"b{index}"]} for index, (label, *_rest) in enumerate(edges)],
    }


def receive_headline(now, regions, target):
    if not now["total"]:
        return "Không có quyển phát sinh trong kỳ."
    if now["on_time_rate"] is None:
        return f"Chưa nhận quyển nào trong {format_vi(now['total'], 0)} quyển phát sinh."
    gap = now["on_time_rate"] - target
    text = (f"{format_vi(now['on_time_rate'])}% quyển đã nhận là đúng hạn, "
            + (f"thấp hơn mục tiêu {format_vi(-gap)} điểm." if gap < 0 else "đạt mục tiêu."))
    below = [row for row in regions if row["on_time_rate"] is not None and row["on_time_rate"] < target]
    if below:
        text += f" {len(below)}/{len(regions)} vùng chưa đạt, thấp nhất là {below[0]['name']} ({format_vi(below[0]['on_time_rate'])}%)."
    return text


# ---------------------------------------------------------------- Chất lượng chứng từ

_ADDITIONAL = Q(status_id__is_request_additional=True)
_PASSED = Q(status_id__checking_status_type__status_type_code=101) & ~_ADDITIONAL
_READY = Q(status_id__isnull=True, folder_id__lastest_received_date__isnull=False)
QUALITY_COUNTS = {
    "total": Count("documents_id"),
    "passed": Count("documents_id", filter=_PASSED),
    "additional": Count("documents_id", filter=_ADDITIONAL),
    "checked": Count("documents_id", filter=Q(status_id__isnull=False)),
    "waiting": Count("documents_id", filter=_READY),
}


def quality_queryset(filters):
    queryset = DocumentsDetail.objects.filter(
        business_type_id__allow_checking=True, folder_id__folder_created_date__range=(filters.start, filters.end),
    )
    if filters.folder_type_id:
        queryset = queryset.filter(folder_id__folder_type_id=filters.folder_type_id)
    if filters.region_id:
        queryset = queryset.filter(manager_id__regionManager=filters.region_id)
    return queryset.order_by()


def finish_quality(row):
    row["failed"] = row["checked"] - row["passed"] - row["additional"]
    row["not_received"] = row["total"] - row["checked"] - row["waiting"]
    row["pass_rate"] = rate(row["passed"], row["checked"])
    row["additional_rate"] = rate(row["additional"], row["checked"])
    row["checked_rate"] = rate(row["checked"], row["total"])
    return row


def quality_summary(filters):
    now = finish_quality(quality_queryset(filters).aggregate(**QUALITY_COUNTS))
    old = finish_quality(quality_queryset(filters.previous).aggregate(**QUALITY_COUNTS))
    return now, [
        metric("pass_rate", "Tỉ lệ đạt", now["pass_rate"], old["pass_rate"], "percent", "up", note="Trên số chứng từ đã duyệt"),
        metric("total", "Chứng từ phát sinh", now["total"], old["total"]),
        metric("checked", "Đã duyệt", now["checked"], good="up", note="Tính đến hôm nay"),
        metric("additional", "Yêu cầu bổ sung", now["additional"], good="down", note="Tính đến hôm nay"),
        metric("waiting", "Đã nhận, chờ duyệt", now["waiting"], good="down", note="Tính đến hôm nay"),
    ]


def quality_trend(filters):
    return [finish_quality(row) for row in
            monthly(quality_queryset(filters.trend), "folder_id__folder_created_date", filters.trend, QUALITY_COUNTS)]


def quality_groups(queryset, limit=None, **labels):
    fields = list(labels)
    rows = [finish_quality(row) for row in queryset.values(**{key: F(path) for key, path in labels.items()}).annotate(**QUALITY_COUNTS)]
    for row in rows:
        row["name"] = row["name"] or UNKNOWN
    rows.sort(key=lambda row: (-(row["additional"] + row["failed"]), -row["total"], row["name"]))
    return rows[:limit] if limit else rows


def quality_report(filters):
    now, summary = quality_summary(filters)
    queryset = quality_queryset(filters)
    statuses = [
        {"name": row["name"] or UNKNOWN, "count": row["count"], "is_pass": row["type_code"] == 101 and not row["additional"]}
        for row in queryset.filter(status_id__isnull=False).values(
            name=F("status_id__checking_status_name"), type_code=F("status_id__checking_status_type__status_type_code"),
            additional=F("status_id__is_request_additional"),
        ).annotate(count=Count("documents_id")).order_by("-count", "name")
    ]
    if not now["total"]:
        headline = "Không có chứng từ cần duyệt trong kỳ."
    elif not now["checked"]:
        headline = f"Chưa duyệt chứng từ nào trong {format_vi(now['total'], 0)} chứng từ phát sinh."
    else:
        headline = f"{format_vi(now['pass_rate'])}% chứng từ đã duyệt là đạt; {format_vi(now['waiting'], 0)} chứng từ đã nhận đang chờ duyệt."
    return {
        "headline": headline, "summary": summary, "totals": now, "trend": quality_trend(filters),
        "reasons": [row for row in statuses if not row["is_pass"]], "statuses": statuses,
        "document_types": quality_groups(queryset, name="document_type_id__document_type_name"),
        "regions": quality_groups(queryset, name="manager_id__regionManager__regionManager_name"),
        "shops": quality_groups(queryset, limit=100, name="shop_id__shop_name", code="shop_id__shop_code"),
    }


# ---------------------------------------------------------------- Phản hồi lỗi quyển

def feedback_queryset(filters):
    queryset = FolderIssue.objects.filter(folder__folder_created_date__range=(filters.start, filters.end))
    if filters.folder_type_id:
        queryset = queryset.filter(folder__folder_type_id=filters.folder_type_id)
    if filters.region_id:
        queryset = queryset.filter(folder__manager_id__regionManager=filters.region_id)
    return queryset.order_by()


# Mỗi quyển có thể có nhiều lỗi nên đếm quyển phải distinct.
FEEDBACK_COUNTS = {
    "reviewed": Count("folder_id", distinct=True),
    "with_issue": Count("folder_id", filter=Q(issue_type__is_no_issue=False), distinct=True),
    "issues": Count("issue_id", filter=Q(issue_type__is_no_issue=False)),
}


def finish_feedback(row):
    row["clean"] = row["reviewed"] - row["with_issue"]
    row["issue_rate"] = rate(row["with_issue"], row["reviewed"])
    return row


def feedback_summary(filters):
    now = finish_feedback(feedback_queryset(filters).aggregate(**FEEDBACK_COUNTS))
    old = finish_feedback(feedback_queryset(filters.previous).aggregate(**FEEDBACK_COUNTS))
    return now, [
        metric("issue_rate", "Tỉ lệ quyển có lỗi", now["issue_rate"], old["issue_rate"], "percent", "down", note="Trên số quyển đã ghi nhận tình trạng"),
        metric("reviewed", "Quyển đã ghi nhận", now["reviewed"], old["reviewed"]),
        metric("with_issue", "Quyển có lỗi", now["with_issue"], old["with_issue"], good="down"),
        metric("issues", "Lượt lỗi", now["issues"], old["issues"], good="down", note="Một quyển có thể có nhiều lỗi"),
    ]


def feedback_trend(filters):
    return [finish_feedback(row) for row in
            monthly(feedback_queryset(filters.trend), "folder__folder_created_date", filters.trend, FEEDBACK_COUNTS)]


def feedback_report(filters):
    now, summary = feedback_summary(filters)
    queryset = feedback_queryset(filters)

    def groups(**labels):
        rows = [finish_feedback({**row, "name": row["name"] or UNKNOWN})
                for row in queryset.values(**{key: F(path) for key, path in labels.items()}).annotate(**FEEDBACK_COUNTS)]
        return sorted((row for row in rows if row["with_issue"]), key=lambda row: (-row["with_issue"], row["name"]))

    types = [{"name": row["name"], "count": row["count"]} for row in
             queryset.filter(issue_type__is_no_issue=False).values(name=F("issue_type__issue_type_name"))
             .annotate(count=Count("issue_id")).order_by("-count", "name")]
    if not now["reviewed"]:
        headline = "Chưa ghi nhận tình trạng lỗi cho quyển nào trong kỳ."
    elif not types:
        headline = f"{format_vi(now['reviewed'], 0)} quyển đã ghi nhận, không có lỗi."
    else:
        headline = (f"{format_vi(now['issue_rate'])}% quyển đã ghi nhận có lỗi; nhiều nhất là “{types[0]['name']}” "
                    f"({format_vi(rate(types[0]['count'], now['issues']))}% số lượt lỗi).")
    return {
        "headline": headline, "summary": summary, "totals": now, "trend": feedback_trend(filters), "types": types,
        "regions": groups(name="folder__manager_id__regionManager__regionManager_name"),
        "shops": groups(name="folder__shop_id__shop_name", code="folder__shop_id__shop_code")[:100],
    }


# ---------------------------------------------------------------- Mượn chứng từ

def borrow_states(today):
    returned = Q(borrow_status_id__flag_return=True)
    dated = Q(return_date__isnull=False, appointment_date__isnull=False)
    active = Q(borrow_status_id__flag_is_borrowing=True)
    return {
        "returned_on_time": returned & dated & Q(return_date__lte=F("appointment_date")),
        "returned_late": returned & dated & Q(return_date__gt=F("appointment_date")),
        "returned_undated": returned & (Q(return_date__isnull=True) | Q(appointment_date__isnull=True)),
        "active": active,
        "overdue": active & Q(appointment_date__lt=today),
        "lost": Q(borrow_status_id__flag_is_lost=True),
    }


def borrow_counts(today):
    return {"total": Count("borrow_id"),
            **{key: Count("borrow_id", filter=condition) for key, condition in borrow_states(today).items()}}


def borrow_queryset(filters):
    return BorrowingDocument.objects.filter(borrow_date__range=(filters.start, filters.end)).order_by()


def finish_borrow(row):
    row["active_ok"] = row["active"] - row["overdue"]
    row["returned"] = row["returned_on_time"] + row["returned_late"] + row["returned_undated"]
    row["overdue_rate"] = rate(row["overdue"], row["active"])
    row["sla_rate"] = rate(row["returned_on_time"], row["returned_on_time"] + row["returned_late"])
    return row


def borrow_summary(filters):
    counts = borrow_counts(timezone.now().date())
    now = finish_borrow(borrow_queryset(filters).aggregate(**counts))
    old = finish_borrow(borrow_queryset(filters.previous).aggregate(**counts))
    # Đang mượn/quá hạn là ảnh chụp hôm nay: kỳ cũ luôn đã trả nhiều hơn, so sánh sẽ gây hiểu sai.
    return now, [
        metric("sla_rate", "Trả đúng hạn", now["sla_rate"], old["sla_rate"], "percent", "up", note="Trên số lượt đã trả có ngày hẹn"),
        metric("total", "Lượt mượn", now["total"], old["total"]),
        metric("active", "Đang mượn", now["active"], note="Tính đến hôm nay"),
        metric("overdue", "Đang quá hạn", now["overdue"], good="down", note="Tính đến hôm nay"),
        metric("overdue_rate", "Tỉ lệ quá hạn", now["overdue_rate"], unit="percent", good="down", note="Trên số lượt đang mượn"),
        metric("lost", "Báo thất lạc", now["lost"], good="down"),
    ]


def borrow_trend(filters):
    return [finish_borrow(row) for row in
            monthly(borrow_queryset(filters.trend), "borrow_date", filters.trend, borrow_counts(timezone.now().date()))]


def borrow_row(item, today):
    document = item.documents_id
    status = item.borrow_status_id
    if status and status.flag_is_lost:
        state = "lost"
    elif status and status.flag_is_borrowing:
        state = "overdue" if item.appointment_date and item.appointment_date < today else "active"
    elif item.return_date and item.appointment_date:
        state = "returned_late" if item.return_date > item.appointment_date else "returned_on_time"
    else:
        state = "returned"
    end = today if state == "overdue" else item.return_date if state == "returned_late" else None
    return {
        "id": item.pk, "borrower": item.borrower.shop_name, "document_code": document.documents_code,
        "contract_code": (document.contract_id.contract_code if document.contract_id else "")
        or (document.loan_id.loan_code if document.loan_id else ""),
        "borrow_date": item.borrow_date, "appointment_date": item.appointment_date, "return_date": item.return_date,
        "state": state, "status": status.borrow_status_name if status else "", "note": item.note or "",
        "days_late": (end - item.appointment_date).days if end else 0,
    }


def borrow_report(filters):
    now, summary = borrow_summary(filters)
    today = timezone.now().date()
    queryset = borrow_queryset(filters)
    overdue = borrow_states(today)["overdue"]

    departments = [finish_borrow({**row, "name": row["name"] or UNKNOWN}) for row in
                   queryset.values(name=F("borrower__shop_name")).annotate(**borrow_counts(today))]
    departments.sort(key=lambda row: (-row["overdue"], -row["total"], row["name"]))

    edges = [("1–7 ngày", 1, 7), ("8–30 ngày", 8, 30), ("31–90 ngày", 31, 90), ("Trên 90 ngày", 91, None)]
    aging = queryset.aggregate(**{
        f"b{index}": Count("borrow_id", filter=overdue & Q(appointment_date__lte=today - timedelta(days=low))
                           & (Q(appointment_date__gte=today - timedelta(days=high)) if high else Q()))
        for index, (_label, low, high) in enumerate(edges)
    })

    window, matrix = filters.trend, {}
    for row in (borrow_queryset(window).annotate(bucket=TruncMonth("borrow_date"))
                .values("bucket", name=F("borrower__shop_name")).annotate(count=Count("borrow_id"))):
        matrix.setdefault(row["name"] or UNKNOWN, {})[row["bucket"].strftime("%Y-%m")] = row["count"]
    months = month_keys(window)
    heatmap = sorted(({"name": name, "values": [cells.get(key, 0) for key in months]} for name, cells in matrix.items()),
                     key=lambda row: (-sum(row["values"]), row["name"]))[:12]

    related = ("borrower", "borrow_status_id", "documents_id__loan_id", "documents_id__contract_id")
    rows = [borrow_row(item, today) for item in queryset.filter(overdue).select_related(*related).order_by("appointment_date", "pk")[:200]]
    seen = {row["id"] for row in rows}
    rows += [borrow_row(item, today) for item in queryset.select_related(*related).order_by("-borrow_date", "-pk")[:300] if item.pk not in seen]

    if not now["total"]:
        headline = "Không có lượt mượn trong kỳ."
    elif now["overdue"]:
        headline = (f"{format_vi(now['overdue'], 0)}/{format_vi(now['active'], 0)} lượt đang mượn đã quá hạn; "
                    f"nhiều nhất là {departments[0]['name']} ({format_vi(departments[0]['overdue'], 0)} lượt).")
    else:
        headline = f"{format_vi(now['active'], 0)} lượt đang mượn, không có lượt nào quá hạn."
    return {
        "headline": headline, "summary": summary, "totals": now, "trend": borrow_trend(filters),
        "overdue_aging": [{"label": label, "count": aging[f"b{index}"]} for index, (label, *_rest) in enumerate(edges)],
        "departments": departments, "heatmap": {"months": months, "rows": heatmap}, "rows": rows,
        "pending_requests": BorrowRequest.objects.filter(
            status__in=[BorrowRequestStatus.HANDED_OVER, BorrowRequestStatus.PARTIALLY_RETURNED],
            created_at__date__range=(filters.start, filters.end)).count(),
    }


# ---------------------------------------------------------------- Thất lạc

def lost_querysets(filters=None):
    documents = DocumentsDetail.objects.filter(document_status_id__is_lost=True)
    folders = Folder.objects.filter(folder_status_id__is_lost=True)
    if filters:
        documents = documents.filter(documents_created_date__range=(filters.start, filters.end))
        folders = folders.filter(folder_created_date__range=(filters.start, filters.end))
        if filters.folder_type_id:
            documents = documents.filter(folder_id__folder_type_id=filters.folder_type_id)
            folders = folders.filter(folder_type_id=filters.folder_type_id)
        if filters.region_id:
            documents = documents.filter(manager_id__regionManager=filters.region_id)
            folders = folders.filter(manager_id__regionManager=filters.region_id)
    return documents.order_by(), folders.order_by()


def lost_summary(filters):
    documents, folders = lost_querysets(filters)
    old_documents, old_folders = lost_querysets(filters.previous)
    all_documents, all_folders = lost_querysets()
    now = {"documents": documents.count(), "folders": folders.count(),
           "all_documents": all_documents.count(), "all_folders": all_folders.count()}
    return now, [
        metric("documents", "Chứng từ thất lạc", now["documents"], old_documents.count(), good="down", note="Theo ngày phát sinh trong kỳ"),
        metric("folders", "Quyển thất lạc", now["folders"], old_folders.count(), good="down", note="Theo ngày phát sinh trong kỳ"),
        metric("all_documents", "Chứng từ, mọi thời điểm", now["all_documents"], note="Không phụ thuộc bộ lọc"),
        metric("all_folders", "Quyển, mọi thời điểm", now["all_folders"], note="Không phụ thuộc bộ lọc"),
    ]


def lost_trend(filters):
    window = filters.trend
    documents, folders = lost_querysets(window)
    document_rows = monthly(documents, "documents_created_date", window, {"documents": Count("documents_id")})
    folder_rows = monthly(folders, "folder_created_date", window, {"folders": Count("folder_id")})
    return [{**left, "folders": right["folders"]} for left, right in zip(document_rows, folder_rows)]


def lost_report(filters):
    now, summary = lost_summary(filters)
    documents, _folders = lost_querysets(filters)

    def groups(path):
        return [{"name": row["name"] or UNKNOWN, "count": row["count"]} for row in
                documents.values(name=F(path)).annotate(count=Count("documents_id")).order_by("-count", "name")]

    rows = [{
        "document_code": row.documents_code, "shop": row.shop_id.shop_name,
        "document_type": row.document_type_id.document_type_name if row.document_type_id else "",
        "contract_code": (row.contract_id.contract_code if row.contract_id else "") or (row.loan_id.loan_code if row.loan_id else ""),
        "created_date": row.documents_created_date, "note": row.note or "",
    } for row in documents.select_related("shop_id", "document_type_id", "contract_id", "loan_id")
        .order_by("-documents_created_date", "-pk")[:200]]
    count = now["documents"] + now["folders"]
    headline = (f"{format_vi(now['documents'], 0)} chứng từ và {format_vi(now['folders'], 0)} quyển phát sinh trong kỳ đang ở trạng thái thất lạc."
                if count else "Không có chứng từ hoặc quyển thất lạc phát sinh trong kỳ.")
    return {
        "headline": headline, "summary": summary, "totals": now, "trend": lost_trend(filters),
        "regions": groups("manager_id__regionManager__regionManager_name"), "shops": groups("shop_id__shop_name")[:20],
        "document_types": groups("document_type_id__document_type_name"), "rows": rows,
    }


# ---------------------------------------------------------------- Năng suất

def productivity_report(filters):
    def totals(window):
        row = UserPresenceDaily.objects.filter(work_date__range=(window.start, window.end)).aggregate(
            minutes=Sum("total_active_minutes"), users=Count("user_id", distinct=True), days=Count("work_date", distinct=True))
        row["minutes"] = row["minutes"] or 0
        row["hours"] = round(row["minutes"] / 60, 1)
        row["hours_per_user"] = round(row["hours"] / row["users"], 1) if row["users"] else None
        row["hours_per_day"] = round(row["hours"] / row["days"], 1) if row["days"] else None
        return row

    now, old = totals(filters), totals(filters.previous)
    hourly = UserPresenceHourly.objects.filter(work_date__range=(filters.start, filters.end)).order_by()
    found = {row["hour"]: row for row in hourly.values("hour").annotate(seconds=Sum("active_seconds"), users=Count("user_id", distinct=True))}
    hours = [{"hour": hour, "minutes": (found.get(hour, {}).get("seconds") or 0) // 60,
              "users": found.get(hour, {}).get("users") or 0} for hour in range(24)]
    groups = {}
    for row in hourly.values("hour", name=F("user__userprofile__department")).annotate(seconds=Sum("active_seconds")):
        groups.setdefault(row["name"] or UNKNOWN, [0] * 24)[row["hour"]] += (row["seconds"] or 0) // 60
    users = [{
        "username": row["user__username"], "department": row["user__userprofile__department"] or "",
        "name": f"{row['user__last_name']} {row['user__first_name']}".strip() or row["user__username"],
        "minutes": row["minutes"] or 0, "days": row["days"],
    } for row in UserPresenceDaily.objects.filter(work_date__range=(filters.start, filters.end)).values(
        "user__username", "user__first_name", "user__last_name", "user__userprofile__department",
    ).annotate(minutes=Sum("total_active_minutes"), days=Count("work_date", distinct=True)).order_by("-minutes", "user__username")]
    peak = max(hours, key=lambda row: row["minutes"])
    return {
        "headline": (f"Cao điểm lúc {peak['hour']}h với {format_vi(peak['minutes'], 0)} phút hoạt động từ {peak['users']} người."
                     if peak["minutes"] else "Không có hoạt động được ghi nhận trong kỳ."),
        "summary": [
            metric("hours", "Tổng giờ hoạt động", now["hours"], old["hours"], "hours"),
            metric("users", "Người hoạt động", now["users"], old["users"]),
            metric("days", "Ngày có hoạt động", now["days"], old["days"]),
            metric("hours_per_user", "Giờ trung bình mỗi người", now["hours_per_user"], old["hours_per_user"], "hours"),
            metric("hours_per_day", "Giờ trung bình mỗi ngày", now["hours_per_day"], old["hours_per_day"], "hours"),
        ],
        "totals": now, "hours": hours, "users": users,
        "heatmap": [{"name": name, "values": values} for name, values in sorted(groups.items())],
    }


# ---------------------------------------------------------------- Tổng quan

def overview_report(filters):
    receive, receive_metrics = receive_summary(filters)
    sections = [
        ("receive", "Nhận chứng từ", receive_metrics, ["total", "late", "pending"], receive_trend(filters), "on_time_rate"),
        ("quality", "Chất lượng chứng từ", quality_summary(filters)[1], ["checked", "additional", "waiting"], quality_trend(filters), "pass_rate"),
        ("feedback", "Phản hồi lỗi", feedback_summary(filters)[1], ["reviewed", "with_issue", "issues"], feedback_trend(filters), "issue_rate"),
        ("borrow", "Mượn chứng từ", borrow_summary(filters)[1], ["total", "active", "overdue"], borrow_trend(filters), "sla_rate"),
        ("lost", "Thất lạc", lost_summary(filters)[1], ["folders", "all_documents", "all_folders"], lost_trend(filters), "documents"),
    ]
    cards = []
    for key, title, metrics, supporting, trend, lead in sections:
        lookup = {item["key"]: item for item in metrics}
        cards.append({"key": key, "title": title, "lead": lookup[lead], "supporting": [lookup[name] for name in supporting],
                      "trend": [{"month": row["month"], "value": row[lead]} for row in trend]})
    target = get_targets()["on_time_rate"]
    waiting, overdue = cards[1]["supporting"][2]["value"], cards[3]["supporting"][2]["value"]
    headline = (f"{receive_headline(receive, [], target)} {format_vi(waiting, 0)} chứng từ đã nhận đang chờ duyệt, "
                f"{format_vi(overdue, 0)} lượt mượn đang quá hạn.")
    return {"headline": headline, "totals": receive, "target": target, "sections": cards}


REPORTS = {
    "overview": ("Tổng quan", overview_report),
    "receive": ("Nhận chứng từ", receive_report),
    "quality": ("Chất lượng chứng từ", quality_report),
    "feedback": ("Phản hồi lỗi", feedback_report),
    "borrow": ("Mượn chứng từ", borrow_report),
    "lost": ("Thất lạc", lost_report),
    "productivity": ("Năng suất", productivity_report),
}


def build_report(name, filters):
    title, builder = REPORTS[name]
    return {"report": name, "title": title, "filters": filters.as_dict(), **builder(filters)}
