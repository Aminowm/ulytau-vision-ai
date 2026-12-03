"""M3: разметка кадров по фактическим событиям CV, режим интерфейса экземпляра, имя cookie сессии.
События — интеграционные фикстуры контракта v1, а не результаты ИИ."""
from datetime import timedelta

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import _mount_spa
from tests.conftest import PASSWORD, T0, event, evidence, login, make_zone, post_events


def _card(clients, *events):
    post_events(clients["admin"], *events)
    vid = clients["operator"].get("/api/v1/yellow/violations").json()["items"][0]["id"]
    return clients["operator"].get(f"/api/v1/yellow/violations/{vid}").json()


def test_frame_annotation_comes_from_the_same_frame_event(clients):
    z = make_zone(clients["admin"], "cam-y-01", points=[[0.1, 0.5], [0.9, 0.5], [0.9, 0.9], [0.1, 0.9]])
    det_frame, det_crop = evidence(at=T0 + timedelta(minutes=2)), evidence("plate_crop", at=T0 + timedelta(minutes=2))
    entry_frame = evidence(at=T0)
    det = event("yellow.detected", zone=z["id"], visit="va-1", at=T0 + timedelta(minutes=2),
                evidence_list=[det_frame, det_crop])
    det["plate"]["confidence"] = 0.91
    # yellow.fixed переиспользует кадр въезда: время съёмки не совпадает с событием — рамку не рисуем
    fixed = event("yellow.fixed", zone=z["id"], visit="va-1", at=T0 + timedelta(minutes=3), evidence_list=[entry_frame])
    card = _card(clients, event("visit.entered", zone=z["id"], visit="va-1", at=T0 - timedelta(seconds=1)), det, fixed)
    ann = {e["id"]: e["annotation"] for e in card["evidence"]}

    a = ann[det_frame["evidence_id"]]
    assert a["same_frame"] and a["event_type"] == "yellow.detected"
    assert a["vehicle"] == {"bbox": [0.4, 0.5, 0.6, 0.8], "track_id": 7}
    assert a["plate"] == {"status": "read", "text": "123ABC02", "confidence": 0.91}
    assert a["zone"]["version"] == 1 and a["zone"]["polygon"] == z["polygon"]

    crop = ann[det_crop["evidence_id"]]
    assert crop["vehicle"] is None and crop["plate"]["confidence"] == 0.91  # у вырезки номера нет рамки ТС

    reused = ann[entry_frame["evidence_id"]]
    assert reused["same_frame"] is False and reused["vehicle"] is None and reused["plate"] is None
    assert reused["zone"] is not None  # зона камеры известна по версии события


def test_bbox_outside_normalized_range_is_not_drawn(clients):
    z = make_zone(clients["admin"], "cam-y-01")["id"]
    fr = evidence(at=T0 + timedelta(minutes=2))
    det = event("yellow.detected", zone=z, visit="va-2", at=T0 + timedelta(minutes=2), evidence_list=[fr])
    det["track"]["bbox"] = [120, 300, 480, 600]  # пиксели вместо долей кадра
    card = _card(clients, event("visit.entered", zone=z, visit="va-2"), det)
    assert card["evidence"][0]["annotation"]["vehicle"] is None


def test_parking_session_frames_are_annotated(clients):
    z = make_zone(clients["admin"], "cam-p-01")["id"]
    fr = evidence(at=T0)
    post_events(clients["admin"], event("visit.entered", camera="cam-p-01", zone=z, visit="pa-1", at=T0,
                                        evidence_list=[fr]))
    s = clients["operator"].get("/api/v1/parking/sessions/pa-1").json()
    assert s["evidence"][0]["annotation"]["vehicle"]["track_id"] == 7


def test_ui_module_meta_is_injected(tmp_path, monkeypatch):
    (tmp_path / "index.html").write_text("<html><head><title>x</title></head><body></body></html>")
    for mode in ("yellow", "parking", "both"):
        monkeypatch.setenv("UV_UI_MODULE", mode)
        get_settings.cache_clear()
        app = FastAPI()
        _mount_spa(app, tmp_path)
        c = TestClient(app)
        for path in ("/", "/yellow/violations", "/index.html"):
            r = c.get(path)
            assert f'<meta name="uv-module" content="{mode}" />' in r.text, (mode, path)
    get_settings.cache_clear()


def test_session_cookie_name_is_configurable(app_env, monkeypatch):
    app, _ = app_env
    monkeypatch.setenv("UV_SESSION_COOKIE", "uv_session_p")
    get_settings.cache_clear()
    c = TestClient(app)
    r = c.post("/api/v1/auth/login", json={"username": "operator", "password": PASSWORD})
    assert r.status_code == 200
    assert "uv_session_p" in c.cookies and "uv_session" not in c.cookies
    assert c.get("/api/v1/auth/me").status_code == 200
    # cookie другого экземпляра (другое имя) здесь не действует
    other = login(app, "operator")
    other.cookies = {"uv_session": c.cookies["uv_session_p"]}
    assert other.get("/api/v1/auth/me").status_code == 401


def test_monitor_now_counts_vehicles_in_zone_and_open_sessions(clients):
    zy = make_zone(clients["admin"], "cam-y-01")["id"]
    zp = make_zone(clients["admin"], "cam-p-01")["id"]
    post_events(clients["admin"],
                event("visit.entered", zone=zy, visit="mn-1"), event("visit.entered", zone=zy, visit="mn-2"),
                event("visit.left", zone=zy, visit="mn-2", at=T0 + timedelta(seconds=5)),
                event("visit.entered", camera="cam-p-01", zone=zp, visit="mn-p1"))
    # камера ещё не прислала состояние → «сейчас» никого не показываем
    assert clients["operator"].get("/api/v1/monitor/now").json()["yellow"]["in_zone"] == 0
    from tests.conftest import WORKER
    assert clients["admin"].post("/internal/v1/health", json={"camera_id": "cam-y-01", "camera_epoch": 1}, headers=WORKER).status_code == 200
    r = clients["operator"].get("/api/v1/monitor/now").json()
    assert r["yellow"]["in_zone"] == 1
    post_events(clients["admin"], event("visit.entered", zone=zy, visit="mn-3"),
                event("visit.uncertain", zone=zy, visit="mn-3", payload={"reason": "track_lost"}))
    assert clients["operator"].get("/api/v1/monitor/now").json()["yellow"]["in_zone"] == 1   # потерянный трек не «в зоне»
    # новая эпоха (перезапуск воркера): незакрытый визит прежнего прогона не считается
    clients["admin"].post("/internal/v1/health", json={"camera_id": "cam-y-01", "camera_epoch": 2}, headers=WORKER)
    assert clients["operator"].get("/api/v1/monitor/now").json()["yellow"]["in_zone"] == 0
    assert r["parking"]["open_total"] == 1 and r["parking"]["open"][0]["id"] == "mn-p1"
    assert clients["recipient"].get("/api/v1/monitor/now").status_code == 403


def test_monitor_now_parking_estimate_live_only_and_review_separate(clients):
    from datetime import datetime, timezone
    zp = make_zone(clients["admin"], "cam-p-01")["id"]
    entry = datetime.now(timezone.utc) - timedelta(minutes=76)
    post_events(clients["admin"],
                event("visit.entered", camera="cam-p-01", zone=zp, visit="est-live", at=entry, source_kind="live"),
                event("visit.entered", camera="cam-p-01", zone=zp, visit="est-file", at=entry),
                event("visit.entered", camera="cam-p-01", zone=zp, visit="est-lost", at=entry, source_kind="live"),
                event("visit.uncertain", camera="cam-p-01", zone=zp, visit="est-lost", at=entry + timedelta(seconds=3),
                      source_kind="live", payload={"reason": "track_lost"}))
    p = clients["operator"].get("/api/v1/monitor/now").json()["parking"]
    by = {s["id"]: s for s in p["open"]}
    assert by["est-live"]["estimate_kzt"] == 200          # 76 мин → 61 платная минута → 2 начатых часа
    assert by["est-file"]["estimate_kzt"] is None          # время записи ≠ реальное время
    assert "est-lost" not in by and p["review_open"] == 1  # потеря трека — без суммы и вне «сейчас на парковке»
