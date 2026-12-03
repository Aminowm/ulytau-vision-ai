"""Серверные тексты kk/ru: письма, заголовки XLSX, статусы. UI переводит message_key сам."""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from .config import get_settings

LOCALES = ("ru", "kk")

T: dict[str, dict[str, str]] = {
    "ru": {
        "mail.review_required": "Требуется ручная проверка: доказательства неполны или номер не подтверждён на обоих кадрах. Это оповещение не является решением о штрафе.",
        "app": "Ulytau Vision",
        "status.detected": "обнаружено",
        "status.resolved": "устранено",
        "status.fixed": "зафиксировано",
        "status.in_zone": "в зоне",
        "status.passed": "проезд",
        "status.open": "на стоянке",
        "status.closed": "завершена",
        "status.review": "требует проверки",
        "plate.unreadable": "номер не распознан",
        "plate.pending": "номер уточняется",
        "delivery.pending": "ожидает",
        "delivery.sent": "отправлено",
        "delivery.failed": "ошибка",
        "col.plate": "ГРНЗ",
        "col.plate_status": "Статус номера",
        "col.camera": "Камера",
        "col.address": "Адрес",
        "col.zone": "Зона",
        "col.status": "Статус",
        "col.detected_at": "Обнаружено",
        "col.fixed_at": "Зафиксировано",
        "col.resolved_at": "Устранено",
        "col.entered_at": "Появление",
        "col.left_at": "Уход",
        "col.duration": "Длительность",
        "col.entry_at": "Въезд",
        "col.exit_at": "Выезд",
        "col.paid": "Платное время",
        "col.amount": "Сумма, ₸",
        "col.delivery": "Статус отправки",
        "col.confidence": "Уверенность OCR",
        "col.evidence": "Доказательства",
        "col.count": "Количество",
        "col.period": "Период",
        "col.hour": "Час",
        "col.tariff": "Тариф",
        "evidence.complete": "полные",
        "evidence.incomplete": "неполные — требуется проверка сотрудником",
        "test_data": "СИНТЕТИЧЕСКИЕ ИЛИ ТЕСТОВЫЕ ДАННЫЕ — не реальное событие",
        "synthetic_tag": "СИНТ/ТЕСТ",
        "demo_scale": "ДЕМО: ускорение ×{k}",
        "card.title": "Карточка нарушения №{id}",
        "card.frame_detected": "Кадр в момент обнаружения",
        "card.frame_fixed": "Кадр в момент фиксации",
        "report.title": "Сводный отчёт Yellow Line Guard",
        "report.summary": "Итоги",
        "report.by_period": "По периодам",
        "report.by_camera": "По камерам",
        "report.by_hour": "По времени суток",
        "report.repeat": "Повторные нарушители",
        "report.total": "Всего нарушений (обнаружено)",
        "report.resolved_share": "Доля устранённых за отведённое время",
        "report.no_data": "нет данных",
        "report.definitions": "Отбор по времени обнаружения в интервале [начало, конец), часовой пояс {tz}. Доля устранённых = устранено / (устранено + зафиксировано). Повторный нарушитель — уверенно прочитанный ГРНЗ с ≥ 2 зафиксированными нарушениями в периоде.",
        "parking.export_title": "Журнал платной парковки",
        "mail.yellow.subject": "Нарушение зафиксировано: {plate} — {place}",
        "mail.yellow.body": "Зафиксировано нарушение правил остановки/стоянки.\n\nГРНЗ: {plate}\nМесто: {place}\nОбнаружено: {detected}\nЗафиксировано: {fixed}\n\nКарточка нарушения (требуется вход): {link}\n",
        "mail.parking.subject": "Стоянка завершена: {plate} — {amount} ₸",
        "mail.parking.body": "Запись о стоянке.\n\nГРНЗ: {plate}\nЗона: {zone}\nВъезд: {entry}\nВыезд: {exit}\nДлительность: {duration}\nПлатное время: {paid}\nСумма к оплате: {amount} ₸\n\nКабинет (требуется вход): {link}\n",
        "dur.h": "ч",
        "dur.min": "мин",
        "dur.s": "с",
    },
    "kk": {
        "mail.review_required": "Қолмен тексеру қажет: дәлелдер толық емес немесе нөмір екі кадрда да расталмаған. Бұл хабарлама айыппұл туралы шешім емес.",
        "app": "Ulytau Vision",
        "status.detected": "анықталды",
        "status.resolved": "жойылды",
        "status.fixed": "тіркелді",
        "status.in_zone": "аймақта",
        "status.passed": "өтіп кетті",
        "status.open": "тұрақта",
        "status.closed": "аяқталды",
        "status.review": "тексеру қажет",
        "plate.unreadable": "нөмір танылмады",
        "plate.pending": "нөмір нақтылануда",
        "delivery.pending": "күтуде",
        "delivery.sent": "жіберілді",
        "delivery.failed": "қате",
        "col.plate": "МТНБ",
        "col.plate_status": "Нөмір күйі",
        "col.camera": "Камера",
        "col.address": "Мекенжай",
        "col.zone": "Аймақ",
        "col.status": "Күйі",
        "col.detected_at": "Анықталды",
        "col.fixed_at": "Тіркелді",
        "col.resolved_at": "Жойылды",
        "col.entered_at": "Кірген уақыты",
        "col.left_at": "Шыққан уақыты",
        "col.duration": "Ұзақтығы",
        "col.entry_at": "Кіру",
        "col.exit_at": "Шығу",
        "col.paid": "Ақылы уақыт",
        "col.amount": "Сомасы, ₸",
        "col.delivery": "Жіберу күйі",
        "col.confidence": "OCR сенімділігі",
        "col.evidence": "Дәлелдер",
        "col.count": "Саны",
        "col.period": "Кезең",
        "col.hour": "Сағат",
        "col.tariff": "Тариф",
        "evidence.complete": "толық",
        "evidence.incomplete": "толық емес — қызметкердің тексеруі қажет",
        "test_data": "СИНТЕТИКАЛЫҚ НЕМЕСЕ СЫНАҚ ДЕРЕКТЕРІ — нақты оқиға емес",
        "synthetic_tag": "СИНТ/СЫНАҚ",
        "demo_scale": "ДЕМО: жеделдету ×{k}",
        "card.title": "Бұзушылық карточкасы №{id}",
        "card.frame_detected": "Анықталған сәттегі кадр",
        "card.frame_fixed": "Тіркелген сәттегі кадр",
        "report.title": "Yellow Line Guard жиынтық есебі",
        "report.summary": "Қорытынды",
        "report.by_period": "Кезеңдер бойынша",
        "report.by_camera": "Камералар бойынша",
        "report.by_hour": "Тәулік уақыты бойынша",
        "report.repeat": "Қайталап бұзушылар",
        "report.total": "Барлық бұзушылық (анықталған)",
        "report.resolved_share": "Белгіленген уақытта жойылғандар үлесі",
        "report.no_data": "деректер жоқ",
        "report.definitions": "Іріктеу [басы, соңы) аралығындағы анықталу уақыты бойынша, уақыт белдеуі {tz}. Жойылғандар үлесі = жойылды / (жойылды + тіркелді). Қайталап бұзушы — кезеңде ≥ 2 тіркелген бұзушылығы бар сенімді оқылған МТНБ.",
        "parking.export_title": "Ақылы тұрақ журналы",
        "mail.yellow.subject": "Бұзушылық тіркелді: {plate} — {place}",
        "mail.yellow.body": "Тоқтау/тұрақ ережесін бұзу тіркелді.\n\nМТНБ: {plate}\nОрны: {place}\nАнықталды: {detected}\nТіркелді: {fixed}\n\nБұзушылық карточкасы (кіру қажет): {link}\n",
        "mail.parking.subject": "Тұрақ аяқталды: {plate} — {amount} ₸",
        "mail.parking.body": "Тұрақ туралы жазба.\n\nМТНБ: {plate}\nАймақ: {zone}\nКіру: {entry}\nШығу: {exit}\nҰзақтығы: {duration}\nАқылы уақыт: {paid}\nТөлеуге сома: {amount} ₸\n\nЖеке кабинет (кіру қажет): {link}\n",
        "dur.h": "сағ",
        "dur.min": "мин",
        "dur.s": "с",
    },
}


def t(locale: str, key: str, **kw) -> str:
    table = T.get(locale) or T["ru"]
    s = table.get(key) or T["ru"].get(key) or key
    return s.format(**kw) if kw else s


def local_tz() -> ZoneInfo:
    return ZoneInfo(get_settings().timezone)


def fmt_dt(dt: datetime | None) -> str:
    if dt is None:
        return "—"
    return dt.astimezone(local_tz()).strftime("%d.%m.%Y %H:%M:%S")


def fmt_duration(ms: int | None, locale: str) -> str:
    """«1 ч 16 мин»; секунды показываются всегда, когда не нулевые (иначе сумма выглядит неверной)."""
    if ms is None:
        return "—"
    total_s = ms // 1000
    h, rem = divmod(total_s, 3600)
    m, s = divmod(rem, 60)
    parts = []
    if h:
        parts += [f"{h} {t(locale, 'dur.h')}", f"{m} {t(locale, 'dur.min')}"]
    elif m:
        parts.append(f"{m} {t(locale, 'dur.min')}")
    if s or not (h or m):
        parts.append(f"{s} {t(locale, 'dur.s')}")
    return " ".join(parts)


def plate_label(status: str | None, text: str | None, locale: str) -> str:
    if status == "read" and text:
        return text
    if status == "pending":
        return t(locale, "plate.pending")
    return t(locale, "plate.unreadable")
