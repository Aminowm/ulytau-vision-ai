#!/usr/bin/env bash
# Запуск API + собранного web на 127.0.0.1:${UV_PORT:-8000}. Повторный запуск безопасен.
# Необязательно: UV_ADMIN_PASSWORD — создать пользователя admin при первом запуске.
source "$(dirname "$0")/common.sh"
[ -x "$API_PY" ] || { echo "Нет $API_PY — см. README «Локальный запуск»: python3.11 -m venv api/.venv …"; exit 1; }
[ -f "$ROOT/web/dist/index.html" ] || { echo "Нет web/dist — выполните: (cd web && npm ci && npm run build)"; exit 1; }
if alive "$RUN/api.pid"; then echo "API уже запущен (pid $(cat "$RUN/api.pid"))"; exit 0; fi

# Probe before migrations or creating users. An unrelated healthy API may already own this port.
"$API_PY" - "$PORT" <<'PYPORT'
import socket
import sys
with socket.socket() as listener:
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        listener.bind(("127.0.0.1", int(sys.argv[1])))
    except OSError:
        sys.exit("Порт уже занят. Укажите свободный порт этого стенда.")
PYPORT

export UV_WORKER_TOKEN="$(worker_token)"
cd "$ROOT/api"
if [ -n "${UV_ADMIN_PASSWORD:-}" ]; then
  # create-user сам применяет миграции — один запуск интерпретатора вместо двух
  if ! out="$(UV_NEW_PASSWORD="$UV_ADMIN_PASSWORD" "$API_PY" -m app.cli create-user admin admin 2>&1)"; then
    case "$out" in
      *"существует"*) ;;  # повторный запуск: пароль существующего admin не меняется
      *) echo "admin не создан: $out" >&2; exit 1 ;;
    esac
  fi
else
  "$API_PY" -m app.cli migrate >/dev/null
fi
# Пароль нужен только create-user: долгоживущий процесс API его не наследует (ps -E)
unset UV_ADMIN_PASSWORD UV_NEW_PASSWORD
nohup "$API_PY" -m uvicorn app.main:app --host 127.0.0.1 --port "$PORT" >>"$RUN/api.log" 2>&1 &
echo $! > "$RUN/api.pid"
for _ in $(seq 1 60); do
  if alive "$RUN/api.pid" && curl -fsS "http://127.0.0.1:$PORT/healthz" >/dev/null 2>&1; then
    echo "API: http://127.0.0.1:$PORT  (pid $(cat "$RUN/api.pid"), журнал $RUN/api.log)"; exit 0
  fi
  alive "$RUN/api.pid" || break
  sleep 0.2
done
echo "API не запустился, см. $RUN/api.log"; tail -20 "$RUN/api.log"; exit 1
