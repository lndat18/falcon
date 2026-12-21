#!/usr/bin/env bash
# Mang lớp dùng chung của .claude/ sang project khác.
#   share.sh                 tạo .claude-share ở gốc project nguồn (copy một phát)
#   share.sh --into <đích>   gộp vào project đã có .claude/
#   share.sh check           kiểm tra lớp chung còn sạch không
set -euo pipefail
HERE="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
exec python3 "$HERE/share.py" "$@"
