"""Hook PostToolUse tự format file vừa sửa.

Lệnh lấy từ mục `- auto-format:` của `.claude/project.md`, với `{file}` là đường dẫn file.
Không có mục này hoặc file không thuộc repo thì không làm gì. Hook không bao giờ chặn:
lỗi format chỉ bị bỏ qua, vì gate lint/format của develop-cycle sẽ bắt lại.
"""

from __future__ import annotations

import shlex
import subprocess

import hooklib


def main() -> None:
    """Format file vừa sửa nếu project khai báo lệnh auto-format."""
    template = hooklib.field("auto-format")
    if not template:
        return
    tool_input = hooklib.read_event().get("tool_input") or {}
    target = tool_input.get("file_path")
    if not isinstance(target, str):
        return
    rel = hooklib.relative_to_root(target)
    if rel is None or not rel.endswith(".py"):
        return
    command = [part.replace("{file}", rel) for part in shlex.split(template)]
    subprocess.run(command, cwd=hooklib.ROOT, capture_output=True, timeout=60, check=False)


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: BLE001 - PostToolUse không được làm hỏng công việc
        pass
