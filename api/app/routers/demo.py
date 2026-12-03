"""Панель демонстрации (M19): admin и presenter этого стенда. Только разрешённые сценарии, без произвольных команд."""
from __future__ import annotations

import os

from fastapi import APIRouter, Depends, File, Form, Header, Request, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from .. import serialize
from ..config import get_settings
from ..db import get_db
from ..models import AuditLog, Camera, User
from ..errors import ApiError
from ..security import ADMIN, DEMO
from ..services import demo, preview

router = APIRouter(tags=["demo"])


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scenario_id: str | None = Field(None, pattern=r"^[a-z0-9][a-z0-9-]{0,39}$")
    request_id: str | None = Field(None, pattern=r"^[A-Za-z0-9-]{8,64}$")


def _audit(db: Session, user: User, action: str, sid: str | None):
    db.add(AuditLog(user_id=user.id, action=action, object_type="demo", object_id=sid or "-"))
    db.commit()


def _progress(db: Session, sc: dict, state: dict) -> dict:
    cam = db.get(Camera, sc["camera"])
    out = {"camera_status": None, "fps": None, "last_seen_at": None, "position_ms": None, "duration_ms": None,
           "stream": None}
    if cam is None:
        return out
    c = serialize.camera(cam)
    h = cam.health or {}
    out.update(camera_status=c["status"], last_seen_at=c["last_seen_at"], fps=h.get("fps"))
    p = preview.read(get_settings().snapshot_dir.resolve() / "preview" / (cam.id + ".sqlite3"))
    out["stream"] = p.get("status")
    if sc["kind"] != "live":
        out["duration_ms"] = demo.duration_ms(sc["source"])
        if p.get("source") == "file" and p.get("frames") and state["scenario"] == sc["id"]:
            out["position_ms"] = max(p["frames"])
    return out


@router.get("/demo")
def demo_state(db: Session = Depends(get_db), _u: User = Depends(DEMO)):
    s = get_settings()
    state = demo.controller.state()
    items = []
    for sc in demo.scenarios().values():
        items.append({"id": sc["id"], "kind": sc["kind"], "camera": sc["camera"], "title": sc["title"],
                      "note": sc["note"], "uploaded": bool(sc.get("uploaded")), **_progress(db, sc, state)})
    return {"module": s.ui_module, "scenarios": items, "state": state,
            "mail": "blocked"}   # письма по демо-камерам не отправляются (delivery.process_due)


@router.post("/demo/start", status_code=202)
def demo_start(body: Action, db: Session = Depends(get_db), user: User = Depends(DEMO)):
    res = demo.controller.start(body.scenario_id or "", user.username, body.request_id)
    _audit(db, user, "demo.start", body.scenario_id)
    return res


@router.post("/demo/restart", status_code=202)
def demo_restart(body: Action, db: Session = Depends(get_db), user: User = Depends(DEMO)):
    sid = body.scenario_id or demo.controller.state()["scenario"] or ""
    res = demo.controller.start(sid, user.username, body.request_id, restart=True)
    _audit(db, user, "demo.restart", sid)
    return res


@router.post("/demo/stop", status_code=202)
def demo_stop(body: Action, db: Session = Depends(get_db), user: User = Depends(DEMO)):
    res = demo.controller.stop(user.username, body.request_id)
    _audit(db, user, "demo.stop", res.get("scenario"))
    return res


# ── собственные записи (резервная демонстрация) ──

def _ensure_upload_camera(db: Session, module: str) -> None:
    cid = demo.UPLOAD_CAMERA[module]
    if db.get(Camera, cid) is None:
        db.add(Camera(id=cid, module=module, name="Своя запись (резерв)", city="", is_active=True))
        db.commit()


@router.post("/demo/uploads", status_code=201)
async def upload_video(module: str = Form(..., pattern="^(yellow|parking)$"), title: str = Form("", max_length=80),
                       file: UploadFile = File(...), db: Session = Depends(get_db), user: User = Depends(ADMIN)):
    s = get_settings()
    if s.ui_module not in ("both", module):
        raise ApiError(404, "camera_not_found")
    ext = "." + (file.filename or "").rsplit(".", 1)[-1].lower() if "." in (file.filename or "") else ""
    if ext not in demo.UPLOAD_EXT:
        raise ApiError(415, "video_format_unsupported")
    demo.uploads_dir().mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = demo.uploads_dir() / f".incoming-{user.id}{ext}"
    size = 0
    try:
        with open(tmp, "wb") as f:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > demo.UPLOAD_MAX_BYTES:
                    raise ApiError(413, "video_too_large")
                f.write(chunk)
        if not demo.probe_ms(str(tmp)):
            raise ApiError(422, "video_unreadable")
        sc = demo.add_upload(module, title, tmp)
    finally:
        tmp.unlink(missing_ok=True)
    _ensure_upload_camera(db, module)
    db.add(AuditLog(user_id=user.id, action="demo.upload", object_type="demo", object_id=sc["id"],
                    details={"bytes": size}))
    db.commit()
    return {"id": sc["id"], "camera": sc["camera"], "title": sc["title"]}


@router.delete("/demo/uploads/{sid}")
def delete_video(sid: str, db: Session = Depends(get_db), user: User = Depends(ADMIN)):
    st = demo.controller.state()
    if st["scenario"] == sid and st["phase"] in ("starting", "running"):
        raise ApiError(409, "demo_busy")
    if not demo.remove_upload(sid):
        raise ApiError(404, "demo_scenario_not_found")
    _audit(db, user, "demo.upload.delete", sid)
    return {"deleted": sid}


# ── загрузка частями: прокси перед стендом (Cloudflare и т. п.) ограничивают размер одного запроса (~100 МБ) ──
PART_MAX = 32 * 1024 * 1024
PARTS_PER_USER = 2               # одновременных незавершённых загрузок на администратора
PART_TTL_S = 3600                # брошенная загрузка удаляется через час без новых частей
STORAGE_MAX_BYTES = 20 * 1024 ** 3   # все свои записи стенда вместе


def _limit_new_upload(user: User) -> None:
    import time as _t

    d = demo.uploads_dir()
    for f in d.glob(".part-*"):
        try:
            if _t.time() - f.stat().st_mtime > PART_TTL_S:
                f.unlink(missing_ok=True)
        except OSError:
            pass
    if len(list(d.glob(f".part-{user.id}-*"))) >= PARTS_PER_USER:
        raise ApiError(429, "upload_in_progress")
    used = sum(f.stat().st_size for f in d.iterdir() if f.is_file())
    if used >= STORAGE_MAX_BYTES:
        raise ApiError(507, "upload_storage_full")


def _part_path(user: User, upload_id: str):
    if not upload_id or len(upload_id) > 64 or not upload_id.replace("-", "").replace("_", "").isalnum():
        raise ApiError(422, "validation")
    return demo.uploads_dir() / f".part-{user.id}-{upload_id}"


@router.post("/demo/uploads/parts")
async def upload_part(request: Request, x_upload_id: str = Header(...), x_offset: int = Header(..., ge=0),
                      user: User = Depends(ADMIN)):
    demo.uploads_dir().mkdir(mode=0o700, parents=True, exist_ok=True)
    path = _part_path(user, x_upload_id)
    size = path.stat().st_size if path.exists() else 0
    if size == 0:
        _limit_new_upload(user)
    if x_offset != size:                       # повтор или пропуск части: клиент продолжает с размера на сервере
        return {"size": size, "accepted": False}
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > PART_MAX:
            raise ApiError(413, "video_too_large")
    used = sum(f.stat().st_size for f in demo.uploads_dir().iterdir() if f.is_file())
    if size + len(body) > demo.UPLOAD_MAX_BYTES or used + len(body) > STORAGE_MAX_BYTES:
        path.unlink(missing_ok=True)
        raise ApiError(413, "video_too_large")
    with open(path, "ab") as f:
        f.write(body)
    os.chmod(path, 0o600)
    return {"size": size + len(body), "accepted": True}


class Complete(BaseModel):
    model_config = ConfigDict(extra="forbid")
    upload_id: str = Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    module: str = Field(pattern="^(yellow|parking)$")
    title: str = Field("", max_length=80)
    filename: str = Field(min_length=1, max_length=255)


@router.post("/demo/uploads/complete", status_code=201)
def upload_complete(body: Complete, db: Session = Depends(get_db), user: User = Depends(ADMIN)):
    if get_settings().ui_module not in ("both", body.module):
        raise ApiError(404, "camera_not_found")
    part = _part_path(user, body.upload_id)
    if not part.exists():
        raise ApiError(404, "upload_not_found")
    ext = "." + body.filename.rsplit(".", 1)[-1].lower() if "." in body.filename else ""
    try:
        if ext not in demo.UPLOAD_EXT:
            raise ApiError(415, "video_format_unsupported")
        tmp = part.with_name(f".incoming-{user.id}{ext}")
        os.replace(part, tmp)
        part = tmp
        if not demo.probe_ms(str(tmp)):
            raise ApiError(422, "video_unreadable")
        size = tmp.stat().st_size
        sc = demo.add_upload(body.module, body.title, tmp)
    finally:
        part.unlink(missing_ok=True)
    _ensure_upload_camera(db, body.module)
    db.add(AuditLog(user_id=user.id, action="demo.upload", object_type="demo", object_id=sc["id"], details={"bytes": size}))
    db.commit()
    return {"id": sc["id"], "camera": sc["camera"], "title": sc["title"]}
