#!/usr/bin/env bash
# Временный HTTPS-адрес для проверки настоящего телефона через мобильный интернет.
# Cloudflare Quick Tunnel: без аккаунта, без открытия портов и без изменения Tailscale Funnel / публичных сайтов.
# Адрес случайный (*.trycloudflare.com) и живёт, пока запущен туннель; после «down» он перестаёт работать.
#   deploy/local/phone-tunnel.sh up   <порт API> <каталог состояния>   → печатает https-адрес
#   deploy/local/phone-tunnel.sh down <каталог состояния>
#   deploy/local/phone-tunnel.sh url  <каталог состояния>
set -euo pipefail
cmd="${1:-}"
case "$cmd" in
  up)
    port="$2"; dir="$3"; mkdir -p "$dir"
    command -v cloudflared >/dev/null || { echo "Нет cloudflared. Установите: brew install cloudflared" >&2; exit 1; }
    if [ -f "$dir/tunnel.pid" ] && kill -0 "$(cat "$dir/tunnel.pid")" 2>/dev/null; then cat "$dir/tunnel.url"; exit 0; fi
    : > "$dir/tunnel.log"
    nohup cloudflared tunnel --no-autoupdate --url "http://127.0.0.1:$port" >"$dir/tunnel.log" 2>&1 &
    echo $! > "$dir/tunnel.pid"
    for _ in $(seq 60); do
      url=$(grep -Eo 'https://[a-z0-9-]+\.trycloudflare\.com' "$dir/tunnel.log" | head -1 || true)
      [ -n "$url" ] && { echo "$url" > "$dir/tunnel.url"; echo "$url"; exit 0; }
      sleep 1
    done
    echo "Туннель не получил адрес, журнал: $dir/tunnel.log" >&2; exit 1 ;;
  down)
    dir="$2"
    [ -f "$dir/tunnel.pid" ] && kill "$(cat "$dir/tunnel.pid")" 2>/dev/null || true
    rm -f "$dir/tunnel.pid" "$dir/tunnel.url"; echo "Туннель остановлен" ;;
  url) cat "$2/tunnel.url" ;;
  *) echo "usage: $0 up <port> <dir> | down <dir> | url <dir>" >&2; exit 2 ;;
esac
