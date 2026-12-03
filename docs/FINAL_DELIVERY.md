# Сдача финальной версии: состав, переключение публичного стенда, откат

[Claude] 03.12.2026. **Публичный стенд не переключён.** Ниже — план для решения владельца.

## Состав

| Что | Где |
|---|---|
| Код | Ветка `final/integration` в `~/Projects/ulytau-final-integration` (feat/final-product + исправления Codex + фильтр HLS + камера в браузере), без push |
| Матрица приёмки | [FINAL_ACCEPTANCE_MATRIX.md](FINAL_ACCEPTANCE_MATRIX.md) |
| LIVE: установка, iPhone, безопасность, письмо CONNECT | [LIVE_SOURCES.md](LIVE_SOURCES.md) |
| Метрики | [METRICS_REPORT.md](METRICS_REPORT.md) |
| Ограничения | [LIMITATIONS.md](LIMITATIONS.md) |
| План пилота | [PILOT_PLAN.md](PILOT_PLAN.md) |
| Сценарии резервных видео | [BACKUP_VIDEO_SCRIPTS.md](BACKUP_VIDEO_SCRIPTS.md) |
| Заметки спикерам о LIVE | [defense/LIVE_SPEAKER_NOTES.md](defense/LIVE_SPEAKER_NOTES.md) |
| Модели и лицензии | [LICENSES.md](LICENSES.md) |
| Установка | [../README.md](../README.md) и [LIVE_SOURCES.md](LIVE_SOURCES.md#установка) |

## Что изменится на публичном стенде

1. Миграция `0004` добавит поле «Город» камеры. Откат проверен на копии базы.
2. В разделе «Камеры и зоны» появится кнопка «Источник». Шлюз MediaMTX стартует, только когда задан источник. Пока источников нет, процессов не прибавится.
3. На мониторе появятся:
   - сводка LIVE и метки LIVE/ЗАПИСЬ/СИНТЕТИКА;
   - свежесть кадра;
   - таймер устранения;
   - у P — предварительная сумма; потерянные треки идут отдельной строкой.
4. Вкладка «Демонстрация» станет «Демонстрационные сценарии».
5. «Сейчас в зоне» начнёт считать только текущие визиты. Сейчас публичный стенд показывает «висящие» визиты прошлых прогонов.

Не меняются: модели, пороги, тариф, авторизация, роли, SMTP (на стендах защиты он по-прежнему не подключён), Funnel.

## Переключение (≈ 2 мин простоя; только с согласия владельца)

```sh
cd ~/Projects/ulytau-defense && deploy/defense/defense.sh backup      # копии обеих баз
deploy/defense/defense.sh stop                                       # Funnel не снимается
cd ~/Projects/ulytau-final-integration && deploy/defense/defense.sh start   # код — этот worktree; данные — ulytau-release
deploy/defense/defense.sh status
```

Проверка после переключения:
- три публичных адреса отвечают 200;
- вход presenter-y и presenter-p работает;
- «Демонстрационные сценарии» запускаются;
- на мониторе есть сводка LIVE: «Прямого эфира сейчас нет…» — честно, пока нет источника;
- камера в браузере после переключения работает прямо через публичный адрес стенда (HTTPS Funnel), туннель не нужен: ссылка строится от `UV_PUBLIC_BASE_URL` стенда. Перед проверкой убедитесь, что он равен публичному адресу.

## Откат (≈ 3 мин)

```sh
cd ~/Projects/ulytau-final-integration && deploy/defense/defense.sh stop
for m in yellow parking; do
  d=~/Projects/ulytau-release/data/release-$m
  [ -f "$d/live/gateway.pid" ] && bash deploy/live/gateway.sh stop "$d/live"
  pkill -f "app.services.hls_guard $d/live" || true          # фильтр HLS (есть только при HLS-источнике)
  pkill -f "deploy/live/browser_bridge.py" || true            # мосты камер в браузере (сами завершаются после остановки API)
  (cd api && UV_DATA_DIR="$d" ~/Projects/ulytau-release/api/.venv/bin/python -c \
    "from alembic import command; from app.db import get_engine; from app.migrate import alembic_config; command.downgrade(alembic_config(get_engine()), '0003')")
done
cd ~/Projects/ulytau-defense && deploy/defense/defense.sh start
```

**Проверено на копии базы стенда:**
- откат схемы до `0003`: столбец удалён, `foreign_key_check` пуст, `integrity_check` = ok;
- старый код (`5cf4f69`) стартует;
- повторное обновление до `0004` проходит.

Если что-то пошло не так, восстановите базу из копии, сделанной на первом шаге: `defense.sh rollback` подскажет команды.

## Рабочий режим (03.12.2026, после запроса владельца)

- Главный экран — LIVE-мониторинг; иностранная ночная запись не показывается в интерфейсе и не входит в сценарии защиты. Она остаётся только в технических регрессиях (`integration/`, `deploy/acceptance/run.py`).
- Рабочие стенды проверки запущены на **чистых базах** (без записей прошлых прогонов) и без файла демо-сценариев (`UV_DEMO_SCENARIOS` пуст). Прежние базы сохранены без изменений и служат для отката.
- При переключении публичного стенда нужно решение владельца:
  - (а) чистая база и пустой `UV_DEMO_SCENARIOS` — как на рабочих стендах;
  - (б) прежняя база с журналами прошлых прогонов.

  Рекомендуется (а). Учётные записи presenter/jury в чистой базе нужно создать заново (`app.cli create-user`).

## Переключение на чистые базы — `deploy/defense/final-switch.sh` (только с разрешения владельца)

1. `prepare` (выполнено 03.12.2026, действующие стенды не затронуты): созданы `data/final-yellow`, `data/final-parking`.
   - Учётные записи перенесены вместе с прежними паролями (копируются хеши).
   - Y: admin, operator (jury-y), inspector, presenter-y.
   - P: admin, operator (jury-p), recipient (owner), presenter-p.
   - Также перенесены получатели (по 2) и параметры (120/60 с, 15 мин, 100 ₸).
   - Журналов, камер и записей прошлых прогонов нет. Технические учётные записи `*-check` не переносятся.

   Если до переключения меняли пароли или пользователей на действующих стендах, удалите `data/final-*` и повторите `prepare`.
2. `switch --yes`:
   - `defense.sh backup`;
   - остановка;
   - `data/release-<m>` → `data/release-<m>.pre-final-<время>`;
   - `data/final-<m>` → `data/release-<m>`;
   - в `release.env` (копия `release.env.pre-final-<время>`) пустые `UV_DEMO_*_SCENARIOS`;
   - запуск кода `ulytau-final-integration`, `defense.sh status`.

   Простой ≈ 2 мин. Funnel и адреса не меняются.
3. Проверка после переключения:
   - три адреса отвечают 200;
   - вход presenter-y/p и admin;
   - главный экран — «LIVE-мониторинг» без записей прошлых прогонов;
   - «Подключить камеру» выдаёт ссылку с публичным адресом стенда.
4. `rollback --yes` (≈ 3 мин):
   - остановка;
   - рабочие данные новой версии → `data/final-<m>.after-<время>`;
   - прежние каталоги и `release.env` возвращаются;
   - запуск кода `ulytau-defense`.

   Даунгрейд схемы не нужен: прежние базы не изменялись.
