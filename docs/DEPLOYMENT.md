# Онлайн-развёртывание двух продуктов

[Claude] 2026-11-30, ветка `feature/m6-deployment`. Ничего не публиковалось: варианты ниже — для решения
владельца. Docker, Caddy и cloudflared на машине разработки отсутствуют; конфигурации проверены
статически (`api/tests/test_deploy_products.py`), запуск на сервере не выполнялся.

Два продукта — **Yellow Line Guard** и **Smart Parking** — разворачиваются как отдельные экземпляры:
свой домен, БД, кадры, токен воркера, cookie сессии, получатели и настройки. Общие только образы и Caddy.

## Варианты

| Вариант | Стоимость | CV на сервере | HTTPS | Данные УЦТ | Когда выбирать |
|---|---|---|---|---|---|
| **A. VPS в Казахстане** + `docker-compose.products.yml` | по прайсу провайдера | да (CPU, 4+ vCPU) | Caddy, автоматический сертификат | **да** (локализация ПДн) | пилот, защита с потоком УЦТ |
| **B. Hetzner CAX21** (ARM, 4 vCPU / 8 ГБ) | ≈ €10,49/мес + IPv4 €0,50 (с 15.06.2026) | да | Caddy | нет — сервер в ЕС | публичная запись, недорого |
| **C. Oracle Cloud Always Free** (Ampere A1) | бесплатно | да, медленно | Caddy | нет | эксперимент; лимиты в 2026 сокращались, возможна блокировка |
| **D. Именованный Cloudflare Tunnel** с ноутбука M1 | бесплатно (нужен домен) | да, локально | Cloudflare | **нет** — Cloudflare видит трафик | показ публичной записи с этой машины |

Не подходят: Cloudflare Quick Tunnel (`trycloudflare.com`) — нет SSE (живая лента) и адрес меняется;
бесплатные PaaS без постоянного диска — теряют БД и кадры при перезапуске.

**Рекомендация.** Для защиты с потоком УЦТ — вариант A (сервер в РК). Если сервер не согласован —
D или B только с разрешённой публичной записью и тестовыми учётными записями, с явным сообщением жюри.
Требования к ресурсам: 2 воркера CV по 2 потока ONNX; на M1 при двух 4K-записях ≈ 1,7 кадра/с на воркер
(docs/M4_DEMO.md). На сервере закладывать 4 vCPU и 8 ГБ ОЗУ, диск под кадры по сроку хранения.

### Производительность релиза M5 на сервере

CoreML (ускорение M5 на Mac) на Linux недоступен: контейнеры CV работают на CPU. На CPU Apple M1 M5
обрабатывает ≈ 2,1–2,3 кадра/с на камеру (docs/M5_QUALITY.md); целевые 2,5 кадра/с на CPU не достигнуты.
На сервере закладывать ≥ 4 vCPU на две камеры или увеличить `interval_ms` в калибровке; скорость на
конкретном сервере измерить до показа (`cv.eval.anpr_profile`, CPU).

## Вариант E (рекомендуемый бесплатный, M8): Tailscale Funnel с этого Mac

Бесплатно на всех тарифах Tailscale, домен не нужен, сертификат HTTPS выдаётся автоматически, TLS
завершается **на этом компьютере** (Tailscale пересылает зашифрованный трафик и не видит содержимое).
Funnel принимает только порты 443, 8443 и 10000 и имеет нерегулируемый лимит пропускной способности.
Камер УЦТ больше нет — показываются разрешённые записи. **SSE через Funnel здесь не проверялся**
(Tailscale не установлен): проверить живую ленту до защиты.

```sh
# 1. Установить Tailscale для macOS, войти; в админ-консоли разрешить Funnel (HTTPS + атрибут funnel)
# 2. Стенды с публичными адресами (ссылки в письмах, Secure-cookie):
source data/release.env
export UV_DEMO_Y_URL=https://<машина>.<tailnet>.ts.net UV_DEMO_P_URL=https://<машина>.<tailnet>.ts.net:8443
deploy/demo/demo.sh all down && deploy/demo/demo.sh all up
# 3. Публикация (только с согласия владельца и на время показа):
tailscale funnel --bg --https=443  http://127.0.0.1:8141     # Yellow Line Guard
tailscale funnel --bg --https=8443 http://127.0.0.1:8142     # Smart Parking
tailscale funnel status
# 4. Снять публикацию:
tailscale funnel --https=443 off && tailscale funnel --https=8443 off
```

Авторизация — штатная (логин и пароль, роли); учётные записи жюри — отдельные, отключить после защиты.
Два продукта — разные порты одного хоста: cookie у них разные (`uv_session_y` / `uv_session_p`), сессии
не пересекаются. Funnel не умеет закрывать пути: `/internal/*` защищён токеном воркера (256 бит),
`/api/docs` раскрывает только схему API без данных. Mac не должен засыпать: `caffeinate -dims`.

Запасной бесплатный вариант без ноутбука — Oracle Always Free + `docker-compose.products.yml` + Caddy
(раздел ниже; домены — свои или бесплатного DNS-сервиса). Не проверялся.

## Вариант A/B/C: сервер с Docker

```sh
# 1. DNS: A-записи yellow.<домен> и parking.<домен> → IP сервера. Открыть 80/tcp, 443/tcp, 443/udp; SSH — по ключу.
git clone <репозиторий> /srv/ulytau && cd /srv/ulytau/deploy
cp products/.env.example .env                       # домены, каталог моделей, ID камер
cp products/yellow.env.example products/yellow.env  # SMTP и срок хранения продукта Y
cp products/parking.env.example products/parking.env
./products/init-secrets.sh                          # токены воркеров 0600; RTSP — вручную в secrets/
docker compose -f docker-compose.products.yml up -d --build
# Администраторы (пароль спрашивается скрыто, ≥ 10 символов):
docker compose -f docker-compose.products.yml exec api-yellow python -m app.cli create-user admin admin
docker compose -f docker-compose.products.yml exec api-parking python -m app.cli create-user admin admin
# С камерами (веса моделей — в UV_CV_MODELS_DIR, доступ UID 10001):
docker compose -f docker-compose.products.yml --profile cv up -d
```

Каталоги `deploy/backups/<продукт>` монтируются в контейнеры как `/backups`; владелец — пользователь
образа API (`chown` по `id ulytau` внутри контейнера).

## Вариант D: два продукта с этого Mac через именованный туннель

```sh
cloudflared tunnel login && cloudflared tunnel create ulytau-demo
cloudflared tunnel route dns ulytau-demo yellow.<домен>
cloudflared tunnel route dns ulytau-demo parking.<домен>
cp deploy/products/cloudflared.example.yml deploy/products/cloudflared.yml   # домены, путь к credentials
UV_DEMO_Y_URL=https://yellow.<домен> UV_DEMO_P_URL=https://parking.<домен> deploy/demo/demo.sh all up
cloudflared tunnel --config deploy/products/cloudflared.yml run ulytau-demo
```

Служебные пути `/internal/*` и `/api/docs` закрыты правилом туннеля. Cookie становится Secure
автоматически (адрес https). Mac не должен засыпать (`caffeinate -dims`).

## HTTPS, авторизация, хранение

- **HTTPS**: Caddy получает и продлевает сертификаты сам; HSTS; HTTP → HTTPS. В туннеле — Cloudflare.
- **Авторизация**: вход по логину и паролю для всех журналов и кадров (C3); роли; учётные записи жюри —
  отдельные, отключаются после защиты. Регистрации нет — пользователей создаёт администратор.
- **Данные**: тома `data-yellow` / `data-parking` (SQLite WAL, кадры), права 0700; секреты — Docker secrets
  (не в образе, не в аргументах, не в `docker compose config`); журналы контейнеров с ротацией 5×10 МБ.
- **Срок хранения кадров**: `UV_EVIDENCE_RETENTION_DAYS` (в шаблоне 30 — согласовать с УЦТ); кадры
  непроверенных «зафиксировано» не удаляются до решения сотрудника.
- **Шифрование диска**: на стороне провайдера или LUKS; копии — `age` (docs/BACKUP.md).
- **Почта**: SMTP с STARTTLS и проверкой сертификата; для показа без реальной отправки —
  `deploy/local/mailsink.py` (письма сохраняются локально в `.eml`).

## Проверка после развёртывания

```sh
curl -sI https://yellow.<домен>/ | grep -Ei 'strict-transport|content-security|x-frame'
curl -s -o /dev/null -w '%{http_code}\n' https://yellow.<домен>/internal/v1/health   # 404
curl -s -o /dev/null -w '%{http_code}\n' https://yellow.<домен>/api/v1/cameras       # 401 без входа
docker compose -f docker-compose.products.yml ps                                      # healthy
```
