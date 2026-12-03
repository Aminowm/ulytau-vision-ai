"""Smart Parking: журнал (P4), детали стоянки с прозрачным расчётом (P2), экспорт, кабинет (P3)."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session

from .. import serialize, tariff
from ..db import get_db
from ..errors import ApiError
from ..models import CabinetRecord, Delivery, ParkingSession, User, Zone
from ..security import STAFF, require_roles
from ..services import analytics, exports, queries, settings_store

router = APIRouter(tags=["parking"])
RECIPIENT = require_roles("recipient")


def _xlsx(data: bytes, name: str) -> Response:
    return Response(
        data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "private, no-store"},
    )


def _zones(db: Session) -> dict[str, Zone]:
    return {z.id: z for z in db.query(Zone)}


def _out(db: Session, rows: list[ParkingSession]) -> list[dict]:
    zones = _zones(db)
    ds = queries.delivery_summary(db, "parking_session", [s.id for s in rows])
    return [serialize.session(s, zones.get(s.zone_id), ds.get(s.id)) for s in rows]


def calculation(s: ParkingSession) -> dict | None:
    """Прозрачный расчёт «D − F → ceil → × R» для UI; пересчитан той же функцией, что проверяет ingest."""
    if s.status != "closed" or s.duration_ms is None or s.tariff_rate_kzt is None:
        return None
    r = tariff.compute(s.duration_ms, s.tariff_free_ms or 0, s.tariff_rate_kzt)
    hours = 0 if r.paid_ms == 0 else -(-r.paid_ms // tariff.HOUR_MS)
    return {
        "duration_ms": s.duration_ms,
        "free_ms": s.tariff_free_ms,
        "paid_ms": r.paid_ms,
        "billable_hours": hours,
        "rate_kzt": s.tariff_rate_kzt,
        "amount_kzt": r.amount_kzt,
        "matches_stored": r.amount_kzt == s.amount_kzt and r.paid_ms == s.paid_ms,
        "time_scale": s.time_scale,
        "real_duration_ms": s.real_duration_ms,
    }


@router.get("/parking/sessions")
def list_sessions(
    plate: str | None = None, from_: str | None = Query(None, alias="from"), to: str | None = None,
    zone: str | None = None, delivery_status: str | None = None, status: str | None = None,
    cursor: str | None = None, limit: int = 50, db: Session = Depends(get_db), _u: User = Depends(STAFF),
):
    q = queries.sessions(db, plate=plate, from_=from_, to=to, zone=zone, delivery_status=delivery_status,
                         status=status)
    items, nxt, total = queries.page(q, cursor, limit)
    return {"items": _out(db, items), "next_cursor": nxt, "total": total}


@router.get("/parking/sessions/export")
def export_sessions(
    plate: str | None = None, from_: str | None = Query(None, alias="from"), to: str | None = None,
    zone: str | None = None, delivery_status: str | None = None, status: str | None = None,
    format: Literal["xlsx"] = "xlsx", lang: str | None = None,
    db: Session = Depends(get_db), user: User = Depends(STAFF),
):
    rows = queries.sessions(db, plate=plate, from_=from_, to=to, zone=zone, delivery_status=delivery_status,
                            status=status).limit(50_000).all()
    ds = queries.delivery_summary(db, "parking_session", [s.id for s in rows])
    locale = lang if lang in ("ru", "kk") else user.locale
    stamp = datetime.now().strftime("%Y%m%d")
    return _xlsx(exports.parking_journal(db, rows, ds, locale), f"parking-{stamp}.xlsx")


def _detail(db: Session, s: ParkingSession, with_deliveries: bool, reveal: bool = False) -> dict:
    out = _out(db, [s])[0]
    out["calculation"] = calculation(s)
    out["evidence"] = serialize.evidence_for(db, s.id)
    if with_deliveries:
        out["deliveries"] = [serialize.delivery(d, reveal=reveal) for d in db.query(Delivery).filter(
            Delivery.object_type == "parking_session", Delivery.object_id == s.id)]
    return out


@router.get("/parking/sessions/{sid}")
def get_session(sid: str, db: Session = Depends(get_db), user: User = Depends(STAFF)):
    s = db.get(ParkingSession, sid)
    if s is None:
        raise ApiError(404, "not_found")
    return _detail(db, s, True, reveal=user.role == "admin")


@router.get("/parking/occupancy")
def occupancy(db: Session = Depends(get_db), _u: User = Depends(STAFF)):
    return analytics.occupancy(db)


@router.get("/parking/analytics")
def parking_analytics(from_: str | None = Query(None, alias="from"), to: str | None = None,
                      db: Session = Depends(get_db), _u: User = Depends(STAFF)):
    return analytics.parking(db, from_=from_, to=to)


# ───────────────────────── Личный кабинет (P3) ─────────────────────────


def _cabinet_ids(db: Session, user: User):
    return db.query(CabinetRecord.session_id).filter(CabinetRecord.user_id == user.id)


@router.get("/cabinet/records")
def cabinet_records(
    plate: str | None = None, from_: str | None = Query(None, alias="from"), to: str | None = None,
    cursor: str | None = None, limit: int = 50, db: Session = Depends(get_db), user: User = Depends(RECIPIENT),
):
    q = queries.sessions(db, plate=plate, from_=from_, to=to, status="closed", ids=_cabinet_ids(db, user))
    items, nxt, total = queries.page(q, cursor, limit)
    all_rows = q.with_entities(ParkingSession.amount_kzt).all()
    return {
        "items": _out(db, items),
        "next_cursor": nxt,
        "total": total,
        "amount_total_kzt": sum(a or 0 for (a,) in all_rows),
    }


@router.get("/cabinet/records/{sid}")
def cabinet_record(sid: str, db: Session = Depends(get_db), user: User = Depends(RECIPIENT)):
    rec = db.query(CabinetRecord).filter_by(session_id=sid, user_id=user.id).one_or_none()
    s = db.get(ParkingSession, sid) if rec else None
    if s is None:
        raise ApiError(404, "not_found")  # чужая запись неотличима от несуществующей
    return _detail(db, s, False)


@router.get("/monitor/now")
def monitor_now(db: Session = Depends(get_db), _u: User = Depends(STAFF)):
    """Сводка «прямо сейчас» для монитора: ТС в зонах Y и открытые стоянки P (последние 12).
    Отдельный путь, чтобы монитор не конкурировал с запросами журналов."""
    in_zone = _in_zone_now(db)
    base = queries.sessions(db, status="open")
    # «Сейчас на парковке» — только подтверждённые стоянки; потерянные треки и неясный въезд — отдельным счётчиком
    q = base.filter(ParkingSession.needs_review.is_(False))
    rows = q.limit(12).all()
    out = _out(db, rows)
    rates = settings_store.get(db, "parking").value
    free_ms, rate = int(float(rates.get("free_min", 15)) * 60_000), int(rates.get("rate_kzt", 100))
    now = datetime.now(timezone.utc)
    for item, s in zip(out, rows):
        # Предварительная сумма — только для прямого эфира в реальном времени; итог считает воркер при выезде
        item["estimate_kzt"] = None
        if s.source_kind == "live" and s.entry_at is not None and (s.time_scale or 1) == 1:
            entry = s.entry_at if s.entry_at.tzinfo else s.entry_at.replace(tzinfo=timezone.utc)
            dur = max(0, int((now - entry).total_seconds() * 1000))
            item["estimate_kzt"] = tariff.compute(dur, free_ms, rate).amount_kzt
    return {"yellow": {"in_zone": in_zone},
            "parking": {"open_total": q.count(), "review_open": base.count() - q.count(), "open": out,
                        "estimate_note": "preliminary"}}


def _in_zone_now(db: Session) -> int:
    """ТС в зонах Y «прямо сейчас»: только открытые визиты текущей эпохи воркера у камер, которые в сети.
    Визиты прерванных прогонов (остановка анализа, обрыв, перезапуск) воркер не закрывает — их не считаем."""
    from sqlalchemy import func

    from ..models import Camera, IngestedEvent, YellowVisit

    total = 0
    for cam in db.query(Camera).filter(Camera.module == "yellow", Camera.is_active.is_(True)).all():
        view = serialize.camera(cam)
        epoch = (cam.health or {}).get("camera_epoch")
        if view["status"] not in ("online", "degraded") or epoch is None:
            continue
        current = (db.query(IngestedEvent.visit_id)
                   .filter(IngestedEvent.camera_id == cam.id, IngestedEvent.visit_id.isnot(None),
                           func.json_extract(IngestedEvent.envelope, "$.camera_epoch") == int(epoch)))
        # visit.uncertain (потеря трека, обрыв) завершает визит в воркере, а в журнале оставляет статус и флаг проверки
        ended = (db.query(IngestedEvent.visit_id)
                 .filter(IngestedEvent.camera_id == cam.id, IngestedEvent.type.in_(("visit.uncertain", "visit.left"))))
        total += (db.query(YellowVisit)
                  .filter(YellowVisit.camera_id == cam.id, YellowVisit.status.in_(("in_zone", "detected")),
                          YellowVisit.id.in_(current), YellowVisit.id.notin_(ended))
                  .count())
    return total
