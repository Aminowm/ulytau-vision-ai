"""Очередь доставки во внешний канал (P0: e-mail). Состояния pending → sent | failed, повтор с задержкой.

Стабильный Message-ID на задание позволяет распознать дубль, если SMTP принял письмо, а
подтверждение потерялось (ARCHITECTURE.md «Контракты интеграции»). Тестовые (synthetic) записи
во внешний канал не отправляются.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import socket
import uuid
import smtplib
import ssl
from collections.abc import Callable
from datetime import timedelta
from email.message import EmailMessage

from sqlalchemy import or_, update
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import SessionLocal
from ..i18n import fmt_dt, fmt_duration, plate_label, t
from ..models import Camera, Delivery, Evidence, IngestedEvent, ParkingSession, Recipient, YellowViolation, Zone, utcnow
from .evidence import for_visit
from .ingest import Reject, safe_evidence_path

log = logging.getLogger("ulytau.delivery")

Transport = Callable[[EmailMessage], None]


def smtp_transport(msg: EmailMessage) -> None:
    s = get_settings()
    if s.smtp_ssl:
        with smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, context=ssl.create_default_context(), timeout=s.smtp_timeout_s) as c:
            if s.smtp_user:
                c.login(s.smtp_user, s.smtp_secret())
            c.send_message(msg)
    else:
        with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=s.smtp_timeout_s) as c:
            if s.smtp_starttls:
                c.starttls(context=ssl.create_default_context())
            if s.smtp_user:
                c.login(s.smtp_user, s.smtp_secret())
            c.send_message(msg)


_transport: Transport | None = None


def set_transport(fn: Transport | None) -> None:
    """Тесты подменяют транспорт; в работе — SMTP."""
    global _transport
    _transport = fn


def _attach(msg: EmailMessage, evs: list[Evidence]) -> None:
    for ev in evs:
        try:
            data = safe_evidence_path(ev.path).read_bytes()
        except (Reject, OSError):
            raise ValueError("evidence_unavailable") from None
        if ev.integrity != "ok" or (ev.sha256 and hashlib.sha256(data).hexdigest() != ev.sha256):
            raise ValueError("evidence_integrity_failed")
        msg.add_attachment(data, maintype="image", subtype="jpeg", filename=f"{ev.kind}-{ev.id}.jpg")


def _place(db: Session, camera_id: str, zone_id: str) -> str:
    cam, zn = db.get(Camera, camera_id), db.get(Zone, zone_id)
    parts = [cam.name if cam else camera_id]
    addr = (zn.address if zn and zn.address else "") or (cam.address if cam else "")
    if addr:
        parts.append(addr)
    parts.append(zn.name if zn else zone_id)
    return " · ".join(parts)


def _header(text: str) -> str:
    """Тема письма собирается из названий, введённых пользователями: убираем переводы строки."""
    return " ".join(text.split())[:250]


def _mark(loc: str, synthetic: bool, subject: str) -> str:
    """Тема письма по синтетической/тестовой записи всегда начинается с явной пометки."""
    return f"[{t(loc, 'synthetic_tag')}] {subject}" if synthetic else subject


def _mark_body(loc: str, synthetic: bool, body: str) -> str:
    return t(loc, "test_data") + "\n\n" + body if synthetic else body


def build_message(db: Session, d: Delivery) -> EmailMessage:
    s = get_settings()
    loc = d.locale
    msg = EmailMessage()
    msg["From"] = s.smtp_from or "ulytau-vision@localhost"
    msg["To"] = d.address
    msg["Message-ID"] = d.message_id
    base = s.public_base_url.rstrip("/")
    if d.object_type == "yellow_violation":
        v = db.get(YellowViolation, int(d.object_id))
        assert v is not None
        plate = plate_label(v.plate_status, v.plate_text, loc)
        place = _place(db, v.camera_id, v.zone_id)
        msg["Subject"] = _header(_mark(loc, v.synthetic, t(loc, "mail.yellow.subject", plate=plate, place=place)))
        body = t(loc, "mail.yellow.body", plate=plate, place=place,
                                   detected=fmt_dt(v.detected_at), fixed=fmt_dt(v.fixed_at),
                                   link=f"{base}/yellow/violations/{v.id}")
        if not v.evidence_complete:
            body = t(loc, "mail.review_required") + "\n\n" + body
        msg.set_content(_mark_body(loc, v.synthetic, body))
        # Y5: кадр фиксации (и кроп номера, если есть)
        evs = [e for e, _ in for_visit(db, v.visit_id, event_types=["yellow.detected", "yellow.fixed"], ok_only=True)]
        _attach(msg, evs)
    elif d.object_type == "parking_session":
        ps = db.get(ParkingSession, d.object_id)
        assert ps is not None
        plate = plate_label(ps.plate_status, ps.plate_text, loc)
        zn = db.get(Zone, ps.zone_id)
        body = t(loc, "mail.parking.body", plate=plate, zone=zn.name if zn else ps.zone_id,
                 entry=fmt_dt(ps.entry_at), exit=fmt_dt(ps.exit_at), duration=fmt_duration(ps.duration_ms, loc),
                 paid=fmt_duration(ps.paid_ms, loc), amount=ps.amount_kzt, link=f"{base}/cabinet")
        if ps.time_scale and ps.time_scale > 1:
            body = t(loc, "demo_scale", k=f"{ps.time_scale:g}") + "\n\n" + body
        msg["Subject"] = _header(_mark(loc, ps.synthetic, t(loc, "mail.parking.subject", plate=plate, amount=ps.amount_kzt)))
        msg.set_content(_mark_body(loc, ps.synthetic, body))
        # P3: кадры въезда и выезда
        evs = [e for e, _ in for_visit(db, ps.id, kind="frame")]
        boundaries = []
        for at in (ps.entry_at, ps.exit_at):
            matches = [e for e in evs if at is not None and e.captured_at is not None
                       and e.camera_id == ps.camera_id and abs((e.captured_at-at).total_seconds()) <= .001]
            if not matches:
                raise ValueError("parking_boundary_evidence_missing")
            boundaries.append(matches[0])
        if boundaries[0].id == boundaries[1].id:
            raise ValueError("parking_boundary_evidence_not_distinct")
        _attach(msg, boundaries)
    else:
        raise ValueError(d.object_type)
    return msg


def _backoff(attempts: int) -> timedelta:
    return timedelta(seconds=min(30 * 2 ** max(0, attempts - 1), 1800))


LEASE = timedelta(minutes=2)  # больше таймаута SMTP (20 с) с запасом
_OWNER = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"


def _claim(db: Session, delivery_id: int, now) -> bool:
    """Атомарный захват задания одним UPDATE: из нескольких процессов отправляет только победивший.
    Аренда истекает сама, если процесс упал во время отправки (тогда возможен повтор с тем же Message-ID)."""
    res = db.execute(
        update(Delivery)
        .where(Delivery.id == delivery_id, Delivery.status != "sent",
               or_(Delivery.lease_until.is_(None), Delivery.lease_until < now))
        .values(lease_owner=_OWNER, lease_until=now + LEASE)
    )
    db.commit()
    return res.rowcount == 1


def _demo_object(db: Session, d: Delivery) -> bool:
    from .demo import demo_cameras
    cams = demo_cameras()
    model = {"yellow_violation": YellowViolation, "parking_session": ParkingSession}.get(d.object_type)
    obj = db.get(model, int(d.object_id) if model is YellowViolation else d.object_id) if model else None
    # камеры *-demo — демонстрационные всегда: блок не снимается, даже если файл сценариев недоступен
    return obj is not None and (obj.camera_id in cams or obj.camera_id.endswith("-demo"))


def blocked_reason(db: Session, d: Delivery) -> str | None:
    """Recheck authority and event scope at send time, including a manual retry."""
    s = get_settings()
    recipient = db.get(Recipient, d.recipient_id)
    if (not recipient or not recipient.is_active or recipient.module != d.module
            or recipient.channel != d.channel or recipient.address.strip().lower() != d.address.strip().lower()):
        return "recipient_changed_or_disabled"
    if not s.recipient_allowed(d.address):
        return "recipient_not_allowed"
    event = db.get(IngestedEvent, d.event_id)
    if s.delivery_not_before and (not event or event.observed_at < s.delivery_not_before):
        return "event_before_delivery_window"
    cameras = {c.strip() for c in s.delivery_camera_ids.split(',') if c.strip()}
    if cameras and (not event or event.camera_id not in cameras):
        return "camera_outside_delivery_window"
    return None


def process_due(db: Session, limit: int = 20, *, delivery_ids: list[int] | None = None) -> int:
    """Отправить задания, срок которых наступил. Возвращает число обработанных этим процессом."""
    s = get_settings()
    now = utcnow()
    due_ids = [
        i for (i,) in db.query(Delivery.id)
        .filter(
            Delivery.next_attempt_at <= now,
            Delivery.id.in_(delivery_ids) if delivery_ids is not None else True,
            or_(Delivery.lease_until.is_(None), Delivery.lease_until < now),
            or_(Delivery.status == "pending",
                (Delivery.status == "failed") & (Delivery.attempts < s.delivery_max_attempts)),
        )
        .order_by(Delivery.id)
        .limit(limit)
        .all()
    ]
    done = 0
    for delivery_id in due_ids:
        if not _claim(db, delivery_id, now):
            continue  # задание захватил другой процесс
        d = db.get(Delivery, delivery_id)
        db.refresh(d)
        if d.status == "sent":
            continue
        done += 1
        d.attempts += 1
        d.lease_owner = d.lease_until = None
        if d.synthetic and not s.deliver_synthetic:
            d.status, d.last_error = "failed", "test_data_not_sent"
            d.attempts = s.delivery_max_attempts
            db.commit()
            continue
        if _demo_object(db, d):
            # Демонстрационный прогон (панель M19): во внешний канал не уходит никогда, в т. ч. после «повторить»
            d.status, d.last_error = "failed", "demo_not_sent"
            d.attempts = s.delivery_max_attempts
            db.commit()
            continue
        reason = blocked_reason(db, d)
        if reason:
            d.status, d.last_error, d.attempts = "failed", reason, s.delivery_max_attempts
            db.commit()
            continue
        transport = _transport
        if transport is None:
            if not s.smtp_configured:
                d.status, d.last_error = "failed", "smtp_not_configured"
                d.next_attempt_at = now + _backoff(d.attempts)
                db.commit()
                continue
            transport = smtp_transport
        if not s.recipient_allowed(d.address):
            # Адрес вне разрешённого списка: письмо не отправляется, повторов нет
            d.status, d.last_error, d.attempts = "failed", "recipient_not_allowed", s.delivery_max_attempts
            db.commit()
            continue
        try:
            msg = build_message(db, d)
            transport(msg)
        except Exception as e:  # noqa: BLE001 — любой отказ транспорта фиксируется в статусе
            d.status = "failed"
            d.last_error = f"{type(e).__name__}: {e}"[:255]
            d.next_attempt_at = utcnow() + _backoff(d.attempts)
            log.warning("delivery %s failed: %s", d.id, d.last_error)
        else:
            d.status, d.sent_at, d.last_error = "sent", utcnow(), None
        db.commit()
    return done


async def runner(stop: asyncio.Event) -> None:
    interval = get_settings().delivery_poll_s
    while not stop.is_set():
        try:
            await asyncio.to_thread(_tick)
        except Exception:  # noqa: BLE001
            log.exception("delivery runner tick failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
        except asyncio.TimeoutError:
            pass


def _tick() -> None:
    db = SessionLocal()
    try:
        process_due(db)
    finally:
        db.close()
