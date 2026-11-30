#!/usr/bin/env bash
# Проверка онлайн-ссылок с ЛЮБОГО внешнего устройства (нужны bash и curl):
#   bash check-online.sh https://<машина>.<tailnet>.ts.net https://<машина>.<tailnet>.ts.net:8443
# Без входа: страница входа открывается, журналы/кадры/настройки/API закрыты, схема API выключена.
# С входом (необязательно): UV_CHECK_USER=<логин> — пароль спросят скрыто; проверяются Secure-cookie и SSE.
set -uo pipefail
[ $# -eq 2 ] || { echo "Использование: $0 <URL Yellow Line Guard> <URL Smart Parking>"; exit 2; }
fail=0
ok()  { printf '  PASS  %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fail=1; }
code() { curl -s -o /dev/null -w '%{http_code}' --max-time 15 "$@"; }

check() {
  local base="${1%/}" mod="$2" cam="$3"
  echo "── $mod: $base"
  case "$base" in https://*) ok "HTTPS" ;; *) bad "адрес не HTTPS" ;; esac
  local page; page="$(curl -s -D /tmp/uv-h.$$ --max-time 15 "$base/login")"
  grep -q "content=\"$mod\"" <<<"$page" && ok "страница входа, режим $mod" || bad "страница входа / режим $mod"
  grep -qi '^content-security-policy:' /tmp/uv-h.$$ && ok "CSP" || bad "нет CSP"
  grep -qi '^x-frame-options: *deny' /tmp/uv-h.$$ && ok "X-Frame-Options" || bad "нет X-Frame-Options"
  rm -f /tmp/uv-h.$$
  local p
  for p in /api/v1/auth/me /api/v1/cameras /api/v1/yellow/violations /api/v1/yellow/visits /api/v1/parking/sessions \
           /api/v1/settings/yellow /api/v1/settings/parking /api/v1/users /api/v1/recipients /api/v1/deliveries \
           /api/v1/recognitions /api/v1/feed /api/v1/feed/stream /api/v1/monitor/now /api/v1/evidence/x \
           "/api/v1/cameras/$cam/snapshot" "/api/v1/cameras/$cam/preview" "/api/v1/cameras/$cam/zones" \
           "/api/v1/yellow/violations/export?format=xlsx" "/api/v1/parking/sessions/export?format=xlsx"; do
    c="$(code "$base$p")"; [ "$c" = 401 ] || [ "$c" = 403 ] && ok "без входа $p → $c" || bad "без входа $p → $c"
  done
  c="$(code -X POST -H 'Content-Type: application/json' -d '{"events":[]}' "$base/internal/v1/events")"
  [ "$c" = 401 ] || [ "$c" = 403 ] || [ "$c" = 404 ] && ok "канал воркера без токена → $c" || bad "канал воркера → $c"
  for p in /api/docs /api/openapi.json; do
    c="$(code "$base$p")"; [ "$c" = 404 ] && ok "$p выключено" || bad "$p доступно ($c) — запустите стенд с UV_API_DOCS=false"
  done
  if [ -n "${UV_CHECK_USER:-}" ]; then
    local jar; jar="$(mktemp)"; local pw
    read -rsp "Пароль $UV_CHECK_USER для $mod (скрыто): " pw; echo
    local body; body="$(mktemp)"
    local hdr; hdr="$(curl -s -D - -o "$body" -c "$jar" --max-time 15 -H 'Content-Type: application/json' \
      --data-binary @- "$base/api/v1/auth/login" <<<"{\"username\":\"$UV_CHECK_USER\",\"password\":$(printf '%s' "$pw" | python3 -c 'import json,sys;print(json.dumps(sys.stdin.read()))')}")"
    unset pw
    grep -qiE '^set-cookie: uv_session_[yp]=.*; *secure' <<<"$hdr" && ok "вход, cookie Secure ($( grep -oiE 'uv_session_[yp]' <<<"$hdr" | head -1))" || bad "вход или Secure-cookie"
    local sse; sse="$(curl -s -N -b "$jar" --max-time 6 "$base/api/v1/feed/stream" | head -c 200)"
    grep -q "retry:" <<<"$sse" && ok "SSE: поток открылся через туннель" || bad "SSE: нет данных потока"
    local csrf; csrf="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1])).get("csrf_token",""))' "$body" 2>/dev/null)"
    curl -s -o /dev/null -b "$jar" -H "X-CSRF-Token: $csrf" -X POST "$base/api/v1/auth/logout" --max-time 10
    rm -f "$jar" "$body"
  fi
}

check "$1" yellow cam-y-01
check "$2" parking cam-p-01
[ "$fail" = 0 ] && echo "ИТОГ: PASS" || { echo "ИТОГ: FAIL"; exit 1; }
