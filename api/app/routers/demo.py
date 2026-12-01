"""Панель демонстрации (M19): admin и presenter этого стенда. Только разрешённые сценарии, без произвольных команд."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from .. import serialize
from ..config import get_settings
from ..db import get_db
from ..models import AuditLog, Camera, User
from ..security import DEMO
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
                      "note": sc["note"], **_progress(db, sc, state)})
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
