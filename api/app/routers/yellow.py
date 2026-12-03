"""Yellow Line Guard: визиты (Y2), журнал и карточки (Y3–Y4, Y6), аналитика и сводный отчёт (Y6)."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import serialize
from ..db import get_db
from ..errors import ApiError
from ..models import (
    AuditLog,
    Camera,
    Delivery,
    IngestedEvent,
    User,
    YellowViolation,
    YellowVisit,
    Zone,
    utcnow,
)
from ..plates import normalize_plate
from ..security import STAFF, VIEW_YELLOW, require_roles
from ..services import analytics, exports, queries

router = APIRouter(prefix="/yellow", tags=["yellow"])

INSPECTOR = require_roles("inspector", "admin")


def _lang(user: User, lang: str | None) -> str:
    return lang if lang in ("ru", "kk") else user.locale


def _xlsx(data: bytes, name: str) -> Response:
    return Response(
        data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "private, no-store"},
    )


def _maps(db: Session):
    return {c.id: c for c in db.query(Camera)}, {z.id: z for z in db.query(Zone)}


@router.get("/visits")
def list_visits(
    status: str | None = None, plate: str | None = None, from_: str | None = Query(None, alias="from"),
    to: str | None = None, camera: str | None = None, zone: str | None = None, cursor: str | None = None,
    limit: int = 50, db: Session = Depends(get_db), _u: User = Depends(STAFF),
):
    items, nxt, total = queries.page(
        queries.visits(db, status=status, plate=plate, from_=from_, to=to, camera=camera, zone=zone), cursor, limit
    )
    cams, zones = _maps(db)
    return {"items": [serialize.visit(v, cams.get(v.camera_id), zones.get(v.zone_id)) for v in items],
            "next_cursor": nxt, "total": total}


@router.get("/visits/{visit_id}")
def get_visit(visit_id: str, db: Session = Depends(get_db), _u: User = Depends(STAFF)):
    """Y2: визит с кадрами появления и ухода (в т. ч. проезд) и ссылкой на нарушение, если оно есть."""
    v = db.get(YellowVisit, visit_id)
    if v is None:
        raise ApiError(404, "not_found")
    cams, zones = _maps(db)
    viol = db.query(YellowViolation).filter_by(visit_id=v.id).one_or_none()
    return {**serialize.visit(v, cams.get(v.camera_id), zones.get(v.zone_id)),
            "evidence": serialize.evidence_for(db, v.id), "violation_id": viol.id if viol else None}


@router.get("/violations")
def list_violations(
    status: str | None = None, plate: str | None = None, from_: str | None = Query(None, alias="from"),
    to: str | None = None, camera: str | None = None, zone: str | None = None, cursor: str | None = None,
    limit: int = 50, db: Session = Depends(get_db), user: User = Depends(VIEW_YELLOW),
):
    if user.role == "inspector" and status is None:
        status = "fixed"  # сотрудник по умолчанию видит зафиксированные (MASTER_PLAN §8.2)
    items, nxt, total = queries.page(
        queries.violations(db, status=status, plate=plate, from_=from_, to=to, camera=camera, zone=zone),
        cursor, limit,
    )
    cams, zones = _maps(db)
    return {"items": [serialize.violation(v, cams.get(v.camera_id), zones.get(v.zone_id)) for v in items],
            "next_cursor": nxt, "total": total}


@router.get("/violations/export")
def export_violations(
    status: str | None = None, plate: str | None = None, from_: str | None = Query(None, alias="from"),
    to: str | None = None, camera: str | None = None, zone: str | None = None, lang: str | None = None,
    db: Session = Depends(get_db), user: User = Depends(VIEW_YELLOW),
):
    rows = queries.violations(db, status=status, plate=plate, from_=from_, to=to, camera=camera, zone=zone).limit(
        50_000).all()
    return _xlsx(exports.violations_journal(db, rows, _lang(user, lang)), "yellow-violations.xlsx")


def _violation(db: Session, vid: int) -> YellowViolation:
    v = db.get(YellowViolation, vid)
    if v is None:
        raise ApiError(404, "not_found")
    return v


def _timeline(db: Session, v: YellowViolation, visit: YellowVisit | None) -> list[dict]:
    """Таймлайн-доказательство: вход → неподвижен с → обнаружено → устранено/зафиксировано → уход."""
    steps = []
    if visit and visit.entered_at:
        steps.append({"kind": "entered", "at": serialize.iso(visit.entered_at)})
    if v.still_since:
        steps.append({"kind": "still_since", "at": serialize.iso(v.still_since), "threshold_s": v.threshold_s})
    steps.append({"kind": "detected", "at": serialize.iso(v.detected_at)})
    if v.resolved_at:
        steps.append({"kind": "resolved", "at": serialize.iso(v.resolved_at)})
    if v.fixed_at:
        steps.append({"kind": "fixed", "at": serialize.iso(v.fixed_at), "fix_window_s": v.fix_window_s})
    if visit and visit.left_at and v.status == "fixed":
        steps.append({"kind": "left", "at": serialize.iso(visit.left_at)})
    return steps


@router.get("/violations/{vid}")
def get_violation(vid: int, db: Session = Depends(get_db), user: User = Depends(VIEW_YELLOW)):
    v = _violation(db, vid)
    cams, zones = _maps(db)
    visit = db.get(YellowVisit, v.visit_id)
    deliveries = db.query(Delivery).filter(Delivery.object_type == "yellow_violation",
                                           Delivery.object_id == str(v.id)).all()
    zone_snapshot = None
    from ..models import ZoneVersion

    zv = db.get(ZoneVersion, (v.zone_id, v.zone_version))
    if zv:
        zone_snapshot = {"polygon": zv.snapshot.get("polygon"), "name": zv.snapshot.get("name"),
                         "version": v.zone_version}
    return {
        **serialize.violation(v, cams.get(v.camera_id), zones.get(v.zone_id)),
        "visit": serialize.visit(visit, cams.get(visit.camera_id), zones.get(visit.zone_id)) if visit else None,
        "timeline": _timeline(db, v, visit),
        "evidence": serialize.evidence_for(db, v.visit_id),
        "deliveries": [serialize.delivery(d, reveal=user.role == "admin") for d in deliveries],
        "zone_snapshot": zone_snapshot,
    }


@router.get("/violations/{vid}/export")
def export_card(vid: int, format: Literal["xlsx"] = "xlsx", lang: str | None = None,
                db: Session = Depends(get_db), user: User = Depends(VIEW_YELLOW)):
    v = _violation(db, vid)
    return _xlsx(exports.violation_card(db, v, _lang(user, lang)), f"violation-{v.id}.xlsx")


class ReviewIn(BaseModel):
    decision: Literal["confirmed", "rejected"]
    manual_plate: str | None = Field(None, max_length=32)
    comment: str | None = Field(None, max_length=2000)


@router.post("/violations/{vid}/review")
def review_violation(vid: int, body: ReviewIn, db: Session = Depends(get_db), user: User = Depends(INSPECTOR)):
    """P1: решение сотрудника. Исходный ответ OCR сохраняется в plate_raw и аудите."""
    v = _violation(db, vid)
    if v.status != "fixed":
        raise ApiError(409, "review_only_fixed")
    before = {"plate_status": v.plate_status, "plate_text": v.plate_text, "plate_raw": v.plate_raw}
    if body.manual_plate:
        v.plate_text = body.manual_plate.strip().upper()
        v.plate_norm = normalize_plate(v.plate_text)
        v.plate_status = "read"
    v.review_status = body.decision
    v.review_comment = body.comment
    v.reviewed_by = user.id
    v.reviewed_at = utcnow()
    db.add(AuditLog(user_id=user.id, action="violation.review", object_type="yellow_violation",
                    object_id=str(v.id), details={"before": before, **body.model_dump()}))
    db.commit()
    cams, zones = _maps(db)
    return serialize.violation(v, cams.get(v.camera_id), zones.get(v.zone_id))


@router.get("/analytics")
def yellow_analytics(
    from_: str | None = Query(None, alias="from"), to: str | None = None,
    granularity: Literal["day", "week", "month"] = "day", camera: str | None = None,
    db: Session = Depends(get_db), _u: User = Depends(STAFF),
):
    return analytics.yellow(db, from_=from_, to=to, granularity=granularity, camera=camera)


@router.get("/reports/summary")
def yellow_summary(
    from_: str | None = Query(None, alias="from"), to: str | None = None,
    granularity: Literal["day", "week", "month"] = "day", camera: str | None = None,
    format: Literal["xlsx"] = "xlsx", lang: str | None = None,
    db: Session = Depends(get_db), user: User = Depends(STAFF),
):
    data = analytics.yellow(db, from_=from_, to=to, granularity=granularity, camera=camera)
    has_syn = queries.violations(db, from_=from_, to=to, camera=camera, synthetic=True).count() > 0
    stamp = datetime.now().strftime("%Y%m%d")
    return _xlsx(exports.yellow_summary(db, data, _lang(user, lang), has_syn), f"yellow-summary-{stamp}.xlsx")


@router.get("/events/rejected")
def rejected_events(limit: int = 50, db: Session = Depends(get_db), _u: User = Depends(STAFF)):
    """Диагностика интеграции: отклонённые события воркера с причиной."""
    rows = (db.query(IngestedEvent).filter(IngestedEvent.status == "rejected")
            .order_by(IngestedEvent.received_at.desc()).limit(min(limit, 200)))
    return {"items": [{"event_id": e.event_id, "type": e.type, "camera_id": e.camera_id, "reason": e.reason,
                       "received_at": serialize.iso(e.received_at)} for e in rows]}
