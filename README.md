# Ulytau Vision

Городская AI-платформа видеоконтроля для ГУ «Управление цифровых технологий области Ұлытау».
Решение двух кейсов хакатона Ulytau Hub на одном ядре:

- **Yellow Line Guard.** Нарушения остановки и стоянки в зоне разметки 1.4: порог N, отсчёт на устранение, карточка для сотрудника, оповещение, аналитика.
- **Smart Parking.** Въезд и выезд в зоне платной парковки, расчёт суммы (15 мин бесплатно, 100 ₸ за каждый начатый час), личный кабинет и внешний канал.

Интерфейс на казахском и русском. Распознавание выполняется **локально** открытыми моделями, платные облачные API не используются. Реестр моделей и лицензий — [docs/LICENSES.md](docs/LICENSES.md).

**Приёмка заказчика, 03.12.2026:** [матрица оригинальных ТЗ, фактические проверки и интеграция](docs/CUSTOMER_ACCEPTANCE.md) · [нативная установка Linux](deploy/customer/README.md) · [контролируемое внешнее уведомление](docs/CUSTOMER_NOTIFICATIONS.md) · [оценка собственных видео](docs/CUSTOMER_VIDEO_EVALUATION.md). Реальный LIVE, текущая доставка письма и установка Linux требуют отдельных натурных подтверждений; исторические файловые проверки ниже их не заменяют.

**Статус на 29.11.2026.** На Apple M1 проверен путь от видеофайла через локальные модели и API до карточки с двумя исходными кадрами в Chromium. На открытой записи проверены проезд без нарушения, бесплатная парковка и платная парковка с демонстрационным ускорением ×300. Код и схемы находятся в ветке `ai/codex`. Для измерения качества ГРНЗ нужны размеченные записи с целевых камер. Результаты проверки (внутренний документ, не публикуется) · [Контракт v1](contracts/v1) · [Запуск воркера](cv/README.md)

## Состав

```
api/      FastAPI + SQLAlchemy 2 + Alembic, SQLite (WAL); приём событий cv-worker, журналы, XLSX, SMTP, SSE
web/      React 18 + TypeScript + Vite, TanStack Query, react-i18next (kk/ru), SVG-редактор зон и графики
deploy/   Dockerfile, docker-compose.yml, Caddyfile (HTTPS), .env.example
cv/       CV-воркер: детекция, трекинг, OCR ГРНЗ, события (Codex)
domain/   правила: геометрия, неподвижность, автомат Y, сессии P, тариф (Codex)
docs/     требования, архитектура, план, API, расхождения контракта
```

Локальный сквозной стенд запускает API с собранным web и отдельный CV-процесс для каждой камеры. Базовый Compose запускает API, web и Caddy. Файл `deploy/docker-compose.cv.yml` добавляет два CV-процесса для камер Y и P.
Кадры и БД лежат в томе `data`. Кадры отдаются только через API с проверкой роли и объекта.

## Установка на сервер заказчика (Linux, Docker Compose)

Требования: Linux x86-64 или arm64, Docker Engine 24+ с Compose v2.17+, 2+ vCPU, 4+ ГБ RAM (без CV-воркера).
Для HTTPS нужна DNS-запись домена на сервер и открытые порты 80/443.

```bash
git clone <репозиторий> ulytau-vision && cd ulytau-vision/deploy
umask 077
cp .env.example .env
# заполнить .env: UV_DOMAIN, UV_PUBLIC_BASE_URL, UV_SMTP_*
docker compose up -d --build
docker compose exec -e UV_NEW_PASSWORD='сложный-пароль' api python -m app.cli create-user admin admin
```

Откройте `https://<UV_DOMAIN>` и войдите под `admin`. Дальше всё настраивается в интерфейсе:

1. **Камеры и зоны.** Добавьте камеры (модуль Y или P, адрес, координаты) и откройте «Разметить зоны». На кадре камеры нарисуйте линию с полосой (Y) или участок (Y/P). Зон на камеру может быть несколько. Активные зоны Y одной камеры не должны пересекаться.
2. **Параметры.** Y: порог N (по ТЗ 120 с) и время на устранение (60 с). P: бесплатное время (15 мин), тариф (100 ₸/ч), ускорение для демо (1 — реальное время), ёмкость.
3. **Пользователи.** Роли: администратор, оператор, сотрудник по штрафам (Y), получатель данных (кабинет P).
4. **Получатели.** E-mail для оповещений Y и для записей P. Получатель P, связанный с учётной записью, видит записи в личном кабинете.

### Прямой эфир (LIVE): камеры RTSP/RTSPS, HLS, iPhone

Источник камеры задаётся в интерфейсе («Камеры и зоны» → «Источник»), без правки файлов. Для этого нужен MediaMTX v1.21.4 (MIT) — путь в `UV_MEDIAMTX_BIN`. Шлюз стартует сам, когда задан первый источник. Адрес с паролем хранится только в `data/live` (0600). Частные сети разрешаются отдельно: `UV_SOURCES_ALLOW_PRIVATE=true`. Подробно, вместе с iPhone (Larix) и проверками: [docs/LIVE_SOURCES.md](docs/LIVE_SOURCES.md). Итоговая матрица приёмки: [docs/FINAL_ACCEPTANCE_MATRIX.md](docs/FINAL_ACCEPTANCE_MATRIX.md).

### Запуск камер Y и P

После создания камер укажите их ID в `deploy/.env` через `UV_YELLOW_CAMERA_ID` и `UV_PARKING_CAMERA_ID`. В `UV_CV_MODELS_DIR` укажите абсолютный путь к каталогу с файлами `vehicle.onnx`, `text_detector.onnx`, `text_reader.onnx` и `dictionary.yml`. Подготовка и проверка SHA-256 описаны в [инструкции CV](cv/README.md). Контейнеры монтируют этот каталог только для чтения. UID 10001 должен иметь право прохода в каталог и чтения файлов.

Из каталога `deploy/` при первой установке подготовьте файлы секретов. В `secrets/worker_token` поместите общий случайный токен API и воркеров, в `secrets/yellow_rtsp` и `secrets/parking_rtsp` — по одному полному RTSP-адресу соответствующей камеры. Создайте каталог с правами 0700, файлы с правами 0400 и владельцем UID 10001 на Linux. Используйте доверенный способ записи без вывода значений в терминал. Для существующего узла перенесите текущий токен в файл. При запуске с этим Compose-файлом оставьте `UV_WORKER_TOKEN` в `.env` пустым. API получает только общий токен, каждый воркер получает токен и адрес своей камеры. Секреты исключены из Git и контекста сборки.

```sh
export COMPOSE_FILE=docker-compose.yml:docker-compose.cv.yml
docker compose config --quiet
docker compose build api cv-yellow cv-parking
docker compose run --rm --no-deps --entrypoint python cv-yellow -m cv.models /models
docker compose up -d
docker compose ps
docker compose logs --tail=50 cv-yellow cv-parking
```

Оба процесса обращаются к API по loopback в его сетевом пространстве. Зоны, таймеры и тарифы приходят по API. Контейнер считается здоровым при свежем кадре и подтверждённом API статусе `online`. Удержанные события переводят камеру в `degraded`. Общий UID 10001 записывает JPEG в `/data/evidence` и снимки редактора в `/data/snapshots`. Состояние очереди каждой камеры находится в `/data/worker/<camera-id>`.

Для восстановления отправки на примере Y выполните команды ниже в той же оболочке. В переменной `CAMERA_ID` укажите фактический ID камеры из конфигурации. Остановленный воркер освобождает блокировку своей очереди.

```sh
CAMERA_ID=cam-y-01
docker compose stop cv-yellow
docker compose run --rm --no-deps --entrypoint /usr/local/bin/runtime-secrets cv-yellow \
  python -m cv.sender --backend http://127.0.0.1:8000 --camera "$CAMERA_ID" \
  --data-dir /data --output "/data/worker/$CAMERA_ID" --retry-failed
docker compose up -d cv-yellow
```

Для обновления используйте тот же `COMPOSE_FILE` и `docker compose up -d --build`. Резервная копия тома `data` включает БД приложения, записи воркеров и доказательства. Docker на машине разработки недоступен. Проверены конфигурация сервисов, команда healthcheck и сквозной путь в нативных процессах. Сборка образов, запуск Compose и приёмка на чистом Linux остаются открытыми.

## Локальная разработка (macOS / Linux)

```bash
# Backend
cd api
python3.11 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
export UV_DATA_DIR=../data UV_WORKER_TOKEN=dev-token
UV_NEW_PASSWORD='dev-password-1' .venv/bin/python -m app.cli create-user admin admin
.venv/bin/python -m uvicorn app.main:app --reload --port 8000

# Frontend (в другом терминале) — http://localhost:5173, /api проксируется на :8000
cd web && npm ci && npm run dev
```

### Тестовые данные для проверки интерфейса

```bash
cd api && .venv/bin/python -m app.cli seed-test-data --count 40   # создать
cd api && .venv/bin/python -m app.cli purge-test-data             # удалить
```

Это **явно помеченные тестовые данные**: камеры `test-*`, номера вида `101TST02`, кадры — нарисованные
заглушки с надписью «ТЕСТОВЫЕ ДАННЫЕ», уверенность OCR 0. В интерфейсе, XLSX и ленте они помечены «ТЕСТ».
Во внешний канал не отправляются. Это **не результаты ИИ**, и показывать их жюри как таковые нельзя.

## Релиз M5: руководство пользователя

[docs/M5_USER_GUIDE.md](docs/M5_USER_GUIDE.md) — запуск, роли, камеры и зоны, работа с Y и P, своя запись,
оценка ANPR, режимы ускорения. Точность чтения номеров РК пока не измерена.

## Внешние уведомления (SMTP)

Письма Y (нарушение «зафиксировано») и P (стоянка завершена) отправляются через любой SMTP-сервер с TLS.
Платные API не нужны: подойдёт ящик команды с двухэтапной защитой и **паролем приложения**.

```sh
# 1. Пароль приложения — скрытым вводом в приватный файл (вне Git, права 0600)
umask 077 && read -rs 'P?Пароль приложения SMTP: ' && echo && printf '%s' "$P" > data/smtp.pw && unset P
# 2. Настройки — без секрета в окружении: только путь к файлу и разрешённые адреса
export UV_SMTP_HOST=smtp.example.com UV_SMTP_PORT=587 UV_SMTP_STARTTLS=true UV_SMTP_SSL=false
export UV_SMTP_USER=team@example.com UV_SMTP_FROM=team@example.com
export UV_SMTP_PASSWORD_FILE="$PWD/data/smtp.pw" UV_SMTP_ALLOWED_RECIPIENTS=team@example.com
# 3. Проверочное письмо (без журналов и кадров), затем перезапуск стенда в этой же сессии
(cd api && UV_DATA_DIR=<каталог данных> .venv/bin/python -m app.cli send-test-mail team@example.com)
deploy/demo/demo.sh all down && deploy/demo/demo.sh all up
```

Затем «Получатели» → адрес (ru или kk). Сертификат сервера проверяется всегда (без перехода на открытый
текст); `UV_SMTP_ALLOWED_RECIPIENTS` не даёт отправить письмо на другой адрес; повтор отправленного письма
отклоняется, повторное событие не создаёт новое письмо. Пока включён SMTP или есть активные получатели,
`replay` контрольной записи отказывается работать (защита от случайных писем). Проверка без реальной
отправки — `deploy/local/mailsink.py`. Пароль приложения после мероприятия отзовите у почтового провайдера.

## Онлайн-развёртывание, безопасность, резервные копии

- Два продукта на одном сервере с HTTPS: [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) (`deploy/docker-compose.products.yml`).
- Резервное копирование и восстановление: [docs/BACKUP.md](docs/BACKUP.md) (`deploy/demo/demo.sh <case> backup|restore`).
- Аудит безопасности и остающиеся риски: [docs/SECURITY_AUDIT.md](docs/SECURITY_AUDIT.md).
- Проверка почты без реальной отправки: `api/.venv/bin/python deploy/local/mailsink.py data/mailsink`.

## Две демонстрации (Yellow Line Guard и Smart Parking)

Два изолированных стенда на одной машине — отдельные порты, БД, токены воркера и cookie, интерфейс
каждого показывает только свой кейс: `deploy/demo/demo.sh all up` (пароль admin — скрытым вводом в `UV_ADMIN_PASSWORD`, см. ниже)
(Y — http://127.0.0.1:8101, P — http://127.0.0.1:8102), остановка — `deploy/demo/demo.sh all down`.
Автоматический прогон обоих кейсов и синхронные кадры AI описаны в [руководстве M4](docs/M4_DEMO.md). Параметры отдельных стендов приведены в [руководстве M3](docs/DEMO.md).

## Локальный запуск на Apple M1 без Docker

Проверено на Apple M1 (macOS, arm64, Python 3.11, Node 22): API с собранным web, CV-воркер на записи,
журнал и кабинет, остановка. Всё работает только на `127.0.0.1`: наружу ничего не публикуется.

**1. Один раз — окружения и модели**

```bash
python3.11 -m venv api/.venv && api/.venv/bin/pip install -r api/requirements.txt
(cd web && npm ci && npm run build)                        # web/dist отдаёт API
python3.11 -m venv .venv && .venv/bin/pip install -r cv/requirements.txt "httpx==0.29.0"   # httpx — для replay
.venv/bin/python -m cv.models .venv/ulytau-models --download   # веса по models/manifest.json (SHA-256)
.venv/bin/python -m cv.models .venv/ulytau-models              # проверка хешей без сети
# Контрольная запись (Wikimedia Commons, CC BY-SA 4.0, docs/LICENSES.md) — только для replay:
curl -fL -o .venv/ulytau-models/public-traffic.webm \
  "https://commons.wikimedia.org/wiki/Special:FilePath/Cars_Passing_by_at_Night.webm"
echo "f15a2299b70fe4f43b87e411ccc05641d34e4dd74139c3247acf61f630e3b3c0  .venv/ulytau-models/public-traffic.webm" | shasum -a 256 -c
```

**2. Запуск**

```bash
# Пароль admin — скрытым вводом, не в командной строке (иначе попадёт в историю терминала)
read -rs 'UV_ADMIN_PASSWORD?Пароль admin (≥10): ' && echo && export UV_ADMIN_PASSWORD   # zsh; в bash: read -rsp
deploy/local/up.sh && unset UV_ADMIN_PASSWORD           # API + web: http://127.0.0.1:8000
# Оба продукта отдельно (Y :8101, P :8102) и контрольная запись: deploy/demo/demo.sh all up && deploy/demo/demo.sh all replay
# Смена пароля (скрытый ввод, все сессии завершаются): cd api && UV_DATA_DIR=<каталог данных> .venv/bin/python -m app.cli set-password admin
```

Войдите под `admin`. В «Камеры и зоны» создайте камеру (например, `cam-p-01`, Smart Parking) и разметьте
зону. Если воркер ещё не писал снимок, загрузите стоп-кадр. Затем запустите воркер этой камеры:

```bash
# разрешённая запись (UTC-время первого кадра обязательно):
deploy/local/worker.sh cam-p-01 --file /путь/к/записи.mp4 --start 2026-11-29T10:00:00+05:00
# поток камеры: адрес только в окружении процесса, не в аргументах и не в файлах репозитория
ULYTAU_RTSP_URL='rtsp://…' deploy/local/worker.sh cam-p-01 --rtsp-env
deploy/local/status.sh                                     # состояние процессов и /healthz
```

**3. Остановка**

```bash
deploy/local/down.sh   # воркеры — SIGINT (досылают очередь, до 45 с), затем API
```

Данные, журналы процессов (`data/run/*.log`) и секрет канала воркера (`data/run/worker_token`, 0600)
лежат в `data/` (0700, в git не попадает). Другие пути задаются переменными `UV_DATA_DIR`, `UV_PORT`,
`UV_API_PYTHON`, `UV_CV_PYTHON`, `UV_MODELS_DIR`. Письма уходят, только если заданы `UV_SMTP_*`,
иначе задания получают статус «ошибка: SMTP не настроен».

## Тесты

| Набор | Команда | Что проверяет |
|---|---|---|
| API (pytest) | `cd api && .venv/bin/python -m pytest -q` | роли и CSRF, доступ к кадрам по объекту, зоны и версии, приём событий (идемпотентность, переходы, отказы), тариф по таблице PDF и границам, двойная проверка суммы, аналитика против ручного эталона = XLSX, доставка (отказ → повтор → одно письмо), совместимость с конвертами `cv/events.py` |
| Web unit (vitest) | `cd web && npm test` | полнота словарей kk/ru и всех ключей из кода, формат времени Asia/Almaty, длительности и ₸, геометрия полосы = сервер, бейджи статусов |
| Типы и сборка | `cd web && npm run build` | `tsc -b` + production-сборка |
| Браузер (Playwright) | `cd web && npx playwright install chromium && npm run e2e` | вход и ошибки, роли, журналы и поиск, карточка + XLSX, аналитика + сводный отчёт, расчёт P + выгрузка, редактор зон (создание, правка, пересечение, удаление), версии настроек, kk/ru, ссылка из письма, кабинет на телефоне |

Команды проверки контрактов, доставки и реального видео приведены в [инструкции CV](cv/README.md).

Стенд Playwright для регрессионных тестов интерфейса поднимается автоматически (`web/e2e/server.sh`): временная БД и тестовые данные с меткой «ТЕСТ».

## Безопасность

- Пароли — Argon2id. Сессия — HttpOnly cookie (Secure за HTTPS). Изменяющие запросы защищены CSRF-заголовком, перебор паролей ограничен.
- Права проверяются на каждом запросе: роль и принадлежность объекта (кадр, кабинет, выгрузка, ссылка из письма).
- `/internal/v1` (cv-worker) доступен только по секрету `UV_WORKER_TOKEN`, Caddy наружу его не проксирует. Без токена канал отключён.
- Кадры хранятся вне статики, API отдаёт только `.jpg` из каталога доказательств и проверяет путь.
- Секреты (SMTP, поток УЦТ) — только в `.env` и окружении, их нет в БД, логах и клиентском JS.
- ГРНЗ не попадает в журналы доступа: uvicorn пишет путь без строки запроса (`?plate=…` → `?…`), access-лог Caddy выключен.
- Выход, смена пароля или роли и отключение пользователя завершают его сессии, в том числе живую ленту (SSE), в течение секунды.
- Хранение кадров: `UV_EVIDENCE_RETENTION_DAYS` (0 — без автоудаления) или `python -m app.cli purge-evidence --days N [--dry-run]`. Удаляются только JPEG, метаданные и журналы сохраняются. Кадры непроверенных карточек «зафиксировано» не удаляются. Срок согласуется с УЦТ.
- Оригиналы ТЗ (`docs/*.pdf`), записи, кадры, БД, веса и `deploy/secrets/` исключены из git, это проверяет `api/tests/test_repo_hygiene.py`.

## Документация

- [docs/API.md](docs/API.md) — маршруты API (генерируется: `cd api && .venv/bin/python -m app.cli api-doc > ../docs/API.md`)
- [docs/CONTRACT_GAPS.md](docs/CONTRACT_GAPS.md) — расхождения cv-worker ↔ API для contracts/v1

## Лицензии компонентов (web и API)

Только MIT / BSD / Apache-2.0 / OFL / HPND: FastAPI, Starlette, Uvicorn, SQLAlchemy, Alembic, Pydantic,
argon2-cffi, openpyxl, Pillow (HPND), tzdata (Apache-2.0), email-validator (Unlicense), React, React Router,
TanStack Query, i18next, Vite, шрифт Inter (SIL OFL 1.1), Caddy (Apache-2.0). Модели и CV-зависимости —
[docs/LICENSES.md](docs/LICENSES.md) (ведёт Codex).
