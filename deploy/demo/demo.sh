#!/usr/bin/env bash
# Два самостоятельных демонстрационных стенда на одной машине без Docker:
#   yellow  — Yellow Line Guard, порт ${UV_DEMO_Y_PORT:-8101}, данные data/demo-yellow
#   parking — Smart Parking,     порт ${UV_DEMO_P_PORT:-8102}, данные data/demo-parking
# У каждого своя БД SQLite, кадры, журнал, токен воркера и имя cookie сессии (браузер не разделяет
# cookie по порту), интерфейс показывает только свой кейс (UV_UI_MODULE). Общая сборка web/dist.
#
#   deploy/demo/demo.sh yellow up            # UV_ADMIN_PASSWORD=… — создать admin при первом запуске
#   deploy/demo/demo.sh yellow worker cam-y-01 --file запись.mp4 --start 2026-12-03T10:00:00+05:00
#   LIVE: UV_RTSP_URL_FILE=data/live/rtsp-cam-y.url deploy/demo/demo.sh yellow worker cam-y-live --rtsp-env
#   deploy/demo/demo.sh yellow worker-stop cam-y-live      # остановить один воркер (переключение LIVE ↔ запись)
#   deploy/demo/demo.sh parking status
#   deploy/demo/demo.sh all down
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
usage() { echo "Использование: $0 {yellow|parking|all} {up|down|status|replay|backup|restore|worker …|worker-stop CAM}"; exit 2; }
[ $# -ge 2 ] || usage
case_="$1"; cmd="$2"; shift 2
case "$cmd" in up|down|status|worker|worker-stop|replay|backup|restore) ;; *) usage ;; esac

if [ "${UV_DEMO_Y_PORT:-8101}" = "${UV_DEMO_P_PORT:-8102}" ]; then
  echo "Стендам нужны разные порты." >&2
  exit 2
fi
python3 - "${UV_DEMO_Y_DATA:-$ROOT/data/demo-yellow}" "${UV_DEMO_P_DATA:-$ROOT/data/demo-parking}" <<'PYDATA'
from pathlib import Path
import sys
a, b = (Path(p).resolve() for p in sys.argv[1:])
if a == b or a in b.parents or b in a.parents:
    sys.exit("Стендам нужны отдельные каталоги данных.")
PYDATA

run_one() {
  local m="$1"; shift
  local port data cookie scen
  # Шлюз LIVE (MediaMTX) у каждого стенда свой: RTSP только 127.0.0.1, RTMP iPhone — локальная сеть
  case "$m" in
    yellow)  export UV_GATEWAY_RTSP_PORT="${UV_DEMO_Y_RTSP_PORT:-8554}" UV_GATEWAY_RTMP_PORT="${UV_DEMO_Y_RTMP_PORT:-1935}" ;;
    parking) export UV_GATEWAY_RTSP_PORT="${UV_DEMO_P_RTSP_PORT:-8556}" UV_GATEWAY_RTMP_PORT="${UV_DEMO_P_RTMP_PORT:-1936}" ;;
  esac
  case "$m" in
    yellow)  port="${UV_DEMO_Y_PORT:-8101}"; data="${UV_DEMO_Y_DATA:-$ROOT/data/demo-yellow}"; cookie=uv_session_y
             scen="${UV_DEMO_Y_SCENARIOS:-${UV_DEMO_SCENARIOS:-}}" ;;
    parking) port="${UV_DEMO_P_PORT:-8102}"; data="${UV_DEMO_P_DATA:-$ROOT/data/demo-parking}"; cookie=uv_session_p
             scen="${UV_DEMO_P_SCENARIOS:-${UV_DEMO_SCENARIOS:-}}" ;;
    *) usage ;;
  esac
  echo "── ${m} (порт ${port}, данные ${data})"
  if [ "$cmd" = replay ]; then
    "${UV_CV_PYTHON:-$ROOT/.venv/bin/python}" "$ROOT/deploy/local/demo_video.py" "$m" "$@"
    return
  fi
  # Публичный адрес экземпляра (ссылки в письмах; https → Secure-cookie): UV_DEMO_Y_URL / UV_DEMO_P_URL
  local url
  case "$m" in yellow) url="${UV_DEMO_Y_URL:-http://127.0.0.1:$port}" ;; parking) url="${UV_DEMO_P_URL:-http://127.0.0.1:$port}" ;; esac
  if [ "$cmd" = worker-stop ]; then   # остановить один воркер (LIVE ↔ запись), API продолжает работать
    UV_PORT="$port" UV_DATA_DIR="$data" UV_STOP_ONLY_CAMERA="${1:?укажите ID камеры}" bash "$ROOT/deploy/local/down.sh"
    return
  fi
  # Панель показа (M19): свой список разрешённых сценариев у каждого стенда (UV_DEMO_Y_SCENARIOS / UV_DEMO_P_SCENARIOS)
  UV_DEMO_SCENARIOS="$scen" UV_PUBLIC_BASE_URL="$url" UV_UI_MODULE="$m" UV_PORT="$port" UV_DATA_DIR="$data" UV_SESSION_COOKIE="$cookie" \
    bash "$ROOT/deploy/local/${cmd}.sh" "$@"
}

if [ "$case_" = all ]; then
  [ "$cmd" != worker ] && [ "$cmd" != worker-stop ] && [ "$cmd" != restore ] || usage  # восстановление — по одному экземпляру
  if [ "$cmd" = up ] || [ "$cmd" = down ]; then
    # Экземпляры независимы — запускаем и останавливаем параллельно, вывод — по порядку
    tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
    run_one yellow "$@" >"$tmp/y" 2>&1 & py=$!
    run_one parking "$@" >"$tmp/p" 2>&1 & pp=$!
    rc=0; wait "$py" || rc=1; wait "$pp" || rc=1
    cat "$tmp/y" "$tmp/p"
    exit "$rc"
  fi
  run_one yellow "$@"; run_one parking "$@"
else
  run_one "$case_" "$@"
fi
