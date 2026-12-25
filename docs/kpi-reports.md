# Báo cáo Chỉ tiêu chứng từ

Trang `/chi-tieu-chung-tu-v2` và [API báo cáo](report-api.md) cùng lấy số từ `app_documents/kpi_reports.py`. Đổi công thức ở đó thì sửa file này trong cùng commit.

## Quy ước chung

- Kỳ báo cáo tính cả ngày đầu và ngày cuối. Không chọn ngày thì lấy 30 ngày gần nhất.
- Kỳ trước là tháng liền trước nếu đang xem trọn một tháng, còn lại là khoảng liền trước có cùng số ngày.
- Xu hướng luôn là 12 tháng đến tháng của ngày cuối kỳ, không phụ thuộc ngày bắt đầu.
- Mẫu số bằng 0 thì tỉ lệ để trống (`null` trong API), không ghi 0%.
- Số "đã nhận", "chưa nhận", "đã duyệt", "đang mượn", "quá hạn" là tình trạng **hôm nay** của những gì phát sinh trong kỳ. Kỳ cũ có nhiều thời gian xử lý hơn nên các số này không so với kỳ trước.
- Tỉ lệ đúng hạn, tỉ lệ đạt và tỉ lệ trả đúng hạn vẫn so với kỳ trước. Ở kỳ chưa kết thúc, phần chưa nhận hoặc chưa trả chưa có trong mẫu số, nên tỉ lệ còn thay đổi về sau.

## Nhận chứng từ

Tập dữ liệu: quyển gốc có phát sinh (`is_original`, `is_issue`), theo ngày phát sinh quyển. Mỗi quyển thuộc đúng một nhóm:

| Nhóm | Điều kiện |
|---|---|
| Đúng hạn | `is_on_time` |
| Trễ hạn | `is_late` và không đúng hạn |
| Chưa nhận | Trạng thái quyển là chưa nhận, hoặc chưa có cả trạng thái lẫn ngày nhận |
| Đã nhận, chưa chấm hạn | Trạng thái đã nhận nhưng chưa có đúng hạn/trễ hạn |
| Trạng thái khác | Phần còn lại, ví dụ thất lạc |

- Đã nhận = đúng hạn + trễ hạn + đã nhận chưa chấm hạn.
- Tỉ lệ đúng hạn và trễ hạn chia cho **số đã nhận**. Trước đây các bảng chia cho tổng phát sinh, còn thẻ số chia cho số đã nhận.
- Tỉ lệ chưa nhận chia cho tổng phát sinh.
- Mục tiêu lấy từ tab Cấu hình KPI: đúng hạn là mức sàn, trễ hạn và chưa nhận là mức trần.

## Chất lượng chứng từ

Tập dữ liệu: chứng từ có loại nghiệp vụ cần duyệt (`allow_checking`), theo ngày phát sinh quyển.

- Đạt: nhóm trạng thái duyệt mã `101` và không yêu cầu bổ sung.
- Yêu cầu bổ sung: `is_request_additional`. Không đạt: các trạng thái duyệt còn lại.
- Tỉ lệ đạt = đạt / đã duyệt.
- Chờ duyệt: quyển đã có ngày nhận nhưng chứng từ chưa có trạng thái duyệt.

## Phản hồi lỗi

Tập dữ liệu: các tình trạng lỗi đã ghi cho quyển, theo ngày phát sinh quyển. Tỉ lệ có lỗi = quyển có ít nhất một lỗi / quyển đã ghi nhận tình trạng. Một quyển có thể có nhiều lượt lỗi.

## Mượn chứng từ

Tập dữ liệu: lượt mượn theo ngày mượn. Lọc loại quyển và vùng không áp dụng.

- Trả đúng hạn = trả đúng hạn / (trả đúng hạn + trả trễ). Lượt đang mượn không nằm trong mẫu số. Trước đây chia cho mọi lượt mượn.
- Quá hạn: đang mượn và ngày hẹn trả trước hôm nay.

## Thất lạc

Đếm chứng từ và quyển đang ở trạng thái thất lạc, theo **ngày phát sinh**, vì hệ thống chưa lưu ngày báo mất.

## Năng suất

Thời gian mở hệ thống lấy từ heartbeat, theo ngày, giờ, phòng ban và người dùng. Đây không phải số chứng từ đã xử lý.
