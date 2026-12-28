# API báo cáo chứng từ

API chỉ đọc để lấy báo cáo và dữ liệu chi tiết từ Power BI, Excel hoặc script, không cần kết nối cơ sở dữ liệu qua PAM. Code: `app_documents/report_api.py`. Công thức: [kpi-reports.md](kpi-reports.md).

## Token

Admin tạo tại `/master-data/tokens/`, mục **Báo cáo chứng từ**. Token chỉ hiện một lần, hệ thống chỉ lưu hash.

| Quyền | Đọc được |
|---|---|
| `reports:read` | Số liệu tổng hợp của các báo cáo |
| `reports:rows:read` | Dữ liệu từng dòng, và số phút theo từng người trong báo cáo năng suất |
| `tables:read` | Kéo cả bảng về database BI, xem [bi-table-sync.md](bi-table-sync.md). Chỉ Super Admin cấp |
| `tables:personal:read` | Thêm cột cá nhân, ghi chú và JSON khi kéo bảng |

- Gửi bằng header `Authorization: Bearer <token>`. Không đặt token trong URL.
- Token luôn có thời hạn: 30, 90, 180 hoặc 365 ngày, mặc định 90. `token_expires_at` trong danh mục cho biết ngày hết hạn.
- Token ngừng hoạt động khi hết hạn, khi bị thu hồi, khi người tạo bị khóa hoặc mất quyền admin.
- Token đã cấp trước đây cho Master Data hay intake không tự có quyền báo cáo.
- Admin đang đăng nhập có thể mở thẳng URL trên trình duyệt để xem thử.

## Endpoint

| Đường dẫn (GET) | Nội dung |
|---|---|
| `/api/reports/v1/` | Danh mục báo cáo, bảng, cột và giới hạn |
| `/api/reports/v1/reports/{name}/` | `overview`, `receive`, `quality`, `feedback`, `borrow`, `lost`, `productivity` |
| `/api/reports/v1/datasets/{name}/` | `folders`, `documents`, `borrowings`, `folder-issues` |

Tham số lọc: `start_date` và `end_date` (`YYYY-MM-DD`) hoặc `month` (`YYYY-MM`); tùy chọn `region_id`, `folder_type_id`.

```bash
curl -H "Authorization: Bearer $REPORT_TOKEN" \
  "https://<máy-chủ>/api/reports/v1/reports/receive/?month=2026-11"
```

## Dữ liệu từng dòng

- Bắt buộc có khoảng ngày, tối đa 366 ngày mỗi lần gọi. Có thêm bộ lọc `shop_code`.
- Bảng `borrowings` không nhận `region_id` và `folder_type_id`; `shop_code` ở đó là đơn vị mượn.
- JSON: mặc định 500 dòng, `limit` tối đa 1000. Khi `next_cursor` khác `null`, gọi lại với `cursor=<next_cursor>`. `total` chỉ có ở trang đầu.
- CSV: thêm `format=csv`, tối đa 100.000 dòng một file, UTF-8 có BOM. Ô chữ bắt đầu bằng `=`, `+`, `-`, `@` được thêm dấu `'` để Excel không chạy như công thức.
- Chỉ trả các cột khai báo trong `DATASETS`. Không có tên khách hàng, email, ghi chú; có mã hợp đồng, mã GNN và tên đăng nhập của người nhận/duyệt.

## Excel và Power BI

Trong Power Query: Lấy dữ liệu → Truy vấn trống → Trình soạn thảo nâng cao. Khi được hỏi cách đăng nhập thì chọn Ẩn danh (Anonymous). Đoạn mã tự lấy hết các trang:

```text
let
  Token = "<token>",
  Get = (cursor) => Json.Document(Web.Contents("https://<máy-chủ>/api/reports/v1/", [
    RelativePath = "datasets/folders/",
    Query = [start_date = "2026-12-01", end_date = "2026-12-25", limit = "1000"]
            & (if cursor = null then [] else [cursor = Text.From(cursor)]),
    Headers = [Authorization = "Bearer " & Token]])),
  Pages = List.Generate(() => Get(null), each _ <> null,
    each if [next_cursor] = null then null else Get([next_cursor]), each [results]),
  Rows = Table.FromRecords(List.Combine(Pages))
in
  Rows
```

Token nằm trong file, nên chỉ chia sẻ file với người được phép xem dữ liệu.

## Mã lỗi

| HTTP | `error` | Khi nào |
|---|---|---|
| 400 | `invalid_parameter` | Sai ngày, sai số, quá giới hạn; `message` nói rõ tham số |
| 401 | `authentication_required`, `invalid_token`, `token_expired` | Thiếu token, token sai, đã thu hồi hoặc hết hạn |
| 403 | `insufficient_scope`, `token_owner_not_admin`, `admin_required` | Không đủ quyền |
| 404 | `unknown_report`, `unknown_dataset` | Sai tên; `available` liệt kê tên đúng |

## Thêm bảng hoặc cột

Khai báo trong `DATASETS`. Cột đầu tiên phải là khóa chính vì được dùng làm con trỏ phân trang. Không thêm thông tin khách hàng khi chưa được duyệt.
