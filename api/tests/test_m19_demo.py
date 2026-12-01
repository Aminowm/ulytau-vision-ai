"""M19: панель демонстрации — права, белый список сценариев, конфликты, повторы, отсутствие писем."""
from __future__ import annotations

import json
import threading
import time

import pytest

from app.config import get_settings
from app.db import SessionLocal
from app.models import Delivery, User, YellowViolation
from app.security import hash_password
from app.services import delivery, demo
from tests.conftest import PASSWORD, login
from tests.test_m14_synthetic import _fixed
from tests.test_smtp_local import smtp_server  # noqa: F401


@pytest.fixture()
def demo_env(app_env, tmp_path, monkeypatch):
    app, _ = app_env
    clip = tmp_path / "clip.mp4"; clip.write_bytes(b"x")
    cfg = tmp_path / "scenarios.json"
    cfg.write_text(json.dumps({"scenarios": [
        {"id": "y-video", "kind": "video", "camera": "cam-y-01", "source": str(clip), "title": {"ru": "Видео", "kk": "Бейне"}},
        {"id": "y-syn", "kind": "synthetic", "camera": "cam-y-01", "source": str(clip)},
    ]}))
    monkeypatch.setenv("UV_DEMO_SCENARIOS", str(cfg))
    get_settings.cache_clear()
    s = SessionLocal()
    s.add(User(username="presenter", password_hash=hash_password(PASSWORD), role="presenter", display_name="p"))
    s.commit(); s.close()

    alive = {"cam": None}
    calls = []
    ctl = demo.Controller()

    def spawn(sc, start_iso):
        calls.append(("spawn", sc["id"], sc["kind"])); time.sleep(0.2); alive["cam"] = sc["camera"]; return 0, "ok"

    def kill(cam):
        calls.append(("kill", cam)); time.sleep(0.2); alive["cam"] = None

    monkeypatch.setattr(ctl, "spawn", spawn); monkeypatch.setattr(ctl, "kill", kill)
    monkeypatch.setattr(demo, "controller", ctl)
    monkeypatch.setattr(demo, "worker_alive", lambda cam: alive["cam"] == cam)
    monkeypatch.setattr(demo, "duration_ms", lambda path: 10_000)
    monkeypatch.setattr(demo, "COOLDOWN_S", 0.0)
    yield app, ctl, calls, alive
    get_settings.cache_clear()


def wait_phase(c, phase, t=5):
    end = time.time() + t
    while time.time() < end:
        st = c.get("/api/v1/demo").json()["state"]
        if st["phase"] == phase:
            return st
        time.sleep(0.05)
    raise AssertionError(st)


def test_roles_only_admin_and_presenter_control(demo_env):
    app, *_ = demo_env
    for name, code in (("operator", 403), ("inspector", 403), ("recipient", 403)):
        c = login(app, name)
        assert c.get("/api/v1/demo").status_code == code
        assert c.post("/api/v1/demo/start", json={"scenario_id": "y-video"}).status_code == code
    p = login(app, "presenter")
    body = p.get("/api/v1/demo").json()
    assert [s["id"] for s in body["scenarios"]] == ["y-video", "y-syn"] and body["mail"] == "blocked"
    assert "source" not in body["scenarios"][0]                    # пути к файлам не раскрываются
    assert p.get("/api/v1/yellow/violations").status_code == 200   # просмотр — как у оператора
    assert p.get("/api/v1/users").status_code == 403               # администрирование — нет
    assert p.post("/api/v1/deliveries/1/retry").status_code == 403  # переотправка писем — нет


def test_only_whitelisted_scenarios_no_arbitrary_input(demo_env):
    app, _, calls, _ = demo_env
    p = login(app, "presenter")
    assert p.post("/api/v1/demo/start", json={"scenario_id": "nope"}).status_code == 404
    assert p.post("/api/v1/demo/start", json={"scenario_id": "y-video; rm -rf /"}).status_code == 422
    assert p.post("/api/v1/demo/start", json={"scenario_id": "y-video", "source": "/etc/passwd"}).status_code == 422
    assert p.post("/api/v1/demo/start", json={"scenario_id": "y-video", "args": ["--x"]}).status_code == 422
    assert calls == []
    # без CSRF — отказ
    p.headers.pop("X-CSRF-Token")
    assert p.post("/api/v1/demo/start", json={"scenario_id": "y-video"}).status_code == 403


def test_start_conflict_duplicate_stop_restart(demo_env):
    app, _, calls, alive = demo_env
    p = login(app, "presenter"); a = login(app, "admin")
    r = p.post("/api/v1/demo/start", json={"scenario_id": "y-video", "request_id": "req-00000001"})
    assert r.status_code == 202
    # повтор того же запроса (двойной клик / переотправка) — тот же ответ, второго запуска нет
    assert p.post("/api/v1/demo/start", json={"scenario_id": "y-video", "request_id": "req-00000001"}).json() == r.json()
    # параллельный конфликтующий запуск во время старта
    assert a.post("/api/v1/demo/start", json={"scenario_id": "y-syn"}).status_code == 409
    wait_phase(p, "running")
    assert a.post("/api/v1/demo/start", json={"scenario_id": "y-syn"}).json()["error"]["code"] == "demo_already_running"
    st = p.get("/api/v1/demo").json()
    y = st["scenarios"][0]
    assert y["duration_ms"] == 10_000 and st["state"]["scenario"] == "y-video"
    # перезапуск: остановить и запустить заново
    assert p.post("/api/v1/demo/restart", json={}).status_code == 202
    wait_phase(p, "running")
    assert p.post("/api/v1/demo/stop", json={}).status_code == 202
    wait_phase(p, "stopped")
    assert p.post("/api/v1/demo/stop", json={}).status_code == 409   # нечего останавливать
    assert [c[0] for c in calls] == ["spawn", "kill", "spawn", "kill"] and alive["cam"] is None
    # видео закончилось само → «finished»
    p.post("/api/v1/demo/start", json={"scenario_id": "y-syn"}); wait_phase(p, "running")
    alive["cam"] = None
    assert wait_phase(p, "finished")["scenario"] == "y-syn"


def test_concurrent_starts_only_one_wins(demo_env):
    app, _, calls, _ = demo_env
    cs = [login(app, "presenter") for _ in range(6)]
    codes = []
    ts = [threading.Thread(target=lambda c=c: codes.append(
        c.post("/api/v1/demo/start", json={"scenario_id": "y-video"}).status_code)) for c in cs]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert sorted(codes) == [202] + [409] * 5
    assert sum(1 for c in calls if c[0] == "spawn") == 1


def test_cooldown_rejects_rapid_actions(demo_env, monkeypatch):
    app, *_ = demo_env
    monkeypatch.setattr(demo, "COOLDOWN_S", 30.0)
    p = login(app, "presenter")
    assert p.post("/api/v1/demo/start", json={"scenario_id": "y-video"}).status_code == 202
    wait_phase(p, "running")
    assert p.post("/api/v1/demo/stop", json={}).status_code == 429


def test_demo_camera_never_sends_mail_even_after_retry(demo_env, smtp_server):  # noqa: F811
    app, *_ = demo_env
    sink, cert, mp = smtp_server
    mp.setenv("SSL_CERT_FILE", str(cert))
    admin = login(app, "admin")
    admin.post("/api/v1/recipients", json={"name": "Команда", "module": "yellow", "address": "team@example.com"})
    _fixed(admin, "demo-1")                      # реальное (не синтетика) событие на демо-камере cam-y-01
    db = SessionLocal()
    delivery.process_due(db)
    d = db.query(Delivery).one()
    assert sink.messages == [] and d.status == "failed" and d.last_error == "demo_not_sent"
    assert admin.post(f"/api/v1/deliveries/{d.id}/retry").status_code == 200   # «повторить» вручную
    delivery.process_due(db)
    db.refresh(d)
    assert sink.messages == [] and d.last_error == "demo_not_sent"
    db.close()


def test_non_demo_camera_still_delivers(demo_env, smtp_server, monkeypatch):  # noqa: F811
    app, *_ = demo_env
    sink, cert, mp = smtp_server
    mp.setenv("SSL_CERT_FILE", str(cert))
    monkeypatch.setenv("UV_DEMO_SCENARIOS", "")
    get_settings.cache_clear()
    admin = login(app, "admin")
    admin.post("/api/v1/recipients", json={"name": "Команда", "module": "yellow", "address": "team@example.com"})
    _fixed(admin, "real-1")
    db = SessionLocal()
    delivery.process_due(db)
    assert len(sink.messages) == 1
    db.close()


def test_state_survives_api_restart(demo_env, monkeypatch):
    app, ctl, calls, alive = demo_env
    p = login(app, "presenter")
    p.post("/api/v1/demo/start", json={"scenario_id": "y-video"}); wait_phase(p, "running")
    fresh = demo.Controller()                      # новый процесс API
    monkeypatch.setattr(demo, "controller", fresh)
    st = p.get("/api/v1/demo").json()["state"]
    assert st["phase"] == "running" and st["scenario"] == "y-video" and st["by"] == "presenter" and st["started_at"]


def test_demo_suffix_camera_blocked_without_scenarios(app_env, smtp_server, monkeypatch):  # noqa: F811
    """Файл сценариев пропал или испорчен — камера *-demo всё равно не шлёт писем (fail-closed)."""
    app, _ = app_env
    sink, cert, mp = smtp_server
    mp.setenv("SSL_CERT_FILE", str(cert))
    monkeypatch.setenv("UV_DEMO_SCENARIOS", "/nonexistent.json")
    get_settings.cache_clear()
    admin = login(app, "admin")
    admin.post("/api/v1/cameras", json={"id": "cam-y-demo", "module": "yellow", "name": "demo", "address": "-"})
    admin.post("/api/v1/recipients", json={"name": "Команда", "module": "yellow", "address": "team@example.com"})
    v = _fixed(admin, "demo-2")
    db = SessionLocal()
    db.get(YellowViolation, v["id"]).camera_id = "cam-y-demo"; db.commit()   # событие демо-камеры
    delivery.process_due(db)
    assert sink.messages == [] and db.query(Delivery).one().last_error == "demo_not_sent"
    db.close()
    get_settings.cache_clear()
