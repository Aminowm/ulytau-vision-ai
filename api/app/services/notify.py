"""Лента оператора и постановка заданий доставки (в той же транзакции, что и событие)."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from ..models import Delivery, FeedItem, Recipient


def add_feed(
    db: Session,
    *,
    module: str,
    kind: str,
    severity: str,
    camera_id: str,
    object_type: str,
    object_id: str,
    observed_at: datetime,
    plate_text: str | None,
    plate_status: str | None,
    data: dict[str, Any] | None = None,
    synthetic: bool = False,
) -> FeedItem:
    item = FeedItem(
        module=module,
        kind=kind,
        severity=severity,
        camera_id=camera_id,
        object_type=object_type,
        object_id=str(object_id),
        observed_at=observed_at,
        plate_text=plate_text,
        plate_status=plate_status,
        data=data or {},
        synthetic=synthetic,
    )
    db.add(item)
    return item


def enqueue_deliveries(
    db: Session,
    *,
    event_id: str,
    module: str,
    object_type: str,
    object_id: str,
    synthetic: bool = False,
) -> list[Delivery]:
    """Одно задание на (событие, канал, получатель) — уникальный ключ в БД исключает дубли писем."""
    recipients = (
        db.query(Recipient).filter(Recipient.module == module, Recipient.is_active.is_(True)).all()
    )
    jobs = []
    for r in recipients:
        exists = (
            db.query(Delivery)
            .filter_by(event_id=event_id, channel=r.channel, recipient_id=r.id)
            .one_or_none()
        )
        if exists:
            continue
        job = Delivery(
            event_id=event_id,
            module=module,
            object_type=object_type,
            object_id=str(object_id),
            channel=r.channel,
            recipient_id=r.id,
            address=r.address,
            locale=r.locale,
            message_id=f"<{event_id}.{r.channel}.{r.id}@ulytau-vision>",
            synthetic=synthetic,
        )
        db.add(job)
        jobs.append(job)
    return jobs
