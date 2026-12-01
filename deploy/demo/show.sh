#!/usr/bin/env bash
# Показ обоих кейсов на MacBook одной командой. Работает и без интернета (всё локально на 127.0.0.1);
# онлайн-ссылка Tailscale Funnel подключается сама, когда есть сеть. Адрес Wi-Fi нигде не используется.
#
#   deploy/demo/show.sh start | stop | status | check
#   deploy/demo/show.sh video yellow cam-y-01 /путь/запись.mp4     # VIDEO: локальный файл (без интернета)
#   deploy/demo/show.sh set-rtsp cam-y-city                         # сохранить RTSP-адрес IP-камеры (скрытый ввод, 0600)
#   deploy/demo/show.sh live  yellow cam-y-01 cam-y-city            # LIVE: этот RTSP, автопереподключение
#
# Окружение стендов: UV_SHOW_ENV (по умолчанию data/release.env) и, если есть, data/release-smtp.env.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENVF="${UV_SHOW_ENV:-$ROOT/data/release.env}"
[ -f "$ENVF" ] || { echo "Нет файла окружения $ENVF (UV_SHOW_ENV)"; exit 1; }
source "$ENVF"
SMTP="${UV_SHOW_SMTP_ENV-$ROOT/data/release-smtp.env}"; [ -n "$SMTP" ] && [ -f "$SMTP" ] && source "$SMTP"
LIVE="${UV_LIVE_DIR:-$ROOT/data/live}"
DEMO="$ROOT/deploy/demo/demo.sh"
TS="${UV_TAILSCALE:-/Applications/Tailscale.app/Contents/MacOS/Tailscale}"
mod() { case "$1" in y|yellow) echo yellow ;; p|parking) echo parking ;; *) echo "кейс: yellow или parking" >&2; exit 2 ;; esac; }

tailscale_line() {   # онлайн-доступ не обязателен: без сети стенды работают локально
  [ -x "$TS" ] || { echo "Tailscale: не установлен — только локально"; return; }
  if ! "$TS" status >/dev/null 2>&1; then
    [ "${1:-}" = wake ] && { open -ga Tailscale 2>/dev/null || true; for _ in $(seq 1 20); do "$TS" status >/dev/null 2>&1 && break; sleep 1; done; }
  fi
  if "$TS" status >/dev/null 2>&1; then
    echo "Tailscale: подключён; Funnel: $("$TS" funnel status 2>/dev/null | grep -c 'Funnel on)') адрес(а)"
  else
    echo "Tailscale: нет связи — показ локально: http://127.0.0.1:${UV_DEMO_Y_PORT:-8101} (Y), http://127.0.0.1:${UV_DEMO_P_PORT:-8102} (P)"
  fi
}

health() {
  local rc=0
  for x in "Y ${UV_DEMO_Y_PORT:-8101} ${UV_DEMO_Y_URL:-}" "P ${UV_DEMO_P_PORT:-8102} ${UV_DEMO_P_URL:-}"; do
    set -- $x
    if curl -fsS -m 5 "http://127.0.0.1:$2/healthz" >/dev/null 2>&1; then echo "$1 локально: OK http://127.0.0.1:$2"; else echo "$1 локально: НЕТ"; rc=1; fi
    case "${3:-}" in https://*)
      if curl -fsS -m 10 "$3/healthz" >/dev/null 2>&1; then echo "$1 онлайн:   OK $3"; else echo "$1 онлайн:   недоступен (нет интернета/Tailscale) — показ локально"; fi ;;
    esac
  done
  return $rc
}

stop_worker() { "$DEMO" "$1" worker-stop "$2" >/dev/null; }

case "${1:-}" in
start)
  tailscale_line wake
  "$DEMO" all up
  health ;;
stop)
  "$DEMO" all down ;;   # Tailscale и Funnel не трогаются
status)
  "$DEMO" all status; tailscale_line ;;
check)
  tailscale_line; health ;;
video)
  m="$(mod "${2:-}")"; cam="${3:?камера}"; file="${4:?файл записи}"
  [ -f "$file" ] || { echo "Нет файла $file"; exit 1; }
  stop_worker "$m" "$cam"
  "$DEMO" "$m" worker "$cam" --file "$file" --start "$(date -u +%Y-%m-%dT%H:%M:%S+00:00)" ;;
set-rtsp)
  name="${2:?имя, например cam-y-city}"; mkdir -p "$LIVE"; chmod 700 "$LIVE"
  read -rsp "RTSP-адрес камеры (rtsp://логин:пароль@адрес:554/…; ввод скрыт): " url; echo
  case "$url" in rtsp://*|rtsps://*) ;; *) echo "Нужен адрес rtsp://…"; exit 1 ;; esac
  (umask 077; printf '%s' "$url" > "$LIVE/rtsp-$name.url"); echo "Сохранено: $LIVE/rtsp-$name.url (0600)" ;;
live)
  m="$(mod "${2:-}")"; cam="${3:?камера}"; src="${4:?источник: имя из set-rtsp (cam-y-city) или cam-y/cam-p MediaMTX}"
  f="$LIVE/rtsp-$src.url"; [ -s "$f" ] || { echo "Нет $f — сначала: $0 set-rtsp $src"; exit 1; }
  stop_worker "$m" "$cam"
  UV_RTSP_URL_FILE="$f" "$DEMO" "$m" worker "$cam" --rtsp-env ;;
*)
  sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
