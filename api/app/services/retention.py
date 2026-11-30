"""Политика хранения кадров (персональные данные: ГРНЗ, внешний вид ТС и людей в кадре).

Удаляется только файл JPEG; строка Evidence остаётся с integrity="purged", поэтому журналы, суммы
и таймлайны не меняются, а в карточке видно, что кадр удалён по сроку хранения.
Не удаляются кадры зафиксированных нарушений, по которым сотрудник ещё не принял решение (Y4).
"""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import SessionLocal
from ..models import Evidence, EvidenceLink, YellowViolation, utcnow
from . import preview
from .ingest import Reject, safe_evidence_path

log = logging.getLogger("ulytau.retention")


def protected_visits(db: Session) -> set[str]:
    rows = db.query(YellowViolation.visit_id).filter(
        YellowViolation.status == "fixed", YellowViolation.review_status.is_(None))
    return {v for (v,) in rows}


def purge(db: Session, days: int, *, dry_run: bool = False) -> dict[str, int]:
    if days <= 0:
        raise ValueError("days must be positive")
    cutoff = utcnow() - timedelta(days=days)
    keep = protected_visits(db)
    result = {"purged": 0, "kept_pending_review": 0, "files_missing": 0}
    candidates = db.query(Evidence).filter(
        Evidence.captured_at.isnot(None), Evidence.captured_at < cutoff,
        Evidence.integrity.in_(["ok", "hash_mismatch", "missing"])).all()
    for ev in candidates:
        visits = {v for (v,) in db.query(EvidenceLink.visit_id).filter(EvidenceLink.evidence_id == ev.id)}
        if visits & keep:
            result["kept_pending_review"] += 1
            continue
        if dry_run:
            result["purged"] += 1
            continue
        try:
            path = safe_evidence_path(ev.path)
            if path.is_file():
                path.unlink()
            else:
                result["files_missing"] += 1
        except (Reject, OSError) as e:
            log.warning("retention: cannot delete %s: %s", ev.id, type(e).__name__)
            continue
        ev.integrity = "purged"
        result["purged"] += 1
    preview_count = preview.purge(get_settings().snapshot_dir.resolve()/"preview", cutoff.timestamp(), dry_run)
    if preview_count:
        result["preview_frames"] = preview_count
    if not dry_run:
        db.commit()
    return result


async def runner(stop: asyncio.Event, interval_s: float = 6 * 3600) -> None:
    days = get_settings().evidence_retention_days
    while not stop.is_set():
        def tick():
            db = SessionLocal()
            try:
                log.info("retention: %s", purge(db, days))
            finally:
                db.close()
        try:
            await asyncio.to_thread(tick)
        except Exception:  # noqa: BLE001
            log.exception("retention tick failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval_s)
        except asyncio.TimeoutError:
            pass
