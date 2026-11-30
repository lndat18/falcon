# falcon

Gom email theo từng lô hàng (`AE-xxxxx`) vào PostgreSQL và xem trên web.

## Chạy

1. Chép `.env.example` thành `.env`, điền `IMAP_*`, `POSTGRES_PASSWORD`, `DATABASE_URL`,
   `SYNC_SINCE`.
2. Từ thư mục gốc:

```bash
docker compose up -d --wait  # chạy PostgreSQL
uv sync
uv run falcon db migrate     # tạo bảng
uv run falcon mail folders   # xem tên folder thật, sửa SYNC_FOLDERS nếu cần
uv run falcon sync           # lấy email (thêm --loop để chạy định kỳ)
uv run falcon web            # http://127.0.0.1:8000
```

`uv run falcon sync --full` quét lại từ đầu, dùng sau khi lùi `SYNC_SINCE`.

## PostgreSQL (Docker)

| Lệnh | Việc |
| --- | --- |
| `docker compose ps` | Xem trạng thái |
| `docker compose logs postgres` | Xem log |
| `docker compose stop` / `start` | Tắt / bật lại, giữ dữ liệu |
| `docker compose exec postgres psql -U falcon -d falcon` | Mở psql |
| `docker compose down -v` | **Xóa toàn bộ dữ liệu** |

`POSTGRES_PASSWORD` chỉ có tác dụng ở lần tạo dữ liệu đầu tiên; đổi giá trị trong `.env` sau đó
không đổi mật khẩu trong database.

## Kiểm tra

```bash
uv run pytest
TEST_DATABASE_URL=postgresql://... uv run pytest   # kèm test PostgreSQL thật
uv run ruff check . && uv run mypy src tests scripts
```

Cấu trúc code: [src/falcon/backend/README.md](src/falcon/backend/README.md).
