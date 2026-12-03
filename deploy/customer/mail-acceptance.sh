#!/usr/bin/env bash
# Изолированная приёмка внешних уведомлений по docs/CUSTOMER_NOTIFICATIONS.md — БЕЗ ОТПРАВКИ.
#
#   UV_MAIL_TO=<согласованный адрес> deploy/customer/mail-acceptance.sh up   [каталог]
#   deploy/customer/mail-acceptance.sh plan <каталог> <delivery_id> [<delivery_id> …]   → .eml + plan.json + SHA
#   deploy/customer/mail-acceptance.sh down [каталог]
#
# up: чистый стенд обоих модулей (порт 38101) с временным HTTPS-адресом (Cloudflare Quick Tunnel); камеры own-y/own-p
# с источником «браузер»; получатель — только UV_MAIL_TO (Y и P); вход admin/inspector/recipient — пароли в файлах 0600.
# SMTP-хост пуст и фоновая доставка выключена: письма формируются в очереди, но не уходят.
# Отправка — только отдельной командой Codex `delivery_acceptance send --confirm-sha256 …` после разрешения владельца.
set -euo pipefail
CODE="$(cd "$(dirname "$0")/../.." && pwd)"
REL="${UV_RELEASE_DIR:-$HOME/Projects/ulytau-release}"
DIR="${2:-$HOME/Projects/ulytau-mail-acceptance}"
API_PY="$REL/api/.venv/bin/python"; CV_PY="$REL/.venv/bin/python"; MODELS="$REL/.venv/ulytau-models"
PORT=38101

env_for() {   # окружение стенда приёмки (без наследования настроек рабочих стендов)
  local url; url=$(cat "$DIR/tunnel/tunnel.url")
  echo HOME="$HOME" PATH="$PATH" LANG=en_US.UTF-8 PYTHONPATH="$CODE:$CODE/api" \
    UV_API_PYTHON="$API_PY" UV_CV_PYTHON="$CV_PY" UV_MODELS_DIR="$MODELS" \
    UV_MEDIAMTX_BIN="$HOME/Projects/ulytau-tools/mediamtx-1.21.4/mediamtx" \
    UV_DATA_DIR="$DIR/data" UV_DATABASE_URL= UV_DELIVERY_ENABLED=false UV_DELIVER_SYNTHETIC=false UV_DEMO_SCENARIOS= \
    UV_DELIVERY_NOT_BEFORE="$(cat "$DIR/not_before")" UV_DELIVERY_CAMERA_IDS=own-y,own-p \
    UV_PORT=$PORT UV_GATEWAY_RTSP_PORT=38554 UV_GATEWAY_GUARD_PORT=38555 UV_GATEWAY_RTMP_PORT=31935 \
    UV_SESSION_COOKIE=uv_mail_acceptance UV_COOKIE_SECURE=true UV_API_DOCS=false UV_SOURCES_ALLOW_LOOPBACK=false \
    UV_SMTP_HOST= UV_SMTP_STARTTLS=true UV_SMTP_SSL=false \
    UV_SMTP_ALLOWED_RECIPIENTS="$(cat "$DIR/mail_to")" UV_SMTP_FROM="$(cat "$DIR/mail_from")" \
    UV_PUBLIC_BASE_URL="$url"
}

case "${1:-}" in
up)
  : "${UV_MAIL_TO:?укажите согласованный адрес: UV_MAIL_TO=… $0 up}"
  umask 077
  if [ ! -d "$DIR/data" ]; then
    mkdir -p "$DIR"
    printf '%s' "$UV_MAIL_TO" > "$DIR/mail_to"; printf '%s' "${UV_MAIL_FROM:-$UV_MAIL_TO}" > "$DIR/mail_from"
    (cd "$CODE/api" && env -i HOME="$HOME" PATH="$PATH" PYTHONPATH="$CODE:$CODE/api" "$API_PY" -m app.delivery_acceptance init "$DIR/data" \
      --camera own-y --camera own-p --capture-reference "${UV_CAPTURE_REF:-team-permission-2026-12-03}" >/dev/null)
    "$API_PY" -c 'import json,sys; print(json.load(open(sys.argv[1]))["not_before"])' "$DIR/data/customer-mail-acceptance.json" > "$DIR/not_before"
    NEW=1
  fi
  bash "$CODE/deploy/local/phone-tunnel.sh" up $PORT "$DIR/tunnel" >/dev/null
  E=$(env_for)
  if [ "${NEW:-}" = 1 ]; then
    for u in admin:admin inspector:inspector recipient:recipient; do
      n=${u%%:*}; r=${u##*:}; pw=$("$API_PY" -c 'import secrets;print(secrets.token_urlsafe(18))')
      printf '%s\n' "$pw" > "$DIR/$n.pw"
      (cd "$CODE/api" && env -i $E UV_NEW_PASSWORD="$pw" "$API_PY" -m app.cli create-user "$n" "$r" >/dev/null)
    done
  fi
  (cd "$CODE" && env -i $E bash deploy/local/up.sh | tail -1)
  if [ ! -f "$DIR/.configured" ]; then
    for _ in $(seq 30); do curl -fsS "$(cat "$DIR/tunnel/tunnel.url")/healthz" >/dev/null 2>&1 && break; sleep 2; done
    # через HTTPS-адрес: cookie входа помечены Secure
    "$API_PY" - "$(cat "$DIR/tunnel/tunnel.url")" "$DIR" <<'PY'
import http.cookiejar, json, sys, urllib.request
base, d = sys.argv[1], sys.argv[2]
import ssl, certifi
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
                                 urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=certifi.where())))
csrf = ""
def call(m, p, b=None):
    r = urllib.request.Request(base + "/api/v1" + p, method=m, data=None if b is None else json.dumps(b).encode(),
                               headers={"Content-Type": "application/json", "X-CSRF-Token": csrf})
    with op.open(r, timeout=30) as resp:
        return json.loads(resp.read() or b"null")
call("POST", "/auth/login", {"username": "admin", "password": open(f"{d}/admin.pw").read().strip()})
csrf = call("GET", "/auth/me")["csrf_token"]
to = open(f"{d}/mail_to").read().strip()
for cid, mod, name in (("own-y", "yellow", "Своя камера Y (приёмка уведомлений)"), ("own-p", "parking", "Своя камера P (приёмка уведомлений)")):
    call("POST", "/cameras", {"id": cid, "module": mod, "name": name})
    call("PUT", f"/cameras/{cid}/source", {"kind": "browser", "url": None})
users = {u["username"]: u["id"] for u in call("GET", "/users")["items"]}
call("POST", "/recipients", {"name": "Команда (приёмка Y)", "module": "yellow", "address": to})
call("POST", "/recipients", {"name": "Команда (приёмка P)", "module": "parking", "address": to, "user_id": users["recipient"]})
print("камеры own-y, own-p (браузер, без зон); получатель Y и P — согласованный адрес; кабинет P — учётная запись recipient")
PY
    touch "$DIR/.configured"
  fi
  echo "Адрес: $(cat "$DIR/tunnel/tunnel.url")/login  (admin — пароль в $DIR/admin.pw)"
  echo "Окно событий с: $(cat "$DIR/not_before") (UTC). SMTP не настроен — письма не уходят."
  ;;
plan)
  DIR="${2:?каталог}"; shift 2
  [ $# -gt 0 ] || { echo "укажите delivery ID из журнала отправки"; exit 2; }
  ids=(); for i in "$@"; do ids+=(--id "$i"); done
  review="$DIR/review-$(date +%H%M%S)"
  E=$(env_for)
  (cd "$CODE/api" && env -i $E "$API_PY" -m app.delivery_acceptance plan "$review" "${ids[@]}")
  echo "Письма для просмотра: $review (не публиковать: адреса и номера)"
  ;;
down)
  E=$(env_for)
  (cd "$CODE" && env -i $E bash deploy/local/down.sh >/dev/null 2>&1 || true)
  bash "$CODE/deploy/live/gateway.sh" stop "$DIR/data/live" >/dev/null 2>&1 || true
  bash "$CODE/deploy/local/phone-tunnel.sh" down "$DIR/tunnel"
  echo "Стенд приёмки остановлен; данные сохранены в $DIR"
  ;;
*) sed -n 2,12p "$0"; exit 2 ;;
esac
