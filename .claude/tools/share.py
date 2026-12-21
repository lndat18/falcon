#!/usr/bin/env python3
"""Đóng gói lớp dùng chung của .claude/ để mang sang project khác (chỉ stdlib).

  (không tham số)     tạo thư mục .claude-share ở gốc project nguồn, copy một phát
  --into <đích>       gộp lớp chung vào <đích>/.claude/ đã có (hook, quyền; không đè file riêng)
  check               báo file chung còn nhắc thứ riêng của project
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent  # .claude/tools
CLAUDE = HERE.parent  # .claude
# Chuỗi không được xuất hiện trong lớp chung (thêm vào nếu có project mới).
FORBIDDEN = ["falcon", "baylink", "shipment", "uv run", "ruff", "pytest", "mypy"]
# Ngoại lệ có chủ đích: file → chuỗi được phép.
ALLOWED = {
    "tools/share.py": FORBIDDEN,
}
SKIP_DIRS = {"__pycache__", "state"}


def manifest() -> list[str]:
    lines = (HERE / "generic.manifest").read_text(encoding="utf-8").splitlines()
    return [x.strip() for x in lines if x.strip() and not x.startswith("#")]


def files() -> list[Path]:
    out: list[Path] = []
    for entry in manifest():
        p = CLAUDE / entry
        if entry.endswith("/"):
            out += [f for f in sorted(p.rglob("*")) if f.is_file() and not SKIP_DIRS & set(f.parts)]
        elif p.is_file():
            out.append(p)
        else:
            print(f"THIẾU: {entry} có trong manifest nhưng không tồn tại")
            sys.exit(1)
    return out


def check() -> int:
    bad = 0
    for f in files():
        rel = f.relative_to(CLAUDE).as_posix()
        text = f.read_text(encoding="utf-8").lower()
        for word in FORBIDDEN:
            if word in ALLOWED.get(rel, []):
                continue
            if word in text:
                print(f"{rel}: nhắc '{word}'")
                bad += 1
    print("Lớp chung sạch." if not bad else f"{bad} chỗ cần sửa.")
    return 1 if bad else 0


def merge_settings(dest: Path) -> None:
    generic = json.loads((HERE / "settings.generic.json").read_text(encoding="utf-8"))
    path = dest / ".claude" / "settings.json"
    cur = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    allow = cur.setdefault("permissions", {}).setdefault("allow", [])
    for rule in generic["permissions"]["allow"]:
        if rule not in allow:
            allow.append(rule)
    for event, groups in generic["hooks"].items():
        have = cur.setdefault("hooks", {}).setdefault(event, [])
        cmds = {h.get("command") for g in have for h in g.get("hooks", [])}
        for group in groups:
            if not all(h.get("command") in cmds for h in group["hooks"]):
                have.append(group)
    path.write_text(json.dumps(cur, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def export(dest: Path) -> int:
    if check():
        print("Dừng: sửa lớp chung trước khi xuất.")
        return 1
    if dest == CLAUDE.parent:
        print("Đích trùng với project nguồn: hãy truyền thư mục project khác.")
        return 1
    if not dest.is_dir():
        print(f"Không thấy thư mục đích: {dest}")
        return 1
    target = dest / ".claude"
    target.mkdir(exist_ok=True)
    for f in files():
        if f.name == "settings.generic.json":
            continue  # được gộp bên dưới, không chép nguyên
        out = target / f.relative_to(CLAUDE)
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, out)
    merge_settings(dest)
    shutil.copy2(HERE / "settings.generic.json", target / "tools" / "settings.generic.json")
    gi = dest / ".gitignore"
    text = gi.read_text(encoding="utf-8") if gi.exists() else ""
    if ".claude/state/" not in text:
        gi.write_text(text.rstrip("\n") + "\n.claude/state/\n", encoding="utf-8")
    if not (target / "project.md").exists():
        shutil.copy2(CLAUDE / "project.template.md", target / "project.md")
        print("Đã tạo .claude/project.md từ mẫu: HÃY ĐIỀN (gate, đường dẫn, loại module).")
    print(f"Đã xuất lớp chung vào {target}. Việc còn lại: điền project.md, viết CLAUDE.md,")
    print("skill nghiệp vụ và skill quy ước riêng, cấp quyền Bash cho lệnh gate.")
    return 0


SHARE_NOTE = """Cách dùng .claude-share
1. Project đích CHƯA có .claude/:   cp -r .claude-share/.claude <project-đích>/
2. Project đích ĐÃ có .claude/:     chạy .claude/tools/share.sh --into <project-đích> (gộp, không ghi đè file riêng)
3. Mở Claude Code trong project đích và gõ /setup-project: nó khảo sát repo rồi tự điền
   project.md, CLAUDE.md, skill nghiệp vụ, skill stack và quyền Bash (chỉ hỏi điều không suy ra được).
"""


def pack(out: Path) -> int:
    if check():
        print("Dừng: sửa lớp chung trước khi đóng gói.")
        return 1
    marker = out / ".share-marker"
    if out.exists():
        if not marker.exists():
            print(f"{out} đã tồn tại và không phải thư mục do lệnh này tạo: dừng.")
            return 1
        shutil.rmtree(out)  # chỉ xoá thư mục do chính lệnh này tạo ra
    target = out / ".claude"
    target.mkdir(parents=True)
    marker.write_text("do tools/share.py tạo; có thể xoá và tạo lại\n", encoding="utf-8")
    for f in files():
        if f.name == "settings.generic.json":
            continue
        dest = target / f.relative_to(CLAUDE)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, dest)
    shutil.copy2(HERE / "settings.generic.json", target / "tools" / "settings.generic.json")
    merge_settings(out)  # settings.json = phần chung (hook + quyền set-phase)
    shutil.copy2(CLAUDE / "project.template.md", target / "project.md")
    (target / ".gitignore").write_text("state/\n__pycache__/\n", encoding="utf-8")
    (out / "CACH-DUNG.txt").write_text(SHARE_NOTE, encoding="utf-8")
    print(f"Đã tạo {out}")
    print("Copy một phát:  cp -r " + str(out / ".claude") + " <project-đích>/")
    return 0


def main() -> int:
    args = sys.argv[1:]
    if args == ["check"]:
        return check()
    if not args:
        return pack(CLAUDE.parent / ".claude-share")
    if len(args) == 2 and args[0] == "--into":
        return export(Path(args[1]).resolve())
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
