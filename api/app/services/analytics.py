"""Аналитика Y (Y6) и сводка P (опция §5). Определения — ARCHITECTURE.md «Yellow Line Guard»:
отбор по времени обнаружения в местном интервале [начало, конец); доля устранённых —
устранено / (устранено + зафиксировано) с числителем и знаменателем; повторный нарушитель —
уверенно прочитанный ГРНЗ с ≥ 2 зафиксированными карточками в периоде.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from ..i18n import local_tz
from ..models import Camera, ParkingSession, utcnow
from . import queries, settings_store


def _bucket(d: date, granularity: str) -> date:
    if granularity == "week":
        return d - timedelta(days=d.weekday())
    if granularity == "month":
        return d.replace(day=1)
    return d


def _next(d: date, granularity: str) -> date:
    if granularity == "week":
        return d + timedelta(days=7)
    if granularity == "month":
        return (d.replace(day=28) + timedelta(days=4)).replace(day=1)
    return d + timedelta(days=1)


def yellow(db: Session, *, from_: str | None, to: str | None, granularity: str = "day",
           camera: str | None = None) -> dict[str, Any]:
    if granularity not in ("day", "week", "month"):
        granularity = "day"
    tz = local_tz()
    period = queries.Period.of(from_, to)
    rows = queries.violations(db, from_=from_, to=to, camera=camera).all()
    cams = {c.id: c for c in db.query(Camera).filter(Camera.module == "yellow")}

    totals = Counter(v.status for v in rows)
    resolved, fixed = totals.get("resolved", 0), totals.get("fixed", 0)
    denom = resolved + fixed

    series: dict[date, Counter] = defaultdict(Counter)
    by_camera: dict[str, Counter] = defaultdict(Counter)
    by_hour = [Counter() for _ in range(24)]
    heat = [[0] * 24 for _ in range(7)]
    fixed_by_plate: dict[str, list[datetime]] = defaultdict(list)

    for v in rows:
        local = v.detected_at.astimezone(tz)
        b = _bucket(local.date(), granularity)
        series[b][v.status] += 1
        series[b]["total"] += 1
        by_camera[v.camera_id][v.status] += 1
        by_camera[v.camera_id]["total"] += 1
        by_hour[local.hour][v.status] += 1
        by_hour[local.hour]["total"] += 1
        heat[local.weekday()][local.hour] += 1
        if v.status == "fixed" and v.plate_status == "read" and v.plate_norm:
            fixed_by_plate[v.plate_norm].append(v.detected_at)

    # Непрерывная шкала: пустые периоды показываются нулями
    keys = sorted(series)
    if period.start and period.end:
        start = _bucket(period.start.astimezone(tz).date(), granularity)
        end = (period.end.astimezone(tz) - timedelta(microseconds=1)).date()
        d, keys = start, []
        while d <= end and len(keys) < 400:
            keys.append(d)
            d = _next(d, granularity)

    def counts(c: Counter) -> dict[str, int]:
        return {k: c.get(k, 0) for k in ("total", "detected", "resolved", "fixed")}

    repeat = sorted(
        (
            {"plate": p, "count": len(ts), "last_at": max(ts).isoformat(timespec="milliseconds")}
            for p, ts in fixed_by_plate.items()
            if len(ts) >= 2
        ),
        key=lambda r: (-r["count"], r["plate"]),
    )

    return {
        "period": {
            "from": period.start.isoformat() if period.start else None,
            "to": period.end.isoformat() if period.end else None,
            "granularity": granularity,
            "timezone": str(tz),
        },
        "totals": {
            "total": len(rows),
            "detected": totals.get("detected", 0),  # ещё в отсчёте на устранение
            "resolved": resolved,
            "fixed": fixed,
        },
        "resolved_share": {"numerator": resolved, "denominator": denom,
                           "value": (resolved / denom) if denom else None},
        "series": [{"bucket": k.isoformat(), **counts(series.get(k, Counter()))} for k in keys],
        "by_camera": [
            {"camera_id": cid, "name": cams[cid].name if cid in cams else cid, **counts(c)}
            for cid, c in sorted(by_camera.items(), key=lambda kv: -kv[1]["total"])
        ],
        "by_hour": [{"hour": h, **counts(c)} for h, c in enumerate(by_hour)],
        "heatmap": heat,  # [weekday 0=Пн][hour]
        "repeat_offenders": repeat,
        "repeat_offenders_count": len(repeat),
    }


def parking(db: Session, *, from_: str | None, to: str | None) -> dict[str, Any]:
    tz = local_tz()
    period = queries.Period.of(from_, to)
    rows = queries.sessions(db, from_=from_, to=to, status="closed").all()
    total_amount = sum(s.amount_kzt or 0 for s in rows)
    paid = [s for s in rows if (s.amount_kzt or 0) > 0]
    by_day: dict[str, dict[str, int]] = defaultdict(lambda: {"sessions": 0, "amount_kzt": 0})
    for s in rows:
        k = s.entry_at.astimezone(tz).date().isoformat()
        by_day[k]["sessions"] += 1
        by_day[k]["amount_kzt"] += s.amount_kzt or 0

    # Загрузка по часам суток: средняя занятость (машино-минуты в этот час / число дней периода)
    minutes = [0.0] * 24
    days: set[date] = set()
    # The billing journal is selected by entry date. Occupancy is an interval:
    # include cars entering before the period, and never count time outside it.
    occupancy_rows = db.query(ParkingSession).filter(ParkingSession.status == "closed")
    if period.start:
        occupancy_rows = occupancy_rows.filter(ParkingSession.exit_at > period.start)
    if period.end:
        occupancy_rows = occupancy_rows.filter(ParkingSession.entry_at < period.end)
    for s in occupancy_rows:
        a, b = s.entry_at.astimezone(tz), s.exit_at.astimezone(tz)
        if period.start:
            a = max(a, period.start)
        if period.end:
            b = min(b, period.end)
        cur = a
        while cur < b:
            nxt = min(b, cur.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1))
            minutes[cur.hour] += (nxt - cur).total_seconds() / 60
            days.add(cur.date())
            cur = nxt
    if period.start and period.end:
        ndays = max(1, (period.end - period.start).days)
    else:
        ndays = max(1, len(days))
    return {
        "period": {"from": period.start.isoformat() if period.start else None,
                   "to": period.end.isoformat() if period.end else None, "timezone": str(tz)},
        "totals": {
            "sessions": len(rows),
            "paid_sessions": len(paid),
            "free_sessions": len(rows) - len(paid),
            "amount_kzt": total_amount,
            "avg_duration_ms": int(sum(s.duration_ms or 0 for s in rows) / len(rows)) if rows else None,
        },
        "by_day": [{"day": k, **v} for k, v in sorted(by_day.items())],
        "by_hour": [{"hour": h, "avg_occupied": round(m / 60 / ndays, 3)} for h, m in enumerate(minutes)],
    }


def occupancy(db: Session) -> dict[str, Any]:
    """Занято сейчас — только стоянки с подтверждённым непрерывным наблюдением.

    Открытая стоянка с visit.uncertain (разрыв потока, потеря трека, конец записи) не закрывается
    выдуманным выездом и не попадает в «занято»: она остаётся в журнале «на стоянке · требует проверки»
    и считается отдельно, без начисления (MASTER_PLAN §4.1 п.4, §5.3).
    """
    base = db.query(ParkingSession).filter(ParkingSession.status == "open")
    occupied = base.filter(ParkingSession.needs_review.is_(False)).count()
    uncertain = base.filter(ParkingSession.needs_review.is_(True)).count()
    cap = settings_store.get(db, "parking").value.get("capacity")
    return {
        "occupied": occupied,
        "uncertain": uncertain,
        "capacity": cap,
        "free_estimate": max(0, cap - occupied) if cap else None,
        "estimate": True,  # «ёмкость − занято», подпись «оценка» (MASTER_PLAN §2 п.13)
        "at": utcnow().isoformat(timespec="milliseconds"),
    }
