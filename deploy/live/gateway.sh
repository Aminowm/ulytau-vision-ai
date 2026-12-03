#!/usr/bin/env bash
# Шлюз источников LIVE стенда (MediaMTX). Конфигурацию gateway.yml пишет API (app/services/sources.py).
#   deploy/live/gateway.sh start|restart|stop|status <каталог data/live> [путь к mediamtx]
# RTSP слушает только 127.0.0.1 (читает воркер); RTMP — адрес текущей сети и только при источнике «iPhone».
# HLS/WebRTC/SRT/API/метрики выключены. Пароли — в файлах 0600 каталога, не в аргументах.
set -euo pipefail
CMD="${1:?start|restart|stop|status}"; DIR="${2:?каталог data/live}"; BIN="${3:-${UV_MEDIAMTX_BIN:-$HOME/Projects/ulytau-tools/mediamtx-1.21.4/mediamtx}}"
umask 077
alive() { [ -f "$DIR/gateway.pid" ] && pgrep -f mediamtx | grep -qx "$(cat "$DIR/gateway.pid")"; }
stop() {
  if alive; then
    pid="$(cat "$DIR/gateway.pid")"; kill "$pid" 2>/dev/null || true
    for _ in 1 2 3 4 5 6 7 8 9 10; do kill -0 "$pid" 2>/dev/null || break; sleep 0.3; done
  fi
  rm -f "$DIR/gateway.pid"
}
start() {
  alive && return 0
  [ -x "$BIN" ] || { echo "нет MediaMTX: $BIN"; exit 1; }
  [ -s "$DIR/gateway.yml" ] || { echo "нет $DIR/gateway.yml"; exit 1; }
  cd "$DIR"   # служебные файлы MediaMTX — в data/live
  nohup "$BIN" "$DIR/gateway.yml" >> "$DIR/gateway.log" 2>&1 &
  echo $! > "$DIR/gateway.pid"
  sleep 1
  alive || { tail -5 "$DIR/gateway.log" | sed -E 's#//[^@/ ]+@#//***@#g'; exit 1; }
}
case "$CMD" in
  start) start; echo "шлюз запущен" ;;
  restart) stop; start; echo "шлюз перезапущен" ;;
  stop) stop; echo "шлюз остановлен" ;;
  status) alive && echo "шлюз работает (pid $(cat "$DIR/gateway.pid"))" || { echo "шлюз остановлен"; exit 3; } ;;
  *) echo "неизвестная команда"; exit 2 ;;
esac
