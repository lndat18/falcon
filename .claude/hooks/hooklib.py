"""Thư viện dùng chung cho các hook của develop-cycle.

Chỉ dùng thư viện chuẩn. Mọi thông tin riêng của project (đường dẫn test, lệnh gate,
danh sách không được commit) đọc từ `.claude/project.md`, nên hook dùng lại được ở
project khác miễn là có file hợp đồng đó.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any, NoReturn

ROOT = Path(__file__).resolve().parents[2]
STATE_DIR = ROOT / ".claude" / "state"
CONTRACT = ROOT / ".claude" / "project.md"
PHASES = ("idle", "test", "implement")

_CODE = re.compile(r"`([^`]+)`")

# Đặt tên tuple thay vì viết `except ValueError, OSError:` (cú pháp chỉ có từ Python 3.14,
# formatter tự đổi sang). Hook phải chạy được ở mọi phiên bản: lỗi cú pháp lúc khởi động
# làm hook thoát không-chặn, tức là fail open.
PATH_ERRORS = (ValueError, OSError)


def read_event() -> dict[str, Any]:
    """Đọc JSON sự kiện hook từ stdin."""
    raw = sys.stdin.read()
    return json.loads(raw) if raw.strip() else {}


def deny(reason: str) -> NoReturn:
    """Từ chối lệnh PreToolUse.

    Lệnh từ chối phải lồng trong `hookSpecificOutput`; để ở cấp ngoài thì Claude Code
    bỏ qua và hook mất tác dụng mà không báo.
    """
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": reason,
                }
            },
            ensure_ascii=False,
        )
    )
    sys.exit(0)


def phase() -> str:
    """Pha hiện tại của develop-cycle; thiếu file hoặc giá trị lạ thì coi là `idle`."""
    try:
        value = (STATE_DIR / "phase").read_text(encoding="utf-8").strip()
    except OSError:
        return "idle"
    return value if value in PHASES else "idle"


def _contract_lines() -> list[str]:
    if not CONTRACT.is_file():
        return []
    return CONTRACT.read_text(encoding="utf-8").splitlines()


def field(label: str) -> str | None:
    """Giá trị trong dấu backtick đầu tiên của dòng `- <label>: ...` trong project.md."""
    prefix = f"- {label}:"
    for line in _contract_lines():
        if line.startswith(prefix):
            match = _CODE.search(line)
            return match.group(1) if match else None
    return None


def section(heading: str) -> list[str]:
    """Mọi đoạn trong backtick đầu mỗi dòng danh sách dưới `## <heading>`."""
    found: list[str] = []
    inside = False
    for line in _contract_lines():
        if line.startswith("## "):
            inside = line[3:].strip() == heading
            continue
        if inside and line.startswith("- "):
            match = _CODE.search(line)
            if match:
                found.append(match.group(1))
    return found


def relative_to_root(path: str) -> str | None:
    """Đường dẫn tương đối so với root repo (đã giải symlink); None nếu nằm ngoài repo."""
    try:
        resolved = (ROOT / path).resolve() if not Path(path).is_absolute() else Path(path).resolve()
        return resolved.relative_to(ROOT).as_posix()
    except PATH_ERRORS:
        return None


def under(rel: str, prefix: str) -> bool:
    """`rel` có nằm trong thư mục `prefix` (tương đối root) không."""
    prefix = prefix.strip("/")
    return rel == prefix or rel.startswith(prefix + "/")
