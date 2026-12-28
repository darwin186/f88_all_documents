# API đẩy hợp đồng bản mềm

Dùng để gửi hợp đồng từ Web-Ops hoặc script vào module **Kiểm chứng từ bản mềm**, thay cho tải file Excel. Mỗi lần gửi nhận kết quả từng dòng ngay trong phản hồi, không phải chờ xử lý nền. Hợp đồng gửi xong hiện ở `/kiem-ban-mem/`; admin tạo đợt kiểm như bình thường.

Quy tắc chuẩn hóa giống hệt nhập Excel (BRD 6.1), cùng một hàm xử lý. Tài liệu này cũng xem được tại Master Data → APIs. Code: `app_soft_review/api.py`, `app_soft_review/services/importing.py`.

## 1. Tạo token

Admin vào `/master-data/tokens/`, mục **Hợp đồng bản mềm**, đặt tên và chọn thời hạn 30, 90, 180 hoặc 365 ngày.

- Token chỉ hiện một lần; hệ thống chỉ lưu hash.
- Token chỉ có quyền `soft_review:contracts:write`: đẩy hợp đồng và xem kết quả các lần đẩy. Không đọc được danh sách hợp đồng hay kết quả kiểm. Token cấp trước đây cho việc khác không tự có quyền này.
- Token ngừng hoạt động khi hết hạn, bị thu hồi, hoặc người tạo bị khóa hay mất quyền admin.
- Gửi bằng header `Authorization: Bearer <token>` qua HTTPS. Không đặt token trong URL, mã nguồn hay log.

## 2. Các endpoint

| Method | Đường dẫn | Việc |
|---|---|---|
| GET | `/api/soft-review/v1/` | Thử token; xem hạn token, giới hạn, danh sách trường |
| POST | `/api/soft-review/v1/contracts/` | Đẩy từ 1 đến 1.000 hợp đồng |
| GET | `/api/soft-review/v1/imports/{request_id}/` | Xem lại kết quả của một lần đẩy |

Đường dẫn phải có dấu `/` ở cuối.

## 3. Đẩy hợp đồng

```bash
curl -X POST "https://<máy-chủ>/api/soft-review/v1/contracts/" \
  -H "Authorization: Bearer $SOFT_REVIEW_TOKEN" \
  -H "Content-Type: application/json" \
  --data-binary @contracts.json
```

`contracts.json`, mã hóa UTF-8:

```json
{
  "request_id": "webops-2026-12-24-01",
  "source": "web-ops",
  "records": [
    {
      "loan_code": "GNN2612240001",
      "contract_code": "HD2612240001",
      "shop_code": 9304,
      "customer_name": "Nguyễn Văn A",
      "business_date": "2026-12-24",
      "is_tls": "KDML",
      "customer_type": "Mới",
      "is_econtract": 1,
      "package_name": "Vay đăng ký xe máy",
      "customer_name_flag": 1,
      "asset_type_name": "ĐKXM"
    }
  ]
}
```

### Trường của body

| Trường | Bắt buộc | Ý nghĩa |
|---|---|---|
| `records` | Có | Mảng 1 đến 1.000 hợp đồng. Nhiều hơn thì chia thành nhiều lần gửi |
| `request_id` | Không, nên có | Mã của lần gửi, xem mục 5. Tối đa 100 ký tự: chữ không dấu, số và `. _ : -`. Bỏ trống thì hệ thống tự sinh |
| `source` | Không | Tên nguồn, tối đa 100 ký tự, hiện ở Lịch sử nhập. Bỏ trống thì lấy tên token |
| `dry_run` | Không | `true`: kiểm tra đầy đủ nhưng không lưu gì. Mặc định `false` |

### Trường của mỗi hợp đồng

| Trường | Bắt buộc | Quy tắc |
|---|---|---|
| `loan_code` | Có | Mã GNN, tối đa 50 ký tự. **Khóa chống trùng** |
| `contract_code` | Có | Mã hợp đồng, tối đa 50 ký tự |
| `shop_code` | Có | Mã số PGD trong danh mục dùng chung, chỉ phần số: `9304` |
| `customer_name` | Có | Tối đa 255 ký tự |
| `business_date` | Có | `yyyy-mm-dd` hoặc `dd/mm/yyyy` |
| `is_tls` | Có | Chỉ nhận `KDML`; giá trị khác bị loại |
| `customer_type` | Có | `Mới` hoặc `Quay lại`; giá trị khác (ví dụ Đáo) bị loại |
| `customer_name_flag` | Có | `1` chính chủ, `0` không chính chủ |
| `asset_type_name` | Có | `ĐKXM` là xe máy, `ĐK Ô tô` là ô tô; giá trị khác, kể cả trống, xếp vào Khác |
| `is_econtract` | Không | `1` là ký HĐ điện tử. Trống mà gói vay có `CIMB` cũng là điện tử; còn lại là ký giấy |
| `package_name` | Không | Tối đa 255 ký tự |

- So khớp giá trị không phân biệt hoa thường và bỏ khoảng trắng hai đầu.
- Gửi mã dạng chuỗi nếu có số 0 ở đầu.
- Có thể gửi thêm cột khác, tối đa 200 trường mỗi hợp đồng. Chúng được giữ nguyên trong dữ liệu nguồn và có trong file Excel xuất ra. Cột `los_url` dùng làm nút mở LOS nếu tên miền đã được cho phép trong cấu hình.

## 4. Kết quả

`201 Created`:

```json
{
  "request_id": "webops-2026-12-24-01",
  "dry_run": false,
  "replayed": false,
  "received": 3,
  "created": 1,
  "duplicates": 1,
  "rejected": 1,
  "errors": [
    {"row": 2, "loan_code": "GNN2612240001", "code": "duplicate_loan_code", "message": "loan_code đã tồn tại, không ghi đè dữ liệu cũ."},
    {"row": 3, "loan_code": "GNN2612240009", "code": "unknown_shop", "message": "Mã PGD không có trong danh mục dùng chung."}
  ]
}
```

**HTTP 201 không có nghĩa mọi hợp đồng đều được nhập.** Dòng hợp lệ vẫn được lưu dù có dòng khác bị loại, nên luôn đọc `rejected` và `errors`. `received = created + duplicates + rejected`; `row` là thứ tự trong `records`, bắt đầu từ 1.

| `code` của dòng | Nghĩa | Cần làm |
|---|---|---|
| `duplicate_loan_code` | GNN đã có trên hệ thống hoặc lặp trong lần gửi | Thường bỏ qua được |
| `out_of_scope` | `is_tls` hoặc `customer_type` ngoài phạm vi kiểm | Bình thường, không cần sửa |
| `unknown_shop` | Không có PGD này | Kiểm tra mã, hoặc bổ sung danh mục PGD rồi gửi lại |
| `invalid_field` | Thiếu trường, quá dài, sai định dạng | Sửa dòng rồi gửi lại |

Gửi lại các dòng đã sửa bằng `request_id` **mới**. API không cập nhật hay xóa hợp đồng đã nhập: gửi lại GNN cũ với thông tin khác sẽ báo trùng và giữ dữ liệu cũ.

## 5. Gửi lại an toàn

- Mỗi lần gửi được lưu trọn vẹn hoặc không lưu gì. Gặp timeout, mất mạng hay lỗi 5xx thì gửi lại **nguyên nội dung với cùng `request_id`**.
- Nếu lần trước đã lưu, API trả lại kết quả cũ với `"replayed": true` và HTTP 200, không nhập lần hai.
- Cùng `request_id` nhưng `records` khác sẽ bị từ chối với HTTP 409.
- Cũng có thể hỏi `GET /imports/{request_id}/`: 404 nghĩa là chưa lưu.
- Không gửi lại tự động khi gặp lỗi 4xx; phải sửa nguyên nhân trước.

## 6. Lỗi của cả lần gửi

Trả JSON gồm `error` và `message`; không hợp đồng nào được lưu.

| HTTP | `error` | Khi nào |
|---|---|---|
| 400 | `invalid_json`, `invalid_request` | JSON hỏng, sai cấu trúc, quá 1.000 hợp đồng, trường lạ ở body |
| 401 | `authentication_required`, `invalid_token`, `token_expired` | Thiếu token, token sai, đã thu hồi hoặc hết hạn |
| 403 | `insufficient_scope`, `token_owner_not_admin` | Token không có quyền này, hoặc người tạo không còn là admin |
| 404 | `not_found` | Không có lần gửi nào với `request_id` đó |
| 405 | `method_not_allowed` | Sai method |
| 409 | `request_id_conflict` | `request_id` đã dùng cho dữ liệu khác |
| 413 | `payload_too_large` | Nội dung quá lớn (mặc định 2,5 MB); chia nhỏ hơn |

Lỗi 5xx có thể không phải JSON.

## 7. Ví dụ Python

```python
import os
import time

import requests

API = os.environ["SOFT_REVIEW_API_URL"].rstrip("/")  # https://<máy-chủ>/api/soft-review/v1
TOKEN = os.environ["SOFT_REVIEW_TOKEN"]


def push(records, run_id, size=500):
    """Đẩy toàn bộ hợp đồng. Giữ nguyên run_id và records khi chạy lại cùng một lần."""
    total = {"created": 0, "duplicates": 0, "rejected": 0}
    errors = []
    for start in range(0, len(records), size):
        body = {"request_id": f"{run_id}-{start // size + 1}", "source": "web-ops", "records": records[start:start + size]}
        for attempt in range(5):
            try:
                response = requests.post(f"{API}/contracts/", json=body, timeout=60,
                                         headers={"Authorization": f"Bearer {TOKEN}"})
                if response.status_code < 500:
                    break
            except requests.RequestException:
                response = None
            time.sleep(2 ** attempt)
        if response is None:
            raise RuntimeError("Không kết nối được máy chủ.")
        if not response.ok:
            raise RuntimeError(f"HTTP {response.status_code}: {response.text[:300]}")
        result = response.json()
        for key in total:
            total[key] += result[key]
        errors += [{**error, "row": error["row"] + start} for error in result["errors"]]
    return total, errors


if __name__ == "__main__":
    rows = [{
        "loan_code": "GNN2612240001", "contract_code": "HD2612240001", "shop_code": 9304,
        "customer_name": "Nguyễn Văn A", "business_date": "2026-12-24", "is_tls": "KDML", "customer_type": "Mới",
        "is_econtract": 1, "package_name": "Vay đăng ký xe máy", "customer_name_flag": 1, "asset_type_name": "ĐKXM",
    }]
    total, errors = push(rows, run_id="webops-2026-12-24")
    print(total)
    for error in errors:
        print(error["row"], error["loan_code"], error["code"], error["message"])
```

Đọc từ database hay pandas thì đổi ngày sang chuỗi `yyyy-mm-dd` và ô trống (`NaN`) sang `None` trước khi gửi.

## 8. Vận hành

- Triển khai: chạy `python manage.py migrate app_soft_review` (migration `0002_api_import`). Không cần Celery hay cấu hình mới.
- Mỗi lần đẩy có một dòng trong Lịch sử nhập ở màn Nhập dữ liệu, kèm file các dòng bị loại. Người nhập là người tạo token.
- Nên chạy mỗi ngày sau khi Web-Ops chốt dữ liệu ngày trước, vì danh sách mặc định hiện ngày hôm qua. Chạy chồng ngày vẫn an toàn vì GNN không nhập hai lần.
- Lần đầu nên gửi `dry_run: true` để soát mã PGD và các dòng bị loại.
