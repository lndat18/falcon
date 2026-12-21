"""Đặt pha của develop-cycle (`idle`, `test` hoặc `implement`).

Orchestrator gọi: `python3 .claude/hooks/set-phase.py implement`. Các hook guard-paths và
stop-gate đọc pha này. Đây là lan can chống nhầm lẫn và chống "sửa test cho xanh", không
phải rào chắn trước một agent cố tình vượt: điều đó được phủ bởi kiểm tra `git diff` ở
develop-cycle và checklist của reviewer.
"""

from __future__ import annotations

import sys

import hooklib


def main() -> int:
    """Ghi pha mới vào `.claude/state/phase`."""
    if len(sys.argv) != 2 or sys.argv[1] not in hooklib.PHASES:
        print(f"Dùng: set-phase.py {'|'.join(hooklib.PHASES)}", file=sys.stderr)
        return 1
    hooklib.STATE_DIR.mkdir(parents=True, exist_ok=True)
    (hooklib.STATE_DIR / "phase").write_text(sys.argv[1], encoding="utf-8")
    (hooklib.STATE_DIR / "stop-gate-count").write_text("0", encoding="utf-8")
    print(f"phase={sys.argv[1]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
