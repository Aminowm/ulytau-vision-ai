"""Регрессии по итогам проверки этапа P0: Y2-кадры визита, инъекция формул в XLSX,
заголовки писем, отзыв сессий, JSON при внутренней ошибке."""
import io

from openpyxl import load_workbook

from app.db import SessionLocal
from app.services import delivery
from tests.conftest import PASSWORD, T0, event, evidence, make_zone, minutes, post_events


def test_visit_detail_has_frames_for_pass_through(clients):
    """Y2: «по каждому автомобилю, оказавшемуся в зоне … кадры», в т. ч. для проезда."""
    admin = clients["admin"]
    z = make_zone(admin, "cam-y-01")["id"]
    post_events(admin,
                event("visit.entered", zone=z, visit="vp-1", evidence_list=[evidence()]),
                event("visit.left", zone=z, visit="vp-1", at=T0 + minutes(0.3), evidence_list=[evidence()]))
    v = clients["operator"].get("/api/v1/yellow/visits/vp-1").json()
    assert v["status"] == "passed" and v["violation_id"] is None
    assert [e["event_type"] for e in v["evidence"]] == ["visit.entered", "visit.left"]
    assert clients["inspector"].get("/api/v1/yellow/visits/vp-1").status_code == 403
    assert clients["operator"].get("/api/v1/yellow/visits/nope").status_code == 404


def test_xlsx_does_not_execute_user_formulas(clients):
    admin = clients["admin"]
    z = make_zone(admin, "cam-y-01", name='=HYPERLINK("http://evil","x")')["id"]
    post_events(admin, event("visit.entered", zone=z, visit="vf-1"),
                event("yellow.detected", zone=z, visit="vf-1", evidence_list=[evidence()]))
    r = clients["operator"].get("/api/v1/yellow/violations/export")
    ws = load_workbook(io.BytesIO(r.content)).active
    cells = [c for row in ws.iter_rows() for c in row if isinstance(c.value, str) and "HYPERLINK" in c.value]
    assert cells and all(c.data_type == "s" and not c.value.startswith("=") for c in cells)


def test_control_chars_rejected_in_names(clients):
    r = clients["admin"].post("/api/v1/cameras/cam-y-01/zones", json={
        "name": "A\r\nBcc: x@y", "kind": "polygon", "points": [[0.1, 0.1], [0.3, 0.1], [0.3, 0.3]]})
    assert r.status_code == 422


def test_mail_subject_single_line_even_with_legacy_names(clients):
    admin = clients["admin"]
    admin.post("/api/v1/recipients", json={"name": "S", "module": "yellow", "address": "s@example.com"})
    z = make_zone(admin, "cam-y-01")["id"]
    db = SessionLocal()
    from app.models import Zone

    db.get(Zone, z).name = "Зона\nс переносом"  # данные, записанные в обход API
    db.commit()
    post_events(admin, event("visit.entered", zone=z, visit="vm-1"),
                event("yellow.detected", zone=z, visit="vm-1"), event("yellow.fixed", zone=z, visit="vm-1"))
    sent = []
    delivery.set_transport(sent.append)
    delivery.process_due(db)
    db.close()
    assert len(sent) == 1 and "\n" not in sent[0]["Subject"] and "Зона с переносом" in sent[0]["Subject"]


def test_password_change_revokes_sessions(app_env, clients):
    from tests.conftest import login

    app, _ = app_env
    op = clients["operator"]
    assert op.get("/api/v1/auth/me").status_code == 200
    uid = op.get("/api/v1/auth/me").json()["user"]["id"]
    assert clients["admin"].patch(f"/api/v1/users/{uid}", json={"password": "new-password-123"}).status_code == 200
    assert op.get("/api/v1/auth/me").status_code == 401
    # отключение пользователя — то же
    insp = clients["inspector"]
    iid = insp.get("/api/v1/auth/me").json()["user"]["id"]
    clients["admin"].patch(f"/api/v1/users/{iid}", json={"is_active": False})
    assert insp.get("/api/v1/auth/me").status_code == 401
    assert PASSWORD and login  # используется фикстурой


def test_unexpected_error_is_json_without_details(app_env, clients, monkeypatch):
    from fastapi.testclient import TestClient

    from app.services import analytics

    def boom(*a, **k):
        raise RuntimeError("secret internal detail")

    monkeypatch.setattr(analytics, "occupancy", boom)
    app, _ = app_env
    c = TestClient(app, raise_server_exceptions=False)
    c.cookies = clients["operator"].cookies
    r = c.get("/api/v1/parking/occupancy")
    assert r.status_code == 500
    assert r.json() == {"error": {"code": "internal", "message_key": "errors.internal"}}
    assert "secret" not in r.text
