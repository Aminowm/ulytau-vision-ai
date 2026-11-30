#!/bin/sh
# Создать секреты двух продуктов (один раз). Файлы 0600 в deploy/secrets/ (каталог в .gitignore).
# RTSP-адреса камер записываются вручную: printf '%s' 'rtsp://…' > deploy/secrets/yellow_rtsp
set -eu
cd "$(dirname "$0")/.."
umask 077
mkdir -p secrets backups/yellow backups/parking
chmod 700 secrets
for name in worker_token_yellow worker_token_parking; do
  [ -s "secrets/$name" ] || head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n' > "secrets/$name"
done
for name in yellow_rtsp parking_rtsp; do [ -e "secrets/$name" ] || : > "secrets/$name"; done
echo "Секреты: $(pwd)/secrets (токены воркеров созданы; RTSP заполните сами)"
