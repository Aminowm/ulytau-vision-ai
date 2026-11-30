# Резервное копирование и восстановление

[Claude] 2026-11-30. Каждый продукт копируется и восстанавливается отдельно. Архив содержит ГРНЗ и кадры —
это персональные данные: хранить зашифрованным, вне сервера и не дольше срока хранения кадров.

## Что входит в архив

| Входит | Не входит |
|---|---|
| БД SQLite — согласованная копия через online-backup (API может работать) | токен воркера и прочие секреты (`data/run`) |
| кадры-доказательства `evidence/` | временное превью CV (`snapshots/preview`) |
| опорные кадры камер `snapshots/*.jpg` | журналы, кеши |
| `manifest.json`: версия схемы, число записей, SHA-256 каждого файла | веса моделей (восстанавливаются `cv.models --download` с проверкой хешей) |

Архив `ulytau-<yellow|parking>-<UTC>.tar.gz`, права 0600, каталог 0700. Пароли пользователей входят
в БД (Argon2id-хеши) — после восстановления вход прежними паролями.

## Локальные стенды (Mac, без Docker)

```sh
deploy/demo/demo.sh yellow backup                 # → backups/yellow/ulytau-yellow-<UTC>.tar.gz
deploy/demo/demo.sh all backup                    # оба продукта
deploy/demo/demo.sh parking backup /Volumes/USB/ulytau --keep 7   # свой каталог, хранить 7 последних
api/.venv/bin/python -m app.cli verify-backup backups/yellow/ulytau-yellow-<UTC>.tar.gz

deploy/demo/demo.sh yellow down                   # восстановление — только на остановленном стенде
deploy/demo/demo.sh yellow restore backups/yellow/ulytau-yellow-<UTC>.tar.gz
deploy/demo/demo.sh yellow up
```

Восстановление проверяет состав, SHA-256, целостность БД и пути внутри архива; прежние данные не
удаляются, а переносятся в `data/demo-yellow/pre-restore-<UTC>/` (откат — перенос обратно). Схема БД
доводится до текущей версии. Новый токен воркера создаётся при `up` — воркеры получают его автоматически.

## Сервер (docker-compose.products.yml)

```sh
cd /srv/ulytau/deploy
C="docker compose -f docker-compose.products.yml"
$C exec api-yellow  python -m app.cli backup /backups --keep 14
$C exec api-parking python -m app.cli backup /backups --keep 14
# зашифровать и вынести с сервера (ключ age хранится у владельца, не на сервере)
age -r <публичный-ключ> -o yellow.tar.gz.age backups/yellow/ulytau-yellow-<UTC>.tar.gz
```

Ежедневно (cron хоста, 03:30):
`30 3 * * * cd /srv/ulytau/deploy && docker compose -f docker-compose.products.yml exec -T api-yellow python -m app.cli backup /backups --keep 14`
(и такая же строка для `api-parking`), затем копирование зашифрованных архивов во внешнее хранилище.

Восстановление на сервере:

```sh
$C stop cv-yellow api-yellow
$C run --rm --no-deps api-yellow python -m app.cli restore /backups/ulytau-yellow-<UTC>.tar.gz --force
$C up -d api-yellow && $C --profile cv up -d cv-yellow
```

## Проверка копий

Раз в неделю: `verify-backup` последнего архива и пробное восстановление на отдельном стенде
(`UV_DEMO_Y_DATA=/tmp/restore-test deploy/demo/demo.sh yellow restore …`, затем `up` на свободном порту
`UV_DEMO_Y_PORT`). Автотесты: `api/tests/test_backup.py` (повреждённый архив, выход за каталог, ротация)
и `test_local_scripts.py::test_backup_restore_scripts_on_a_real_stand` (копия работающего стенда →
восстановление → вход прежним паролем).
