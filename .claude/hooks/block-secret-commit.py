"""Hook PreToolUse chặn `git add`/`git commit` đụng tới file không bao giờ được commit.

Danh sách lấy từ mục "Đường dẫn không bao giờ commit" của `.claude/project.md`
(mặc định `.env`, `.env.*` nếu mục này thiếu). Với `git commit` hook còn quét dòng được
thêm vào để tìm khoá riêng và token rõ ràng. FAIL CLOSED: lỗi không lường trước thì từ chối.
"""

from __future__ import annotations

import fnmatch
import re
import shlex
import subprocess

import hooklib

DEFAULT_PROTECTED = [".env", ".env.*"]
SECRET_PATTERNS = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "khoá riêng"),
    (re.compile(r"AKIA[0-9A-Z]{16}"), "AWS access key"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"), "token GitHub"),
]


def is_protected(path: str, patterns: list[str]) -> str | None:
    """Mẫu bảo vệ đầu tiên khớp `path`, hoặc None."""
    path = path.removeprefix("./")
    for pattern in patterns:
        if pattern.endswith("/"):
            if path.startswith(pattern) or f"/{pattern}" in f"/{path}":
                return pattern
        elif "/" in pattern:
            if fnmatch.fnmatch(path, pattern):
                return pattern
        elif fnmatch.fnmatch(path.rsplit("/", 1)[-1], pattern):
            return pattern
    return None


def git(*args: str) -> str:
    """Chạy lệnh git chỉ-đọc ở root repo và trả stdout."""
    result = subprocess.run(
        ["git", *args], cwd=hooklib.ROOT, capture_output=True, text=True, timeout=30, check=True
    )
    return result.stdout


def check_add(tokens: list[str], patterns: list[str]) -> None:
    """Từ chối `git add` nêu đích danh đường dẫn được bảo vệ (kể cả `-f`)."""
    for token in tokens[2:]:
        if token.startswith("-"):
            continue
        hit = is_protected(token, patterns)
        if hit:
            hooklib.deny(f"Không được `git add` {token}: khớp mục không-bao-giờ-commit `{hit}`.")


def check_commit(tokens: list[str], patterns: list[str]) -> None:
    """Từ chối commit khi file sắp commit khớp mẫu bảo vệ hoặc chứa bí mật rõ ràng."""
    staged = git("diff", "--cached", "--name-only", "-z").split("\0")
    flags = [t for t in tokens[2:] if t.startswith("-")]
    commits_all = any(f == "--all" or (not f.startswith("--") and "a" in f[1:]) for f in flags)
    if commits_all:  # `commit -a` kéo thêm mọi file tracked đã sửa
        staged += git("diff", "--name-only", "-z").split("\0")
    for name in filter(None, staged):
        hit = is_protected(name, patterns)
        if hit:
            hooklib.deny(f"Không được commit {name}: khớp mục không-bao-giờ-commit `{hit}`.")

    added = [
        line[1:]
        for line in git("diff", "--cached", "-U0").splitlines()
        if line.startswith("+") and not line.startswith("+++")
    ]
    for line in added:
        for pattern, label in SECRET_PATTERNS:
            if pattern.search(line):
                hooklib.deny(f"Phát hiện {label} trong nội dung sắp commit; bỏ nó ra trước.")


def main() -> None:
    """Phân loại lệnh Bash và kiểm tra."""
    command = (hooklib.read_event().get("tool_input") or {}).get("command", "")
    tokens = shlex.split(command)
    if len(tokens) < 2 or tokens[0] != "git":
        return
    patterns = hooklib.section("Đường dẫn không bao giờ commit") or DEFAULT_PROTECTED
    if tokens[1] == "add":
        check_add(tokens, patterns)
    elif tokens[1] == "commit":
        check_commit(tokens, patterns)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:  # noqa: BLE001 - fail closed
        hooklib.deny(f"block-secret-commit lỗi ({type(error).__name__}); từ chối để an toàn")
