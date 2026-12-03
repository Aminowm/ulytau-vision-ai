"""Камеры, снимок кадра для редактора, зоны с версиями (Y1, P1)."""
from __future__ import annotations

import io
import secrets
from typing import Literal

from fastapi import APIRouter, Depends, File, Header, UploadFile
from fastapi.responses import FileResponse
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func
from sqlalchemy.orm import Session

from .. import geometry, serialize
from ..config import get_settings
from ..db import get_db
from ..errors import ApiError
from ..models import AuditLog, Camera, User, Zone, ZoneVersion, utcnow
from ..security import ADMIN, STAFF
from ..services import preview

router = APIRouter(tags=["cameras"])


# ───────────────────────── Камеры ─────────────────────────


class CameraIn(BaseModel):
    id: str = Field(min_length=3, max_length=64, pattern=r"^[a-z0-9][a-z0-9\-_]*$")
    module: Literal["yellow", "parking"]
    name: str = Field(min_length=1, max_length=128, pattern=r"^[^\x00-\x1f\x7f]*$")
    city: str = Field("", max_length=64, pattern=r"^[^\x00-\x1f\x7f]*$")
    address: str = Field("", max_length=255, pattern=r"^[^\x00-\x1f\x7f]*$")
    lat: float | None = Field(None, ge=-90, le=90)
    lon: float | None = Field(None, ge=-180, le=180)


class CameraPatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=128, pattern=r"^[^\x00-\x1f\x7f]*$")
    city: str | None = Field(None, max_length=64, pattern=r"^[^\x00-\x1f\x7f]*$")
    address: str | None = Field(None, max_length=255, pattern=r"^[^\x00-\x1f\x7f]*$")
    lat: float | None = Field(None, ge=-90, le=90)
    lon: float | None = Field(None, ge=-180, le=180)
    is_active: bool | None = None


def _camera(db: Session, camera_id: str) -> Camera:
    cam = db.get(Camera, camera_id)
    if cam is None:
        raise ApiError(404, "camera_not_found")
    return cam


def _zone_counts(db: Session) -> dict[str, int]:
    rows = db.query(Zone.camera_id, func.count()).filter(Zone.is_active.is_(True)).group_by(Zone.camera_id)
    return dict(rows.all())


@router.get("/cameras")
def list_cameras(module: str | None = None, db: Session = Depends(get_db), _u: User = Depends(STAFF)):
    q = db.query(Camera).order_by(Camera.module, Camera.id)
    if module:
        q = q.filter(Camera.module == module)
    counts = _zone_counts(db)
    return {"items": [serialize.camera(c, counts.get(c.id, 0)) for c in q]}


@router.post("/cameras", status_code=201)
def create_camera(body: CameraIn, db: Session = Depends(get_db), user: User = Depends(ADMIN)):
    if db.get(Camera, body.id):
        raise ApiError(409, "camera_exists")
    cam = Camera(**body.model_dump())
    db.add(cam)
    db.add(AuditLog(user_id=user.id, action="camera.create", object_type="camera", object_id=cam.id))
    db.commit()
    return serialize.camera(cam, 0)


@router.get("/cameras/{camera_id}")
def get_camera(camera_id: str, db: Session = Depends(get_db), _u: User = Depends(STAFF)):
    cam = _camera(db, camera_id)
    return serialize.camera(cam, _zone_counts(db).get(cam.id, 0))


@router.patch("/cameras/{camera_id}")
def patch_camera(camera_id: str, body: CameraPatch, db: Session = Depends(get_db), user: User = Depends(ADMIN)):
    cam = _camera(db, camera_id)
    changes = body.model_dump(exclude_unset=True)
    for k, v in changes.items():
        setattr(cam, k, v)
    db.add(AuditLog(user_id=user.id, action="camera.update", object_type="camera", object_id=cam.id,
                    details=changes))
    db.commit()
    return serialize.camera(cam, _zone_counts(db).get(cam.id, 0))


@router.get("/cameras/{camera_id}/health")
def camera_health(camera_id: str, db: Session = Depends(get_db), _u: User = Depends(STAFF)):
    cam = _camera(db, camera_id)
    data = serialize.camera(cam)
    return {"status": data["status"], "last_seen_at": data["last_seen_at"], "health": cam.health}


def _snapshot_path(camera_id: str):
    return get_settings().snapshot_dir / f"{camera_id}.jpg"


def _preview_path(db, camera_id):
    cam = _camera(db, camera_id)
    settings = get_settings()
    if not cam.is_active or settings.ui_module not in ("both", cam.module):
        raise ApiError(404, "camera_not_found")
    return settings.snapshot_dir.resolve() / "preview" / (cam.id + ".sqlite3")


@router.get("/cameras/{camera_id}/preview")
def preview_index(camera_id: str, db: Session = Depends(get_db), _u: User = Depends(STAFF)):
    data = preview.read(_preview_path(db, camera_id))
    if isinstance(data, dict):
        data["origin"] = _origin(camera_id, data.get("source"))
    return data


def _origin(camera_id: str, source: str | None) -> str | None:
    """Происхождение кадров для явной метки в интерфейсе: live — прямой эфир, recorded — запись,
    synthetic — синтетический сценарий панели показа (воркер такой флаг в превью не пишет)."""
    if source == "live":
        return "live"
    if source != "file":
        return None
    from ..services import demo as demo_svc

    st = demo_svc.controller.state()
    sc = demo_svc.scenarios().get(st.get("scenario") or "")
    if sc and sc["camera"] == camera_id and sc["kind"] == "synthetic":
        return "synthetic"
    return "recorded"


@router.get("/cameras/{camera_id}/preview/{run}/{ms}")
def preview_frame(camera_id: str, run: str, ms: int, db: Session = Depends(get_db), _u: User = Depends(STAFF)):
    return preview.read(_preview_path(db, camera_id), run, ms)


@router.get("/cameras/{camera_id}/snapshot")
def get_snapshot(camera_id: str, db: Session = Depends(get_db), _u: User = Depends(STAFF)):
    _camera(db, camera_id)
    p = _snapshot_path(camera_id)
    if not p.is_file():
        raise ApiError(404, "snapshot_not_found")
    return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "private, no-store"})


@router.post("/cameras/{camera_id}/snapshot")
async def upload_snapshot(
    camera_id: str, file: UploadFile = File(...), db: Session = Depends(get_db), user: User = Depends(ADMIN)
):
    """Опорный кадр для разметки зон, пока воркер не пишет снимок сам (см. HANDOFF)."""
    _camera(db, camera_id)
    raw = await file.read(15 * 1024 * 1024 + 1)
    if len(raw) > 15 * 1024 * 1024:
        raise ApiError(413, "file_too_large")
    try:
        img = Image.open(io.BytesIO(raw))
        img = img.convert("RGB")  # перекодирование убирает метаданные
    except (UnidentifiedImageError, OSError) as e:
        raise ApiError(422, "bad_image") from e
    p = _snapshot_path(camera_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    img.save(tmp, "JPEG", quality=90)
    tmp.replace(p)
    db.add(AuditLog(user_id=user.id, action="camera.snapshot", object_type="camera", object_id=camera_id))
    db.commit()
    return {"ok": True, "width": img.width, "height": img.height}


# ───────────────────────── Зоны ─────────────────────────

Pt = tuple[float, float]


NO_CTRL = r"^[^\x00-\x1f\x7f]*$"


class ZoneIn(BaseModel):
    name: str = Field(min_length=1, max_length=128, pattern=NO_CTRL)
    address: str = Field("", max_length=255, pattern=NO_CTRL)
    kind: Literal["line", "polygon"]
    points: list[Pt] = Field(min_length=2, max_length=64)
    line_width: float | None = Field(None, gt=0, le=0.5)
    line_side: Literal["left", "right", "both"] | None = None
    frame_aspect: float = Field(16 / 9, gt=0.2, le=5)
    is_active: bool = True

    @field_validator("points")
    @classmethod
    def _unit(cls, v: list[Pt]) -> list[Pt]:
        for x, y in v:
            if not (0 <= x <= 1 and 0 <= y <= 1):
                raise ValueError("points_out_of_frame")
        return v


def _build_polygon(body: ZoneIn, module: str) -> list[Pt]:
    try:
        if body.kind == "line":
            if module != "yellow":
                raise ValueError("parking_zone_must_be_polygon")
            if body.line_width is None or body.line_side is None:
                raise ValueError("line_needs_width_and_side")
            poly = geometry.line_to_polygon(list(body.points), body.line_width, body.line_side, body.frame_aspect)
        else:
            poly = list(body.points)
        geometry.validate_polygon(poly)
    except ValueError as e:
        raise ApiError(422, "zone_geometry", f"errors.zone.{e}") from e
    return poly


def _check_overlap(db: Session, camera: Camera, poly: list[Pt], exclude_id: str | None) -> None:
    """MASTER_PLAN §2 п.14: активные зоны Y одной камеры не пересекаются."""
    if camera.module != "yellow":
        return
    others = db.query(Zone).filter(Zone.camera_id == camera.id, Zone.is_active.is_(True))
    for z in others:
        if z.id == exclude_id:
            continue
        if geometry.polygons_intersect(poly, [tuple(p) for p in z.polygon]):
            raise ApiError(409, "zone_overlap", "errors.zone_overlap", {"zone_id": z.id, "name": z.name})


def _snapshot(z: Zone) -> dict:
    return serialize.zone(z)


def _zone(db: Session, zone_id: str) -> Zone:
    z = db.get(Zone, zone_id)
    if z is None or z.deleted_at is not None:
        raise ApiError(404, "zone_not_found")
    return z


def _if_match(value: str | None, z: Zone) -> None:
    if value is None:
        raise ApiError(428, "if_match_required")
    if value.strip('"W/ ') != str(z.version):
        raise ApiError(409, "version_conflict", "errors.version_conflict", {"current": serialize.zone(z)})


@router.get("/cameras/{camera_id}/zones")
def list_zones(camera_id: str, db: Session = Depends(get_db), _u: User = Depends(STAFF)):
    _camera(db, camera_id)
    zs = db.query(Zone).filter(Zone.camera_id == camera_id, Zone.deleted_at.is_(None)).order_by(Zone.created_at)
    return {"items": [serialize.zone(z) for z in zs]}


@router.post("/cameras/{camera_id}/zones", status_code=201)
def create_zone(camera_id: str, body: ZoneIn, db: Session = Depends(get_db), user: User = Depends(ADMIN)):
    cam = _camera(db, camera_id)
    poly = _build_polygon(body, cam.module)
    if body.is_active:
        _check_overlap(db, cam, poly, None)
    z = Zone(
        id=f"zn_{secrets.token_hex(5)}",
        camera_id=cam.id,
        module=cam.module,
        name=body.name,
        address=body.address,
        kind=body.kind,
        points=[list(p) for p in body.points],
        line_width=body.line_width if body.kind == "line" else None,
        line_side=body.line_side if body.kind == "line" else None,
        frame_aspect=body.frame_aspect,
        polygon=[list(p) for p in poly],
        version=1,
        is_active=body.is_active,
    )
    db.add(z)
    db.flush()
    db.add(ZoneVersion(zone_id=z.id, version=1, snapshot=_snapshot(z), created_by=user.id))
    db.add(AuditLog(user_id=user.id, action="zone.create", object_type="zone", object_id=z.id))
    db.commit()
    return serialize.zone(z)


@router.put("/zones/{zone_id}")
def update_zone(
    zone_id: str,
    body: ZoneIn,
    if_match: str | None = Header(None, alias="If-Match"),
    db: Session = Depends(get_db),
    user: User = Depends(ADMIN),
):
    z = _zone(db, zone_id)
    _if_match(if_match, z)
    cam = _camera(db, z.camera_id)
    poly = _build_polygon(body, cam.module)
    if body.is_active:
        _check_overlap(db, cam, poly, z.id)
    z.name, z.address, z.kind = body.name, body.address, body.kind
    z.points = [list(p) for p in body.points]
    z.line_width = body.line_width if body.kind == "line" else None
    z.line_side = body.line_side if body.kind == "line" else None
    z.frame_aspect = body.frame_aspect
    z.polygon = [list(p) for p in poly]
    z.is_active = body.is_active
    z.version += 1
    z.updated_at = utcnow()
    db.add(ZoneVersion(zone_id=z.id, version=z.version, snapshot=_snapshot(z), created_by=user.id))
    db.add(AuditLog(user_id=user.id, action="zone.update", object_type="zone", object_id=z.id,
                    details={"version": z.version}))
    db.commit()
    return serialize.zone(z)


@router.delete("/zones/{zone_id}")
def delete_zone(
    zone_id: str,
    if_match: str | None = Header(None, alias="If-Match"),
    db: Session = Depends(get_db),
    user: User = Depends(ADMIN),
):
    """Мягкое удаление: старые визиты и карточки сохраняют ссылку на прежнее место."""
    z = _zone(db, zone_id)
    _if_match(if_match, z)
    z.is_active = False
    z.deleted_at = utcnow()
    z.version += 1
    db.add(ZoneVersion(zone_id=z.id, version=z.version, snapshot={**_snapshot(z), "deleted": True},
                       created_by=user.id))
    db.add(AuditLog(user_id=user.id, action="zone.delete", object_type="zone", object_id=z.id))
    db.commit()
    return {"ok": True}


# ───────────────────────── Источник LIVE и анализ (администратор) ─────────────────────────

from ..services import sources as live_sources  # noqa: E402


class SourceIn(BaseModel):
    kind: Literal["rtsp", "hls", "iphone", "browser"]
    url: str | None = Field(None, max_length=1024)


def _live_camera(db: Session, camera_id: str) -> Camera:
    from ..services.demo import demo_cameras

    cam = _camera(db, camera_id)
    if get_settings().ui_module not in ("both", cam.module):
        raise ApiError(404, "camera_not_found")
    if cam.id in demo_cameras():
        raise ApiError(409, "camera_reserved_for_demo")
    return cam


def _source_state(cam: Camera) -> dict:
    view = live_sources.public_view(cam.id)
    data = serialize.camera(cam)
    return {"source": view, "analysis_running": live_sources.analysis_running(cam.id),
            "gateway_running": live_sources.gateway_running() if view else False,
            "status": data["status"], "last_seen_at": data["last_seen_at"],
            "fps": (cam.health or {}).get("fps"), "source_kind": (cam.health or {}).get("source_kind")}


@router.get("/cameras/{camera_id}/source")
def get_source(camera_id: str, db: Session = Depends(get_db), _u: User = Depends(ADMIN)):
    return _source_state(_live_camera(db, camera_id))


@router.put("/cameras/{camera_id}/source")
def put_source(camera_id: str, body: SourceIn, db: Session = Depends(get_db), user: User = Depends(ADMIN)):
    cam = _live_camera(db, camera_id)
    parts = live_sources.validate(body.kind, body.url)
    data = live_sources.load()
    data[cam.id] = {"kind": body.kind, "url": body.url if body.kind not in live_sources.PUSH_KINDS else None,
                    "updated_at": utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"), "updated_by": user.username}
    live_sources.save(data)
    live_sources.apply()
    db.add(AuditLog(user_id=user.id, action="camera.source.set", object_type="camera", object_id=cam.id,
                    details={"kind": body.kind, "scheme": parts["scheme"], "host": parts["host"]}))
    db.commit()
    return _source_state(cam)


@router.delete("/cameras/{camera_id}/source")
def delete_source(camera_id: str, db: Session = Depends(get_db), user: User = Depends(ADMIN)):
    cam = _live_camera(db, camera_id)
    data = live_sources.load()
    if cam.id not in data:
        raise ApiError(404, "source_not_configured")
    if live_sources.analysis_running(cam.id):
        live_sources.stop_analysis(cam.id)
    data.pop(cam.id)
    live_sources.save(data)
    live_sources.reader_file(cam.id).unlink(missing_ok=True)
    live_sources.apply()
    db.add(AuditLog(user_id=user.id, action="camera.source.delete", object_type="camera", object_id=cam.id))
    db.commit()
    return _source_state(cam)


@router.post("/cameras/{camera_id}/source/test")
def test_source(camera_id: str, db: Session = Depends(get_db), user: User = Depends(ADMIN)):
    """Проверка соединения: один кадр через шлюз (тот же путь, что у воркера) → опорный снимок для зон."""
    cam = _live_camera(db, camera_id)
    if cam.id not in live_sources.load():
        raise ApiError(404, "source_not_configured")
    if not live_sources.gateway_running():
        live_sources.apply()
    res = live_sources.probe(cam.id, _snapshot_path(cam.id))
    db.add(AuditLog(user_id=user.id, action="camera.source.test", object_type="camera", object_id=cam.id,
                    details={"ok": res.get("ok"), "error": res.get("error")}))
    db.commit()
    return res


@router.get("/cameras/{camera_id}/source/publish")
def source_publish_info(camera_id: str, db: Session = Depends(get_db), _u: User = Depends(ADMIN)):
    """Настройки Larix для iPhone (содержит пароль публикации — только администратору, без кеширования)."""
    cam = _live_camera(db, camera_id)
    from fastapi.responses import JSONResponse

    return JSONResponse(live_sources.publish_info(cam.id), headers={"Cache-Control": "no-store"})


@router.post("/cameras/{camera_id}/analysis/start")
def analysis_start(camera_id: str, db: Session = Depends(get_db), user: User = Depends(ADMIN)):
    cam = _live_camera(db, camera_id)
    if not live_sources.analysis_running(cam.id):
        live_sources.start_analysis(cam.id)
    db.add(AuditLog(user_id=user.id, action="camera.analysis.start", object_type="camera", object_id=cam.id))
    db.commit()
    return _source_state(cam)


@router.post("/cameras/{camera_id}/analysis/stop")
def analysis_stop(camera_id: str, db: Session = Depends(get_db), user: User = Depends(ADMIN)):
    cam = _live_camera(db, camera_id)
    if live_sources.analysis_running(cam.id):
        live_sources.stop_analysis(cam.id)
    db.add(AuditLog(user_id=user.id, action="camera.analysis.stop", object_type="camera", object_id=cam.id))
    db.commit()
    return _source_state(cam)
