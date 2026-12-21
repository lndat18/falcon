"""Hook PreToolUse chặn sửa file theo vùng, dùng để khoá quyền sở hữu giữa các vai.

Chế độ (đối số dòng lệnh):
- `lock-tests`: khi pha là `implement`, cấm sửa thư mục test (developer không được sửa test).
- `tests-only`: chỉ cho sửa trong thư mục test (gắn vào agent `tester`).

Thư mục test lấy từ mục `- Test:` của `.claude/project.md`. Hook FAIL CLOSED: mọi lỗi
không lường trước (JSON hỏng, thiếu đường dẫn, không đọc được hợp đồng) đều bị từ chối,
vì hook fail open thì khoá vô hiệu mà không ai biết.

Giới hạn: chỉ phủ công cụ Edit/Write. Ghi file qua Bash (sed -i, chuyển hướng) không bị
chặn ở đây; bước kiểm tra `git diff <tests_sha>` của develop-cycle và reviewer bắt phần đó.
"""

from __future__ import annotations

import sys

import hooklib

MODES = ("lock-tests", "tests-only")


def main() -> None:
    """Quyết định cho phép hay từ chối một lệnh sửa file."""
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if mode not in MODES:
        hooklib.deny(f"guard-paths: chế độ không hợp lệ {mode!r}")

    if mode == "lock-tests" and hooklib.phase() != "implement":
        return  # chỉ khoá trong pha implement

    tests_dir = hooklib.field("Test")
    if not tests_dir:
        hooklib.deny("guard-paths: không đọc được mục `- Test:` trong .claude/project.md")

    tool_input = hooklib.read_event().get("tool_input") or {}
    target = tool_input.get("file_path") or tool_input.get("notebook_path")
    if not isinstance(target, str) or not target:
        hooklib.deny("guard-paths: không xác định được file đang sửa")

    rel = hooklib.relative_to_root(target)
    if rel is None:
        hooklib.deny(f"guard-paths: {target} nằm ngoài repo")

    in_tests = hooklib.under(rel, tests_dir)
    if mode == "lock-tests" and in_tests:
        hooklib.deny(
            f"Đang ở pha implement: {rel} thuộc thư mục test ({tests_dir}) và đã bị khoá. "
            "Test sai so với spec thì báo TEST_DISPUTE kèm mục spec, không tự sửa test."
        )
    if mode == "tests-only" and not in_tests:
        hooklib.deny(
            f"Tester chỉ được sửa trong {tests_dir}; {rel} thuộc vùng của developer. "
            "Lỗi ở mã nguồn thì báo trong handoff."
        )


if __name__ == "__main__":
    try:
        main()
    except Exception as error:  # noqa: BLE001 - fail closed cho mọi lỗi không lường trước
        hooklib.deny(f"guard-paths lỗi ({type(error).__name__}); từ chối để an toàn")
