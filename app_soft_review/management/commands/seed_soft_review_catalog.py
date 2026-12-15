from django.core.management.base import BaseCommand
from django.db import transaction
from app_soft_review.models import Lane, ReviewCriterion, ReviewGroup, ReviewOutcome


class Command(BaseCommand):
    help = "Tạo nội dung kiểm theo BRD, không tự suy diễn mã lỗi chưa được xác nhận."

    @transaction.atomic
    def handle(self, *args, **options):
        groups = [
            ("identity", "Hồ sơ nhân thân", Lane.OPERATIONS, [
                ("proposal", "Giấy đề nghị", "17"), ("id-card", "CMND", "1,2"), ("citizen-card", "CCCD", "3,4"),
                ("vneid", "VNeID", "45"), ("customer-photo", "Ảnh khách hàng", "18"), ("mobile-verification", "Xác minh ĐTDĐ", "7")]),
            ("partner", "Theo yêu cầu đối tác", Lane.OPERATIONS, [
                ("epay", "Ủy quyền Epay", "21"), ("beneficiary", "Cam kết NTH", "22"), ("kyc", "Ảnh KYC", "")]),
            ("asset", "Hồ sơ tài sản", Lane.OPERATIONS, [
                ("registration", "Đăng ký xe", "24"), ("scanner", "Máy soi", "46"), ("asset-photo", "Ảnh tài sản", "27"),
                ("frame", "Số khung", "42"), ("engine", "Số máy", "43"), ("purchase", "Hợp đồng mua bán", "25"),
                ("vehicle-check", "Phiếu kiểm tra xe", "26"), ("asset-commitment", "Cam kết tài sản", "37"),
                ("authorization", "Hợp đồng ủy quyền", "35"), ("co", "CO", ""), ("vat", "VAT", "")]),
            ("agreement", "Hồ sơ hợp đồng", Lane.OPERATIONS, [
                ("loan-note", "Giấy nhận nợ", "47"), ("schedule", "Lịch thanh toán", "29"), ("payment", "Phiếu chi", "31"),
                ("agreement", "Hợp đồng", "28"), ("handover", "Biên bản bàn giao", "33"), ("arrangement", "Thỏa thuận", "34"),
                ("borrowing", "Biên bản cho mượn", "32")]),
            ("insurance", "Hồ sơ bảo hiểm", Lane.OPERATIONS, [("bmi-1", "BMI 1", ""), ("bmi-2", "BMI 2", ""), ("bmi-3", "BMI 3", ""),
                ("maplife", "Maplife", ""), ("pvi-1", "PVI 1", ""), ("pvi-2", "PVI 2", ""), ("bsh-1", "BSH 1", ""), ("bsh-2", "BSH 2", "")]),
            ("risk-customer", "Quy cách hồ sơ khách hàng", Lane.COMPLIANCE, [
                ("id", "CMND", ""), ("home", "Check nhà", ""), ("profession", "Chứng minh nghề nghiệp", ""),
                ("income", "Chứng minh thu nhập", ""), ("business", "Chứng minh địa điểm kinh doanh", ""),
                ("subscriber", "Thông tin thuê bao", ""), ("health-insurance", "BHYT", ""), ("other", "Khác", "")]),
            ("risk-asset", "Quy cách hồ sơ tài sản", Lane.COMPLIANCE, [
                ("registration", "Đăng ký xe", ""), ("inspection", "Đăng kiểm", ""),
                ("identification", "Số khung / số máy / mã xe", ""), ("secured-transaction", "Giao dịch bảo đảm", "")]),
        ]
        rules = {
            "identity-mobile-verification": ({"customer_type": "KHM"}, "Chỉ gợi ý cho khách mới."),
            "identity-vneid": ({"customer_type": "KHC"}, "Khách cũ không có ảnh CCCD; kiểm tra tình trạng ảnh thực tế trên LOS."),
            "partner-epay": ({}, "CIMB + giải ngân tiền mặt; rà soát tên gói/hình thức giải ngân từ nguồn."),
            "partner-beneficiary": ({"asset_type": "car"}, "Ô tô trên 100 triệu + tiền mặt; kiểm tra số tiền trên hồ sơ."),
            "asset-purchase": ({"owner_type": "KCC"}, "Tên KH khác tên trên đăng ký xe."),
            "asset-vat": ({}, "Chỉ áp dụng gói mua xe máy salon."),
            "asset-asset-photo": ({}, "Xe máy tối thiểu 5 ảnh; ô tô tối thiểu 8 ảnh."),
            "agreement-loan-note": ({"contract_type": "paper"}, "Nguồn F88 ký giấy; xác nhận nguồn giải ngân."),
            "agreement-agreement": ({"contract_type": "paper"}, "Nguồn F88 ký giấy; xác nhận nguồn giải ngân."),
            "agreement-payment": ({}, "Chỉ áp dụng giải ngân tiền mặt."),
        }
        for order, (code, name, lane, items) in enumerate(groups):
            group, _ = ReviewGroup.objects.get_or_create(code=code, defaults={"name": name, "lane": lane, "order": order})
            for index, (key, title, trays) in enumerate(items):
                item_code = f"{code}-{key}"
                conditions, guidance = rules.get(item_code, ({}, "Đối chiếu hồ sơ LOS và chuẩn nghiệp vụ đã ban hành."))
                needs_source_mapping = code in {"partner", "insurance"} or item_code in {
                    "identity-vneid", "asset-vat", "agreement-loan-note", "agreement-agreement",
                    "agreement-payment", "agreement-handover", "agreement-arrangement", "agreement-borrowing"}
                ReviewCriterion.objects.get_or_create(code=item_code, defaults={"name": title, "group": group,
                    "tray_codes": trays, "conditions": conditions, "suggestion_enabled": not needs_source_mapping,
                    "guidance": guidance, "order": index})
        for lane in Lane.values:
            ReviewOutcome.objects.get_or_create(lane=lane, code="1", defaults={"label": "Đã hợp lệ", "is_error": False})
        self.stdout.write(self.style.SUCCESS("Đã tạo nội dung kiểm; cần bổ sung danh mục lỗi chuẩn trước khi xác nhận đợt."))
