# API nội bộ của giao diện

Các API do màn hình trong hệ thống gọi. Tài liệu này để tra cứu và bảo trì. **Không dùng cho tích hợp:** chúng cần phiên đăng nhập, không nhận token và có thể đổi theo giao diện.

## Quy ước

- Cần đăng nhập. Chưa đăng nhập thì bị chuyển về trang đăng nhập.
- Lệnh `POST` cần header `X-CSRFToken` và body JSON.
- Lỗi trả `error` là câu tiếng Việt để hiện cho người dùng. HTTP 400: dữ liệu sai; 403: không có quyền; 404: không tìm thấy; 409: dữ liệu đã thay đổi hoặc người khác đang xử lý.

## Nhận chứng từ

Dành cho admin và checker.

| Method | Đường dẫn | Việc | Dữ liệu gửi |
|---|---|---|---|
| POST | `/api/folder/receive-v2/` | Nhận quyển, gán vào thùng | `folder_id`, `folder_status_id`, `package_code`, `received_date`, `issue_type_ids`, `redirect_url` |
| GET | `/api/folder/{folder_id}/appointment-v2/` | Xem lịch hẹn và 30 lần thay đổi gần nhất | |
| POST | `/api/folder/{folder_id}/appointment-v2/` | Hẹn, đổi hoặc hủy lịch nhận quyển | `action` là `schedule` hoặc `cancel`; `appointment_date`, `reason` |
| POST | `/api/folder/{folder_id}/note/` | Sửa ghi chú quyển; trống để xóa | `note` |
| POST | `/api/document/{document_id}/note/` | Sửa ghi chú chứng từ; trống để xóa | `note` |

Khi nhận quyển, bắt buộc có `folder_id`, `folder_status_id` và `package_code`; loại thùng phải khớp loại quyển; bỏ trống `received_date` thì lấy giờ hiện tại.

## Thùng

Tạo, sửa và chuyển thùng dành cho admin và checker. Hai API gợi ý mã dùng được với mọi tài khoản đã đăng nhập.

| Method | Đường dẫn | Việc | Dữ liệu gửi |
|---|---|---|---|
| POST | `/api/packages/create-v2/` | Tạo thùng | `package_code`, `region_code`, `partner_id`, `partner_package_code`, `folder_type_id` |
| POST | `/api/package/{package_id}/partner/` | Gán đối tác, mã thùng đối tác, trạng thái | `partner_id`, `partner_package_code`, `status_id` |
| POST | `/api/package/{package_id}/note/` | Sửa ghi chú thùng | `note` |
| POST | `/api/package/{package_id}/transfer/` | Chuyển toàn bộ sang thùng khác | `target_package_code`, `reason`, `confirm` |
| GET | `/api/package-codes/suggest/` | Gợi ý hoặc kiểm tra mã thùng | `q`, `package_type`, `recent=1`, `check` |
| GET | `/api/partner-package-codes/suggest/` | Gợi ý mã thùng đối tác | `q` |

- Trạng thái thùng đối tác chỉ đi theo luồng trong kho → đã xuất → đã trả về → đã xuất. Thùng đã xuất hoặc trả về thì chỉ admin đổi được trạng thái.
- Chuyển thùng: không có `confirm: true` thì chỉ trả bản xem trước, chưa chuyển gì.

## Mượn chứng từ

| Method | Đường dẫn | Việc | Dữ liệu gửi |
|---|---|---|---|
| GET | `/api/borrow-contact-recipients/search/` | Tìm người liên hệ theo tên, mã nhân viên, email hoặc số điện thoại, tối đa 20 kết quả. Dành cho admin và checker | `q`, `selected_id` |

Tạo yêu cầu mượn từ hệ thống khác: xem [API tạo yêu cầu mượn](borrow-request-api.md).

## Giao dịch bảo đảm

Cần quyền vào màn Giao dịch bảo đảm.

| Method | Đường dẫn | Việc | Dữ liệu gửi |
|---|---|---|---|
| GET | `/api/gddb/dashboard/` | Số liệu dashboard | Bộ lọc của màn dashboard |
| POST | `/api/gddb/{registration_id}/claim/` | Nhận, gia hạn hoặc trả hồ sơ | `action` là `claim`, `heartbeat` hoặc `release` |
| POST | `/api/gddb/claims/bulk/` | Nhận hoặc gia hạn nhiều hồ sơ | `action` là `claim` hoặc `heartbeat`; `registration_ids` |
| POST | `/api/gddb/{registration_id}/update/` | Lưu kết quả đăng ký | `gddb_status`, `registered_identity_id`, `reason`, `status_change_reason`, `postmini_updated`, `note`, `previous_application_no`, `it_ticket_code`, `pgd_note` |
| POST | `/api/gddb/{registration_id}/note/` | Sửa ghi chú, tối đa 5.000 ký tự | `note` |
| POST | `/api/gddb/{registration_id}/postmini/` | Cập nhật PosMini, chỉ với hồ sơ đã đăng ký | `postmini_updated`, `note` |
| POST | `/api/gddb/gapo-group/send/` | Admin gửi thông báo vào nhóm Gapo; trả 202 khi đã vào hàng đợi | `message`, tối đa 5.000 ký tự |

- Trừ admin, phải nhận hồ sơ trước khi sửa. Lượt giữ có thời hạn; màn hình gọi `heartbeat` để gia hạn.
- Nhận hàng loạt tối đa 50 hồ sơ, cùng batch và cùng nguồn vay.
- `gddb_status` nhận `registered` (cần `registered_identity_id`) hoặc `not_registered` (cần `reason` trong danh mục). Đổi giữa hai trạng thái này cần `status_change_reason`.

Đẩy hồ sơ từ hệ thống khác: xem [API intake giao dịch bảo đảm](gddb-intake-api.md).

## PGD phản hồi lỗi chứng từ

PGD không đăng nhập mà dùng link riêng; `raw_token` là mã trong link. Vẫn cần `X-CSRFToken`.

| Method | Đường dẫn | Việc | Dữ liệu gửi |
|---|---|---|---|
| POST | `/error-campaigns/api/respond/{raw_token}/autosave/` | Lưu nháp phản hồi | `changes`: mảng gồm `error_uid`, `answer_code`, `note`, `answer_payload`, `version_no` |
| POST | `/error-campaigns/api/respond/{raw_token}/submit/` | Nộp phản hồi; gọi lại vẫn trả lần nộp đầu | `idempotency_key`, tối đa 100 ký tự |

HTTP 409: người khác vừa sửa, xem `conflicts`. HTTP 410: link không dùng được. HTTP 423: đã khóa, chỉ xem.

## Đo thời gian làm việc

| Method | Đường dẫn | Việc |
|---|---|---|
| POST | `/api/heartbeat/` | Trình duyệt gọi mỗi 60 giây để ghi nhận người dùng đang hoạt động; không cần body |
