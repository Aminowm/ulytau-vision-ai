#!/usr/bin/env bash
# Восстановление экземпляра из архива: deploy/local/restore.sh <архив.tar.gz>
# Стенд должен быть остановлен (down.sh). Прежние данные не удаляются — переносятся в data/pre-restore-*.
source "$(dirname "$0")/common.sh"
arch="${1:?укажите архив}"
for f in "$RUN"/api.pid "$RUN"/cv-*.pid; do
  if alive "$f"; then echo "Стенд работает ($(basename "$f" .pid)). Сначала остановите: down.sh" >&2; exit 1; fi
done
arch="$(cd "$(dirname "$arch")" && pwd)/$(basename "$arch")"
force=(); { [ -e "$UV_DATA_DIR/ulytau.sqlite3" ] || [ -e "$UV_DATA_DIR/evidence" ]; } && force=(--force)
cd "$ROOT/api" && "$API_PY" -m app.cli restore "$arch" ${force[@]+"${force[@]}"}
