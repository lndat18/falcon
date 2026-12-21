"""Hook Stop: không cho Claude dừng khi gate local còn đỏ trong pha implement.

Chỉ hoạt động khi pha là `implement` và có thay đổi chưa commit trong thư mục mã nguồn hoặc
test. Lệnh gate lấy từ mục "Stop gate" của `.claude/project.md`. Gate đỏ thì thoát với mã 2
và đưa lỗi cho Claude làm tiếp. Để không lặp vô hạn, sau MAX_BLOCKS lần chặn liên tiếp hook
cho dừng và báo cho user.
"""

from __future__ import annotations

import json
import shlex
import subprocess
import sys

import hooklib

MAX_BLOCKS = 3
TAIL_LINES = 40
COUNTER = hooklib.STATE_DIR / "stop-gate-count"


def has_changes() -> bool:
    """Có thay đổi chưa commit trong vùng mã nguồn hoặc test không."""
    paths = [p for p in (hooklib.field("Mã nguồn"), hooklib.field("Test")) if p]
    if not paths:
        return False
    out = subprocess.run(
        ["git", "status", "--porcelain", "--", *paths],
        cwd=hooklib.ROOT,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    return bool(out.stdout.strip())


def run_gates(commands: list[str]) -> list[str]:
    """Chạy lần lượt các lệnh gate; trả danh sách mô tả lỗi (rỗng nếu xanh hết)."""
    failures: list[str] = []
    for command in commands:
        try:
            done = subprocess.run(
                shlex.split(command),
                cwd=hooklib.ROOT,
                capture_output=True,
                text=True,
                timeout=300,
                check=False,
            )
        except subprocess.TimeoutExpired:
            failures.append(f"$ {command}\n(quá 300 giây)")
            continue
        if done.returncode != 0:
            tail = "\n".join((done.stdout + done.stderr).splitlines()[-TAIL_LINES:])
            failures.append(f"$ {command}\n{tail}")
    return failures


def read_count() -> int:
    """Số lần đã chặn liên tiếp."""
    try:
        return int(COUNTER.read_text(encoding="utf-8").strip())
    except hooklib.PATH_ERRORS:
        return 0


def write_count(value: int) -> None:
    """Ghi số lần chặn liên tiếp."""
    hooklib.STATE_DIR.mkdir(parents=True, exist_ok=True)
    COUNTER.write_text(str(value), encoding="utf-8")


def main() -> int:
    """Trả mã thoát của hook."""
    if hooklib.phase() != "implement" or not has_changes():
        return 0
    commands = hooklib.section("Stop gate")
    if not commands:
        return 0
    failures = run_gates(commands)
    if not failures:
        write_count(0)
        return 0
    blocks = read_count() + 1
    if blocks > MAX_BLOCKS:
        write_count(0)
        print(
            json.dumps(
                {
                    "systemMessage": (
                        f"Gate local vẫn đỏ sau {MAX_BLOCKS} lần chặn; cho dừng để user can thiệp."
                    )
                },
                ensure_ascii=False,
            )
        )
        return 0
    write_count(blocks)
    print(
        f"Gate local còn đỏ (lần chặn {blocks}/{MAX_BLOCKS}). Sửa rồi chạy lại:\n\n"
        + "\n\n".join(failures),
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    try:
        code = main()
    except Exception:  # noqa: BLE001 - lỗi của chính hook không được chặn Claude dừng mãi
        code = 0
    raise SystemExit(code)
