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
- typecheck: `uv run mypy src tests`
- test nhanh (theo file): `uv run pytest -m "not integration" <file>`
- test đầy đủ: `uv run pytest -ra` (test `integration` cần `DATABASE_URL`/`TEST_DATABASE_URL`)
- auto-format (hook, theo file): `uv run ruff format {file}`

## Stop gate

Hook `Stop` chạy các lệnh này khi pha là `implement` và có thay đổi chưa commit; đỏ thì không cho dừng (tối đa 3 lần chặn). Chỉ lệnh nhanh, không cần DB.

- `uv run ruff format --check .`
- `uv run ruff check .`
- `uv run mypy src tests`
- `uv run pytest -m "not integration" -q`

## Đặt tên branch

`<chức năng>_<code|llm>_<mô tả>`; `code`/`llm` là cách làm của chức năng mà branch phục vụ, không phải loại module (xem `CLAUDE.md`). Áp dụng cả cho tham số branch của `develop-cycle`.

## Cập nhật tiến độ

- Nơi ghi: mục "Trạng thái hiện tại" trong `CLAUDE.md`.
- Khi nào: ngay trong branch của feature, trước khi mở PR, để tiến độ vào `main` cùng lúc PR được merge. Áp dụng cả khi không chạy `develop-cycle`.
- CI kiểm tra: `.github/workflows/progress.yml` đỏ khi PR sửa `src/` mà không sửa `CLAUDE.md`. PR không đổi tiến độ thì gắn nhãn `no-progress`.
- Cách ghi: viết lại như thể PR đã merge. Chuyển feature sang "Đã có trên `main`", bỏ nó khỏi "Việc kế tiếp", xóa dòng đã lỗi thời (kể cả ở mục Kiến trúc nếu cấu trúc đổi). Không ghi nhật ký thay đổi (git đã giữ), không ghi tên hay domain khách.

## CI

- Nền tảng: github (`.github/workflows/ci.yml`)
- Tên job quyết định: `checks`
- Người push và mở PR: orchestrator
- Merge: user tự làm
- **Sau khi mở PR, hoặc push thêm vào PR đang mở** (cả khi không chạy `develop-cycle`): chạy `gh pr checks <PR> --watch`, không coi PR là xong khi chưa xanh đủ mọi job (`checks`, `docker`, `progress`).
  - Job đỏ: đọc log (`gh run view <run> --log-failed`), tìm nguyên nhân gốc, sửa theo quyền sở hữu (mã nguồn: phiên chính; thư mục test: gọi `tester`), chạy lại 4 gate local, push, chờ xanh lại.
  - Báo user ngắn gọn: job nào đỏ, nguyên nhân, đã sửa gì (commit nào), trạng thái hiện tại. Không im lặng sửa, không nói "sẵn sàng merge" khi còn job đỏ hay đang chờ.
  - Vượt giới hạn vòng sửa ở mục "Giới hạn" thì gọi `debugger`, rồi dừng và báo user.
  - Trước khi viết mô tả PR, kiểm tra luật CI áp dụng cho PR (vd. `progress.yml` đòi sửa `CLAUDE.md` khi PR sửa `src/`); không ghi "không cần" khi chưa kiểm tra.

## Loại module và cách kiểm chứng

| Loại | Ví dụ ở project này | Kiểm chứng |
| --- | --- | --- |
| Xác định | `backend/ingestion`, `backend/shipments`, `backend/storage`, ghép thread, tra `parties.toml` | test viết từ spec (`tester`, test-first) |
| Xác suất / LLM | phân nhóm địa chỉ lạ, rubric cho Haiku, trích xuất; làm sạch email đo trên gold set | eval trên gold set (`eval-pipeline`) |

## Giới hạn

- Vòng sửa thường (CI đỏ hoặc review REJECTED) trước khi gọi `debugger`: 2
- Vòng `debugger` tối đa: 2 (sau đó dừng và báo user)
- Tranh chấp test/spec tối đa: 2
- Spike tối đa mỗi spec: 3; mỗi spike tối đa 50 email thật, không in thân thư ra log

## Đường dẫn không bao giờ commit

- `.env`, `.env.*`
- `config/parties.toml`
- `var/`
