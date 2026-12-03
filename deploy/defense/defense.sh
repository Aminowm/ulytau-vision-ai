#!/usr/bin/env bash
# ULYTAU VISION AI — сервер публичной защиты на этом MacBook.
#
#   deploy/defense/defense.sh start        резервные копии → главная (8140) → Y (8141) + P (8142) → сторож (+ запрет сна)
#   deploy/defense/defense.sh status       процессы, локальная и публичная доступность, Funnel, ресурсы
#   deploy/defense/defense.sh stop         сторож → воркеры → API → главная (Funnel не трогается)
#   deploy/defense/defense.sh restart      stop + start
#   deploy/defense/defense.sh funnel-on    публикация: 443 → главная, 8443 → Y, 10000 → P (только с согласия владельца)
#   deploy/defense/defense.sh funnel-off   снять только эти три публикации
#   deploy/defense/defense.sh backup       резервные копии обеих баз (ничего не удаляет)
#   deploy/defense/defense.sh monitor      одна строка: RAM, swap, CPU, диск, питание, воркеры
#   deploy/defense/defense.sh logs         последние записи журналов сторожа и ошибок
#   deploy/defense/defense.sh rollback     funnel-off + stop + подсказка по возврату баз из копии
#
# Код стендов — этот worktree (fix/public-defense; UV_CODE_DIR), данные, окружения и модели — ulytau-release
# (UV_RELEASE_DIR). Откат на код релиза: UV_CODE_DIR=~/Projects/ulytau-release defense.sh restart.
# SMTP не подключается никогда: письма невозможны.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RELEASE="${UV_RELEASE_DIR:-$HOME/Projects/ulytau-release}"
STATE="${UV_DEFENSE_STATE:-$RELEASE/data/defense}"
LOGS="$STATE/logs"
TS="${UV_TAILSCALE:-/Applications/Tailscale.app/Contents/MacOS/Tailscale}"
PY="${UV_API_PYTHON:-$RELEASE/api/.venv/bin/python}"
L_PORT=8140; Y_PORT=8141; P_PORT=8142
F_L=443; F_Y=8443; F_P=10000
CODE="${UV_CODE_DIR:-$(cd "$HERE/../.." && pwd)}"
DEMO="$CODE/deploy/demo/demo.sh"
mkdir -p "$LOGS" && chmod 700 "$STATE" "$LOGS"

log() { printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" | tee -a "$LOGS/defense.log"; }
ok()  { printf '  [OK]   %s\n' "$*"; }
bad() { printf '  [FAIL] %s\n' "$*"; }
warn(){ printf '  [!]    %s\n' "$*"; }

ts_running() { [ -x "$TS" ] && "$TS" status >/dev/null 2>&1; }

public_host() {   # имя узла Tailscale (MagicDNS) — из него адреса https://<узел>:<порт>
  if [ -n "${UV_PUBLIC_HOST:-}" ]; then echo "$UV_PUBLIC_HOST"; return; fi
  ts_running || return 0
  "$TS" status --json 2>/dev/null | /usr/bin/python3 -I -c 'import json,sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))' 2>/dev/null || true
}

load_env() {      # окружение релиза БЕЗ SMTP; публичные адреса — этого узла
  # shellcheck disable=SC1091
  source "$RELEASE/data/release.env"
  unset UV_SMTP_HOST UV_SMTP_USER UV_SMTP_PASSWORD UV_SMTP_PASSWORD_FILE UV_SMTP_FROM UV_SMTP_PORT UV_SMTP_ALLOWED_RECIPIENTS
  local h; h="$(public_host)"
  if [ -n "$h" ]; then
    export UV_DEMO_Y_URL="https://$h:$F_Y" UV_DEMO_P_URL="https://$h:$F_P"
  else
    unset UV_DEMO_Y_URL UV_DEMO_P_URL     # нет Tailscale — только локально (http://127.0.0.1, cookie без Secure)
  fi
  export UV_BACKUP_DIR="$RELEASE/backups/defense"
}

pid_alive() { [ -f "$1" ] && kill -0 "$(cat "$1")" 2>/dev/null; }
healthy() { curl -fsS -m 4 "http://127.0.0.1:$1/healthz" >/dev/null 2>&1; }

landing_start() {
  if pid_alive "$STATE/landing.pid" && healthy "$L_PORT"; then return 0; fi
  nohup "$PY" -I "$HERE/landing_server.py" --port "$L_PORT" --dir "$HERE/landing" >>"$LOGS/landing.log" 2>&1 &
  echo $! > "$STATE/landing.pid"
  for _ in $(seq 1 25); do healthy "$L_PORT" && return 0; sleep 0.2; done
  return 1
}
landing_stop() {
  pid_alive "$STATE/landing.pid" && kill "$(cat "$STATE/landing.pid")" 2>/dev/null || true
  rm -f "$STATE/landing.pid"
}

watchdog_start() {
  if pid_alive "$STATE/watchdog.pid"; then return 0; fi
  # caffeinate держит Mac бодрствующим, пока жив сторож (-s действует при питании от сети)
  nohup /usr/bin/caffeinate -dims /bin/bash "$HERE/watchdog.sh" >>"$LOGS/watchdog.log" 2>&1 &
  echo $! > "$STATE/watchdog.pid"
}
watchdog_stop() {
  if pid_alive "$STATE/watchdog.pid"; then
    local pid; pid="$(cat "$STATE/watchdog.pid")"
    pkill -TERM -P "$pid" 2>/dev/null || true; kill -TERM "$pid" 2>/dev/null || true
  fi
  rm -f "$STATE/watchdog.pid"
}

api_public_url() {  # с каким UV_PUBLIC_BASE_URL работает запущенный API стенда
  local pf="$1/run/api.pid"; [ -f "$pf" ] || return 0
  ps -E -ww -o command= -p "$(cat "$pf")" 2>/dev/null | tr ' ' '\n' | sed -n 's/^UV_PUBLIC_BASE_URL=//p' | head -1
}

preflight() {
  local rc=0
  [ -x "$PY" ] && ok "Python API" || { bad "нет $PY"; rc=1; }
  [ -x "$RELEASE/.venv/bin/python" ] && ok "Python CV" || { bad "нет окружения CV"; rc=1; }
  [ -f "$CODE/web/dist/index.html" ] && ok "код стендов: $CODE ($(git -C "$CODE" rev-parse --abbrev-ref HEAD 2>/dev/null) $(git -C "$CODE" rev-parse --short HEAD 2>/dev/null))" || { bad "нет $CODE/web/dist"; rc=1; }
  [ -f "$RELEASE/.venv/ulytau-models/vehicle.onnx" ] && ok "модели" || { bad "нет моделей"; rc=1; }
  # Воркер ИИ отказывается писать в каталог с правами шире 0700 (cv/evidence/store.py);
  # копирование/восстановление данных может их расширить — возвращаем приватный режим (данные не меняются).
  local wd n=0
  for wd in "$RELEASE"/data/release-yellow/worker "$RELEASE"/data/release-parking/worker "$RELEASE"/data/release-*/worker/*/; do
    [ -d "$wd" ] || continue
    if [ -n "$(find "$wd" -maxdepth 0 -perm +077 2>/dev/null)" ]; then chmod 700 "$wd" && n=$((n+1)); fi
  done
  [ "$n" -eq 0 ] && ok "каталоги воркеров ИИ приватны (0700)" || warn "права каталогов воркеров ИИ исправлены на 0700: $n"
  local free_gb; free_gb=$(df -g "$RELEASE" | awk 'NR==2{print $4}')
  if [ "$free_gb" -lt 2 ]; then bad "свободно на диске ${free_gb} ГБ (<2)"; rc=1; elif [ "$free_gb" -lt 10 ]; then warn "свободно на диске ${free_gb} ГБ"; else ok "диск: ${free_gb} ГБ свободно"; fi
  pmset -g batt | grep -q "AC Power" && ok "питание от сети" || warn "MacBook на батарее — подключите зарядку (иначе возможен сон и падение скорости)"
  ts_running && ok "Tailscale подключён ($(public_host))" || warn "Tailscale не подключён — стенды будут только локальными"
  return $rc
}

backup_all() {
  load_env
  for m in yellow parking; do
    "$DEMO" "$m" backup >/dev/null 2>"$LOGS/backup-$m.err" && ok "копия $m → $UV_BACKUP_DIR/$m" || { bad "копия $m (см. $LOGS/backup-$m.err)"; return 1; }
  done
}

resources() {   # одна строка; без имён и адресов
  local sw mem cpu disk pwr wk
  sw=$(sysctl -n vm.swapusage | sed -E 's/.*used = ([0-9.]+)M.*/\1/')
  mem=$(memory_pressure -Q 2>/dev/null | sed -nE 's/.*: ([0-9]+)%.*/\1/p')
  cpu=$(top -l 2 -n 0 -s 1 | awk '/CPU usage/{u=$3+$5} END{printf "%.0f", u}')
  disk=$(df -g "$RELEASE" | awk 'NR==2{print $4}')
  pwr=$(pmset -g batt | grep -q "AC Power" && echo AC || pmset -g batt | grep -oE '[0-9]+%' | head -1 | sed 's/^/battery /')
  wk=$(pgrep -f 'cv\.worker' | wc -l | tr -d ' ')
  echo "mem_free=${mem:-?}% swap_used=${sw}MB cpu=${cpu}% disk_free=${disk}GB power=${pwr} workers=${wk}"
}

public_check() {  # снаружи: через публичный DNS (минуя MagicDNS tailnet) → вход Funnel
  local h; h="$(public_host)"; [ -n "$h" ] || { warn "имя узла неизвестно"; return 0; }
  local ip; ip="$(dig +short @1.1.1.1 "$h" A 2>/dev/null | grep -E '^[0-9.]+$' | head -1 || true)"
  [ -n "$ip" ] || { warn "публичный DNS не знает $h (Funnel выключен или нет интернета)"; return 0; }
  for x in "главная $F_L" "Yellow Line Guard $F_Y" "Smart Parking $F_P"; do
    local port="${x##* }" name="${x% *}" code
    code=$(curl -s -o /dev/null -w '%{http_code}' -m 10 --resolve "$h:$port:$ip" "https://$h:$port/healthz" || true)
    [ "$code" = 200 ] && ok "снаружи $name: https://$h$([ "$port" = 443 ] || echo ":$port")" || bad "снаружи $name: HTTP ${code:-нет ответа}"
  done
}

status() {
  echo "Процессы:"
  pid_alive "$STATE/landing.pid" && healthy $L_PORT && ok "главная 127.0.0.1:$L_PORT" || bad "главная не отвечает"
  for x in "yellow $Y_PORT release-yellow" "parking $P_PORT release-parking"; do
    set -- $x
    if healthy "$2"; then ok "$1 127.0.0.1:$2 ($(api_public_url "$RELEASE/data/$3"))"; else bad "$1 127.0.0.1:$2 не отвечает"; fi
    for pf in "$RELEASE/data/$3/run"/cv-*.pid; do [ -e "$pf" ] && pid_alive "$pf" && echo "         воркер $(basename "$pf" .pid | sed 's/^cv-//') работает"; done
  done
  pid_alive "$STATE/watchdog.pid" && ok "сторож и запрет сна" || bad "сторож не запущен"
  echo "Funnel:"
  if ts_running; then
    local fs; fs="$("$TS" funnel status 2>&1 || true)"
    for p in $F_L $F_Y $F_P; do
      if [ "$p" = 443 ]; then pat="ts\.net \(Funnel on\)"; else pat="ts\.net:$p \(Funnel on\)"; fi
      echo "$fs" | grep -Eq "$pat" && ok "порт $p опубликован" || warn "порт $p не опубликован"
    done
  else warn "Tailscale не подключён"; fi
  echo "Снаружи:"; public_check
  echo "Ресурсы: $(resources)"
}

case "${1:-}" in
start)
  # один запуск за раз (атомарный mkdir); блокировку старше 10 минут считаем зависшей
  if [ -d "$STATE/.start.lock" ] && [ -n "$(find "$STATE/.start.lock" -maxdepth 0 -mmin +10 2>/dev/null)" ]; then rmdir "$STATE/.start.lock"; fi
  mkdir "$STATE/.start.lock" 2>/dev/null || { echo "Запуск уже выполняется в другом окне"; exit 1; }
  trap 'rmdir "$STATE/.start.lock" 2>/dev/null || true' EXIT
  log "start"
  echo "Проверка:"; preflight || { log "preflight FAIL"; exit 1; }
  load_env
  for x in "yellow release-yellow ${UV_DEMO_Y_URL:-http://127.0.0.1:$Y_PORT}" "parking release-parking ${UV_DEMO_P_URL:-http://127.0.0.1:$P_PORT}"; do
    set -- $x; cur="$(api_public_url "$RELEASE/data/$2")"
    if [ -n "$cur" ] && [ "$cur" != "$3" ]; then
      echo "Стенд $1 уже работает с адресом $cur, нужен $3 — выполните: $0 restart"; exit 1
    fi
  done
  echo "Резервные копии:"; backup_all
  echo "Запуск:"
  landing_start && ok "главная 127.0.0.1:$L_PORT" || { bad "главная не запустилась (см. $LOGS/landing.log)"; exit 1; }
  "$DEMO" all up >>"$LOGS/defense.log" 2>&1 && ok "стенды Y и P" || { bad "стенды (см. $LOGS/defense.log)"; tail -5 "$LOGS/defense.log"; exit 1; }
  watchdog_start && ok "сторож (перезапуск при падении, журнал ресурсов) и запрет сна"
  log "started"
  status ;;
stop)
  log "stop"; watchdog_stop
  load_env; "$DEMO" all down 2>&1 | tee -a "$LOGS/defense.log"
  landing_stop; echo "Остановлено. Funnel не изменён (снять: $0 funnel-off)."; log "stopped" ;;
restart) "$0" stop; "$0" start ;;
status|check) status ;;
funnel-on)
  ts_running || { echo "Tailscale не подключён"; exit 1; }
  h="$(public_host)"; load_env
  for x in "yellow release-yellow $UV_DEMO_Y_URL" "parking release-parking $UV_DEMO_P_URL"; do
    set -- $x; cur="$(api_public_url "$RELEASE/data/$2")"
    [ "$cur" = "$3" ] || { echo "Стенд $1 запущен с адресом '${cur:-нет}', а не $3. Сначала: $0 restart"; exit 1; }
  done
  log "funnel-on $h"
  "$TS" funnel --bg --https=$F_L  "http://127.0.0.1:$L_PORT"
  "$TS" funnel --bg --https=$F_Y  "http://127.0.0.1:$Y_PORT"
  "$TS" funnel --bg --https=$F_P  "http://127.0.0.1:$P_PORT"
  touch "$STATE/funnel.enabled"
  "$TS" funnel status ;;
funnel-off)
  log "funnel-off"; rm -f "$STATE/funnel.enabled"
  for p in $F_L $F_Y $F_P; do "$TS" funnel --https=$p off 2>/dev/null && echo "порт $p: снят" || echo "порт $p: не был опубликован"; done ;;
backup) backup_all ;;
monitor) resources ;;
logs)
  for f in watchdog.log defense.log landing.log; do echo "== $f"; tail -n 20 "$LOGS/$f" 2>/dev/null || true; done
  for m in yellow parking; do echo "== ошибки API $m"; grep -iE 'error|traceback' "$RELEASE/data/release-$m/run/api.log" 2>/dev/null | tail -5 || true; done ;;
rollback)
  "$0" funnel-off || true; "$0" stop || true
  cat <<EOF
Публикация снята, стенды остановлены. Данные не изменялись.
Вернуть базы к копии до защиты (только при необходимости, по одному стенду):
  ls $RELEASE/backups/defense/{yellow,parking}/
  source $RELEASE/data/release.env && $DEMO yellow restore <архив.tar.gz>
  (прежние данные не удаляются — переносятся в data/pre-restore-*)
Локальный показ без интернета: $0 start, затем Chrome → http://127.0.0.1:$L_PORT
Откат кода стендов на релиз v1.3 (без маскировки адресов M-PD): UV_CODE_DIR=$RELEASE $0 start
Данные, окружения и модели общие (ulytau-release) — откат кода их не затрагивает.
EOF
  ;;
# Внутренние команды сторожа (watchdog.sh)
_ensure-landing) landing_start ;;
_up)   load_env; "$DEMO" "${2:?yellow|parking}" up ;;
_down) load_env; "$DEMO" "${2:?yellow|parking}" down ;;
*) sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
