"""Камера в браузере: ссылки (права, срок, отзыв), авторизация по токену, ограничения кадров, без мостa/шлюза."""
import io
import json
from datetime import datetime, timedelta, timezone

import pytest
from PIL import Image

from app.services import browser_cam, sources


def jpeg(w=1280, h=720, q=70):
    b = io.BytesIO()
    Image.new("RGB", (w, h), (90, 120, 150)).save(b, "JPEG", quality=q)
    return b.getvalue()


@pytest.fixture
def no_procs(monkeypatch):
    """Шлюз и мост не запускаются; принятые кадры записываются."""
    monkeypatch.setattr(sources.subprocess, "run", lambda *a, **k: type("P", (), {"returncode": 0, "stdout": "", "stderr": ""})())
    pushed = []

    class FakeBridge:
        def __init__(self, cam):
            self.received = self.dropped = 0
            self.last_at, self.last_size = 0.0, None

        def alive(self):
            return True

        def push(self, data):
            self.received += 1
            pushed.append(data)

        def close(self):
            pass

    monkeypatch.setattr(browser_cam, "Bridge", FakeBridge)
    browser_cam._bridges.clear()
    browser_cam._last_frame.clear()
    return pushed


def setup_camera(admin, cid="cam-y-phone"):
    assert admin.post("/api/v1/cameras", json={"id": cid, "module": "yellow", "name": "Телефон"}).status_code == 201
    r = admin.put(f"/api/v1/cameras/{cid}/source", json={"kind": "browser"})
    assert r.status_code == 200 and r.json()["source"]["kind"] == "browser"


def link(admin, cid="cam-y-phone", ttl=60):
    r = admin.post(f"/api/v1/cameras/{cid}/browser-link", json={"ttl_minutes": ttl})
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    url = r.json()["url"]
    assert "/broadcast#t=" in url
    return url.split("#t=")[1]


def send(anon, token, data=None, ctype="image/jpeg"):
    return anon.post("/api/v1/broadcast/frame", content=data if data is not None else jpeg(),
                     headers={"Authorization": f"Bearer {token}", "Content-Type": ctype})


def test_only_admin_creates_links_and_token_is_stored_hashed(app_env, clients, no_procs):
    admin = clients["admin"]
    setup_camera(admin)
    for role in ("operator", "inspector", "recipient", "presenter"):
        if role in clients:
            assert clients[role].post("/api/v1/cameras/cam-y-phone/browser-link", json={}).status_code == 403
    token = link(admin)
    stored = (sources.live_dir() / "browser-tokens.json").read_text()
    assert token not in stored and browser_cam._hash(token) in stored
    import os
    import stat
    assert stat.S_IMODE(os.stat(sources.live_dir() / "browser-tokens.json").st_mode) == 0o600


def test_link_requires_browser_source(app_env, clients, no_procs):
    admin = clients["admin"]
    admin.post("/api/v1/cameras", json={"id": "cam-y-rtsp", "module": "yellow", "name": "RTSP"})
    assert admin.post("/api/v1/cameras/cam-y-rtsp/browser-link", json={}).json()["error"]["code"] == "source_not_browser"


def test_token_auth_session_and_frames(app_env, clients, anon, no_procs):
    admin = clients["admin"]
    setup_camera(admin)
    token = link(admin)
    s = anon.get("/api/v1/broadcast/session", headers={"Authorization": f"Bearer {token}"})
    assert s.status_code == 200 and s.json()["camera"]["id"] == "cam-y-phone"
    assert anon.get("/api/v1/broadcast/session").status_code == 401
    assert anon.get("/api/v1/broadcast/session", headers={"Authorization": "Bearer " + "x" * 43}).status_code == 401
    assert send(anon, "x" * 43).status_code == 401
    r = send(anon, token)
    assert r.status_code == 200 and r.json()["received"] == 1 and len(no_procs) == 1


def test_frame_limits(app_env, clients, anon, no_procs, monkeypatch):
    admin = clients["admin"]
    setup_camera(admin)
    token = link(admin)
    monkeypatch.setattr(browser_cam, "MIN_INTERVAL_MS", 0)
    assert send(anon, token, b"not a jpeg").status_code == 415
    assert send(anon, token, jpeg(), "image/png").status_code == 415
    png = io.BytesIO(); Image.new("RGB", (640, 480)).save(png, "PNG")
    assert send(anon, token, png.getvalue()).status_code == 415
    assert send(anon, token, b"\xff\xd8" + b"0" * 100).status_code == 415          # повреждённый JPEG
    assert send(anon, token, jpeg(200, 150)).status_code == 422                     # слишком маленький
    assert send(anon, token, jpeg(2560, 1440)).status_code == 422                   # слишком большой
    assert send(anon, token, b"\xff\xd8" + b"0" * (browser_cam.MAX_BYTES + 1)).status_code == 413
    assert no_procs == []


def test_rate_limit(app_env, clients, anon, no_procs):
    admin = clients["admin"]
    setup_camera(admin)
    token = link(admin)
    assert send(anon, token).status_code == 200
    assert send(anon, token).status_code == 429          # сразу второй кадр — чаще MIN_INTERVAL_MS
    assert len(no_procs) == 1


def test_expired_and_revoked_links(app_env, clients, anon, no_procs, monkeypatch):
    admin = clients["admin"]
    setup_camera(admin)
    token = link(admin)
    data = json.loads((sources.live_dir() / "browser-tokens.json").read_text())
    past = (datetime.now(timezone.utc) - timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    for v in data.values():
        v["expires_at"] = past
    (sources.live_dir() / "browser-tokens.json").write_text(json.dumps(data))
    assert send(anon, token).status_code == 401                                     # истёк
    token2 = link(admin)
    assert admin.delete("/api/v1/cameras/cam-y-phone/browser-link").json()["revoked"] >= 1
    assert send(anon, token2).status_code == 401                                    # отозван


def test_changing_source_kind_invalidates_link(app_env, clients, anon, no_procs):
    admin = clients["admin"]
    setup_camera(admin)
    token = link(admin)
    admin.put("/api/v1/cameras/cam-y-phone/source", json={"kind": "rtsp", "url": "rtsp://8.8.8.8/x"})
    assert send(anon, token).status_code == 409


def test_token_of_one_camera_feeds_only_that_camera(app_env, clients, anon, no_procs, monkeypatch):
    admin = clients["admin"]
    setup_camera(admin, "cam-y-phone")
    setup_camera(admin, "cam-y-phone2")
    t1, t2 = link(admin, "cam-y-phone"), link(admin, "cam-y-phone2")
    assert send(anon, t1).status_code == 200 and send(anon, t2).status_code == 200   # своё ограничение частоты у каждой
    st1 = admin.get("/api/v1/cameras/cam-y-phone/browser-status").json()
    st2 = admin.get("/api/v1/cameras/cam-y-phone2/browser-status").json()
    assert st1["received"] == 1 and st2["received"] == 1
    assert clients["operator"].get("/api/v1/cameras/cam-y-phone/browser-status").status_code == 403


def test_camera_permission_only_on_broadcast_page(app_env, anon):
    assert "camera=(self)" in anon.get("/broadcast").headers["permissions-policy"]
    assert "camera=()" in anon.get("/login").headers["permissions-policy"]
    assert "microphone=()" in anon.get("/broadcast").headers["permissions-policy"]


def test_gateway_config_bridge_publishes_only_from_loopback(app_env, monkeypatch):
    cfg, _ = sources.render_config({"cam-y-phone": {"kind": "browser", "url": None}})
    assert "user: bridge" in cfg and "cam-y-phone: {}" in cfg
    block = cfg.split("user: bridge")[1].split("- user:")[0]
    assert 'ips: ["127.0.0.1", "::1"]' in block and "action: publish" in block
    assert "rtmp: false" in cfg                       # браузерная камера не открывает RTMP наружу
