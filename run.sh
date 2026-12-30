#!/usr/bin/env bash
# Gom các lệnh hay dùng. Chạy ./run.sh để xem danh sách.
set -euo pipefail
cd "$(dirname "$0")"

# Chương trình lấy giá chạy ngoài Docker (cần Chrome có cửa sổ), chạy nền, log ở var/quotes.log.
stop_quotes() {
  pkill -f "bin/falcon quotes run" || return 0
  for _ in $(seq 20); do pgrep -f "bin/falcon quotes run" >/dev/null || return 0; sleep 0.5; done
}
start_quotes() {  # bật lại để nhận code mới
  stop_quotes
  mkdir -p var
  setsid nohup uv run falcon quotes run --loop >>var/quotes.log 2>&1 </dev/null &
}

case "${1:-help}" in
  up)      docker compose up -d; start_quotes ;;                  # bật toàn bộ
  build)   docker compose up -d --build; start_quotes ;;          # build lại image rồi bật (dùng sau khi sửa code)
  down)    stop_quotes; docker compose down ;;                    # tắt toàn bộ
  fix)     docker compose up -d --force-recreate sync web classify extract ;; # sửa lỗi "Synced ... ago" quá lâu
  status)  docker compose ps ;;                                   # xem container nào đang chạy
  logs)    docker compose logs --tail 30 "${2:-sync}" ;;          # xem log (mặc định: sync). VD: ./run.sh logs classify
  quotes)  stop_quotes; uv run falcon quotes run --loop "${@:2}" ;;          # chạy lấy giá ở terminal để xem log (up/build đã tự chạy nền)
  langfuse-env)                                                   # in biến Langfuse, chạy đúng một lần
    r() { openssl rand -hex "$1"; }
    cat <<EOF

# Langfuse self-host (docker-compose.langfuse.yml). Đăng nhập: admin@falcon.local
COMPOSE_PROFILES=langfuse
LANGFUSE_HOST=http://localhost:3000
LANGFUSE_PUBLIC_KEY=pk-lf-$(r 16)
LANGFUSE_SECRET_KEY=sk-lf-$(r 16)
LANGFUSE_ADMIN_PASSWORD=$(r 12)
LANGFUSE_DB_PASSWORD=$(r 24)
LANGFUSE_SALT=$(r 16)
LANGFUSE_NEXTAUTH_SECRET=$(r 32)
LANGFUSE_ENCRYPTION_KEY=$(r 32)
EOF
    ;;
  sync)    docker compose exec sync falcon sync ;;                # sync ngay, không chờ 5 phút
  *)
    echo "Dùng: ./run.sh <up|build|down|fix|status|logs [tên]|sync|quotes|langfuse-env>"
    ;;
esac
