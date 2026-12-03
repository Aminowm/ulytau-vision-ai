"""Камера в браузере: ссылки (администратор) и приём кадров со страницы трансляции (по токену ссылки)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..db import get_db
from ..errors import ApiError
from ..models import AuditLog, Camera, User
from ..security import ADMIN
from ..services import browser_cam
from ..services import sources as live_sources
from .cameras import _live_camera

router = APIRouter(tags=["broadcast"])


class LinkIn(BaseModel):
    ttl_minutes: int = Field(browser_cam.DEFAULT_TTL_MIN, ge=5, le=browser_cam.MAX_TTL_MIN)


def _browser_camera(db: Session, camera_id: str) -> Camera:
    cam = _live_camera(db, camera_id)
    src = live_sources.load().get(cam.id)
    if not src or src["kind"] != "browser":
        raise ApiError(409, "source_not_browser")
    return cam


@router.post("/cameras/{camera_id}/browser-link")
def create_link(camera_id: str, body: LinkIn, db: Session = Depends(get_db), user: User = Depends(ADMIN)):
    cam = _browser_camera(db, camera_id)
    link = browser_cam.create_link(cam.id, user.username, body.ttl_minutes)
    db.add(AuditLog(user_id=user.id, action="camera.browser_link.create", object_type="camera", object_id=cam.id,
                    details={"ttl_minutes": link["ttl_minutes"]}))
    db.commit()
    from fastapi.responses import JSONResponse

    return JSONResponse(link, headers={"Cache-Control": "no-store"})


@router.delete("/cameras/{camera_id}/browser-link")
def revoke_links(camera_id: str, db: Session = Depends(get_db), user: User = Depends(ADMIN)):
    cam = _live_camera(db, camera_id)
    n = browser_cam.revoke(cam.id)
    db.add(AuditLog(user_id=user.id, action="camera.browser_link.revoke", object_type="camera", object_id=cam.id,
                    details={"revoked": n}))
    db.commit()
    return {"revoked": n}


@router.get("/cameras/{camera_id}/browser-status")
def browser_status(camera_id: str, db: Session = Depends(get_db), _u: User = Depends(ADMIN)):
    cam = _live_camera(db, camera_id)
    return {"links": browser_cam.active_links(cam.id), **browser_cam.status(cam.id)}


def _token(authorization: str | None) -> str | None:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return None


@router.get("/broadcast/session")
def session(db: Session = Depends(get_db), authorization: str | None = Header(None)):
    token = _token(authorization)
    cam_id = browser_cam.check(token)
    cam = db.get(Camera, cam_id)
    if cam is None:
        raise ApiError(401, "broadcast_token_invalid")
    return {"camera": {"id": cam.id, "name": cam.name, "module": cam.module},
            "expires_at": browser_cam.token_expires(token), "min_interval_ms": browser_cam.MIN_INTERVAL_MS,
            "max_bytes": browser_cam.MAX_BYTES, "max_side": browser_cam.MAX_SIDE,
            "analysis_running": live_sources.analysis_running(cam.id)}


@router.post("/broadcast/frame")
async def frame(request: Request, authorization: str | None = Header(None),
                content_type: str | None = Header(None), content_length: int | None = Header(None)):
    cam_id = browser_cam.check(_token(authorization))
    if (content_type or "").split(";")[0].strip().lower() != "image/jpeg":
        raise ApiError(415, "frame_not_jpeg")
    if content_length is not None and content_length > browser_cam.MAX_BYTES:
        raise ApiError(413, "frame_too_large")
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > browser_cam.MAX_BYTES:
            raise ApiError(413, "frame_too_large")
    res = browser_cam.accept_frame(cam_id, bytes(body))
    res["analysis_running"] = live_sources.analysis_running(cam_id)
    return res
