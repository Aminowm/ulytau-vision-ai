# Установка у заказчика: нативный Linux

Статус 03.12.2026: инструкция и unit подготовлены по существующим скриптам; **установка на Linux и systemd здесь не исполнялись**. Обязателен отдельный приёмочный сервер. Не выполнять эти команды на действующем публичном стенде. Проверенные функции и незакрытые условия — [CUSTOMER_ACCEPTANCE](../../docs/CUSTOMER_ACCEPTANCE.md).

## Комплект и ресурсы

- Выделенный Linux Debian 12 x86-64/arm64 с Python 3.11, Node 22, bash, curl, procps (`pgrep`), FFmpeg, CA-сертификатами, синхронизацией времени. Подбор колёс CV для архитектуры проверять при установке.
- Для двух камер планировать не менее 4 выделенных CPU-ядер и 8 GB RAM; 16 GB дают запас. Это стартовый бюджет пилота, **не подтверждённая производительность Linux**. GPU не обязателен. На M2 два файловых воркера потребляли суммарно около 3,6 CPU-ядер; реальную нагрузку определяет разрешение/частота и число автомобилей.
- SSD: ОС/окружения/модели отдельно от данных. Размер evidence оценить как `событий/сутки × кадров/событие × средний размер JPEG × дней хранения`, плюс резервные копии и минимум 30% запаса. Срок хранения утверждает заказчик, автоматическое удаление по умолчанию выключено.
- Исходники с зафиксированным Git SHA, `api/requirements.txt`, `cv/requirements.txt`, `web/package-lock.json`, веса из `models/manifest.json`, лицензии и NOTICE, MediaMTX **1.21.4 для Linux нужной архитектуры**. Darwin-бинарник не подходит. Проверить архив Linux по контрольной сумме издателя до установки; сумма Darwin из реестра не применима.
- DNS/HTTPS для двух продуктов, доступ к разрешённым камерам, учётная запись SMTP с TLS, согласованные сотрудники/получатели. RTSP-адреса и пароли не включать в документацию, Git, командную строку или снимки экрана.

## Чистая установка

Команды ниже выполняет администратор нового сервера. `/srv/ulytau/app` — **новая** копия согласованной ревизии, не существующий стенд. Не использовать demo seed или чужую запись. Сохранить `git rev-parse HEAD` в акте поставки.

```bash
sudo apt-get update
sudo apt-get install -y python3.11 python3.11-venv python3-pip build-essential \
  curl ca-certificates procps ffmpeg libgl1 libglib2.0-0
# Node 22 и MediaMTX 1.21.4 установить из утверждённого комплекта поставки.
node --version
sudo useradd --system --home /srv/ulytau --shell /usr/sbin/nologin ulytau
sudo install -d -o ulytau -g ulytau -m 0750 /srv/ulytau /srv/ulytau/tools
sudo install -d -o ulytau -g ulytau -m 0700 /var/lib/ulytau/yellow /var/lib/ulytau/parking
sudo install -d -o root -g ulytau -m 0750 /etc/ulytau
# Разместить исходники в /srv/ulytau/app и предоставить ulytau право сборки этой новой копии.
cd /srv/ulytau/app
sudo -u ulytau python3.11 -m venv api/.venv
sudo -u ulytau api/.venv/bin/pip install -r api/requirements.txt
sudo -u ulytau python3.11 -m venv .venv
sudo -u ulytau .venv/bin/pip install -r cv/requirements.txt
sudo -u ulytau bash -c 'cd /srv/ulytau/app/web && npm ci --no-audit --no-fund && npm run build'
# Передать проверенные веса в /srv/ulytau/models (чтение для ulytau).
sudo -u ulytau .venv/bin/python -m cv.models /srv/ulytau/models
/srv/ulytau/tools/mediamtx --version
```

Альтернатива передаче весов: явное разрешение на загрузку и `.venv/bin/python -m cv.models /srv/ulytau/models --download`. Проверка без `--download` обязательна и для offline-комплекта. По умолчанию оставить существующий ANPR baseline; YuNet/CoreML не включать без A/B на собственных видео. CoreML предназначен для Apple, на Linux используется CPU.

Прямые зависимости закреплены, транзитивные Python-зависимости ещё не имеют полного lock с хешами. Для воспроизводимой поставки после успешной установки сохранить `pip freeze --all` обоих окружений, `npm ls --all`, хеши wheelhouse и бинарников и перенести именно этот комплект. Не утверждать побитовую воспроизводимость текущих requirements.

## Два независимых экземпляра

Создать `/etc/ulytau/yellow.env` и `parking.env` как root:ulytau, режим 0640; секрет SMTP в отдельном файле 0600, принадлежащем ulytau. Формат совместим с systemd EnvironmentFile и bash `source`: простые `KEY=value`, значения со спецсимволами заключать в кавычки. Не помещать другие проекты в эти env.

Пример `yellow.env` (домены заменить своими, SMTP пока выключен):

```ini
UV_DATA_DIR=/var/lib/ulytau/yellow
UV_DATABASE_URL=
UV_PORT=18101
UV_UI_MODULE=yellow
UV_SESSION_COOKIE=uv_customer_y
UV_PUBLIC_BASE_URL=https://yellow.customer.example
UV_COOKIE_SECURE=true
UV_API_DOCS=false
UV_TIMEZONE=Asia/Almaty
UV_API_PYTHON=/srv/ulytau/app/api/.venv/bin/python
UV_CV_PYTHON=/srv/ulytau/app/.venv/bin/python
UV_MODELS_DIR=/srv/ulytau/models
UV_MEDIAMTX_BIN=/srv/ulytau/tools/mediamtx
UV_GATEWAY_RTSP_PORT=18554
UV_GATEWAY_GUARD_PORT=18555
UV_GATEWAY_RTMP_PORT=11935
UV_SOURCES_ALLOW_PRIVATE=false
UV_SOURCES_ALLOW_LOOPBACK=false
UV_DELIVERY_ENABLED=false
UV_SMTP_HOST=
UV_DELIVER_SYNTHETIC=false
UV_DEMO_SCENARIOS=
UV_EVIDENCE_RETENTION_DAYS=0
PYTHONPYCACHEPREFIX=/var/lib/ulytau/yellow/pycache
```

Для parking изменить data/cache на `/var/lib/ulytau/parking`, `UV_PORT=18102`, `UV_UI_MODULE=parking`, cookie на `uv_customer_p`, домен на parking, порты gateway на `28554`, `28555`, `21935`. Общие только исходники и read-only модели. Локальные порты предварительно проверить `ss -ltnp`; при занятости выбрать другие **и согласованно изменить env/proxy**, не останавливать неизвестные процессы.

Создать пользователей с интерактивным вводом пароля (не передавать пароль аргументом):

```bash
sudo -u ulytau bash
cd /srv/ulytau/app
set -a
source /etc/ulytau/yellow.env
set +a
PYTHONPATH=api api/.venv/bin/python -m app.cli create-user admin admin
PYTHONPATH=api api/.venv/bin/python -m app.cli create-user operator operator
PYTHONPATH=api api/.venv/bin/python -m app.cli create-user inspector inspector
exit
```

Повторить для parking с его env: admin, operator, recipient. Связать recipient с получателем модуля P в интерфейсе. Роль presenter — только для ограниченного показа, не администратор. Проверить, что чужой recipient не видит карточки/кадры другого получателя, неавторизованный запрос отвергается. Не применять один пароль ко всем ролям.

```bash
sudo install -m 0644 deploy/customer/ulytau@.service /etc/systemd/system/ulytau@.service
sudo systemd-analyze verify /etc/systemd/system/ulytau@.service
sudo systemctl daemon-reload
sudo systemctl enable --now ulytau@yellow ulytau@parking
curl --fail http://127.0.0.1:18101/healthz
curl --fail http://127.0.0.1:18102/healthz
```

Unit использует уже существующие `deploy/local/up.sh`/`down.sh`, согласованные PID-файлы и остановку принадлежащих экземпляру процессов. Проверка `systemd-analyze` не заменяет реальный restart/reboot. После аварийного перезапуска API шлюз восстанавливается supervisor; **запуск анализа камеры проверить и при необходимости повторно включить в UI**. Автовосстановление CV после перезагрузки ОС этим unit отдельно не сертифицировано. При потере самого RTSP соединения существующий `live-loop.sh` перезапускает воркер.

## HTTPS, камеры, уведомления

HTTPS-proxy размещать на новом сервере. Пример Caddy (домены заменить; сертификат выдаётся серверу, не этому документу):

```caddyfile
yellow.customer.example {
    @internal path /internal/* /api/docs* /api/openapi.json*
    respond @internal 404
    reverse_proxy 127.0.0.1:18101
}
parking.customer.example {
    @internal path /internal/* /api/docs* /api/openapi.json*
    respond @internal 404
    reverse_proxy 127.0.0.1:18102
}
```

Наружу открыть только утверждённый HTTPS-доступ; служебные API/RTSP/HLS-guard — loopback. RTMP открывать только в сети съёмки для разрешённого телефона. Browser Camera требует HTTPS и поддержки WebSocket прокси; использовать [инструкцию Claude](../../docs/PHONE_BROWSER_CAMERA.md) из интегрированной ревизии. Старый Docker API-образ **не содержит** нативных gateway/local-скриптов и MediaMTX: не обещать новый browser gateway при простом `docker compose up`. Существующий Compose с прямыми RTSP CV-контейнерами — отдельный вариант, см. корневой README.

В UI создать две камеры разных модулей и задать источник через защищённую форму. Камеру УЦТ подключать только по выданному разрешению; для LAN после проверки владельца разрешить `UV_SOURCES_ALLOW_PRIVATE=true`, не включать loopback-исключение. Нарисовать зоны по текущему кадру; Y — несколько непересекающихся зон, N=120, устранение=60; P — 15 минут/100 ₸/масштаб времени 1. Настроить адрес, координаты, направление и положение зоны с учётом перспективы. Параметры низкой скорости/гистерезиса подтвердить на проезде и остановке, не переносить калибровку другой камеры.

Внешний канал настраивать по [CUSTOMER_NOTIFICATIONS](../../docs/CUSTOMER_NOTIFICATIONS.md). До разрешённого испытания оставить delivery выключенным. При вводе в эксплуатацию установить allowlist, UTC-cutoff и только затем включать очередь после проверки ожидающих записей. Доставка в SMTP и чтение человеком — разные подтверждения.

## Резервирование, восстановление, приёмка

В оболочке пользователя ulytau загрузить **только env нужного экземпляра**, `cd /srv/ulytau/app`, `export PYTHONPATH=api`:

```bash
api/.venv/bin/python -m app.cli backup /var/lib/ulytau/backups --keep 14
api/.venv/bin/python -m app.cli verify-backup /path/to/selected-backup.tar.gz
```

Каталог backups создать заранее с правами 0700 для ulytau. Копии зашифровать и перенести вне сервера. [BACKUP.md](../../docs/BACKUP.md) описывает состав: БД, evidence, опорные кадры. **Не входят** SMTP/worker-секреты, настройки источников `data/live`, очередь/состояние CV в `data/worker`, веса и systemd/env. Для полного disaster recovery сохранить их отдельной зашифрованной копией, согласовав остановку CV; не копировать активные SQLite/WAL обычным `cp`. Секреты восстанавливать приватно; не раскрывать их в акте.

Для восстановления выбрать резервный сервер/пустой data root, остановить только его unit, проверить архив, выполнить `api/.venv/bin/python -m app.cli restore /path/to/selected-backup.tar.gz`, затем запустить. `--force` применять лишь для согласованного замещения тестового каталога: прежние данные сохраняются в pre-restore. На работающем экземпляре restore запрещён.

После установки/восстановления: healthz обоих экземпляров; вход всеми ролями и отказ постороннему; контроль хешей моделей; свежий кадр с физическим часовым тестом; проезд/остановка/разрыв связи; Y два исхода и два кадра; P две границы, 0 и ненулевая сумма, кабинет; реальное письмо только по разрешению; Excel; перезапуск камеры/API/ОС; пробное восстановление backup на отдельной БД. Фиксировать UTC, SHA сборки, версии бинарников, CPU/RSS, FPS и источник каждого измерения. До выполнения этих шагов статус Linux — **NOT_TESTED**, а не готовое промышленное внедрение.
