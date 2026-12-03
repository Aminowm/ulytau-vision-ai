"""Доказательства (кадры с проверкой роли и объекта), лента + SSE, доставки, распознавания (C1)."""
from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy.orm import Session

from .. import serialize
from ..config import get_settings
from ..db import SessionLocal, get_db
from ..errors import ApiError
from ..models import AuthSession, CabinetRecord, Delivery, Evidence, FeedItem, User, utcnow
from ..security import ANY_USER, STAFF, VIEW_YELLOW, current_session, require_roles

RETRY = require_roles("admin", "operator")  # ведущий показа (presenter) письма не переотправляет
from ..services import queries
from ..services.evidence import visits_of
from ..services.ingest import Reject, safe_evidence_path

router = APIRouter(tags=["misc"])


# ───────────────────────── Evidence ─────────────────────────


def can_view_evidence(db: Session, user: User, ev: Evidence) -> bool:
    if user.role in ("admin", "operator", "presenter"):  # presenter (M19): просмотр как у оператора своего стенда
        return True
    if user.role == "inspector":
        return ev.module == "yellow"
    if user.role == "recipient":
        if ev.module != "parking":
            return False
        visits = {v for v, _ in visits_of(db, ev.id) if v}
        return bool(visits) and db.query(CabinetRecord).filter(
            CabinetRecord.user_id == user.id, CabinetRecord.session_id.in_(visits)).first() is not None
    return False


@router.get("/evidence/{evidence_id}")
def get_evidence(evidence_id: str, db: Session = Depends(get_db), user: User = Depends(ANY_USER)):
    ev = db.get(Evidence, evidence_id)
    if ev is None:
        raise ApiError(404, "not_found")
    if not can_view_evidence(db, user, ev):
        raise ApiError(403, "forbidden")
    if ev.integrity == "purged":
        raise ApiError(410, "evidence_purged")
    try:
        path = safe_evidence_path(ev.path)
    except Reject as e:
        raise ApiError(404, "not_found") from e
    if not path.is_file():
        raise ApiError(404, "evidence_missing")
    return FileResponse(path, media_type="image/jpeg",
                        headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"})


# ───────────────────────── Feed ─────────────────────────


def _feed_query(db: Session, user: User, module: str | None):
    q = db.query(FeedItem)
    if user.role == "inspector":
        q = q.filter(FeedItem.module == "yellow", FeedItem.kind == "yellow.fixed")
    elif module:
        q = q.filter(FeedItem.module == module)
    return q


@router.get("/feed")
def feed(module: str | None = None, before: int | None = None, limit: int = 50,
         db: Session = Depends(get_db), user: User = Depends(VIEW_YELLOW)):
    q = _feed_query(db, user, module)
    if before:
        q = q.filter(FeedItem.id < before)
    rows = q.order_by(FeedItem.id.desc()).limit(max(1, min(limit, 200))).all()
    return {"items": [serialize.feed(f) for f in rows],
            "next_cursor": rows[-1].id if len(rows) == max(1, min(limit, 200)) else None}


@router.get("/feed/stream")
async def feed_stream(request: Request, module: str | None = None,
                      last_event_id: int | None = Query(None, alias="after")):
    """SSE. Сессия проверяется при подключении; затем опрос БД раз в секунду."""
    db = SessionLocal()
    try:
        sess = current_session(request, db)
        user = sess.user
        if user.role not in ("admin", "operator", "presenter", "inspector"):  # как GET /feed (VIEW_YELLOW)
            raise ApiError(403, "forbidden")
        hdr = request.headers.get("Last-Event-ID")
        cursor = int(hdr) if hdr and hdr.isdigit() else last_event_id
        if cursor is None:
            last = _feed_query(db, user, module).order_by(FeedItem.id.desc()).first()
            cursor = last.id if last else 0
        sess_id, role = sess.id, user.role
    finally:
        db.close()

    def still_valid() -> bool:
        """Выход, смена пароля/роли, отключение или истечение — поток закрывается (≤ 1 с)."""
        s = SessionLocal()
        try:
            cur = s.get(AuthSession, sess_id)
            return (cur is not None and cur.expires_at > utcnow() and cur.user.is_active
                    and cur.user.role == role)
        finally:
            s.close()

    async def gen():
        nonlocal cursor
        yield "retry: 3000\n\n"
        idle = 0
        while True:
            if await request.is_disconnected() or not await asyncio.to_thread(still_valid):
                break
            s = SessionLocal()
            try:
                rows = (_feed_query(s, user, module).filter(FeedItem.id > cursor)
                        .order_by(FeedItem.id).limit(100).all())
                payload = [serialize.feed(f) for f in rows]
            finally:
                s.close()
            for item in payload:
                cursor = item["id"]
                yield f"id: {item['id']}\nevent: feed\ndata: {json.dumps(item, ensure_ascii=False)}\n\n"
            idle = 0 if payload else idle + 1
            if idle >= 15:
                idle = 0
                yield ": keepalive\n\n"
            await asyncio.sleep(1.0)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ───────────────────────── Deliveries ─────────────────────────


@router.get("/deliveries")
def list_deliveries(status: str | None = None, event: str | None = None, object_type: str | None = None,
                    object_id: str | None = None, limit: int = 100,
                    db: Session = Depends(get_db), user: User = Depends(STAFF)):
    q = db.query(Delivery)
    if status:
        q = q.filter(Delivery.status == status)
    if event:
        q = q.filter(Delivery.event_id == event)
    if object_type:
        q = q.filter(Delivery.object_type == object_type)
    if object_id:
        q = q.filter(Delivery.object_id == object_id)
    rows = q.order_by(Delivery.id.desc()).limit(max(1, min(limit, 500))).all()
    return {"items": [serialize.delivery(d, reveal=user.role == "admin") for d in rows],
            "smtp_configured": get_settings().smtp_configured}


@router.post("/deliveries/{did}/retry")
def retry_delivery(did: int, db: Session = Depends(get_db), user: User = Depends(RETRY)):
    d = db.get(Delivery, did)
    if d is None:
        raise ApiError(404, "not_found")
    if d.status == "sent":
        raise ApiError(409, "already_sent")
    d.status = "pending"
    d.next_attempt_at = utcnow()
    d.last_error = None
    db.commit()
    return serialize.delivery(d, reveal=user.role == "admin")


# ───────────────────────── Recognitions (C1) ─────────────────────────


@router.get("/recognitions")
def list_recognitions(plate: str | None = None, from_: str | None = Query(None, alias="from"),
                      to: str | None = None, camera: str | None = None, status: str | None = None,
                      cursor: str | None = None, limit: int = 50,
                      db: Session = Depends(get_db), _u: User = Depends(STAFF)):
    items, nxt, total = queries.page(
        queries.recognitions(db, plate=plate, from_=from_, to=to, camera=camera, status=status), cursor, limit)
    return {"items": [serialize.recognition(r) for r in items], "next_cursor": nxt, "total": total}


@router.get("/healthz", include_in_schema=False)
def healthz():
    return {"status": "ok"}
