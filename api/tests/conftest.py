"""Тестовое окружение API. Все события здесь — интеграционные фикстуры по контракту §8.1,
а не результаты ИИ (MASTER_PLAN §11.3 п.6)."""
from __future__ import annotations

import hashlib
import io
import itertools
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

_TMP = Path(tempfile.mkdtemp(prefix="uv-test-"))
os.environ["UV_DATA_DIR"] = str(_TMP)
os.environ["UV_WORKER_TOKEN"] = "test-worker-token"
os.environ["UV_SERVE_WEB_DIST"] = "false"
os.environ["UV_PUBLIC_BASE_URL"] = "https://demo.example"
# TestClient ходит по http: Secure-cookie задаём явно выключенным (автовыбор проверяет test_security_m6)
os.environ["UV_COOKIE_SECURE"] = "false"

from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

from app import db as dbmod  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.main import create_app  # noqa: E402
from app.models import Camera, User  # noqa: E402
from app.security import hash_password  # noqa: E402
from app.services import delivery  # noqa: E402

WORKER = {"X-Worker-Token": "test-worker-token"}
PASSWORD = "correct-horse-battery"
_counter = itertools.count(1)


@pytest.fixture()
def app_env(tmp_path, monkeypatch):
    monkeypatch.setenv("UV_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    dbmod.init_engine(f"sqlite:///{tmp_path / 'test.sqlite3'}")
    app = create_app(run_delivery=False)
    with TestClient(app) as c:  # lifespan → миграции
        s = dbmod.SessionLocal()
        for name, role in [("admin", "admin"), ("operator", "operator"), ("inspector", "inspector"),
                           ("recipient", "recipient"), ("recipient2", "recipient")]:
            s.add(User(username=name, password_hash=hash_password(PASSWORD), role=role, display_name=name))
        s.add(Camera(id="cam-y-01", module="yellow", name="Камера Y1", address="ул. Тестовая, 1"))
        s.add(Camera(id="cam-y-02", module="yellow", name="Камера Y2", address="ул. Тестовая, 2"))
        s.add(Camera(id="cam-p-01", module="parking", name="Камера P1", address="пл. Тестовая"))
        s.commit()
        s.close()
        yield app, c
    delivery.set_transport(None)
    get_settings.cache_clear()


def login(app, username: str) -> TestClient:
    c = TestClient(app)
    r = c.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD})
    assert r.status_code == 200, r.text
    c.headers["X-CSRF-Token"] = r.json()["csrf_token"]
    return c


@pytest.fixture()
def clients(app_env):
    app, _ = app_env
    return {name: login(app, name) for name in ("admin", "operator", "inspector", "recipient", "recipient2")}


@pytest.fixture()
def anon(app_env):
    return app_env[1]


# ───────────────────────── helpers ─────────────────────────

T0 = datetime(2026, 11, 28, 4, 0, 0, tzinfo=timezone.utc)  # 09:00 Asia/Almaty (UTC+5)


def iso(dt: datetime) -> str:
    return dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def write_jpeg(rel: str, color=(90, 90, 90)) -> str:
    """Плоский серый кадр-заглушка для проверки хранения; не изображение с камеры."""
    root = get_settings().evidence_dir
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    buf = io.BytesIO()
    Image.new("RGB", (64, 36), color).save(buf, "JPEG")
    p.write_bytes(buf.getvalue())
    return hashlib.sha256(buf.getvalue()).hexdigest()


def evidence(kind="frame", at: datetime = T0, sha=True, exists=True) -> dict:
    n = next(_counter)
    rel = f"2026/11/28/ev_{n}.jpg"
    digest = write_jpeg(rel) if exists else None
    out = {"evidence_id": f"ev_{n}", "kind": kind, "path": rel, "captured_at": iso(at)}
    if sha and digest:
        out["sha256"] = digest
    return out


def event(type_: str, *, camera="cam-y-01", zone: str, visit: str, at: datetime = T0, plate="read",
          text="123ABC02", evidence_list=None, payload=None, time_scale=1, zone_version=1, **extra) -> dict:
    env = {
        "schema": "ulytau.event.v1",
        "event_id": f"evt_{next(_counter)}",
        "type": type_,
        "camera_id": camera,
        "camera_epoch": 1,
        "zone_id": zone,
        "zone_version": zone_version,
        "visit_id": visit,
        "observed_at": iso(at),
        "media_time_ms": 0,
        "source_kind": "file",
        "time_scale": time_scale,
        "track": {"track_id": 7, "bbox": [0.4, 0.5, 0.6, 0.8]},
        "plate": None if plate is None else {
            "status": plate, "text": text if plate == "read" else None, "raw": text, "confidence": 0.9, "votes": 5},
        "evidence": evidence_list or [],
        "payload": payload or {},
    }
    env.update(extra)
    return env


def post_events(client: TestClient, *events) -> list[dict]:
    r = client.post("/internal/v1/events", json={"events": list(events)}, headers=WORKER)
    assert r.status_code == 200, r.text
    return r.json()["results"]


def make_zone(admin: TestClient, camera: str, *, kind="polygon", points=None, **kw) -> dict:
    body = {"name": kw.pop("name", f"Зона {next(_counter)}"), "kind": kind,
            "points": points or [[0.1, 0.1], [0.4, 0.1], [0.4, 0.4], [0.1, 0.4]], **kw}
    r = admin.post(f"/api/v1/cameras/{camera}/zones", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def minutes(n: float) -> timedelta:
    return timedelta(minutes=n)
