"""/internal/v1 — только для cv-worker (заголовок X-Worker-Token). Через Caddy наружу не проксируется."""
from __future__ import annotations

import hashlib
import hmac
import json

from fastapi import APIRouter, Depends, Header, Response
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..errors import ApiError
from ..models import Camera, IngestedEvent, Zone
from ..schemas_internal import EventBatch, ObservationBatch, WorkerHealth
from ..services import ingest, settings_store

router = APIRouter(prefix="/internal/v1", tags=["internal"])


def worker_auth(x_worker_token: str | None = Header(None)) -> None:
    expected = get_settings().worker_token
    if not expected:
        raise ApiError(503, "internal_disabled")
    if not x_worker_token or not hmac.compare_digest(x_worker_token, expected):
        raise ApiError(401, "unauthorized")


def build_config(db: Session, cam: Camera) -> dict:
    zones = (
        db.query(Zone)
        .filter(Zone.camera_id == cam.id, Zone.is_active.is_(True), Zone.deleted_at.is_(None))
        .order_by(Zone.id)
        .all()
    )
    s = settings_store.get(db, cam.module)
    # M16: наибольшая эпоха воркера, уже принятая API для этой камеры. После восстановления копии в новый каталог
    # локальный счётчик воркера начинается заново; воркер продолжает выше этого значения, и идентификаторы
    # визитов не совпадают с прежними.
    floor = db.query(func.max(func.json_extract(IngestedEvent.envelope, "$.camera_epoch"))).filter(
        IngestedEvent.camera_id == cam.id).scalar()
    return {
        "schema": "ulytau.config.v1",
        "camera": {"id": cam.id, "module": cam.module, "is_active": cam.is_active, "epoch_floor": int(floor or 0)},
        "zones": [
            {
                "zone_id": z.id,
                "version": z.version,
                "name": z.name,
                "kind": z.kind,
                "points": z.points,
                "line_width": z.line_width,
                "line_side": z.line_side,
                "polygon": z.polygon,
            }
            for z in zones
        ],
        "settings": {"version": s.version, **s.value},
    }


@router.get("/cameras/{camera_id}/config", dependencies=[Depends(worker_auth)])
def camera_config(
    camera_id: str,
    response: Response,
    if_none_match: str | None = Header(None, alias="If-None-Match"),
    db: Session = Depends(get_db),
):
    cam = db.get(Camera, camera_id)
    if cam is None:
        raise ApiError(404, "camera_not_found")
    cfg = build_config(db, cam)
    etag = '"' + hashlib.sha256(json.dumps(cfg, sort_keys=True).encode()).hexdigest()[:32] + '"'
    if if_none_match == etag:
        return Response(status_code=304, headers={"ETag": etag})
    response.headers["ETag"] = etag
    return cfg


@router.post("/events", dependencies=[Depends(worker_auth)])
def post_events(batch: EventBatch, db: Session = Depends(get_db)):
    return {"results": [ingest.ingest_event(db, raw).model_dump() for raw in batch.events]}


@router.post("/recognitions", dependencies=[Depends(worker_auth)])
def post_recognitions(batch: ObservationBatch, db: Session = Depends(get_db)):
    return {"results": [ingest.ingest_observation(db, o).model_dump() for o in batch.observations]}


@router.post("/health", dependencies=[Depends(worker_auth)])
def post_health(h: WorkerHealth, db: Session = Depends(get_db)):
    if not ingest.record_health(db, h):
        raise ApiError(404, "camera_not_found")
    return {"ok": True}
