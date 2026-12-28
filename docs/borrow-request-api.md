# API tạo yêu cầu mượn chứng từ

Cho hệ thống khác tạo yêu cầu mượn chứng từ. Yêu cầu mới ở trạng thái **Chờ xử lý** và hiện ở màn quản lý yêu cầu mượn. Code: `api_borrow_request_create` trong `app_documents/views.py`.

## Xác thực

- Gửi header `X-API-KEY: <khóa>`.
- Khóa là biến môi trường `BORROW_REQUEST_API_KEY` trên máy chủ. Đây là một khóa dùng chung, không tạo hay thu hồi được ở trang Quản lý API Token. Muốn đổi khóa thì sửa biến môi trường rồi khởi động lại dịch vụ.
- Chưa cấu hình khóa thì API trả 503 và không nhận yêu cầu nào.

## Tạo yêu cầu

`POST /api/borrow-requests/`

```bash
curl -X POST "https://<máy-chủ>/api/borrow-requests/" \
  -H "X-API-KEY: $BORROW_REQUEST_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "borrower_id": 123,
    "needed_date": "2026-12-30",
    "ticket_code": "TICKET-001",
    "contact_email": "nguoi-muon@example.com",
    "note": "Mượn để đối chiếu",
    "source_system": "ticket",
    "external_ref": "REQ-001"
  }'
```

| Trường | Bắt buộc | Ý nghĩa |
|---|---|---|
| `borrower_id` | Có | Khóa chính (`shop_id`) của đơn vị mượn trong danh mục PGD, không phải `shop_code` |
| `needed_date` | Có | Ngày cần chứng từ, `YYYY-MM-DD` |
| `appointment_date` | Không | Ngày hẹn, `YYYY-MM-DD` |
| `contact_recipient_id` | Không | ID người liên hệ trong danh bạ nhận bưu phẩm. Nếu hợp lệ, tên, mã nhân viên, email và số điện thoại lấy theo danh bạ |
| `contact_email`, `contact_phone` | Không | Thông tin liên hệ khi không có trong danh bạ; số điện thoại tối đa 30 ký tự |
| `reference_code` | Không | Mã tham chiếu, tối đa 50 ký tự |
| `ticket_code` | Không | Mã ticket, tối đa 100 ký tự |
| `note` | Không | Ghi chú |
| `source_system` | Không | Tên hệ thống gửi, tối đa 50 ký tự |
| `external_ref` | Không | Mã yêu cầu ở hệ thống gửi, tối đa 100 ký tự |

Nếu phòng ban của người liên hệ trùng tên một đơn vị chỉ dùng để mượn, đơn vị đó được dùng thay cho `borrower_id`.

## Kết quả

```json
{"success": true, "request_id": 456}
```

**API không chống trùng.** Gửi lại sau khi timeout có thể tạo hai yêu cầu, kể cả khi `external_ref` giống nhau. Trước khi gửi lại, hãy kiểm tra trên màn quản lý yêu cầu mượn.

## Mã lỗi

| HTTP | `error` | Khi nào |
|---|---|---|
| 400 | `borrower_id and needed_date are required.` | Thiếu trường bắt buộc |
| 400 | `Invalid request` | Không phải `POST` |
| 401 | `Unauthorized` | Thiếu khóa hoặc khóa sai |
| 404 | `Borrower not found.` | Không có đơn vị mượn |
| 503 | `API key not configured.` | Máy chủ chưa đặt khóa |

Sai định dạng ngày hoặc vượt độ dài hiện trả lỗi 500 thay vì 400, nên hãy kiểm tra trước khi gửi.
