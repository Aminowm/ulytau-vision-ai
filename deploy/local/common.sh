# Общие настройки локального запуска без Docker (macOS arm64 / Linux). Подключается из up/worker/down/status.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
export UV_DATA_DIR="${UV_DATA_DIR:-$ROOT/data}"
API_PY="${UV_API_PYTHON:-$ROOT/api/.venv/bin/python}"
CV_PY="${UV_CV_PYTHON:-$ROOT/.venv/bin/python}"
MODELS="${UV_MODELS_DIR:-$ROOT/.venv/ulytau-models}"
PORT="${UV_PORT:-8000}"
RUN="$UV_DATA_DIR/run"
# Байткод — в общий кеш вне исходников (не засоряет дерево и не компилирует модули при каждом старте)
export PYTHONPYCACHEPREFIX="${PYTHONPYCACHEPREFIX:-$ROOT/.cache/pycache}"
export UV_PUBLIC_BASE_URL="${UV_PUBLIC_BASE_URL:-http://127.0.0.1:$PORT}"

mkdir -p "$RUN" && chmod 700 "$UV_DATA_DIR" "$RUN"

alive() { [ -f "$1" ] && kill -0 "$(cat "$1")" 2>/dev/null; }

worker_token() {
  # Секрет канала cv → API: создаётся один раз, хранится только в data/run (0600), в git не попадает.
  local f="$RUN/worker_token"
  if [ ! -s "$f" ]; then
    (umask 077; "$API_PY" -c 'import secrets; print(secrets.token_hex(32))' > "$f")
  fi
  cat "$f"
}
