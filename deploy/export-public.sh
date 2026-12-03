#!/usr/bin/env bash
# Чистая публичная копия релиза: deploy/export-public.sh <ветка> <каталог-копии>
# Каталог — отдельный git-репозиторий (без remote). Исключаются пересказы закрытых материалов организаторов,
# внутренняя переписка команды и матрицы требований; ссылки на них заменяются пометкой. Ничего не публикует.
set -euo pipefail
ref="${1:?ветка}"; dst="${2:?каталог копии}"
src="$(cd "$(dirname "$0")/.." && pwd)"
EXCLUDE=(docs/REQUIREMENTS.md docs/MASTER_PLAN.md docs/REQUIREMENTS_CHECK.md docs/M7_ACCEPTANCE.md docs/M8_READINESS.md docs/M10_ACCEPTANCE.md docs/DEMO_FINAL.md docs/M12_SMTP.md docs/M13_FINAL_AUDIT.md docs/M14_CRITICAL_FIXES.md docs/M14_OWN_VIDEO_PROTOCOL.md docs/M15_RELEASE_INTEGRATION.md docs/M16_INTEGRITY.md docs/M17_FINAL_ACCEPTANCE.md docs/M18_LIVE.md docs/M19_REMOTE_DEMO.md
         docs/HANDOFF.md docs/TASKS.md docs/CLAUDE_REVIEW.md AGENTS.md CLAUDE.md)
[ -d "$dst/.git" ] || { echo "$dst — не git-репозиторий (создайте: git init -b main)"; exit 1; }
git -C "$dst" rm -rqf --ignore-unmatch . >/dev/null
git -C "$src" archive "$ref" | tar -x -C "$dst"
for f in "${EXCLUDE[@]}"; do rm -f "$dst/$f"; done
python3 - "$dst" "${EXCLUDE[@]}" <<'PY'
import pathlib, re, sys
root, excl = pathlib.Path(sys.argv[1]), [pathlib.Path(p).name for p in sys.argv[2:]]
pat = re.compile(r"\[([^\]]+)\]\((?:\.\./|docs/)?(" + "|".join(map(re.escape, excl)) + r")(#[^)]*)?\)")
for p in root.rglob("*"):
    if p.suffix not in (".md", ".py", ".ts", ".tsx", ".sh", ".json", ".yml", ".html") or ".git" in p.parts or "node_modules" in p.parts:
        continue
    s = p.read_text(encoding="utf-8")
    t = pat.sub(lambda m: m.group(1) + " (внутренний документ, не публикуется)", s).replace(
        "(см. внутреннюю документацию)", "(см. внутреннюю документацию)")
    t = "\n".join(l for l in t.split("\n") if not re.search(r"(MASTER_PLAN|REQUIREMENTS)\.md \(внутренний документ", l))
    t = re.sub(r"[a-z0-9-]+\.tail[a-z0-9]+\.ts\.net", "<адрес-стенда>.ts.net", t)   # имя узла tailnet не публикуется
    if t != s:
        p.write_text(t, encoding="utf-8")
PY
cd "$dst"
# Проверки: нет реальных номеров из приватной разметки, паролей, ключей, личных email, бинарных данных
bad=0
if [ -n "${UV_PRIVATE_PLATES:-}" ]; then   # JSON приватной разметки (M8): номера сверяются, но не выводятся
  python3 - "$UV_PRIVATE_PLATES" . <<'PY' || bad=1
import json, pathlib, re, sys
def strings(x):
    if isinstance(x, dict): return [s for v in x.values() for s in strings(v)]
    if isinstance(x, list): return [s for v in x for s in strings(v)]
    return [x] if isinstance(x, str) else []
norm = lambda s: re.sub(r"[^0-9A-ZА-Я]", "", s.upper())
plates = {norm(s) for s in strings(json.load(open(sys.argv[1]))) if re.fullmatch(r"[0-9]{3}[A-ZА-Я]{2,3}[0-9]{2}", norm(s))}
hits = 0
for p in pathlib.Path(sys.argv[2]).rglob("*"):
    if ".git" in p.parts or not p.is_file(): continue
    try: text = norm(p.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, OSError): continue
    hits += sum(1 for pl in plates if pl in text)
print(f"Сверено номеров из приватной разметки: {len(plates)}, найдено в копии: {hits}")
sys.exit(1 if hits or not plates else 0)
PY
else
  echo "UV_PRIVATE_PLATES не задан — сверка с приватной разметкой пропущена"
fi
grep -rnIiE --exclude-dir=.git -e '-----BEGIN [A-Z ]*PRIVATE KEY|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{30}|@gmail\.|@mail\.ru|@yandex\.' . && bad=1
# адреса tailnet (100.64.0.0/10, кроме нейтральных 100.64.0.0/1 в тестах), имена *.ts.net, домашние каталоги
grep -rnIE --exclude-dir=.git -e '\b100\.(6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])\.[0-9]{1,3}\.[0-9]{1,3}\b' . | grep -vE '100\.64\.0\.[01]\b|100\.64\.0\.0/10' && bad=1
grep -rnIE --exclude-dir=.git -e '[a-z0-9-]+\.tail[a-z0-9]+\.ts\.net|/Users/[a-z]' . && bad=1
find . -path ./.git -prune -o -type f \( -iname '*.pdf' -o -iname '*.jpg' -o -iname '*.jpeg' -o -iname '*.png' -o -iname '*.mp4' \
  -o -iname '*.webm' -o -iname '*.onnx' -o -iname '*.sqlite3' -o -name '.env' -o -iname '*.pw' \) -print | grep . && bad=1
[ "$bad" = 0 ] || { echo "Найдены данные, которые нельзя публиковать — копия не закоммичена"; exit 1; }
git add -A
echo "Готово к коммиту: $(git diff --cached --stat | tail -1)"
