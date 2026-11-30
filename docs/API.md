# API ULYTAU VISION

> Сгенерировано из OpenAPI: `cd api && .venv/bin/python -m app.cli api-doc > ../docs/API.md`.
> Интерактивная схема в работающем приложении — `/api/docs` (снаружи закрыта Caddy).
> `/internal/v1/*` — только для cv-worker (заголовок `X-Worker-Token`); согласование формы — [CONTRACT_GAPS.md](CONTRACT_GAPS.md).

Все `/api/v1` требуют сессию (cookie `uv_session`, имя меняется `UV_SESSION_COOKIE`, HttpOnly); изменяющие запросы — заголовок `X-CSRF-Token` из ответа `/auth/login` или `/auth/me`. Ошибки — `{"error": {"code", "message_key", "details"?}}`, `message_key` переводится в UI (kk/ru). Время — ISO-8601 UTC с миллисекундами; даты фильтров `YYYY-MM-DD` — местные (Asia/Almaty), `to` включительно. Пагинация — `cursor` + `limit` (≤ 500), ответ `{items, next_cursor, total}`. Таблица журнала и её XLSX строятся одной серверной функцией фильтров.

Кадры в `evidence[]` карточки, визита и стоянки содержат `annotation` (или `null`): `{event_id, event_type, same_frame, zone: {id, version, polygon} | null, vehicle: {bbox: [x1, y1, x2, y2] в долях кадра, track_id} | null, plate: {status, text, confidence} | null}`. Источник — принятое событие CV без изменений; рамка ТС и OCR — только если событие снято с этого же кадра (`same_frame`). Рамки номерной пластины и уверенности детектора ТС контракт v1 не передаёт (предложение — [CV_VISUAL_CONTRACT.md](CV_VISUAL_CONTRACT.md)).

| Метод | Путь | Назначение |
|---|---|---|
| POST | `/api/v1/auth/login` | Login |
| POST | `/api/v1/auth/logout` | Logout |
| GET | `/api/v1/auth/me` | Me |
| PUT | `/api/v1/auth/me/locale` | Set Locale |
| GET | `/api/v1/cameras` | List Cameras |
| POST | `/api/v1/cameras` | Create Camera |
| GET | `/api/v1/cameras/{camera_id}` | Get Camera |
| PATCH | `/api/v1/cameras/{camera_id}` | Patch Camera |
| GET | `/api/v1/cameras/{camera_id}/health` | Camera Health |
| GET | `/api/v1/cameras/{camera_id}/snapshot` | Get Snapshot |
| POST | `/api/v1/cameras/{camera_id}/snapshot` | Опорный кадр для разметки зон, пока воркер не пишет снимок сам (см. HANDOFF). |
| GET | `/api/v1/cameras/{camera_id}/zones` | List Zones |
| POST | `/api/v1/cameras/{camera_id}/zones` | Create Zone |
| PUT | `/api/v1/zones/{zone_id}` | Update Zone |
| DELETE | `/api/v1/zones/{zone_id}` | Мягкое удаление: старые визиты и карточки сохраняют ссылку на прежнее место. |
| GET | `/api/v1/settings/{key}` | Get Settings |
| PUT | `/api/v1/settings/{key}` | Put Settings |
| GET | `/api/v1/recipients` | List Recipients |
| POST | `/api/v1/recipients` | Create Recipient |
| PATCH | `/api/v1/recipients/{rid}` | Patch Recipient |
| DELETE | `/api/v1/recipients/{rid}` | Delete Recipient |
| GET | `/api/v1/users` | List Users |
| POST | `/api/v1/users` | Create User |
| PATCH | `/api/v1/users/{uid}` | Patch User |
| GET | `/api/v1/yellow/visits` | List Visits |
| GET | `/api/v1/yellow/visits/{visit_id}` | Y2: визит с кадрами появления и ухода (в т. ч. проезд) и ссылкой на нарушение, если оно есть. |
| GET | `/api/v1/yellow/violations` | List Violations |
| GET | `/api/v1/yellow/violations/export` | Export Violations |
| GET | `/api/v1/yellow/violations/{vid}` | Get Violation |
| GET | `/api/v1/yellow/violations/{vid}/export` | Export Card |
| POST | `/api/v1/yellow/violations/{vid}/review` | P1: решение сотрудника. Исходный ответ OCR сохраняется в plate_raw и аудите. |
| GET | `/api/v1/yellow/analytics` | Yellow Analytics |
| GET | `/api/v1/yellow/reports/summary` | Yellow Summary |
| GET | `/api/v1/yellow/events/rejected` | Диагностика интеграции: отклонённые события воркера с причиной. |
| GET | `/api/v1/parking/sessions` | List Sessions |
| GET | `/api/v1/parking/sessions/export` | Export Sessions |
| GET | `/api/v1/parking/sessions/{sid}` | Get Session |
| GET | `/api/v1/parking/occupancy` | Occupancy |
| GET | `/api/v1/parking/analytics` | Parking Analytics |
| GET | `/api/v1/cabinet/records` | Cabinet Records |
| GET | `/api/v1/cabinet/records/{sid}` | Cabinet Record |
| GET | `/api/v1/monitor/now` | Сводка «прямо сейчас» для монитора: ТС в зонах Y и открытые стоянки P (последние 12). |
| GET | `/api/v1/evidence/{evidence_id}` | Get Evidence |
| GET | `/api/v1/feed` | Feed |
| GET | `/api/v1/feed/stream` | SSE. Сессия проверяется при подключении; затем опрос БД раз в секунду. |
| GET | `/api/v1/deliveries` | List Deliveries |
| POST | `/api/v1/deliveries/{did}/retry` | Retry Delivery |
| GET | `/api/v1/recognitions` | List Recognitions |
| GET | `/internal/v1/cameras/{camera_id}/config` | Camera Config |
| POST | `/internal/v1/events` | Post Events |
| POST | `/internal/v1/recognitions` | Post Recognitions |
| POST | `/internal/v1/health` | Post Health |
