# API intake giao dịch bảo đảm

Đẩy hồ sơ giao dịch bảo đảm (GDĐB) đã xử lý vào hệ thống. Hiện dùng cho flow Prefect `f88_product_pool`. Code: `api_gddb_intake` trong `app_documents/views.py`, quy tắc nhập trong `app_documents/gddb.py`. Màn hình: `/giao-dich-dam-bao/`.

## Xác thực

- Super Admin tạo token tại `/master-data/tokens/`, mục **Giao dịch bảo đảm**, và gán cho một tài khoản. Lần nhập được ghi theo tài khoản đó.
- Gửi một trong hai header: `Authorization: Bearer <token>` hoặc `X-GDDB-Token: <token>`.
- Token ngừng hoạt động khi bị thu hồi hoặc khi tài khoản được gán bị khóa. Loại token này không có thời hạn.
- Biến môi trường `GDDB_INTAKE_TOKEN` của máy chủ, nếu có đặt, cũng được chấp nhận như một token. Lần nhập khi đó không ghi người thực hiện.

## Gửi dữ liệu

`POST /api/gddb/intake/`

```bash
curl -X POST "https://<máy-chủ>/api/gddb/intake/" \
  -H "Authorization: Bearer $GDDB_TOKEN" \
  -H "Content-Type: application/json" \
  --data-binary @records.json
```

```json
{
  "source_type": "prefect",
  "source_url": "f88_product_pool",
  "records": [
    {
      "contract_code": "HD001",
      "license_plate": "30A12345",
      "chassis_number": "RLH0001",
      "engine_number": "E123",
      "asset_type": "Ô tô",
      "gddb_status": "pending",
      "contract_status": "Đang vay",
      "source_created_date": "2026-06-18",
      "disbursement_date": "2026-06-18",
      "shop_name": "PGD Hà Nội",
      "disbursement_source": "Prefect",
      "postmini_updated": "Chưa cập nhật",
      "source_system": "f88_product_pool",
      "external_ref": "optional-id"
    }
  ]
}
```

- `source_type` và `source_url` chỉ để truy vết nguồn, có thể bỏ trống.
- Có thể gửi thẳng một mảng hồ sơ thay cho object.
- Có thể gửi `excel_url` thay cho `records`: máy chủ tải file Excel ở địa chỉ đó và đọc sheet đầu tiên.

## Trường của mỗi hồ sơ

| Trường | Bắt buộc | Quy tắc |
|---|---|---|
| `contract_code` | Có | Mã hợp đồng, **khóa chống trùng**. Thiếu thì dòng bị tính lỗi |
| `license_plate`, `chassis_number`, `engine_number` | Không | Biển số, số khung, số máy |
| `asset_type` | Không | Ví dụ Ô tô, Xe máy; trống thì hiện là Chưa xác định |
| `gddb_status` | Không | `pending`, `registered`, `not_registered` hoặc tiếng Việt tương ứng. Giá trị khác được coi là `pending` |
| `contract_status`, `shop_name`, `disbursement_source` | Không | Trạng thái hợp đồng, tên PGD, nguồn giải ngân |
| `source_created_date`, `disbursement_date`, `previous_registration_date` | Không | Nên dùng `YYYY-MM-DD`. Cũng nhận `dd/mm/YYYY`, `dd-mm-YYYY` và số ngày của Excel. Ngày sai được để trống, không báo lỗi |
| `postmini_updated` | Không | `Chưa cập nhật`, `Đã cập nhật`, `Đã cập nhật 1 dòng`. Trống thì là `Chưa cập nhật` |
| `reason`, `note`, `pgd_note`, `it_ticket_code` | Không | Lý do, ghi chú, ghi chú PGD, mã ticket IT |
| `previous_application_no`, `registered_by_name` | Không | Số đơn cũ, định danh người đăng ký |
| `source_user`, `source_system`, `external_ref` | Không | Truy vết nguồn, không dùng để chống trùng |

## Quy tắc trùng

So theo mã hợp đồng sau khi viết hoa và bỏ khoảng trắng:

- **Chưa có:** tạo hồ sơ mới.
- **Đã có, chưa đăng ký:** cập nhật bằng dữ liệu mới. Trạng thái đăng ký được giữ nguyên. **Trường không gửi sẽ bị xóa trống**, trừ `postmini_updated`, nên luôn gửi đủ trường.
- **Đã có, đã đăng ký (`registered`):** bỏ qua, không thay đổi gì.

## Kết quả

```json
{
  "success": true,
  "batch_id": 123,
  "total_rows": 10,
  "created_rows": 7,
  "updated_rows": 2,
  "skipped_rows": 0,
  "duplicate_rows": 0,
  "error_rows": 1,
  "summary": {"errors": [{"row": 4, "error": "Thiếu mã hợp đồng"}]}
}
```

`success: true` không có nghĩa mọi dòng đều được nhập, nên luôn xem `error_rows`. `summary.errors` liệt kê tối đa 50 lỗi đầu. Xem lại các lần nhập ở màn Giao dịch bảo đảm, mục Quản lý batch.

## Mã lỗi

| HTTP | `error` | Cần làm |
|---|---|---|
| 403 | `Unauthorized` | Thiếu token, token sai, đã thu hồi hoặc tài khoản được gán bị khóa |
| 400 | `Payload JSON không hợp lệ.` | Sửa JSON |
| 400 | `records phải là một danh sách.` | Gửi `records` là mảng |
| 400 | `Không đọc được Excel URL: …` | Kiểm tra địa chỉ và file |
