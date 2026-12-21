---
name: falcon-stack
description: Stack riêng của falcon — đường dẫn, bộ công cụ đã chốt (ruff, mypy, pydantic, typer, uv) và ví dụ nghiệp vụ. Nguyên tắc chung nằm ở skill coding-convention.
---
# Stack và đường dẫn của falcon

Nguyên tắc chung: skill `coding-convention` (và `lang/python.md`). File này chỉ ghi phần riêng của falcon.

## Đường dẫn và kiến trúc

- Mọi source import được nằm trong `src/falcon/`, chia `backend/`, `frontend/`, `agent/` (chiều phụ thuộc: `src/falcon/backend/README.md` và skill `falcon-domain`).
- Mỗi đầu việc một package, ví dụ làm sạch email → `src/falcon/agent/extraction/`.
- Phụ thuộc PostgreSQL, IMAP, LLM: dùng fake qua interface mỏng, hoặc integration thật với marker `integration` (cần `DATABASE_URL`).
- Layout `src/`; import nội bộ dạng `from falcon.agent.extraction.models import CleanedEmail`.

## Bộ công cụ đã chốt (dùng xuyên suốt repo)

| Việc | Công cụ | Thay cho |
| --- | --- | --- |
| Quản lý dependency | `uv` | pip, poetry, pyenv |
| Lint + format | `ruff` (cấu hình trong `pyproject.toml`) | black, isort, flake8 |
| Type check | `mypy` (`ty` còn thiếu plugin pydantic) | — |
| Validate dữ liệu | `pydantic` v2 `BaseModel` | dataclass thô, dict |
| CLI | `typer` (lệnh `falcon ...` trong `src/falcon/cli.py`, `scripts/`); script spike dùng một lần được miễn | argparse |
| Audit dependency | `pip-audit` | — |

Lệnh gate chính xác nằm ở `.claude/project.md`.

## Ví dụ docstring module-level

```python
"""Bỏ phần trích dẫn và chữ ký khỏi thân thư email.

Module này là bước (0) của pipeline xử lý email: nhận thân thư thô và trả về
phần nội dung mới của email, kèm thẻ liên hệ gom từ chữ ký.
"""

from falcon.agent.extraction.models import CleanedEmail
```
