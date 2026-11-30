"""Фильтры журналов. Одна функция на журнал — её используют и таблица, и XLSX (MASTER_PLAN §8.2)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from sqlalchemy import or_
from sqlalchemy.orm import Query, Session

from ..errors import ApiError
from ..i18n import local_tz
from ..models import (
    Delivery,
    ParkingSession,
    Recognition,
    YellowViolation,
    YellowVisit,
)
from ..plates import normalize_plate


def parse_bound(value: str | None, *, end: bool) -> datetime | None:
    """ISO datetime с зоной или дата YYYY-MM-DD (местная). Для даты `to` — начало следующего дня."""
    if not value:
        return None
    try:
        if len(value) == 10:
            d = date.fromisoformat(value)
            if end:
                d = d + timedelta(days=1)
            return datetime.combine(d, time.min, tzinfo=local_tz())
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as e:
        raise ApiError(422, "bad_date", "errors.bad_date") from e
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=local_tz())
    return dt


@dataclass
class Period:
    start: datetime | None
    end: datetime | None

    @classmethod
    def of(cls, from_: str | None, to: str | None) -> "Period":
        p = cls(parse_bound(from_, end=False), parse_bound(to, end=True))
        if p.start and p.end and p.end <= p.start:
            raise ApiError(422, "bad_period", "errors.bad_period")
        return p

    def apply(self, q: Query, col) -> Query:
        if self.start:
            q = q.filter(col >= self.start)
        if self.end:
            q = q.filter(col < self.end)
        return q


def _plate_filter(q: Query, col, plate: str | None) -> Query:
    norm = normalize_plate(plate)
    if norm:
        q = q.filter(col.contains(norm))
    return q


def _status_list(status: str | None, allowed: set[str]) -> list[str] | None:
    if not status:
        return None
    vals = [s for s in status.split(",") if s]
    if any(v not in allowed for v in vals):
        raise ApiError(422, "bad_status", "errors.bad_status")
    return vals


def violations(
    db: Session, *, status=None, plate=None, from_=None, to=None, camera=None, zone=None, synthetic=None
) -> Query:
    q = db.query(YellowViolation)
    st = _status_list(status, {"detected", "resolved", "fixed"})
    if st:
        q = q.filter(YellowViolation.status.in_(st))
    q = _plate_filter(q, YellowViolation.plate_norm, plate)
    q = Period.of(from_, to).apply(q, YellowViolation.detected_at)
    if camera:
        q = q.filter(YellowViolation.camera_id == camera)
    if zone:
        q = q.filter(YellowViolation.zone_id == zone)
    if synthetic is not None:
        q = q.filter(YellowViolation.synthetic.is_(synthetic))
    return q.order_by(YellowViolation.detected_at.desc(), YellowViolation.id.desc())


def visits(db: Session, *, status=None, plate=None, from_=None, to=None, camera=None, zone=None) -> Query:
    q = db.query(YellowVisit)
    st = _status_list(status, {"in_zone", "passed", "detected", "resolved", "fixed"})
    if st:
        q = q.filter(YellowVisit.status.in_(st))
    q = _plate_filter(q, YellowVisit.plate_norm, plate)
    q = Period.of(from_, to).apply(q, YellowVisit.entered_at)
    if camera:
        q = q.filter(YellowVisit.camera_id == camera)
    if zone:
        q = q.filter(YellowVisit.zone_id == zone)
    return q.order_by(YellowVisit.entered_at.desc(), YellowVisit.id.desc())


def sessions(
    db: Session, *, plate=None, from_=None, to=None, zone=None, delivery_status=None, status=None, ids=None
) -> Query:
    q = db.query(ParkingSession)
    st = _status_list(status, {"open", "closed", "review"})
    if st:
        q = q.filter(ParkingSession.status.in_(st))
    q = _plate_filter(q, ParkingSession.plate_norm, plate)
    # Период — по времени въезда; открытые стоянки без въезда не попадают в периодный отбор
    q = Period.of(from_, to).apply(q, ParkingSession.entry_at)
    if zone:
        q = q.filter(ParkingSession.zone_id == zone)
    if ids is not None:
        q = q.filter(ParkingSession.id.in_(ids))
    ds = _status_list(delivery_status, {"pending", "sent", "failed", "none"})
    if ds:
        conds = []
        for s in ds:
            if s == "none":
                conds.append(~ParkingSession.id.in_(db.query(Delivery.object_id).filter(
                    Delivery.object_type == "parking_session")))
            else:
                conds.append(ParkingSession.id.in_(db.query(Delivery.object_id).filter(
                    Delivery.object_type == "parking_session", Delivery.status == s)))
        q = q.filter(or_(*conds))
    return q.order_by(ParkingSession.entry_at.desc(), ParkingSession.id.desc())


def recognitions(db: Session, *, plate=None, from_=None, to=None, camera=None, status=None) -> Query:
    q = db.query(Recognition)
    st = _status_list(status, {"read", "unreadable", "pending"})
    if st:
        q = q.filter(Recognition.plate_status.in_(st))
    q = _plate_filter(q, Recognition.plate_norm, plate)
    q = Period.of(from_, to).apply(q, Recognition.observed_at)
    if camera:
        q = q.filter(Recognition.camera_id == camera)
    return q.order_by(Recognition.observed_at.desc(), Recognition.id.desc())


def page(q: Query, cursor: str | None, limit: int) -> tuple[list, str | None, int]:
    try:
        offset = int(cursor) if cursor else 0
    except ValueError as e:
        raise ApiError(422, "bad_cursor") from e
    limit = max(1, min(limit, 500))
    total = q.order_by(None).count()
    items = q.offset(offset).limit(limit).all()
    nxt = str(offset + limit) if offset + limit < total else None
    return items, nxt, total


def delivery_summary(db: Session, object_type: str, ids: list[str]) -> dict[str, str]:
    """Сводный статус доставки объекта: failed > pending > sent; нет заданий → 'none'."""
    if not ids:
        return {}
    rank = {"failed": 3, "pending": 2, "sent": 1}
    out: dict[str, str] = {}
    for d in db.query(Delivery).filter(Delivery.object_type == object_type, Delivery.object_id.in_(ids)):
        cur = out.get(d.object_id)
        if cur is None or rank[d.status] > rank[cur]:
            out[d.object_id] = d.status
    return {i: out.get(i, "none") for i in ids}
