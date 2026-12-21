# Hợp đồng project: falcon

Các agent/skill dùng chung đọc file này đầu tiên. Định dạng: xem `project.template.md`.

## Nhận diện

- Tên project: falcon (agent xử lý email theo shipment cho Baylink, đích cuối là book trucker)
- Tài liệu gốc cần đọc: `CLAUDE.md`

## Skill của project

- Quy ước code: `coding-convention` (dùng chung, đọc kèm `lang/python.md`)
- Stack và đường dẫn: `falcon-stack`
- Nghiệp vụ và quy tắc an toàn: `falcon-domain`

## Đường dẫn

- Mã nguồn: `src/falcon/` (`backend/`, `frontend/`, `agent/`)
- Test: `tests/` (`agent/`, `frontend/`, `ingestion/`, `integration/`, `storage/`)
- Spec: `<tên>_spec.md` cạnh package nó mô tả, ví dụ `src/falcon/agent/extraction/threading_spec.md`
- Thư mục spike (ngoài git): `var/spikes/<tên spec>/` (`var/` đã nằm trong `.gitignore`)
- Gold set (ngoài git, chứa email thật): `var/gold/`

## Gate local (khớp CI)

- format: `uv run ruff format --check .`
- lint: `uv run ruff check .`
- typecheck: `uv run mypy src tests scripts`
- test nhanh (theo file): `uv run pytest -m "not integration" <file>`
- test đầy đủ: `uv run pytest -ra` (test `integration` cần `DATABASE_URL`/`TEST_DATABASE_URL`)
- auto-format (hook, theo file): `uv run ruff format {file}`

## Stop gate

Hook `Stop` chạy các lệnh này khi pha là `implement` và có thay đổi chưa commit; đỏ thì không cho dừng (tối đa 3 lần chặn). Chỉ lệnh nhanh, không cần DB.

- `uv run ruff format --check .`
- `uv run ruff check .`
- `uv run mypy src tests scripts`
- `uv run pytest -m "not integration" -q`

## CI

- Nền tảng: github (`.github/workflows/ci.yml`)
- Tên job quyết định: `checks`
- Người push và mở PR: orchestrator
- Merge: user tự làm

## Loại module và cách kiểm chứng

| Loại | Ví dụ ở project này | Kiểm chứng |
| --- | --- | --- |
| Xác định | `backend/ingestion`, `backend/shipments`, `backend/storage`, ghép thread, tra `parties.toml` | test viết từ spec (`tester`, test-first) |
| Xác suất / LLM | làm sạch email, phân nhóm địa chỉ lạ, trích xuất | eval trên gold set (`eval-pipeline`) |

## Giới hạn

- Vòng sửa thường (CI đỏ hoặc review REJECTED) trước khi gọi `debugger`: 2
- Vòng `debugger` tối đa: 2 (sau đó dừng và báo user)
- Tranh chấp test/spec tối đa: 2
- Spike tối đa mỗi spec: 3; mỗi spike tối đa 50 email thật, không in thân thư ra log

## Đường dẫn không bao giờ commit

- `.env`, `.env.*`
- `config/parties.toml`
- `var/`
