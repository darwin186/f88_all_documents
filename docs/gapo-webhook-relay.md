# Webhook Gapo

Nhận sự kiện từ Gapo, lưu nguyên JSON gốc trước khi báo thành công, rồi để Project Ops lấy về theo cơ chế giữ chỗ (lease) và xác nhận từng sự kiện bằng ACK hoặc NACK. Code: `gapo_relay/`.

## Hai loại khóa

| Khóa | Ai dùng | Dùng ở đâu |
|---|---|---|
| Ingress | Gapo | Nằm trong URL webhook |
| Delivery | Project Ops | Header `Authorization: Bearer <token>` khi claim, ACK, NACK |

- Tạo hoặc đổi tại Django Admin → **GAPO Webhook Relay** → **GAPO relay credentials**: nhập lại mật khẩu và gõ `ROTATE`. Các khóa này không nằm ở trang Quản lý API Token.
- Khóa chỉ hiện một lần. Hệ thống chỉ lưu hash, dấu nhận dạng, thời điểm và người đổi. Project Ops không cần khóa ingress.
- Sau khi đổi, khóa liền trước vẫn dùng được trong thời gian gối đầu (mặc định 24 giờ) để không mất sự kiện.
- Chỉ Super Admin và nhóm `gapo_relay_technical` mở được trang khóa; người trong nhóm cần thêm quyền change để đổi khóa. Xem JSON gốc và gửi lại dead letter cũng cần vai trò này. Người vận hành chỉ cần thông tin chung thì cấp quyền xem sự kiện.

## Các endpoint

| Method | Đường dẫn | Việc |
|---|---|---|
| GET | `/integrations/gapo/health/` | Kiểm tra dịch vụ và database, không cần khóa |
| POST | `/integrations/gapo/webhook/{secret}/` | Gapo gửi sự kiện vào |
| POST | `/integrations/gapo/deliveries/claim/` | Lấy một lô sự kiện |
| POST | `/integrations/gapo/deliveries/ack/` | Xác nhận đã xử lý xong |
| POST | `/integrations/gapo/deliveries/nack/` | Báo xử lý lỗi để gửi lại |

Mọi lệnh `POST` cần `Content-Type: application/json` và body là object JSON.

## Gapo gửi sự kiện

Đăng ký với Gapo, giữ dấu `/` ở cuối:

```text
https://ida-chungtu.f88.co/integrations/gapo/webhook/<ingress-secret>/
```

Kết quả gồm `ok`, `event_id`, `duplicate`, `received_at`. Sự kiện gửi lại trả `duplicate: true` và không lưu lần hai. `event_id` lấy từ `id` hoặc `event_id` trong JSON; không có thì tính từ nội dung. Body tối đa 10 MB.

## Lấy sự kiện

```json
{"consumer_id": "project-ops-1", "limit": 50, "lease_seconds": 120}
```

- `consumer_id` bắt buộc, tối đa 200 ký tự.
- `limit` từ 1 đến 100, mặc định 50.
- `lease_seconds` từ 1 đến 3.600, mặc định 120. Hết thời gian này mà chưa ACK thì sự kiện được phát lại.

```json
{
  "lease_token": "3f0c6c1e-0000-4000-8000-000000000000",
  "events": [
    {
      "event_id": "evt-123",
      "event_type": "message_created",
      "received_at": "2026-08-24T20:15:00+07:00",
      "thread_id": "1634226883854",
      "message_id": "65183",
      "attempt_count": 1,
      "payload_sha256": "<sha256 của body gốc>",
      "payload": {}
    }
  ]
}
```

`received_at` là lúc bắt đầu nhận, theo giờ của hệ thống.

## Xác nhận xong (ACK)

```json
{"lease_token": "<lease_token>", "event_ids": ["evt-123"]}
```

Chỉ ACK sau khi Project Ops trả HTTP 200 với `queued=true`. Kết quả có `acknowledged` và `ignored`; `ignored` lớn hơn 0 nghĩa là sự kiện không còn thuộc lượt giữ này.

## Báo lỗi (NACK)

```json
{"lease_token": "<lease_token>", "event_id": "evt-123", "error": "timeout", "http_status": 504}
```

`http_status` không bắt buộc. Kết quả có `status` và `retry_after_seconds`. Thời gian chờ tăng dần sau mỗi lần lỗi; quá số lần tối đa (mặc định 20) thì sự kiện chuyển sang `dead_letter` và không tự phát lại.

## Mã lỗi

| HTTP | `error` | Khi nào |
|---|---|---|
| 400 | `invalid_json`, `object_required`, `invalid_<trường>` | Body hoặc trường sai |
| 401 | `unauthorized` | Thiếu khóa hoặc khóa sai |
| 409 | `lease_not_found` | NACK khi không còn giữ sự kiện |
| 413 | `payload_too_large` | Body quá lớn |
| 415 | `json_required` | Thiếu `Content-Type: application/json` |
| 500 | `database_error` | Lỗi database, nên gửi lại |
| 503 | | `health` không kết nối được database |

## Webhook thử nghiệm

| Method | Đường dẫn | Việc |
|---|---|---|
| POST | `/gapo/webhook/poc/` | Lưu lại sự kiện để xem thử; `GET` để kiểm tra đường dẫn |
| GET | `/gapo/webhook/poc/events/` | Xem các sự kiện gần nhất, cần đăng nhập |

Khóa là biến môi trường `GAPO_WEBHOOK_SECRET`, gửi bằng `X-Gapo-Webhook-Secret` hoặc `Authorization: Bearer`. **Nếu không đặt biến này, ai cũng gửi vào được.** Chỉ dùng để thử; tích hợp thật dùng các endpoint ở trên.

## Vận hành

Tạo bảng trước khi mở endpoint:

```bash
python manage.py check --deploy
python manage.py migrate gapo_relay
```

Biến môi trường. Hai biến đầu chỉ dùng khi chưa tạo khóa trong Django Admin:

```bash
GAPO_RELAY_INGRESS_SECRET=<khóa-trong-url-webhook>
GAPO_RELAY_DELIVERY_TOKEN=<token-khác-cho-project-ops>
GAPO_RELAY_MAX_BODY_BYTES=10485760
GAPO_RELAY_DEFAULT_LEASE_SECONDS=120
GAPO_RELAY_MAX_LEASE_SECONDS=3600
GAPO_RELAY_MAX_BATCH_SIZE=100
GAPO_RELAY_MAX_ATTEMPTS=20
GAPO_RELAY_MAX_BACKOFF_SECONDS=900
GAPO_RELAY_SECRET_GRACE_SECONDS=86400
RELAY_RETENTION_DAYS=30
RELAY_DEAD_LETTER_DAYS=90
```

Dọn sự kiện cũ theo lịch, chạy thử với `--dry-run` trước:

```bash
python manage.py relay_cleanup --dry-run
python manage.py relay_cleanup
```

Ở reverse proxy: tắt access log cho `/integrations/gapo/` vì URL chứa khóa, cho body tối thiểu 10 MB, tắt cache và giữ nguyên body.
