# Kéo bảng về database BI

Database BI gọi API qua HTTPS để lấy dữ liệu và tự cập nhật bản sao của mình. Không cần PAM, trigger, hay thay đổi database nguồn. Code: `app_documents/bi_tables.py`. Script bên nhận: `scripts/bi_sync.py`.

## Bắt đầu

1. Super Admin tạo token tại `/master-data/tokens/`, mục **Báo cáo chứng từ**, chọn **Kéo bảng về database BI** và thời hạn (30, 90, 180 hoặc 365 ngày; mặc định 90).
2. Chép `scripts/bi_sync.py` sang máy BI, cài `pip install requests psycopg2-binary`.
3. Đặt biến môi trường rồi chạy:

```powershell
$env:BI_API_URL = "https://<máy-chủ>/api/reports/v1/"
$env:BI_API_TOKEN = "<token>"
$env:BI_TARGET_DSN = "postgresql://user:pass@host:5432/bi"
python bi_sync.py --every 300
```

Script tự tạo schema `f88_documents` và các bảng. Bảng `_sync_state` cho biết mỗi bảng đồng bộ lúc nào và nguồn có bao nhiêu dòng. Database đích phải là PostgreSQL. Tài khoản đích cần quyền tạo schema.

## Cách hoạt động

- **Thêm và sửa:** mỗi dòng PostgreSQL có cột hệ thống `xmin`, là mã giao dịch ghi dòng đó lần cuối. API trả các dòng có `xmin` từ mốc `since` trở đi, nên bắt được cả `.update()`, bulk và SQL chạy tay.
- **Không sót giao dịch đang mở:** mốc là giao dịch cũ nhất còn chạy khi bắt đầu đọc, nên vài dòng có thể được gửi lại. Ghi đè theo khóa chính nên không bị trùng.
- **Xóa:** khi số dòng hai bên lệch, script lấy danh sách khóa và xóa dòng thừa. Nếu cùng lúc có dòng thêm và dòng xóa trong khi đang đọc, dòng xóa được xử lý ở lượt sau.
- **Tự tải lại toàn bộ:** khi cột thay đổi, database nguồn được khôi phục, hoặc mã giao dịch đi hết vòng.
- Mỗi bảng ghi trong một giao dịch. Các bảng đồng bộ lần lượt nên hai bảng có thể lệch nhau vài giây.

Mỗi lượt, nguồn phải quét các bảng một lần để tìm dòng mới. Nên chạy cách nhau từ 5 phút và theo dõi tải của database khi mới bật.

## Dữ liệu không có trong API

- Không bao giờ có: mật khẩu, token, link truy cập, phiên đăng nhập, webhook và tin nhắn thô. Xem `EXCLUDED_TABLES` và `SECRET`.
- Cần thêm quyền `tables:personal:read`: tên khách hàng, email, điện thoại, ngày sinh, biển số, ghi chú tự do và mọi cột JSON. Xem `PERSONAL`.
- `omitted_columns` trong kết quả liệt kê các cột đã bỏ.
- Ảnh và tệp đính kèm chỉ có đường dẫn, không có nội dung.
- Bảng trong database nhưng không khai báo trong Django không xuất hiện.

Bảng mới tự động có trong API. Khi thêm cột bí mật mà tên không khớp `SECRET`, phải bổ sung ở đó trong cùng commit.

## Endpoint (GET, `Authorization: Bearer <token>`)

| Đường dẫn | Nội dung |
|---|---|
| `/api/reports/v1/tables/` | Danh sách bảng, khóa chính, cột và kiểu |
| `/api/reports/v1/tables/<bảng>/` | Dòng dữ liệu; tham số `since`, `after`, `limit` (tối đa 10.000) |
| `/api/reports/v1/tables/<bảng>/keys/` | Mọi khóa chính; tham số `after`, `limit` (tối đa 50.000) |

Nếu tự viết bên nhận:

1. Gọi không có `since` để lấy toàn bộ. Giữ `next_since` của **trang đầu tiên**.
2. Khi `next_after` khác `null`, gọi lại cùng `since` với `after=<next_after>`.
3. Lần sau gửi `since` đã giữ. `mode` là `changes` thì ghi đè theo khóa chính; là `full` thì coi như tải lại từ đầu.
4. Số dòng khác `total` thì gọi `keys/` và xóa dòng không còn trong đó.

Token ngừng hoạt động khi hết hạn, khi bị thu hồi hoặc khi người tạo không còn là Super Admin.

## Đổi token khi sắp hết hạn

Script in cảnh báo từ 14 ngày trước hạn; trang token cũng ghi **Sắp hết hạn**. Hai token dùng song song được nên không phải dừng đồng bộ:

1. Tạo token mới với tên khác.
2. Đổi `BI_API_TOKEN` ở máy BI và khởi động lại script.
3. Khi cột **Dùng gần nhất** của token mới đã có giờ, thu hồi token cũ.

Nếu để quá hạn, script báo lỗi 401 và dữ liệu BI dừng ở lần đồng bộ cuối. Đổi token xong, script chạy tiếp từ mốc cũ, không phải tải lại.
