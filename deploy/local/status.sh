#!/usr/bin/env bash
source "$(dirname "$0")/common.sh"
for f in "$RUN"/*.pid; do
  [ -e "$f" ] || continue
  n="$(basename "$f" .pid)"
  if alive "$f"; then echo "$n: работает (pid $(cat "$f"))"; else echo "$n: остановлен"; fi
done
curl -fsS "http://127.0.0.1:$PORT/healthz" >/dev/null 2>&1 && echo "API /healthz: ok" || echo "API /healthz: нет ответа"
