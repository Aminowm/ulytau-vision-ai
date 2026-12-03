"""Преобразование ORM → JSON ответа. Время — ISO-8601 UTC с миллисекундами."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from .models import (
    Camera,
    Delivery,
    Evidence,
    FeedItem,
    ParkingSession,
    Recipient,
    Recognition,
    User,
    YellowViolation,
    YellowVisit,
    Zone,
)


def iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def plate(obj) -> dict[str, Any]:
    return {
        "status": obj.plate_status,
        "text": obj.plate_text,
        "raw": obj.plate_raw,
        "confidence": obj.plate_confidence,
        "votes": getattr(obj, "plate_votes", None),
    }


def user(u: User) -> dict[str, Any]:
    return {
        "id": u.id,
        "username": u.username,
        "role": u.role,
        "display_name": u.display_name,
        "email": u.email,
        "locale": u.locale,
        "is_active": u.is_active,
    }


def _is_demo(camera_id: str) -> bool:
    from .services.demo import UPLOAD_CAMERA, demo_cameras

    return camera_id in demo_cameras() or camera_id in UPLOAD_CAMERA.values()


def camera(c: Camera, zones_count: int | None = None) -> dict[str, Any]:
    status = "unknown"
    if c.last_seen_at is not None:
        from .models import utcnow

        age = (utcnow() - c.last_seen_at).total_seconds()
        status = (c.health or {}).get("status", "online") if age < 30 else "offline"
    return {
        "id": c.id,
        "module": c.module,
        "name": c.name,
        "city": c.city or "",
        "address": c.address,
        "lat": c.lat,
        "lon": c.lon,
        "is_active": c.is_active,
        "demo": _is_demo(c.id),   # камера записей (резервная демонстрация) — не показывается в мониторинге LIVE
        "status": status,
        "last_seen_at": iso(c.last_seen_at),
        "health": c.health,
        "zones_count": zones_count,
    }


def zone(z: Zone) -> dict[str, Any]:
    return {
        "id": z.id,
        "camera_id": z.camera_id,
        "module": z.module,
        "name": z.name,
        "address": z.address,
        "kind": z.kind,
        "points": z.points,
        "line_width": z.line_width,
        "line_side": z.line_side,
        "frame_aspect": z.frame_aspect,
        "polygon": z.polygon,
        "version": z.version,
        "is_active": z.is_active,
        "updated_at": iso(z.updated_at),
    }


def evidence(e: Evidence, event_type: str | None = None) -> dict[str, Any]:
    return {
        "id": e.id,
        "kind": e.kind,
        "captured_at": iso(e.captured_at),
        "event_type": event_type or e.event_type,
        "integrity": e.integrity,
        "url": f"/api/v1/evidence/{e.id}",
        "synthetic": e.synthetic,
    }


def evidence_for(db: Session, visit_id: str) -> list[dict[str, Any]]:
    from .services.evidence import annotations, for_visit

    rows = for_visit(db, visit_id)
    ann = annotations(db, [e for e, _ in rows])
    return [{**evidence(e, et), "annotation": ann.get(e.id)} for e, et in rows]


def violation(v: YellowViolation, cam: Camera | None, zn: Zone | None) -> dict[str, Any]:
    return {
        "id": v.id,
        "visit_id": v.visit_id,
        "status": v.status,
        "camera": {"id": v.camera_id, "name": cam.name if cam else v.camera_id, "address": cam.address if cam else ""},
        "zone": {"id": v.zone_id, "name": zn.name if zn else v.zone_id, "version": v.zone_version},
        "plate": plate(v),
        "still_since": iso(v.still_since),
        "threshold_s": v.threshold_s,
        "fix_window_s": v.fix_window_s,
        "detected_at": iso(v.detected_at),
        "resolved_at": iso(v.resolved_at),
        "fixed_at": iso(v.fixed_at),
        "evidence_complete": v.evidence_complete,
        "review_status": v.review_status,
        "review_comment": v.review_comment,
        "reviewed_at": iso(v.reviewed_at),
        "synthetic": v.synthetic,
    }


def visit(v: YellowVisit, cam: Camera | None, zn: Zone | None) -> dict[str, Any]:
    return {
        "id": v.id,
        "status": v.status,
        "camera": {"id": v.camera_id, "name": cam.name if cam else v.camera_id, "address": cam.address if cam else ""},
        "zone": {"id": v.zone_id, "name": zn.name if zn else v.zone_id, "version": v.zone_version},
        "plate": plate(v),
        "entered_at": iso(v.entered_at),
        "left_at": iso(v.left_at),
        "duration_ms": v.duration_ms,
        "needs_review": v.needs_review,
        "review_reason": v.review_reason,
        "source_kind": v.source_kind,
        "synthetic": v.synthetic,
    }


def session(s: ParkingSession, zn: Zone | None, delivery_status: str | None) -> dict[str, Any]:
    return {
        "id": s.id,
        "status": s.status,
        "camera_id": s.camera_id,
        "zone": {"id": s.zone_id, "name": zn.name if zn else s.zone_id, "version": s.zone_version},
        "plate": plate(s),
        "entry_at": iso(s.entry_at),
        "exit_at": iso(s.exit_at),
        "duration_ms": s.duration_ms,
        "real_duration_ms": s.real_duration_ms,
        "paid_ms": s.paid_ms,
        "amount_kzt": s.amount_kzt,
        "tariff": None
        if s.tariff_rate_kzt is None
        else {"free_ms": s.tariff_free_ms, "rate_kzt": s.tariff_rate_kzt, "version": s.tariff_version},
        "time_scale": s.time_scale,
        "needs_review": s.needs_review,
        "review_reason": s.review_reason,
        "delivery_status": delivery_status,
        "source_kind": s.source_kind,
        "synthetic": s.synthetic,
    }


def recognition(r: Recognition) -> dict[str, Any]:
    return {
        "id": r.id,
        "camera_id": r.camera_id,
        "module": r.module,
        "observed_at": iso(r.observed_at),
        "track_id": r.track_id,
        "visit_id": r.visit_id,
        "plate": {"status": r.plate_status, "text": r.plate_text, "raw": r.plate_raw, "confidence": r.confidence},
        "frame_url": f"/api/v1/evidence/{r.frame_evidence_id}" if r.frame_evidence_id else None,
        "crop_url": f"/api/v1/evidence/{r.crop_evidence_id}" if r.crop_evidence_id else None,
        "synthetic": r.synthetic,
    }


def feed(f: FeedItem) -> dict[str, Any]:
    return {
        "id": f.id,
        "created_at": iso(f.created_at),
        "observed_at": iso(f.observed_at),
        "module": f.module,
        "kind": f.kind,
        "severity": f.severity,
        "camera_id": f.camera_id,
        "object_type": f.object_type,
        "object_id": f.object_id,
        "plate": {"status": f.plate_status, "text": f.plate_text},
        "data": f.data,
        "synthetic": f.synthetic,
    }


def mask_address(address: str) -> str:
    """Адрес получателя для не-администраторов: первый символ и домен (персональные данные не показываются)."""
    local, at, domain = (address or "").partition("@")
    if not at:
        return "***"
    return f"{local[:1]}***@{domain}"


def delivery(d: Delivery, reveal: bool = True) -> dict[str, Any]:
    """reveal=False — для ролей кроме admin: адрес маскируется (ведущие и жюри видят только статус доставки)."""
    return {
        "id": d.id,
        "event_id": d.event_id,
        "module": d.module,
        "object_type": d.object_type,
        "object_id": d.object_id,
        "channel": d.channel,
        "recipient_id": d.recipient_id,
        "address": d.address if reveal else mask_address(d.address),
        "status": d.status,
        "attempts": d.attempts,
        "last_error": d.last_error,
        "created_at": iso(d.created_at),
        "sent_at": iso(d.sent_at),
        "next_attempt_at": iso(d.next_attempt_at),
        "synthetic": d.synthetic,
    }


def recipient(r: Recipient) -> dict[str, Any]:
    return {
        "id": r.id,
        "name": r.name,
        "module": r.module,
        "channel": r.channel,
        "address": r.address,
        "locale": r.locale,
        "user_id": r.user_id,
        "is_active": r.is_active,
    }
