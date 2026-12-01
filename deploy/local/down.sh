#!/usr/bin/env bash
# Остановка: воркеры — SIGINT (досылают очередь, до 45 с), затем API — SIGTERM.
source "$(dirname "$0")/common.sh"
stop() {  # pidfile signal timeout
  local f="$1" sig="$2" t="$3"
  alive "$f" || { rm -f "$f"; return; }
  local pid; pid="$(cat "$f")"
  # LIVE-цикл (live-loop.sh) не может перехватить SIGINT фонового bash — ему SIGTERM, воркеру он передаёт SIGINT
  if [ "$sig" = INT ] && pgrep -f live-loop.sh | grep -qx "$pid"; then sig=TERM; fi
  kill "-$sig" "$pid" 2>/dev/null || true
  for _ in $(seq 1 $((t * 2))); do kill -0 "$pid" 2>/dev/null || break; sleep 0.5; done
  if kill -0 "$pid" 2>/dev/null; then echo "$(basename "$f" .pid): не завершился за ${t} с, SIGKILL"; kill -KILL "$pid"; fi
  rm -f "$f"; echo "$(basename "$f" .pid): остановлен"
}
if [ -n "${UV_STOP_ONLY_CAMERA:-}" ]; then   # один воркер (переключение LIVE ↔ запись), API продолжает работать
  stop "$RUN/cv-$UV_STOP_ONLY_CAMERA.pid" INT 45; exit 0
fi
for f in "$RUN"/cv-*.pid; do [ -e "$f" ] && stop "$f" INT 45; done
stop "$RUN/api.pid" TERM 20
