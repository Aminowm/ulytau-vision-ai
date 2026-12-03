"""Источники LIVE: защита от SSRF, права, секреты не покидают сервер, файлы 0600."""
import json
import os
import stat

import pytest

from app.config import get_settings
from app.errors import ApiError
from app.services import sources

SECRET = "S3cr3t-pa55"


@pytest.fixture
def no_gateway(monkeypatch):
    """Процесс MediaMTX в модульных тестах не запускается (сквозная проверка — tests/test_live_gateway.py)."""
    calls = []
    monkeypatch.setattr(sources.subprocess, "run", lambda *a, **k: calls.append(a[0]) or type("P", (), {"returncode": 0, "stdout": "", "stderr": ""})())
    return calls


@pytest.mark.parametrize("kind,url,code", [
    ("rtsp", "file:///etc/passwd", "source_url_invalid"),
    ("rtsp", "http://8.8.8.8/x.m3u8", "source_url_invalid"),
    ("hls", "https://8.8.8.8/stream.mp4", "source_url_invalid"),
    ("hls", "ftp://8.8.8.8/a.m3u8", "source_url_invalid"),
    ("rtsp", "rtsp://127.0.0.1:8141/api", "source_host_forbidden_loopback"),
    ("rtsp", "rtsp://[::1]/x", "source_host_forbidden_loopback"),
    ("rtsp", "rtsp://localhost/x", "source_host_forbidden_loopback"),
    ("hls", "http://169.254.169.254/latest/meta-data.m3u8", "source_host_forbidden_special"),
    ("rtsp", "rtsp://100.64.0.1/x", "source_host_forbidden_special"),
    ("rtsp", "rtsp://0.0.0.0/x", "source_host_forbidden_special"),
    ("rtsp", "rtsp://224.0.0.1/x", "source_host_forbidden_special"),
    ("rtsp", "rtsp://10.0.0.5/x", "source_host_forbidden_private"),
    ("rtsp", "rtsp://192.168.1.10:554/x", "source_host_forbidden_private"),
    ("rtsp", "rtsp://[::ffff:127.0.0.1]/x", "source_host_forbidden_loopback"),
    ("rtsp", "rtsp://8.8.8.8/a b", "source_url_invalid"),
    ("rtsp", "rtsp://8.8.8.8:99999/x", "source_url_invalid"),
])
def test_ssrf_rejected(app_env, kind, url, code):
    with pytest.raises(ApiError) as e:
        sources.validate(kind, url)
    assert e.value.code == code if hasattr(e.value, "code") else code in str(e.value)


def test_public_and_private_by_owner_decision(app_env, monkeypatch):
    assert sources.validate("rtsp", "rtsps://user:pw@8.8.8.8:322/live")["scheme"] == "rtsps"
    assert sources.validate("hls", "https://8.8.8.8/cam/index.m3u8")["scheme"] == "https"
    monkeypatch.setenv("UV_SOURCES_ALLOW_PRIVATE", "true")
    get_settings.cache_clear()
    assert sources.validate("rtsp", "rtsp://192.168.1.10/x")["host"] == "192.168.1.10"
    with pytest.raises(ApiError):   # loopback и link-local остаются запрещены
        sources.validate("rtsp", "rtsp://127.0.0.1/x")


def test_mask_hides_credentials():
    assert sources.mask("rtsp", f"rtsp://admin:{SECRET}@8.8.8.8:554/Streaming/101") == "rtsp://***@8.8.8.8:554/Streaming/101"
    assert sources.mask("hls", "https://8.8.8.8/a/index.m3u8") == "https://8.8.8.8/a/index.m3u8"


def _cam(admin, cid="cam-y-live", module="yellow"):
    r = admin.post("/api/v1/cameras", json={"id": cid, "module": module, "name": "LIVE", "city": "Сатпаев",
                                            "address": "тест"})
    assert r.status_code == 201, r.text
    assert r.json()["city"] == "Сатпаев"


def test_source_admin_only_and_secret_never_leaves(app_env, clients, no_gateway):
    admin = clients["admin"]
    _cam(admin)
    url = f"rtsp://admin:{SECRET}@8.8.8.8:554/Streaming/101"
    for role in ("operator", "inspector", "recipient"):
        assert clients[role].put("/api/v1/cameras/cam-y-live/source", json={"kind": "rtsp", "url": url}).status_code == 403
        assert clients[role].get("/api/v1/cameras/cam-y-live/source").status_code == 403
        assert clients[role].post("/api/v1/cameras/cam-y-live/analysis/start").status_code == 403
    r = admin.put("/api/v1/cameras/cam-y-live/source", json={"kind": "rtsp", "url": url})
    assert r.status_code == 200, r.text
    assert SECRET not in r.text and r.json()["source"]["url_masked"] == "rtsp://***@8.8.8.8:554/Streaming/101"
    assert r.json()["source"]["has_credentials"] is True
    assert SECRET not in admin.get("/api/v1/cameras/cam-y-live/source").text
    assert SECRET not in admin.get("/api/v1/cameras").text
    assert SECRET not in admin.get("/api/v1/audit").text if admin.get("/api/v1/audit").status_code == 200 else True
    d = get_settings().data_dir / "live"
    assert stat.S_IMODE(os.stat(d).st_mode) == 0o700
    for f in ("sources.json", "gateway.yml", "rtsp-cam-y-live.url", "gateway-read.pw"):
        assert stat.S_IMODE(os.stat(d / f).st_mode) == 0o600, f
    cfg = (d / "gateway.yml").read_text()
    assert 'rtspAddress: "127.0.0.1:' in cfg and "api: false" in cfg and "hls: false" in cfg and "rtmp: false" in cfg
    assert json.loads((d / "sources.json").read_text())["cam-y-live"]["url"] == url
    assert (d / "rtsp-cam-y-live.url").read_text().startswith("rtsp://worker:")
    from app import db as dbmod
    from app.models import AuditLog
    s = dbmod.SessionLocal()
    try:
        assert all(SECRET not in json.dumps(a.details or {}) for a in s.query(AuditLog).all())
    finally:
        s.close()


def test_forbidden_source_not_saved(app_env, clients, no_gateway):
    admin = clients["admin"]
    _cam(admin)
    r = admin.put("/api/v1/cameras/cam-y-live/source", json={"kind": "hls", "url": "http://169.254.169.254/x.m3u8"})
    assert r.status_code == 422
    assert admin.get("/api/v1/cameras/cam-y-live/source").json()["source"] is None
    assert no_gateway == []


def test_iphone_source_publish_info_admin_only(app_env, clients, no_gateway, monkeypatch):
    admin = clients["admin"]
    _cam(admin, "cam-p-live", "parking")
    monkeypatch.setattr(sources, "lan_ip", lambda: "192.168.0.20")
    r = admin.put("/api/v1/cameras/cam-p-live/source", json={"kind": "iphone"})
    assert r.status_code == 200 and r.json()["source"]["kind"] == "iphone"
    cfg = (get_settings().data_dir / "live/gateway.yml").read_text()
    assert 'rtmpAddress: "192.168.0.20:' in cfg and "rtmp: true" in cfg
    info = admin.get("/api/v1/cameras/cam-p-live/source/publish")
    assert info.status_code == 200 and info.headers["cache-control"] == "no-store"
    assert info.json()["rtmp_url"].startswith("rtmp://192.168.0.20:1935/cam-p-live?user=iphone&pass=")
    assert clients["operator"].get("/api/v1/cameras/cam-p-live/source/publish").status_code == 403
    assert admin.delete("/api/v1/cameras/cam-p-live/source").json()["source"] is None
    assert not (get_settings().data_dir / "live/rtsp-cam-p-live.url").exists()


def test_supervisor_restarts_gateway_only_when_sources_exist(app_env, clients, no_gateway, monkeypatch):
    assert sources.supervise_once() == "none" and no_gateway == []          # нет источников — шлюз не нужен
    _cam(clients["admin"])
    clients["admin"].put("/api/v1/cameras/cam-y-live/source", json={"kind": "rtsp", "url": "rtsp://8.8.8.8/x"})
    no_gateway.clear()
    monkeypatch.setattr(sources, "gateway_running", lambda: False)
    assert sources.supervise_once() == "started" and no_gateway[-1][2] == "start"
    monkeypatch.setattr(sources, "gateway_running", lambda: True)
    no_gateway.clear()
    assert sources.supervise_once() == "none" and no_gateway == []
