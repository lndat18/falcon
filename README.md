# falcon

Gom email theo từng lô hàng (`AE-xxxxx`) vào PostgreSQL và xem trên web.

## Chạy 24/7 bằng Docker

Chép `.env.example` thành `.env`, điền `IMAP_*`, `POSTGRES_PASSWORD`, `DATABASE_URL`,
`SYNC_SINCE`, `DATA_DIR`, `DATA_DIR_HOST`. Rồi từ thư mục gốc:

```bash
docker compose up -d --build   # build và chạy postgres, migrate, sync, web
```

Web ở http://127.0.0.1:8000, chỉ mở trên máy này. Dòng chữ góc trên bên phải cho biết lần sync
gần nhất; chuyển đỏ khi quá 15 phút (hoặc 3 chu kỳ) không sync được. `/health` trả JSON tương tự.

| Lệnh | Việc |
| --- | --- |
| `docker compose up -d --build` | Chạy lại sau khi sửa code (tự migrate) |
| `docker compose ps` | Xem trạng thái |
| `docker compose logs -f sync` | Xem log sync |
| `docker compose stop` / `start` | Tắt / bật lại |

Container tự khởi động lại khi lỗi và khi Docker Desktop bật lên. Docker Desktop chỉ chạy sau
khi đăng nhập Windows, nên sau khi máy khởi động lại phải có người đăng nhập.

Trong WSL không có lệnh `docker` thì dùng `docker.exe compose ...`.

## Chạy tay (khi phát triển)

Postgres vẫn chạy bằng Docker. Đang chạy bản Docker thì web tay dùng cổng khác
(`uv run falcon web --port 8001`); sync tay và sync Docker không chạy chồng nhau (có khóa).

```bash
docker compose up -d --wait postgres  # chỉ chạy PostgreSQL
uv sync
uv run falcon db migrate     # tạo bảng
uv run falcon mail folders   # xem tên folder thật; mặc định sync mọi folder trừ SYNC_EXCLUDE_FOLDERS (config/sync.toml)
uv run falcon sync           # lấy email (thêm --loop để chạy định kỳ)
uv run falcon web            # http://127.0.0.1:8000
```

`uv run falcon sync --full` quét lại từ đầu, dùng sau khi lùi `SYNC_SINCE`.

Sau khi cập nhật code có migration mới, chạy `uv run falcon db migrate` (bản Docker tự chạy). Mail lưu trước
migration `002`, `003`, `004` cần thêm `uv run falcon sync --full` để có màu, định dạng, ảnh nhúng và tên người gửi/nhận.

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
