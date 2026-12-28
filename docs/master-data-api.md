# API danh mục PGD

Đọc và cập nhật danh mục phòng giao dịch (PGD), trưởng PGD và bộ quản lý. Code: `app_documents/master_data.py`. Màn hình: `/master-data/`.

## Xác thực

Có hai cách, không truy cập ẩn danh:

- **Token, cho tích hợp máy với máy:** `Authorization: Bearer <token>`, không cần cookie hay CSRF. Tạo tại `/master-data/tokens/`, mục **Master Data · PGD**.
- **Phiên đăng nhập của admin hoặc Super Admin:** `PATCH` cần thêm header `X-CSRFToken`.

| Quyền | Dùng cho |
|---|---|
| `master_data:shops:read` | `GET` |
| `master_data:shops:write` | `PATCH` |

- Hai quyền độc lập; chọn cả hai nếu cần đọc và ghi.
- Token chỉ hiện một lần, hệ thống chỉ lưu hash. Thu hồi có hiệu lực ngay.
- Người tạo token phải còn hoạt động và còn quyền admin.
- Gửi `Authorization` sai thì API trả lỗi, không chuyển sang dùng phiên đăng nhập.
- Token GDĐB và quyền intake `master_data:write` không dùng được cho API này. Token không vào được màn quản trị.

## Các endpoint

| Method | Đường dẫn | Việc |
|---|---|---|
| GET | `/api/master-data/v1/shops/` | Danh sách, 100 PGD mỗi trang |
| GET | `/api/master-data/v1/shops/{shop_id}/` | Chi tiết một PGD và orgchart |
| PATCH | `/api/master-data/v1/shops/{shop_id}/` | Cập nhật các trường được gửi |

`shop_id` là khóa chính, không phải `shop_code`.

Tham số của danh sách, ví dụ `?q=4303&active=true&page=1`:

- `q`: mã PGD, tên, email, hoặc tên, mã nhân viên, email của trưởng PGD.
- `active`: `true` hoặc `false`; bỏ qua để lấy cả hai.
- `page`: số trang.

## Cập nhật PGD

```bash
curl -X PATCH "https://<máy-chủ>/api/master-data/v1/shops/123/" \
  -H "Authorization: Bearer $MASTER_DATA_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"shop_email": "pgd@example.com"}'
```

Trường không gửi được giữ nguyên. Gửi trường lạ thì cả yêu cầu bị từ chối.

| Trường | Quy tắc |
|---|---|
| `shop_email` | Email tối đa 100 ký tự; chuỗi trống để xóa |
| `shop_manager_name` | Tên trưởng PGD |
| `shop_manager_employee_code` | Mã nhân viên trưởng PGD, bắt đầu bằng F |
| `shop_manager_email` | Email tối đa 254 ký tự; muốn có email thì phải có tên và mã nhân viên |
| `is_shop_active` | `true` hoặc `false`. Tắt thì ghi ngày đóng cửa là hôm nay, bật lại thì xóa ngày đóng cửa |
| `manager_id` | Bộ quản lý QLKV/QLV đang hiệu lực, tách biệt với trưởng PGD |

Không xóa PGD và không sửa thông tin cá nhân của quản lý qua API.

## Kết quả

Danh sách trả `count`, `page`, `pages`, `results`. Chi tiết và `PATCH` trả một PGD:

```json
{
  "shop_id": 123,
  "shop_code": 4303,
  "shop_name": "PGD ví dụ",
  "shop_email": "pgd@example.com",
  "is_shop_active": true,
  "shop_manager_name": "Nguyễn Văn A",
  "shop_manager_employee_code": "F12345",
  "shop_manager_email": "truong-pgd@example.com",
  "shop_closed_date": null,
  "manager_id": 456,
  "orgchart": {
    "manager_code": "QLV001QLKV001",
    "is_current": true,
    "area_manager": {"name": "…", "email": "…", "is_active": true},
    "region_manager": {"name": "…", "email": "…", "is_active": true}
  }
}
```

- `is_current` chỉ cho biết bộ quản lý còn hiệu lực; xem thêm `is_active` của từng người.
- `is_active` là `null` khi chỉ có thông tin cũ, chưa gắn với danh mục quản lý.

## Mã lỗi

| HTTP | Khi nào |
|---|---|
| 400 | Dữ liệu sai hoặc có trường không hỗ trợ |
| 401 | Thiếu xác thực, token sai hoặc đã thu hồi |
| 403 | Token thiếu quyền, người tạo không còn là admin, hoặc CSRF sai |
| 404 | Không có PGD |
| 405 | Sai method |

Lỗi CSRF và 404 có thể trả HTML thay vì JSON. Mỗi thay đổi được ghi trong Django Admin LogEntry, gồm người thực hiện, `token_id` và giá trị trước, sau.

## Nhập và xuất Excel

Chỉ dùng được khi đăng nhập bằng tài khoản admin, không dùng được bằng token.

| Method | Đường dẫn | Việc |
|---|---|---|
| POST | `/master-data/jobs/` | Form `kind=export`, hoặc multipart `kind=import` và `file=<xlsx>` |
| GET | `/master-data/jobs/{job_id}/` | Trạng thái và tiến độ |
| GET | `/master-data/jobs/{job_id}/download/` | Tải file xuất hoặc báo cáo lỗi |

- File xuất có toàn bộ PGD, không theo bộ lọc. Chỉ sửa `shop_email`, `is_shop_active` (TRUE/FALSE) và `manager_id` ở sheet PGD. Sheet Manager liệt kê ID và hiệu lực để tra cứu.
- Giữ nguyên mã PGD và cột ẩn `_snapshot`. Bỏ dòng không làm xóa PGD; nhập không tạo PGD mới.
- Tối đa 10 MB, 10.000 dòng, chỉ `.xlsx`.
- Một dòng lỗi thì cả file bị từ chối. Tải báo cáo lỗi, sửa hoặc xuất lại rồi nhập lại.
- Cả hệ thống chỉ chạy một lượt xuất và một lượt nhập cùng lúc. Yêu cầu trùng trả 409 kèm mã job đang chạy.
- Xử lý bằng Celery. Job đứng quá 20 phút thì kiểm tra worker rồi tải lại trang.
