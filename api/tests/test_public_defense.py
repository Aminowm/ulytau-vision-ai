"""Публичная защита: адреса получателей писем видит только администратор.

Ведущие (presenter) и учётные записи жюри (operator) показывают журналы на проекторе —
в журнале доставок, карточке нарушения Y и карточке сессии P адрес маскируется (статус остаётся).
"""
from app import db as dbmod
from app.models import Delivery, ParkingSession, User
from app.security import hash_password
from app.serialize import mask_address

from .conftest import PASSWORD, login

ADDR = "real.person@example.org"


def _seed(app_env, clients):
    s = dbmod.SessionLocal()
    s.add(User(username="presenter", password_hash=hash_password(PASSWORD), role="presenter", display_name="p"))
    s.commit()
    s.close()
    r = clients["admin"].post("/api/v1/recipients", json={"name": "Получатель", "module": "parking", "channel": "email",
                                                          "address": ADDR, "locale": "ru", "is_active": True})
    assert r.status_code == 201, r.text
    rid = r.json()["id"]
    s = dbmod.SessionLocal()
    for i, (otype, oid) in enumerate((("parking_session", "ps-1"), ("yellow_violation", "1"))):
        s.add(Delivery(event_id=f"ev-{i}", module=otype.split("_")[0][:8], object_type=otype, object_id=oid,
                       channel="email", recipient_id=rid, address=ADDR, message_id=f"<m{i}@t>", status="failed",
                       last_error="demo_not_sent"))
    s.commit()
    s.close()
    return login(app_env[0], "presenter")


def test_mask_address():
    assert mask_address("real.person@example.org") == "r***@example.org"
    assert mask_address("") == "***"
    assert mask_address("no-at-sign") == "***"


def test_delivery_list_masks_address_for_non_admin(app_env, clients):
    presenter = _seed(app_env, clients)
    full = clients["admin"].get("/api/v1/deliveries").json()["items"]
    assert full and all(d["address"] == ADDR for d in full)
    for c in (presenter, clients["operator"]):
        items = c.get("/api/v1/deliveries").json()["items"]
        assert items and all(d["address"] == "r***@example.org" for d in items)
        assert ADDR not in c.get("/api/v1/deliveries").text
        assert all(d["status"] == "failed" and d["last_error"] == "demo_not_sent" for d in items)


def test_parking_detail_masks_address_for_non_admin(app_env, clients):
    presenter = _seed(app_env, clients)
    s = dbmod.SessionLocal()
    s.add(ParkingSession(id="ps-1", camera_id="cam-p-01", zone_id="zn-1", zone_version=1))
    s.commit()
    s.close()
    for c, want in ((clients["admin"], ADDR), (presenter, "r***@example.org"), (clients["operator"], "r***@example.org")):
        r = c.get("/api/v1/parking/sessions/ps-1")
        assert r.status_code == 200, r.text
        assert [d["address"] for d in r.json()["deliveries"]] == [want]


def test_yellow_detail_masks(app_env, clients, monkeypatch):
    presenter = _seed(app_env, clients)
    import app.routers.yellow as yellow

    class _V:
        id = 1
        visit_id = "vis-1"
        camera_id = "cam-y-01"
        zone_id = "zn-1"
        zone_version = 1

    monkeypatch.setattr(yellow, "_violation", lambda db, vid: _V())
    monkeypatch.setattr(yellow, "_maps", lambda db: ({}, {}))
    monkeypatch.setattr(yellow, "_timeline", lambda db, v, visit: [])
    monkeypatch.setattr(yellow.serialize, "violation", lambda v, cam, zone: {"id": v.id})
    monkeypatch.setattr(yellow.serialize, "evidence_for", lambda db, vid: [])
    for c, want in ((clients["admin"], ADDR), (presenter, "r***@example.org"), (clients["operator"], "r***@example.org")):
        r = c.get("/api/v1/yellow/violations/1")
        assert r.status_code == 200, r.text
        assert [d["address"] for d in r.json()["deliveries"]] == [want]


def test_presenter_can_view_evidence_of_own_stand(app_env, clients):
    """Ведущий показывает кадры-доказательства (M19: просмотр как у оператора); recipient — по-прежнему нет."""
    from app.models import Evidence

    presenter = _seed(app_env, clients)
    from .conftest import write_jpeg

    rel = "2026/11/28/cam-y-01/pd-test.jpg"
    sha = write_jpeg(rel)
    s = dbmod.SessionLocal()
    s.add(Evidence(id="ev-pd-1", module="yellow", camera_id="cam-y-01", kind="frame", path=rel, sha256=sha))
    s.commit()
    s.close()
    r = presenter.get("/api/v1/evidence/ev-pd-1")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    assert clients["operator"].get("/api/v1/evidence/ev-pd-1").status_code == 200
    assert clients["recipient"].get("/api/v1/evidence/ev-pd-1").status_code == 403


def test_presenter_gets_live_feed_stream_and_it_closes_on_logout(app_env, clients):
    """Живая лента монитора (SSE) у ведущего: раньше 403 при разрешённом GET /feed; recipient — по-прежнему 403."""
    from .test_audit_fixes import _stream_until_closed

    presenter = _seed(app_env, clients)
    assert presenter.get("/api/v1/feed").status_code == 200
    assert _stream_until_closed(app_env[0], presenter.cookies, lambda: presenter.post("/api/v1/auth/logout"))
    assert clients["recipient"].get("/api/v1/feed/stream").status_code == 403
