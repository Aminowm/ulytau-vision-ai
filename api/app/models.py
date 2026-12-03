"""ORM-модели. Время хранится в UTC; отображение — Asia/Almaty на клиенте и в выгрузках.

Поле `synthetic` у объектов, созданных через ingest, = True только для явно обозначенных
тестовых данных (CLI `seed-test-data`). UI помечает такие записи «ТЕСТ», их нельзя выдавать
за результат ИИ.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


class UTCDateTime(TypeDecorator):
    """Хранит naive UTC, возвращает aware UTC. Портируемо между SQLite и PostgreSQL."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime is not allowed; use UTC-aware")
        return value.astimezone(timezone.utc).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect):
        if value is None:
            return None
        return value.replace(tzinfo=timezone.utc)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ───────────────────────── Пользователи и сессии ─────────────────────────

ROLES = ("admin", "operator", "inspector", "recipient", "presenter")


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(16))
    display_name: Mapped[str] = mapped_column(String(128), default="")
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    locale: Mapped[str] = mapped_column(String(2), default="ru")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class AuthSession(Base):
    __tablename__ = "auth_sessions"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # sha256 токена cookie
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    csrf_token: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    user: Mapped[User] = relationship(lazy="joined")


# ───────────────────────── Камеры, зоны, настройки ─────────────────────────


class Camera(Base):
    __tablename__ = "cameras"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # cam-y-01
    module: Mapped[str] = mapped_column(String(8))  # yellow | parking
    name: Mapped[str] = mapped_column(String(128))
    city: Mapped[str] = mapped_column(String(64), default="", server_default="")
    address: Mapped[str] = mapped_column(String(255), default="")
    lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    lon: Mapped[float | None] = mapped_column(Float, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Последнее состояние воркера (POST /internal/v1/health)
    health: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Zone(Base):
    __tablename__ = "zones"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # zn_xxx
    camera_id: Mapped[str] = mapped_column(ForeignKey("cameras.id"))
    module: Mapped[str] = mapped_column(String(8))
    name: Mapped[str] = mapped_column(String(128))
    address: Mapped[str] = mapped_column(String(255), default="")
    kind: Mapped[str] = mapped_column(String(8))  # line | polygon
    points: Mapped[list[list[float]]] = mapped_column(JSON)  # нормированные 0..1
    line_width: Mapped[float | None] = mapped_column(Float, nullable=True)  # доля высоты кадра
    line_side: Mapped[str | None] = mapped_column(String(8), nullable=True)  # left | right | both
    frame_aspect: Mapped[float] = mapped_column(Float, default=16 / 9)  # ширина/высота кадра
    polygon: Mapped[list[list[float]]] = mapped_column(JSON)  # итоговый полигон
    version: Mapped[int] = mapped_column(Integer, default=1)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class ZoneVersion(Base):
    """История версий: старые визиты и карточки сохраняют прежнее место (TEST_PLAN Y1)."""

    __tablename__ = "zone_versions"
    zone_id: Mapped[str] = mapped_column(ForeignKey("zones.id"), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)


class SettingsRecord(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(32), primary_key=True)  # yellow | parking
    value: Mapped[dict[str, Any]] = mapped_column(JSON)
    version: Mapped[int] = mapped_column(Integer, default=1)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)


class SettingsVersion(Base):
    __tablename__ = "settings_versions"
    key: Mapped[str] = mapped_column(String(32), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)


class Recipient(Base):
    """Получатель оповещений Y или записей P. user_id связывает с личным кабинетом."""

    __tablename__ = "recipients"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    module: Mapped[str] = mapped_column(String(8))  # yellow | parking
    channel: Mapped[str] = mapped_column(String(16))  # email | telegram (P1)
    address: Mapped[str] = mapped_column(String(255))
    locale: Mapped[str] = mapped_column(String(2), default="ru")
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


# ───────────────────────── Приём событий ─────────────────────────


class IngestedEvent(Base):
    __tablename__ = "events"
    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    type: Mapped[str] = mapped_column(String(32))
    camera_id: Mapped[str] = mapped_column(String(64))
    visit_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    observed_at: Mapped[datetime] = mapped_column(UTCDateTime)
    received_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    status: Mapped[str] = mapped_column(String(16))  # accepted | rejected
    reason: Mapped[str | None] = mapped_column(String(128), nullable=True)
    envelope: Mapped[dict[str, Any]] = mapped_column(JSON)
    synthetic: Mapped[bool] = mapped_column(Boolean, default=False)


class Evidence(Base):
    __tablename__ = "evidence"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))  # frame | plate_crop
    path: Mapped[str] = mapped_column(String(512))  # относительно data/evidence
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    captured_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    camera_id: Mapped[str] = mapped_column(String(64))
    module: Mapped[str] = mapped_column(String(8))
    visit_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    event_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    event_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    recognition_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # ok | missing | hash_mismatch — неполнота доказательств видна в UI
    integrity: Mapped[str] = mapped_column(String(16), default="ok")
    synthetic: Mapped[bool] = mapped_column(Boolean, default=False)


class EvidenceLink(Base):
    """Один кадр может подтверждать несколько событий: cv-worker переиспользует evidence_id
    (распознавание, вход, обнаружение — один и тот же кадр). Связь многие-ко-многим."""

    __tablename__ = "evidence_links"
    __table_args__ = (UniqueConstraint("evidence_id", "ref_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    evidence_id: Mapped[str] = mapped_column(ForeignKey("evidence.id"), index=True)
    ref_id: Mapped[str] = mapped_column(String(64))  # event_id или observation_id
    event_type: Mapped[str] = mapped_column(String(32))  # тип события или "recognition"
    visit_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    module: Mapped[str] = mapped_column(String(8))


class Recognition(Base):
    """C1: каждое распознавание — номер, кадр, дата/время, камера; «не распознан» тоже."""

    __tablename__ = "recognitions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    observation_id: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    camera_id: Mapped[str] = mapped_column(String(64), index=True)
    module: Mapped[str] = mapped_column(String(8))
    observed_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    track_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    visit_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    plate_status: Mapped[str] = mapped_column(String(16))  # read | unreadable | pending
    plate_text: Mapped[str | None] = mapped_column(String(32), nullable=True)
    plate_norm: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    plate_raw: Mapped[str | None] = mapped_column(String(64), nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    frame_evidence_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    crop_evidence_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    synthetic: Mapped[bool] = mapped_column(Boolean, default=False)


# ───────────────────────── Yellow Line Guard ─────────────────────────


class PlateMixin:
    plate_status: Mapped[str] = mapped_column(String(16), default="pending")
    plate_text: Mapped[str | None] = mapped_column(String(32), nullable=True)
    plate_norm: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    plate_raw: Mapped[str | None] = mapped_column(String(64), nullable=True)
    plate_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    plate_votes: Mapped[int | None] = mapped_column(Integer, nullable=True)


class YellowVisit(PlateMixin, Base):
    """Y2: каждый визит в зону, включая проезды."""

    __tablename__ = "yellow_visits"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # visit_id из воркера
    camera_id: Mapped[str] = mapped_column(ForeignKey("cameras.id"), index=True)
    zone_id: Mapped[str] = mapped_column(String(32), index=True)
    zone_version: Mapped[int] = mapped_column(Integer)
    settings_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    track_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    entered_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True, index=True)
    left_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # in_zone | passed | detected | resolved | fixed
    status: Mapped[str] = mapped_column(String(16), default="in_zone")
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False)
    review_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    source_kind: Mapped[str] = mapped_column(String(8), default="live")
    synthetic: Mapped[bool] = mapped_column(Boolean, default=False)


class YellowViolation(PlateMixin, Base):
    """Журнал нарушений (обнаружено / устранено / зафиксировано); карточка — для fixed."""

    __tablename__ = "yellow_violations"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    visit_id: Mapped[str] = mapped_column(String(64), unique=True)
    camera_id: Mapped[str] = mapped_column(ForeignKey("cameras.id"), index=True)
    zone_id: Mapped[str] = mapped_column(String(32))
    zone_version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), index=True)  # detected | resolved | fixed
    still_since: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    threshold_s: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fix_window_s: Mapped[int | None] = mapped_column(Integer, nullable=True)
    detected_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    resolved_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    fixed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    detected_event_id: Mapped[str] = mapped_column(String(64))
    final_event_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Y4: ≥2 кадра с читаемым номером. False → «доказательства неполные».
    evidence_complete: Mapped[bool] = mapped_column(Boolean, default=False)
    review_status: Mapped[str | None] = mapped_column(String(16), nullable=True)  # P1
    review_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    synthetic: Mapped[bool] = mapped_column(Boolean, default=False)


# ───────────────────────── Smart Parking ─────────────────────────


class ParkingSession(PlateMixin, Base):
    __tablename__ = "parking_sessions"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # visit_id
    camera_id: Mapped[str] = mapped_column(ForeignKey("cameras.id"), index=True)
    zone_id: Mapped[str] = mapped_column(String(32))
    zone_version: Mapped[int] = mapped_column(Integer)
    track_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    entry_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True, index=True)
    exit_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    real_duration_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    paid_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    amount_kzt: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tariff_free_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    tariff_rate_kzt: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tariff_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    time_scale: Mapped[float] = mapped_column(Float, default=1.0)
    status: Mapped[str] = mapped_column(String(16), default="open")  # open | closed
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False)
    review_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    closed_event_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_kind: Mapped[str] = mapped_column(String(8), default="live")
    synthetic: Mapped[bool] = mapped_column(Boolean, default=False)


class CabinetRecord(Base):
    """P3: запись в личном кабинете получателя."""

    __tablename__ = "cabinet_records"
    __table_args__ = (UniqueConstraint("session_id", "user_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[str] = mapped_column(ForeignKey("parking_sessions.id"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


# ───────────────────────── Доставка, лента, аудит ─────────────────────────


class Delivery(Base):
    __tablename__ = "deliveries"
    __table_args__ = (UniqueConstraint("event_id", "channel", "recipient_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_id: Mapped[str] = mapped_column(String(64))
    module: Mapped[str] = mapped_column(String(8))
    object_type: Mapped[str] = mapped_column(String(24))  # yellow_violation | parking_session
    object_id: Mapped[str] = mapped_column(String(64), index=True)
    channel: Mapped[str] = mapped_column(String(16))
    recipient_id: Mapped[int] = mapped_column(ForeignKey("recipients.id"))
    address: Mapped[str] = mapped_column(String(255))
    locale: Mapped[str] = mapped_column(String(2), default="ru")
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending | sent | failed
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(String(255), nullable=True)
    next_attempt_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    message_id: Mapped[str] = mapped_column(String(255))  # стабильный Message-ID
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    sent_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    synthetic: Mapped[bool] = mapped_column(Boolean, default=False)
    # Аренда задания: только захвативший процесс отправляет письмо (несколько процессов API)
    lease_owner: Mapped[str | None] = mapped_column(String(64), nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class FeedItem(Base):
    __tablename__ = "feed_items"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    observed_at: Mapped[datetime] = mapped_column(UTCDateTime)
    module: Mapped[str] = mapped_column(String(8))
    kind: Mapped[str] = mapped_column(String(32))  # yellow.detected / parking.session_closed …
    severity: Mapped[str] = mapped_column(String(8))  # info | warn | alert
    camera_id: Mapped[str] = mapped_column(String(64))
    object_type: Mapped[str] = mapped_column(String(24))
    object_id: Mapped[str] = mapped_column(String(64))
    plate_text: Mapped[str | None] = mapped_column(String(32), nullable=True)
    plate_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    synthetic: Mapped[bool] = mapped_column(Boolean, default=False)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    action: Mapped[str] = mapped_column(String(64))
    object_type: Mapped[str] = mapped_column(String(32))
    object_id: Mapped[str] = mapped_column(String(64))
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


Index("ix_violation_plate_detected", YellowViolation.plate_norm, YellowViolation.detected_at)
Index("ix_parking_exit", ParkingSession.exit_at)
