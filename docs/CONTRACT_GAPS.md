# Несовместимости cv-worker ↔ API для согласования contracts/v1

**Обновление от 29.11.2026.** Разделы ниже описывают состояние до интеграции. B1–B5 закрыты в ветке `ai/codex`. Форматы запросов и ответов, единицы времени, геометрия, OCR и подтверждения зафиксированы в [контракте v1](../contracts/v1/README.md). Результаты проверки обоих журналов и границы приёмки приведены в передаче этапа (внутренний документ, не публикуется).

[Claude] 2026-11-27. Сверка ветки `ai/codex` @ `f42a637` (cv/, domain/) с `ai/claude` @ `76bf949` (api/).
Чтение — только `git show ai/codex:…`; ветка Codex не изменялась. Каталог `contracts/` ещё не создан, поэтому
сравнение идёт с черновиком MASTER_PLAN §8.1 и с фактическим кодом API.

**Как читать.** «Блокер M1» — без решения ни одно событие с реального прогона не дойдёт до журнала.
«Уже учтено в API» — расхождение поведения, которое API принял на своей стороне без изменения формы контракта
(покрыто тестами `api/tests/test_worker_compat.py`). Остальное требует решения обеих сторон.

## 1. Что уже совпадает (проверено)

| Что | Как проверено |
|---|---|
| Конверт события: `schema`, `event_id`, `type`, `camera_id`, `camera_epoch`, `zone_id`, `zone_version`, `settings_version`, `visit_id`, `observed_at`, `media_time_ms`, `source_kind`, `time_scale`, `track{track_id,bbox}`, `plate{status,text,raw,confidence,votes}`, `evidence[{evidence_id,kind,sha256,path,captured_at}]`, `payload` | `cv/events.py:52–61` против `api/app/schemas_internal.py:EventEnvelope` (`extra="forbid"`); тесты с конвертами формы `emit()` принимаются |
| Типы событий и payload: `visit.entered/left`, `yellow.detected/resolved/fixed`, `parking.session_closed` (= `asdict(Charge)` + `real_duration_ms` + `tariff=asdict(Tariff)`), `visit.uncertain{reason,gap_from,gap_to}`, `plate.updated{}` | `cv/events.py:84–168`; `test_worker_compat.py` |
| ID: Crockford base32, 26 символов | `cv/evidence/store.py:421–436` проходит шаблон `^[A-Za-z0-9_.:\-]+$` |
| Формула тарифа | `domain/tariff.py:tariff()` и `api/app/tariff.py:compute()`: одна таблица PDF и границы ±1 мс в тестах обеих сторон; дополнительно 200 000 случайных случаев (в т. ч. ±2 мс у границ часа), расхождений 0 |
| Геометрия полосы «линия + ширина», стороны `left/right`, ширина — доля высоты кадра, учёт aspect | Численно: `domain.geometry.line_band` против `api.app.geometry.line_to_polygon` на 4 случаях (в т. ч. ломаная из 3 точек), IoU = 1.0000 |
| Запрет пересечения активных зон Y | `domain.geometry.validate_disjoint` и `api` 409 `zone_overlap` |
| Путь кадра относительно каталога доказательств, `YYYY/MM/DD/<sha256>.jpg` | `cv/evidence/store.py:472–490` и `api/app/services/ingest.py:safe_evidence_path` |

## 2. Блокеры M1 (решить до первого сквозного прогона)

| # | Расхождение | cv (Codex) | API (Claude) | Предложение |
|---|---|---|---|---|
| B1 | **Нет доставки в API.** Воркер пишет события в приватный SQLite `records`, HTTP-клиента нет | `cv/evidence/store.py:492` `record()`; `cv/README.md:42` | Ждёт `POST /internal/v1/events` с `X-Worker-Token` | Отдельный процесс-«отправщик» в `cv/` (владелец Codex): читает `records` по `rowid` на камеру, шлёт пачками ≤ 500, помечает `accepted/duplicate`, повторяет `rejected` после исправления. API идемпотентен: повтор отклонённого ID переоценивается |
| B2 | **Формат конфигурации.** Воркер читает локальный JSON, API отдаёт `GET /internal/v1/cameras/{id}/config` | Плоский: `camera_id`, `module`, `settings_version`, `free_ms`, `rate_kzt`, `time_scale`, `threshold_s`, `fix_window_s`, `zones[{id, version, vertices, side, width}]` (`cv/worker.py:232–250`, `cv/README.md:16–28`) | Вложенный: `camera{id,module,is_active}`, `zones[{zone_id, version, name, kind, points, line_width, line_side, polygon}]`, `settings{version, …}`; для P `free_min` (минуты, float) | Утвердить одну схему `config.schema.json`. Сопоставление: `id↔zone_id`, `vertices↔points`, `side↔line_side`, `width↔line_width`, `free_ms = round(free_min·60000)`. Предлагаю, чтобы API отдавал `free_ms` целым, а воркер брал `zones[].points/line_side/line_width`. Калибровочные параметры (`interval_ms`, `margin`, `confirm_frames`, `motion`, `grace_ms`, `max_gap_ms`) остаются в локальном файле воркера: это не настройки оператора |
| B3 | **Распознавания (C1) не совпадают по форме.** Пачка `/recognitions` валидируется целиком, поэтому одна несовместимая запись даёт 422 на всю пачку | Запись `type="recognition"`, `event_id`, `camera_epoch`, `media_time_ms`, `source_kind`, `track{track_id,bbox}`, без `visit_id` (`cv/worker.py:339–348`) | `observation_id`, `track_id` (плоско), `visit_id?`, `extra="forbid"` | Утвердить `observation.schema.json`: `observation_id=event_id`, `track{…}` как в событиях, разрешить `camera_epoch/media_time_ms/source_kind`. После решения API принимает схему без изменения смысла |
| B4 | **Объём распознаваний.** Одна запись на каждый трек на каждом обработанном кадре (при `interval_ms=200` ≈ 5 записей/с на машину), у каждой полный кадр | `cv/worker.py:301` вызывается в цикле по трекам | Каждая запись — строка журнала C1 | Решить, что считается «распознаванием» для C1: например, первое чтение трека, смена голосования и лучший кроп визита. Иначе журнал C1 нечитаем для оператора |
| B5 | **Каталог доказательств.** Воркер требует свой каталог с правами 0700 и держит в нём `worker.sqlite3` и `.lock` | `cv/evidence/store.py:441–458` | Читает кадры из `UV_DATA_DIR/evidence` | `--output` воркера = `data/evidence` на общем томе (Docker: один volume, пользователь с тем же uid). API уже отдаёт только `.jpg/.jpeg` (`76bf949`), поэтому `worker.sqlite3` наружу не попадёт. Альтернатива — отдельный каталог и `evidence_root` в конфиге |

## 3. Расхождения поведения, уже учтённые в API (контракт не менялся)

| # | Поведение воркера | Что сделал API | Коммит / тест |
|---|---|---|---|
| A1 | Один `evidence_id` в нескольких записях: распознавание, вход, обнаружение, фиксация (`Store.frame` кэширует кадр; `yellow.fixed` включает кадры обнаружения) | Связь «кадр ↔ событие» многие-ко-многим; кадр не теряется, если распознавание пришло раньше | `76bf949`, `test_shared_evidence_id_across_recognition_and_events` |
| A2 | `yellow.fixed.payload.evidence_incomplete` — номер на двух кадрах не подтверждён | `evidence_complete = проверка API И NOT evidence_incomplete` | `125b1b2`, `test_yellow_sequence_as_emitted_by_worker` |
| A3 | `real_duration_ms` по PTS; метки `entry_at/exit_at` округлены до мс | Сверка суммы использует `real_duration_ms` воркера, если он в пределах 1 мс от меток | `125b1b2`, `test_parking_closed_as_emitted_by_worker` |
| A4 | При разрыве или неизвестном въезде `ParkingSession.close()` даёт `charge=None` → `parking.session_closed` не отправляется, приходит только `visit.left` | Стоянка получает статус `review`: без суммы, без кабинета, без письма; поздний `session_closed` отклоняется | `125b1b2`, `test_parking_left_without_charge_goes_to_review` |
| A5 | `time_scale` — целое (`domain.ParkingSession`) | `time_scale` в настройках и конверте — целое 1…3600 | `125b1b2` |
| A6 | Y: уход после срока без кадра присутствия → `visit.uncertain(identity_lost)` вместо `fixed` (`domain/yellow_fsm.py:608–617`) | Нарушение остаётся «обнаружено», визит помечен «требует проверки», письма нет | `test_yellow_departure_after_deadline_without_frame` |

## 4. Требует решения (не блокирует M1)

| # | Вопрос | Детали | Предложение |
|---|---|---|---|
| D1 | `line_side="both"` | В API есть (редактор позволяет), `domain.line_band` отвергает (`ValueError`) | Либо Codex добавляет `both` (два single-sided буфера), либо API убирает вариант. Пока воркер упадёт на конфиге с такой зоной |
| D2 | Источник истины для полигона полосы | Сейчас полосу считают обе стороны: совпадают численно, но это два алгоритма. На краю кадра API зажимает вершины, а shapely обрезает по рамке. Площади совпали на проверенных случаях, но не на всех возможных | В конфиге передавать готовый `polygon` от API, и воркер использует его. Либо API импортирует `domain.geometry` (нужен shapely в API) |
| D3 | Понижение номера | Каждое событие несёт текущий итог голосования; при сдвиге окна `Votes(window=12)` прочитанный номер может стать `unreadable`. API берёт последнее значение | Согласовать: понижение `read → unreadable` — только через `plate.updated`, обычные события не затирают номер. Либо оставить как есть, но тогда номер в карточке может «пропасть» после фиксации |
| D4 | Здоровье камеры и снимок для редактора зон | Воркер не шлёт `POST /internal/v1/health` и не пишет `data/snapshots/{camera}.jpg`. В UI статус «нет данных от воркера», кадр загружает администратор вручную | Добавить в отправщик B1: health раз в 5–10 с, снимок раз в N минут (атомарная запись или `POST /internal/v1/cameras/{id}/snapshot`) |
| D5 | Порядок событий при повторной отправке | API требует `visit.entered` до `visit.left`/`plate.updated` для P (иначе `invalid_transition`). Воркер пишет в порядке кадров | Отправщик сохраняет порядок `rowid` в пределах камеры; отклонённые по `invalid_transition` пересылает после предшествующих |
| D6 | `settings_version` при локальном конфиге | Воркер берёт версию из файла (`1`), API проверяет снимок тарифа по своей истории версий | После B2 версия приходит из API, и проблема исчезает. До этого в локальном файле должна стоять версия, существующая в API |
| D7 | Эпоха и «восстановление» | `Store.recover()` порождает `visit.uncertain` копированием последнего события визита (с его кадрами) | API принимает. Согласовать, что `gap_to=null` означает «до рестарта, время неизвестно» — UI так и показывает |

## 5. Что нужно для contracts/v1 (пакет B)

1. `events.schema.json` — по разделу 1 без изменений, плюс явные payload каждого типа (как в `cv/events.py`), включая `evidence_incomplete`.
2. `observation.schema.json` — решение по B3/B4.
3. `config.schema.json` — решение по B2, D1, D2, D6.
4. `fixtures/` — по одному конверту на тип и на каждый отказ API (`schema`, `unknown_camera`, `unknown_zone`, `module_mismatch`, `bad_evidence_path`, `invalid_transition`, `negative_duration`, `duration_mismatch`, `tariff_mismatch`, `tariff_version_mismatch`) и на `duplicate`. Готовые кандидаты — в `api/tests/test_worker_compat.py` и `api/tests/conftest.py:event()`.

Отправщик (B1) и health/snapshot (D4) — каталог `cv/`, владелец Codex. Изменения API под утверждённые схемы — Claude.
