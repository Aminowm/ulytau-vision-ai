#!/usr/bin/env bash
# Резервная копия экземпляра (можно при работающем API): deploy/local/backup.sh [каталог] [--keep N]
# Каталог по умолчанию — ${UV_BACKUP_DIR:-<repo>/backups}/<экземпляр>. Архив содержит ГРНЗ и кадры:
# храните его зашифрованным и вне этого сервера (docs/BACKUP.md).
source "$(dirname "$0")/common.sh"
label="${UV_UI_MODULE:-all}"; [ "$label" = both ] && label=all
dir="${1:-${UV_BACKUP_DIR:-$ROOT/backups}/$label}"; shift || true
cd "$ROOT/api" && "$API_PY" -m app.cli backup "$dir" --label "$label" "$@"
