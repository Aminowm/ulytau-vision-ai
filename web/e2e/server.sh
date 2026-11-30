#!/usr/bin/env bash
# E2E-стенд: свежая временная БД, пользователи, ЯВНО ПОМЕЧЕННЫЕ тестовые данные, API отдаёт web/dist.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
export UV_DATA_DIR="$(mktemp -d -t uv-e2e)"
export UV_WORKER_TOKEN="e2e-worker-token"
export UV_PUBLIC_BASE_URL="http://127.0.0.1:8765"
export UV_NEW_PASSWORD="e2e-password-123"
cd "$ROOT/api"
PY="${ULYTAU_TEST_PYTHON:-.venv/bin/python}"
"$PY" -m app.cli migrate >/dev/null
"$PY" -m app.cli create-user admin admin >/dev/null
"$PY" -m app.cli create-user operator operator >/dev/null
"$PY" -m app.cli create-user inspector inspector >/dev/null
"$PY" -m app.cli create-user recipient recipient --locale kk >/dev/null
"$PY" -m app.cli seed-test-data --count 25 >/dev/null
exec "$PY" -m uvicorn app.main:app --host 127.0.0.1 --port 8765 --log-level warning
