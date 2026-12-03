"""Приём доменных событий от cv-worker. API фиксирует переходы, вычисленные domain/ в воркере,
и не «дорисовывает» их (MASTER_PLAN §10, правило границы). Идемпотентно по event_id.

Проверки, по которым событие отклоняется (rejected, с причиной):
  schema           — конверт не соответствует v1
  unknown_camera   — камера не зарегистрирована
  module_mismatch  — тип события не для модуля камеры
  unknown_zone     — зона не принадлежит камере
  bad_evidence_path — путь к кадру вне каталога доказательств
  invalid_transition — переход невозможен из текущего состояния
  negative_duration / duration_mismatch / tariff_mismatch / tariff_version_mismatch — проверка суммы P
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any

from pydantic import ValidationError
from sqlalchemy.orm import Session

from .. import tariff
from ..config import get_settings
from ..models import (
    Camera,
    CabinetRecord,
    Evidence,
    EvidenceLink,
    IngestedEvent,
    ParkingSession,
    Recipient,
    Recognition,
    YellowViolation,
    YellowVisit,
    Zone,
    utcnow,
)
from ..plates import normalize_plate
from ..schemas_internal import EventEnvelope, EventResult, Observation, WorkerHealth
from . import evidence as evidence_links
from . import settings_store
from .notify import add_feed, enqueue_deliveries

YELLOW_ONLY = {"yellow.detected", "yellow.resolved", "yellow.fixed"}
PARKING_ONLY = {"parking.session_closed"}


class Reject(Exception):
    def __init__(self, reason: str):
        self.reason = reason


@dataclass
class Ctx:
    db: Session
    env: EventEnvelope
    camera: Camera
    zone: Zone
    synthetic: bool


# ───────────────────────── helpers ─────────────────────────


def _parse_dt(value: Any, field: str) -> datetime:
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as e:
            raise Reject(f"bad_payload:{field}") from e
    else:
        raise Reject(f"bad_payload:{field}")
    if dt.tzinfo is None:
        raise Reject(f"bad_payload:{field}")
    return dt


def _opt_dt(payload: dict, field: str, default: datetime) -> datetime:
    return _parse_dt(payload[field], field) if payload.get(field) is not None else default


def _req_int(payload: dict, field: str) -> int:
    v = payload.get(field)
    if not isinstance(v, int) or isinstance(v, bool):
        raise Reject(f"bad_payload:{field}")
    return v


def safe_evidence_path(rel: str) -> Path:
    p = PurePosixPath(rel)
    if p.is_absolute() or ".." in p.parts or rel.startswith("~") or "\\" in rel:
        raise Reject("bad_evidence_path")
    # В каталоге доказательств воркер держит и свой журнал (worker.sqlite3) — отдаём только JPEG.
    if p.suffix.lower() not in (".jpg", ".jpeg"):
        raise Reject("bad_evidence_path")
    root = get_settings().evidence_dir.resolve()
    full = (root / p).resolve()
    if root not in full.parents:
        raise Reject("bad_evidence_path")
    return full


def _register_evidence(
    db: Session,
    refs,
    *,
    camera_id: str,
    module: str,
    visit_id: str | None,
    event_id: str | None,
    event_type: str | None,
    recognition_id: int | None = None,
    synthetic: bool,
) -> list[Evidence]:
    out = []
    for ref in refs:
        full = safe_evidence_path(ref.path)
        existing = db.get(Evidence, ref.evidence_id)
        if existing is not None:
            if (existing.camera_id != camera_id or existing.module != module
                    or existing.kind != ref.kind or existing.path != ref.path
                    or existing.captured_at != ref.captured_at or existing.sha256 != ref.sha256):
                raise Reject("evidence_identity_conflict")
            evidence_links.link(db, existing, ref_id=event_id or f"rec:{recognition_id}",
                                event_type=event_type or "unknown", visit_id=visit_id, module=module)
            out.append(existing)
            continue
        integrity = "ok"
        if not full.is_file():
            integrity = "missing"
        elif ref.sha256:
            if hashlib.sha256(full.read_bytes()).hexdigest() != ref.sha256:
                integrity = "hash_mismatch"
        ev = Evidence(
            id=ref.evidence_id,
            kind=ref.kind,
            path=ref.path,
            sha256=ref.sha256,
            captured_at=ref.captured_at,
            camera_id=camera_id,
            module=module,
            visit_id=visit_id,
            event_id=event_id,
            event_type=event_type,
            recognition_id=recognition_id,
            integrity=integrity,
            synthetic=synthetic,
        )
        db.add(ev)
        db.flush()
        evidence_links.link(db, ev, ref_id=event_id or f"rec:{recognition_id}",
                            event_type=event_type or "unknown", visit_id=visit_id, module=module)
        out.append(ev)
    return out


def _apply_plate(obj, plate) -> None:
    if plate is None:
        return
    # «pending» не затирает уже прочитанный номер
    if plate.status == "pending" and obj.plate_status in ("read", "unreadable"):
        return
    obj.plate_status = plate.status
    obj.plate_text = plate.text if plate.status == "read" else None
    obj.plate_norm = normalize_plate(plate.text) if plate.status == "read" else None
    obj.plate_raw = plate.raw
    obj.plate_confidence = plate.confidence
    obj.plate_votes = plate.votes


# ───────────────────────── Yellow ─────────────────────────


def _yellow_visit(c: Ctx, create: bool = True) -> YellowVisit:
    v = c.db.get(YellowVisit, c.env.visit_id)
    if v is None:
        if not create:
            raise Reject("invalid_transition")
        v = YellowVisit(
            id=c.env.visit_id,
            camera_id=c.camera.id,
            zone_id=c.zone.id,
            zone_version=c.env.zone_version,
            settings_version=c.env.settings_version,
            track_id=c.env.track.track_id if c.env.track else None,
            status="in_zone",
            source_kind=c.env.source_kind,
            synthetic=c.synthetic,
        )
        c.db.add(v)
    elif v.camera_id != c.camera.id or v.zone_id != c.zone.id:
        raise Reject("visit_mismatch")
    return v


def _feed_yellow(c: Ctx, kind: str, severity: str, violation: YellowViolation | None, visit: YellowVisit):
    add_feed(
        c.db,
        module="yellow",
        kind=kind,
        severity=severity,
        camera_id=c.camera.id,
        object_type="yellow_violation" if violation else "yellow_visit",
        object_id=str(violation.id) if violation else visit.id,
        observed_at=c.env.observed_at,
        plate_text=visit.plate_text,
        plate_status=visit.plate_status,
        data={"zone_id": c.zone.id, "zone_name": c.zone.name},
        synthetic=c.synthetic,
    )


def _evidence_complete(db: Session, v: YellowViolation) -> bool:
    """Y4: кадр в момент обнаружения и кадр в момент фиксации, оба на месте, номер прочитан."""
    if v.plate_status != "read" or not v.fixed_at or v.fixed_at <= v.detected_at:
        return False
    frames = []
    for ref, at in ((v.detected_event_id, v.detected_at), (v.final_event_id, v.fixed_at)):
        event = db.get(IngestedEvent, ref)
        plate = (event.envelope.get("plate") or {}) if event else {}
        if (not event or event.status != "accepted" or plate.get("status") != "read"
                or normalize_plate(plate.get("text")) != v.plate_norm
                or event.envelope.get("payload", {}).get("evidence_incomplete")):
            return False
        candidates = db.query(Evidence).join(EvidenceLink, EvidenceLink.evidence_id == Evidence.id).filter(
            EvidenceLink.ref_id == ref, EvidenceLink.visit_id == v.visit_id,
            Evidence.camera_id == v.camera_id, Evidence.kind == "frame", Evidence.integrity == "ok").all()
        frames.append({e.id for e in candidates if e.captured_at is not None
                       and abs((e.captured_at-at).total_seconds()) <= .001})
    return any(a != b for a in frames[0] for b in frames[1])


YELLOW_FINAL = ("passed", "resolved")  # итоговые статусы визита Y; "fixed" может ещё получить visit.left


def handle_yellow(c: Ctx) -> None:
    env, p, db = c.env, c.env.payload, c.db
    if env.type == "visit.entered":
        v = _yellow_visit(c)
        if v.left_at is not None or v.status in YELLOW_FINAL:
            raise Reject("visit_closed")  # M16: завершённый визит не перезаписывается (коллизия идентификаторов)
        v.entered_at = _opt_dt(p, "entered_at", env.observed_at)
        _apply_plate(v, env.plate)
        return

    if env.type == "visit.left":
        v = _yellow_visit(c, create=False)
        v.left_at = _opt_dt(p, "left_at", env.observed_at)
        if v.entered_at and v.left_at < v.entered_at:
            raise Reject("negative_duration")
        v.duration_ms = p.get("duration_ms") if isinstance(p.get("duration_ms"), int) else (
            int((v.left_at - v.entered_at).total_seconds() * 1000) if v.entered_at else None
        )
        if v.status == "in_zone":
            v.status = "passed"
        _apply_plate(v, env.plate)
        return

    if env.type == "yellow.detected":
        v = _yellow_visit(c)
        if v.status not in ("in_zone",):
            raise Reject("invalid_transition")
        if db.query(YellowViolation).filter_by(visit_id=v.id).one_or_none():
            raise Reject("invalid_transition")
        _apply_plate(v, env.plate)
        v.status = "detected"
        viol = YellowViolation(
            visit_id=v.id,
            camera_id=c.camera.id,
            zone_id=c.zone.id,
            zone_version=env.zone_version,
            status="detected",
            still_since=_opt_dt(p, "still_since", env.observed_at) if p.get("still_since") else None,
            threshold_s=p.get("threshold_s"),
            detected_at=env.observed_at,
            detected_event_id=env.event_id,
            synthetic=c.synthetic,
        )
        _copy_plate(v, viol)
        db.add(viol)
        db.flush()
        _feed_yellow(c, "yellow.detected", "warn", viol, v)
        return

    if env.type in ("yellow.resolved", "yellow.fixed"):
        v = _yellow_visit(c, create=False)
        viol = db.query(YellowViolation).filter_by(visit_id=v.id).one_or_none()
        if viol is None or viol.status != "detected":
            raise Reject("invalid_transition")
        _apply_plate(v, env.plate)
        _copy_plate(v, viol)
        viol.final_event_id = env.event_id
        if env.type == "yellow.resolved":
            viol.status = v.status = "resolved"
            viol.resolved_at = _opt_dt(p, "left_at", env.observed_at)
            if v.left_at is None:
                v.left_at = viol.resolved_at
                if v.entered_at:
                    v.duration_ms = int((v.left_at - v.entered_at).total_seconds() * 1000)
            _feed_yellow(c, "yellow.resolved", "info", viol, v)
        else:
            viol.status = v.status = "fixed"
            viol.fixed_at = _opt_dt(p, "fixed_at", env.observed_at)
            viol.fix_window_s = p.get("fix_window_s")
            _feed_yellow(c, "yellow.fixed", "alert", viol, v)
            enqueue_deliveries(
                db,
                event_id=env.event_id,
                module="yellow",
                object_type="yellow_violation",
                object_id=str(viol.id),
                synthetic=c.synthetic,
            )
        return

    if env.type == "visit.uncertain":
        v = _yellow_visit(c)
        v.needs_review = True
        v.review_reason = str(p.get("reason") or "unknown")[:32]
        _feed_yellow(c, "visit.uncertain", "warn", None, v)
        return

    if env.type == "plate.updated":
        v = _yellow_visit(c, create=False)
        _apply_plate(v, env.plate)
        viol = db.query(YellowViolation).filter_by(visit_id=v.id).one_or_none()
        if viol:
            _copy_plate(v, viol)
        return

    raise Reject("module_mismatch")


def _copy_plate(src, dst) -> None:
    for f in ("plate_status", "plate_text", "plate_norm", "plate_raw", "plate_confidence", "plate_votes"):
        setattr(dst, f, getattr(src, f))


# ───────────────────────── Parking ─────────────────────────


def _parking_session(c: Ctx, create: bool = True) -> ParkingSession:
    s = c.db.get(ParkingSession, c.env.visit_id)
    if s is None:
        if not create:
            raise Reject("invalid_transition")
        s = ParkingSession(
            id=c.env.visit_id,
            camera_id=c.camera.id,
            zone_id=c.zone.id,
            zone_version=c.env.zone_version,
            track_id=c.env.track.track_id if c.env.track else None,
            status="open",
            time_scale=c.env.time_scale,
            source_kind=c.env.source_kind,
            synthetic=c.synthetic,
        )
        c.db.add(s)
    elif s.camera_id != c.camera.id or s.zone_id != c.zone.id:
        raise Reject("visit_mismatch")
    return s


def verify_tariff(db: Session, payload: dict, time_scale: float) -> dict:
    entry = _parse_dt(payload.get("entry_at"), "entry_at")
    exit_ = _parse_dt(payload.get("exit_at"), "exit_at")
    duration_ms = _req_int(payload, "duration_ms")
    paid_ms = _req_int(payload, "paid_ms")
    amount = _req_int(payload, "amount_kzt")
    t = payload.get("tariff")
    if not isinstance(t, dict):
        raise Reject("bad_payload:tariff")
    free_ms, rate = _req_int(t, "free_ms"), _req_int(t, "rate_kzt")
    version = t.get("version")

    real_ms = round((exit_ - entry).total_seconds() * 1000)
    if real_ms < 0 or duration_ms < 0:
        raise Reject("negative_duration")
    if "real_duration_ms" in payload:
        # Воркер считает длительность по меткам кадров (PTS); метки времени округлены до мс.
        worker_real = _req_int(payload, "real_duration_ms")
        if worker_real < 0 or abs(worker_real - real_ms) > 1:
            raise Reject("duration_mismatch")
        real_ms = worker_real
    if abs(duration_ms - real_ms * time_scale) > 1:
        raise Reject("duration_mismatch")
    expected = tariff.compute(duration_ms, free_ms, rate)
    if expected.paid_ms != paid_ms or expected.amount_kzt != amount:
        raise Reject("tariff_mismatch")
    if version is not None:
        settings_store.get(db, "parking", commit=False)  # атомарно вместе с событием
        snap = settings_store.get_version(db, "parking", int(version))
        if snap is None or round(snap["free_min"] * 60_000) != free_ms or snap["rate_kzt"] != rate:
            raise Reject("tariff_version_mismatch")
    return {
        "entry_at": entry,
        "exit_at": exit_,
        "duration_ms": duration_ms,
        "real_duration_ms": real_ms,
        "paid_ms": paid_ms,
        "amount_kzt": amount,
        "free_ms": free_ms,
        "rate_kzt": rate,
        "version": version,
    }


def handle_parking(c: Ctx) -> None:
    env, p, db = c.env, c.env.payload, c.db
    if env.type == "visit.entered":
        s = _parking_session(c)
        if s.status != "open":
            raise Reject("visit_closed")  # M16: закрытая стоянка не перезаписывается (коллизия идентификаторов)
        s.entry_at = _opt_dt(p, "entered_at", env.observed_at)
        _apply_plate(s, env.plate)
        add_feed(
            db, module="parking", kind="parking.entered", severity="info", camera_id=c.camera.id,
            object_type="parking_session", object_id=s.id, observed_at=env.observed_at,
            plate_text=s.plate_text, plate_status=s.plate_status,
            data={"zone_id": c.zone.id, "zone_name": c.zone.name}, synthetic=c.synthetic,
        )
        return

    if env.type == "visit.left":
        s = _parking_session(c, create=False)
        if s.status == "open":
            # Выезд без parking.session_closed: воркер не начислил (разрыв, неизвестный въезд).
            # Сумму API не выдумывает — запись уходит оператору на проверку.
            s.exit_at = _opt_dt(p, "left_at", env.observed_at)
            if isinstance(p.get("duration_ms"), int):
                s.real_duration_ms = p["duration_ms"]
            s.status = "review"
            s.needs_review = True
            s.review_reason = s.review_reason or "no_charge"
            add_feed(
                db, module="parking", kind="visit.uncertain", severity="warn", camera_id=c.camera.id,
                object_type="parking_session", object_id=s.id, observed_at=env.observed_at,
                plate_text=s.plate_text, plate_status=s.plate_status,
                data={"reason": s.review_reason}, synthetic=c.synthetic,
            )
        _apply_plate(s, env.plate)
        return

    if env.type == "parking.session_closed":
        s = _parking_session(c)
        if s.status != "open":
            raise Reject("invalid_transition")
        r = verify_tariff(db, p, env.time_scale)
        _apply_plate(s, env.plate)
        s.entry_at, s.exit_at = r["entry_at"], r["exit_at"]
        s.duration_ms, s.real_duration_ms = r["duration_ms"], r["real_duration_ms"]
        s.paid_ms, s.amount_kzt = r["paid_ms"], r["amount_kzt"]
        s.tariff_free_ms, s.tariff_rate_kzt, s.tariff_version = r["free_ms"], r["rate_kzt"], r["version"]
        s.time_scale = env.time_scale
        s.status = "closed"
        s.closed_event_id = env.event_id
        db.flush()
        # Кабинет получателей (P3) — у каждого активного получателя P, связанного с пользователем
        for rec in db.query(Recipient).filter(
            Recipient.module == "parking", Recipient.is_active.is_(True), Recipient.user_id.isnot(None)
        ):
            if not db.query(CabinetRecord).filter_by(session_id=s.id, user_id=rec.user_id).one_or_none():
                db.add(CabinetRecord(session_id=s.id, user_id=rec.user_id))
        # Письмо — и при сумме 0 ₸ (P3: «после выезда … отправляется»)
        enqueue_deliveries(
            db, event_id=env.event_id, module="parking", object_type="parking_session",
            object_id=s.id, synthetic=c.synthetic,
        )
        add_feed(
            db, module="parking", kind="parking.session_closed", severity="info", camera_id=c.camera.id,
            object_type="parking_session", object_id=s.id, observed_at=env.observed_at,
            plate_text=s.plate_text, plate_status=s.plate_status,
            data={"zone_id": c.zone.id, "zone_name": c.zone.name, "amount_kzt": s.amount_kzt,
                  "duration_ms": s.duration_ms},
            synthetic=c.synthetic,
        )
        return

    if env.type == "visit.uncertain":
        s = _parking_session(c)
        s.needs_review = True
        s.review_reason = str(p.get("reason") or "unknown")[:32]
        add_feed(
            db, module="parking", kind="visit.uncertain", severity="warn", camera_id=c.camera.id,
            object_type="parking_session", object_id=s.id, observed_at=env.observed_at,
            plate_text=s.plate_text, plate_status=s.plate_status,
            data={"reason": s.review_reason}, synthetic=c.synthetic,
        )
        return

    if env.type == "plate.updated":
        s = _parking_session(c, create=False)
        _apply_plate(s, env.plate)
        return

    raise Reject("module_mismatch")


# ───────────────────────── entry points ─────────────────────────


def ingest_event(db: Session, raw: dict[str, Any], *, synthetic: bool = False) -> EventResult:
    event_id = raw.get("event_id") if isinstance(raw.get("event_id"), str) else None
    try:
        env = EventEnvelope.model_validate(raw)
    except ValidationError:
        return EventResult(event_id=event_id, status="rejected", reason="schema")

    prev = db.get(IngestedEvent, env.event_id)
    if prev is not None and prev.status == "accepted":
        return EventResult(event_id=env.event_id, status="duplicate")

    try:
        camera = db.get(Camera, env.camera_id)
        if camera is None:
            raise Reject("unknown_camera")
        if (env.type in YELLOW_ONLY and camera.module != "yellow") or (
            env.type in PARKING_ONLY and camera.module != "parking"
        ):
            raise Reject("module_mismatch")
        zone = db.get(Zone, env.zone_id)
        if zone is None or zone.camera_id != camera.id:
            raise Reject("unknown_zone")
        synthetic = synthetic or env.synthetic
        ctx = Ctx(db=db, env=env, camera=camera, zone=zone, synthetic=synthetic)
        (handle_yellow if camera.module == "yellow" else handle_parking)(ctx)
        _register_evidence(
            db, env.evidence, camera_id=camera.id, module=camera.module, visit_id=env.visit_id,
            event_id=env.event_id, event_type=env.type, synthetic=synthetic,
        )
        db.flush()
        _log_event(db, prev, env, raw, "accepted", None, synthetic)
        db.flush()
        if camera.module == "yellow" and env.type in ("yellow.fixed", "plate.updated"):
            viol = db.query(YellowViolation).filter_by(visit_id=env.visit_id).one_or_none()
            if viol and viol.status == "fixed":
                viol.evidence_complete = _evidence_complete(db, viol)
                if not viol.evidence_complete:
                    visit = db.get(YellowVisit, env.visit_id)
                    visit.needs_review = True
                    visit.review_reason = visit.review_reason or "evidence_incomplete"
        db.commit()
        return EventResult(event_id=env.event_id, status="accepted")
    except Reject as r:
        db.rollback()
        prev = db.get(IngestedEvent, env.event_id)
        _log_event(db, prev, env, raw, "rejected", r.reason, synthetic)
        db.commit()
        return EventResult(event_id=env.event_id, status="rejected", reason=r.reason)


def _log_event(db, prev, env: EventEnvelope, raw, status, reason, synthetic):
    if prev is None:
        db.add(
            IngestedEvent(
                event_id=env.event_id, type=env.type, camera_id=env.camera_id, visit_id=env.visit_id,
                observed_at=env.observed_at, status=status, reason=reason, envelope=raw, synthetic=synthetic,
            )
        )
    else:
        prev.status, prev.reason, prev.envelope, prev.received_at = status, reason, raw, utcnow()


def ingest_observation(db: Session, obs: Observation, *, synthetic: bool = False) -> EventResult:
    synthetic = synthetic or obs.synthetic
    if db.query(Recognition).filter_by(observation_id=obs.observation_id).one_or_none():
        return EventResult(event_id=obs.observation_id, status="duplicate")
    camera = db.get(Camera, obs.camera_id)
    if camera is None:
        return EventResult(event_id=obs.observation_id, status="rejected", reason="unknown_camera")
    try:
        rec = Recognition(
            observation_id=obs.observation_id, camera_id=camera.id, module=camera.module,
            observed_at=obs.observed_at, track_id=obs.track_id, visit_id=obs.visit_id,
            plate_status=obs.plate.status,
            plate_text=obs.plate.text if obs.plate.status == "read" else None,
            plate_norm=normalize_plate(obs.plate.text) if obs.plate.status == "read" else None,
            plate_raw=obs.plate.raw, confidence=obs.plate.confidence, synthetic=synthetic,
        )
        db.add(rec)
        db.flush()
        evs = _register_evidence(
            db, obs.evidence, camera_id=camera.id, module=camera.module, visit_id=obs.visit_id,
            event_id=None, event_type="recognition", recognition_id=rec.id, synthetic=synthetic,
        )
        for e in evs:
            if e.kind == "frame":
                rec.frame_evidence_id = e.id
            else:
                rec.crop_evidence_id = e.id
        db.commit()
        return EventResult(event_id=obs.observation_id, status="accepted")
    except Reject as r:
        db.rollback()
        return EventResult(event_id=obs.observation_id, status="rejected", reason=r.reason)


def record_health(db: Session, h: WorkerHealth) -> bool:
    camera = db.get(Camera, h.camera_id)
    if camera is None:
        return False
    camera.health = h.model_dump(mode="json")
    camera.last_seen_at = utcnow()
    db.commit()
    return True
