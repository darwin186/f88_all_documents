# Chart

Biểu đồ và thẻ số cho trang báo cáo. Code: `static/css/ui-charts.css`, `static/js/ui-charts.js` (`window.uiCharts`), không dùng thư viện ngoài. Đang áp dụng cho Chỉ tiêu chứng từ (`static/js/kpi_dashboard.js`).

## Chọn dạng

| Câu hỏi | Hàm |
|---|---|
| Tỉ lệ thay đổi theo tháng, so với mục tiêu | `line` |
| Số lượng theo tháng, chia theo tình trạng | `columns` |
| Một tổng đang nằm ở những nhóm nào | `segments` |
| Xếp hạng lý do, đơn vị, thời gian chờ | `bars` |
| Hai chiều, ví dụ phòng ban và tháng | `heatmap` |
| Xu hướng nhỏ trong thẻ tổng quan | `spark` |

Bọc biểu đồ trong `card({ title, note, legend, table, span }, node)`. `table` tạo nút **Bảng số**.

## Màu

| Token | Nghĩa |
|---|---|
| `--uc-good` | Đạt, đúng hạn |
| `--uc-warn` | Trễ, cần bổ sung |
| `--uc-bad` | Không đạt, quá hạn, thất lạc |
| `--uc-idle` | Đang chờ, chưa nhận |
| `--uc-other` | Nhóm phụ |

Một màu giữ một nghĩa ở mọi biểu đồ. Cam chỉ đạt tương phản 2,35:1 trên nền trắng, nên luôn đi kèm nhãn và bảng số.

## Quy tắc

- Tiêu đề nói biểu đồ đo gì; ghi chú nêu kỳ và mẫu số.
- Trục bắt đầu từ 0, tỉ lệ dùng thang 0–100%. Không dùng hai trục tung.
- Chỉ ghi số ở điểm cuối của đường. Số còn lại xem bằng tooltip hoặc Bảng số.
- Mục tiêu là nét đứt trên biểu đồ đường, vạch đen trên thanh tỉ lệ.
- Cột rộng tối đa 24px, bo 4px ở đầu dữ liệu, cách nhau 2px.
- Biểu đồ trục nhận focus, phím mũi tên đi qua từng tháng.
- Biểu đồ vẽ lại theo bề rộng thật nên chữ không co giãn. Dưới 560px, thanh ngang xuống dòng riêng.
- Chữ đưa vào bằng `textContent`, không ghép HTML từ dữ liệu.
