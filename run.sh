#!/usr/bin/env bash
# Gom các lệnh hay dùng. Chạy ./run.sh để xem danh sách.
set -euo pipefail
cd "$(dirname "$0")"

case "${1:-help}" in
  up)      docker compose up -d ;;                                # bật toàn bộ
  build)   docker compose up -d --build ;;                        # build lại image rồi bật (dùng sau khi sửa code)
  down)    docker compose down ;;                                 # tắt toàn bộ
  fix)     docker compose up -d --force-recreate sync web classify extract ;; # sửa lỗi "Synced ... ago" quá lâu
  status)  docker compose ps ;;                                   # xem container nào đang chạy
  logs)    docker compose logs --tail 30 "${2:-sync}" ;;          # xem log (mặc định: sync). VD: ./run.sh logs classify
  sync)    docker compose exec sync falcon sync ;;                # sync ngay, không chờ 5 phút
  *)
    echo "Dùng: ./run.sh <up|build|down|fix|status|logs [tên]|sync>"
    ;;
esac
