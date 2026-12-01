#!/usr/bin/env bash
# LIVE: локальный MediaMTX для iPhone (Larix Broadcaster) по Wi-Fi. Наружу ничего не публикуется.
#   deploy/live/mediamtx.sh start [--lan]     # по умолчанию 127.0.0.1; --lan: адрес текущей сети (определяется при запуске)
#   deploy/live/mediamtx.sh show              # настройки для Larix (пароль публикации печатается только здесь)
#   deploy/live/mediamtx.sh stop | status
# Городские IP-камеры подключаются к воркеру напрямую (их RTSP-адрес), MediaMTX для них не нужен.
# Безопасность: слушает 127.0.0.1 или адрес текущей сети, не 0.0.0.0 — недоступен через Tailscale/Funnel.
# Публикация (iPhone) и чтение (воркер) — разные пользователи с паролями; HLS, WebRTC, SRT, API, метрики выключены.
# Пароли — data/live/*.pw (0600, вне Git); адрес чтения для воркера — data/live/rtsp-<путь>.url (0600).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
DIR="${UV_LIVE_DIR:-$ROOT/data/live}"; BIN="${UV_MEDIAMTX:-$HOME/Projects/ulytau-tools/mediamtx-1.21.4/mediamtx}"
mkdir -p "$DIR"; chmod 700 "$DIR"; umask 077
pw() { [ -s "$DIR/$1.pw" ] || python3 -c 'import secrets;print(secrets.token_urlsafe(12),end="")' > "$DIR/$1.pw"; cat "$DIR/$1.pw"; }
alive() { [ -f "$DIR/mediamtx.pid" ] && pgrep -f mediamtx | grep -qx "$(cat "$DIR/mediamtx.pid")"; }
bind_ip() { cat "$DIR/bind" 2>/dev/null || true; }
case "${1:-}" in
start)
  alive && { echo "MediaMTX уже запущен ($(bind_ip))"; exit 0; }
  [ -x "$BIN" ] || { echo "Нет MediaMTX: $BIN (UV_MEDIAMTX)"; exit 1; }
  IP=127.0.0.1
  if [ "${2:-}" = "--lan" ]; then   # интерфейс маршрута по умолчанию в момент запуска (Wi-Fi, Ethernet, режим модема)
    IF="$(route -n get default 2>/dev/null | awk '/interface:/{print $2}')"; IP="$(ipconfig getifaddr "${IF:-en0}" || true)"
    [ -n "$IP" ] || { echo "Нет адреса в текущей сети. Подключитесь к сети или запустите без --lan"; exit 1; }
  fi
  PUB="$(pw publish)"; READ="$(pw read)"; echo "$IP" > "$DIR/bind"
  cat > "$DIR/mediamtx.yml" <<YML
logLevel: info
logDestinations: [stdout]
authMethod: internal
authInternalUsers:
  - user: iphone
    pass: "$PUB"
    ips: []
    permissions: [{action: publish, path: "~^(cam-y|cam-p)$"}]
  - user: worker
    pass: "$READ"
    ips: ["127.0.0.1", "::1", "$IP"]
    permissions: [{action: read, path: "~^(cam-y|cam-p)$"}]
api: false
metrics: false
pprof: false
playback: false
rtsp: true
rtspTransports: [tcp]
rtspAddress: $IP:8554
rtmp: true
rtmpAddress: $IP:1935
hls: false
webrtc: false
srt: false
moq: false
paths:
  cam-y: {}
  cam-p: {}
YML
  for p in cam-y cam-p; do printf 'rtsp://worker:%s@%s:8554/%s' "$READ" "$IP" "$p" > "$DIR/rtsp-$p.url"; done
  cd "$DIR"   # автоматически создаваемые файлы MediaMTX (ключи и т. п.) — в data/live, не в репозитории
  nohup "$BIN" "$DIR/mediamtx.yml" >> "$DIR/mediamtx.log" 2>&1 & echo $! > "$DIR/mediamtx.pid"
  sleep 1; alive || { tail -5 "$DIR/mediamtx.log"; exit 1; }
  echo "MediaMTX запущен на $IP (RTSP 8554, RTMP 1935). После смены сети: $0 stop && $0 start --lan" ;;
show)
  IP="$(bind_ip)"; [ -n "$IP" ] || { echo "Сначала: $0 start"; exit 1; }
  echo "Larix Broadcaster → Settings → Connections → New connection (по одной на кейс):"
  for p in cam-y cam-p; do echo "  $p:  URL rtmp://$IP:1935/$p?user=iphone&pass=$(pw publish)"; done
  echo "Пароль показан только в этом терминале; не публикуйте снимок экрана." ;;
stop)
  if alive; then kill "$(cat "$DIR/mediamtx.pid")"; echo "MediaMTX остановлен"; else echo "MediaMTX не запущен"; fi
  rm -f "$DIR/mediamtx.pid" ;;
status)
  alive && echo "MediaMTX работает (pid $(cat "$DIR/mediamtx.pid"), $(bind_ip))" || echo "MediaMTX остановлен" ;;
*) echo "Использование: $0 {start [--lan]|show|stop|status}"; exit 2 ;;
esac
