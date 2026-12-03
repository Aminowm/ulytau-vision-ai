#!/usr/bin/env bash
# Переключение публичных стендов защиты на рабочий продукт (final/integration) с ЧИСТЫМИ базами.
#
#   deploy/defense/final-switch.sh prepare        чистые базы data/final-{yellow,parking}: учётные записи всех ролей,
#                                                 получатели и параметры переносятся из действующих баз (пароли прежние,
#                                                 хеши копируются, ничего не печатается). Действующие стенды не затрагиваются.
#   deploy/defense/final-switch.sh switch --yes   резервная копия → остановка → подмена каталогов данных → без файла
#                                                 демо-сценариев → запуск кода этого worktree → проверка. ТОЛЬКО с разрешения владельца.
#   deploy/defense/final-switch.sh rollback --yes  прежние базы, прежний release.env и прежний код (ulytau-defense).
#   deploy/defense/final-switch.sh status
#
# Funnel и адреса сайтов не меняются. Прежние данные не удаляются: data/release-<m>.pre-final-<время>.
set -euo pipefail
CODE="$(cd "$(dirname "$0")/../.." && pwd)"
RELEASE="${UV_RELEASE_DIR:-$HOME/Projects/ulytau-release}"
OLD_CODE="${UV_OLD_CODE:-$HOME/Projects/ulytau-defense}"
D="$RELEASE/data"
PY="$RELEASE/api/.venv/bin/python"
STAMP_FILE="$D/defense/final-switch.state"
say() { printf '%s\n' "$*"; }

prepare() {
  for m in yellow parking; do
    new="$D/final-$m"; old="$D/release-$m"
    [ -e "$new" ] && { say "уже подготовлено: $new (удалите вручную, чтобы подготовить заново)"; continue; }
    mkdir -m 700 "$new"
    (cd "$CODE/api" && UV_DATA_DIR="$new" "$PY" -m app.cli migrate >/dev/null)
    "$PY" - "$old/ulytau.sqlite3" "$new/ulytau.sqlite3" <<'PY'
import sqlite3, sys
src, dst = sys.argv[1], sys.argv[2]
con = sqlite3.connect(dst, uri=True)
con.execute("ATTACH DATABASE ? AS old", (f"file:{src}?mode=ro",))
def cols(schema, t):
    return [r[1] for r in con.execute(f"PRAGMA {schema}.table_info({t})")]
for t, where in (("users", "WHERE is_active = 1"), ("recipients", ""), ("settings", ""), ("settings_versions", "")):
    c = [x for x in cols("main", t) if x in cols("old", t)]
    cl = ", ".join(c)
    n = con.execute(f"INSERT INTO main.{t} ({cl}) SELECT {cl} FROM old.{t} {where}").rowcount
    print(f"  {t}: перенесено {n}")
con.commit()
print("  роли:", ", ".join(f"{r}×{n}" for r, n in con.execute("SELECT role, count(*) FROM users GROUP BY role")))
PY
    chmod 600 "$new/ulytau.sqlite3"
    say "подготовлено: $new"
  done
}

switch() {
  [ "${1:-}" = "--yes" ] || { say "Переключение только с разрешения владельца: $0 switch --yes"; exit 2; }
  for m in yellow parking; do [ -d "$D/final-$m" ] || { say "нет $D/final-$m — сначала prepare"; exit 1; }; done
  ts=$(date +%Y%m%d-%H%M%S)
  (cd "$OLD_CODE" && deploy/defense/defense.sh backup)
  (cd "$OLD_CODE" && deploy/defense/defense.sh stop)
  for m in yellow parking; do
    mv "$D/release-$m" "$D/release-$m.pre-final-$ts"
    mv "$D/final-$m" "$D/release-$m"
  done
  cp -p "$D/release.env" "$D/release.env.pre-final-$ts"
  # демо-сценарии с прежней записью больше не подключаются (свои записи загружаются в интерфейсе)
  sed -i '' -E 's#^export UV_DEMO_(Y|P)_SCENARIOS=.*#export UV_DEMO_\1_SCENARIOS=#' "$D/release.env"
  echo "$ts" > "$STAMP_FILE"
  (cd "$CODE" && deploy/defense/defense.sh start && deploy/defense/defense.sh status)
  say "Переключено ($ts). Откат: $0 rollback --yes"
}

rollback() {
  [ "${1:-}" = "--yes" ] || { say "$0 rollback --yes"; exit 2; }
  ts=$(cat "$STAMP_FILE" 2>/dev/null) || { say "нет записи о переключении ($STAMP_FILE)"; exit 1; }
  (cd "$CODE" && deploy/defense/defense.sh stop) || true
  for m in yellow parking; do
    d="$D/release-$m"
    [ -f "$d/live/gateway.pid" ] && bash "$CODE/deploy/live/gateway.sh" stop "$d/live" || true
    pkill -f "app.services.hls_guard $d/live" || true
    mv "$d" "$D/final-$m.after-$ts"          # рабочие данные новой версии сохраняются
    mv "$D/release-$m.pre-final-$ts" "$d"
  done
  pkill -f "deploy/live/browser_bridge.py" || true
  cp -p "$D/release.env.pre-final-$ts" "$D/release.env"
  rm -f "$STAMP_FILE"
  (cd "$OLD_CODE" && deploy/defense/defense.sh start && deploy/defense/defense.sh status)
  say "Откат выполнен: прежние базы и код."
}

case "${1:-}" in
  prepare) prepare ;;
  switch) switch "${2:-}" ;;
  rollback) rollback "${2:-}" ;;
  status) ls -d "$D"/final-* "$D"/release-*.pre-final-* 2>/dev/null || true; [ -f "$STAMP_FILE" ] && say "переключено: $(cat "$STAMP_FILE")" || say "не переключено" ;;
  *) sed -n 2,13p "$0"; exit 2 ;;
esac
