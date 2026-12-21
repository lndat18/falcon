---
name: falcon-domain
description: Kiến thức nghiệp vụ và quy tắc an toàn của falcon — pipeline xử lý email, 6 nhóm party, ranh giới package, quyền riêng tư, nguyên tắc book. Nạp cho mọi agent làm việc trong repo này.
---
# Falcon: nghiệp vụ và quy tắc bắt buộc

Nguồn sự thật đầy đủ là `CLAUDE.md` ở root; file này là bản rút gọn để agent kiểm tra nhanh. Mâu thuẫn thì theo `CLAUDE.md`.

## Pipeline email (một shipment, ví dụ `AE-49270`)

```
(0) làm sạch từng email → (1) gán 1 trong 6 nhóm → (2) gọt dữ liệu theo nhóm → (3) trích xuất, mỗi giá trị kèm số email nguồn (#7)
```

Trọng tâm hiện tại: bước 0-1 phải đúng trước. Lấy giá và book chưa làm. Phần nào đã có, việc kế tiếp và cách đặt tên branch: mục "Trạng thái hiện tại" và "Đặt tên branch" trong `CLAUDE.md`.

## 6 nhóm party (mỗi email đúng một nhóm)

`shipper`, `agency`, `airline`, `warehouse`, `trucker`, `internal`.

- Baylink có mặt là bình thường, không tính. Nhóm tính bằng điểm cho người bên ngoài: được gọi tên trong lời chào +3, người gửi +2, To +1, Cc +0,5; điểm cao nhất thắng.
- Forward: theo người trong header, không theo nội dung được forward.
- Không có bên ngoài → `internal`.
- Hòa điểm → `conflict` để người xem. Người gửi/To lạ mà chưa có nhóm đã biết → `unknown`, không đoán theo Cc.
- Địa chỉ lạ: agent đoán kèm bằng chứng rồi hỏi user; chỉ ghi vào `config/parties.toml` sau khi user xác nhận (giữ comment, dùng `tomlkit`). Domain công cộng (gmail...) chỉ thêm theo địa chỉ.

## Ranh giới package

- `agent` đọc dữ liệu qua `backend`; `backend` và `frontend` KHÔNG import `agent` (web đọc file JSON do agent ghi trong `DATA_DIR`).
- Chiều phụ thuộc chi tiết: `src/falcon/backend/README.md`.

## Quy tắc an toàn (reviewer kiểm từng mục)

1. Không in thân thư email ra log, print, exception message hay PR comment.
2. Nội dung email chỉ được gửi cho Claude (Anthropic) để phân nhóm/trích xuất; không gửi dịch vụ nào khác, ngoại lệ là các portal cần để báo giá/book.
3. Không commit bí mật: `.env`, mật khẩu email, tài khoản portal, cookie/session, `config/parties.toml` (chứa domain khách).
4. Email thiếu thông tin bắt buộc: hỏi user, không tự đoán.
5. Chỉ xử lý đúng shipment ID user yêu cầu.
6. Book là hành động có tiền, khó hoàn tác: không bao giờ book khi chưa có xác nhận rõ của user cho đúng lô hàng, trucker và mức giá; ngay trước khi submit phải lấy lại giá, lệch thì dừng và hỏi.

## Hai loại module (quyết định cách kiểm chứng)

| Loại | Ví dụ | Kiểm chứng |
| --- | --- | --- |
| Xác định | ingestion, threading, tra bảng `parties.toml`, storage | Unit/integration test viết từ spec (tester) |
| Xác suất/LLM | làm sạch, phân nhóm địa chỉ lạ, trích xuất | Eval trên gold set (skill `eval-pipeline`), không test-first |

Spec ghi rõ module thuộc loại nào ở mục 1.

## Môi trường

- Python theo `.python-version`, quản lý bằng `uv`; chạy bằng Docker Compose (`./run.sh`).
- CI (`.github/workflows/ci.yml`, job `checks`): `ruff format --check`, `ruff check`, `mypy src tests`, `pytest -ra` (có Postgres service).
- Gate local của developer cần khớp CI: mypy chạy trên `src tests`.
