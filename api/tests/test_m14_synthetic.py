"""M14: СИНТЕТИЧЕСКИЕ записи (worker --synthetic) помечены во всём конвейере: API → UI-поле → XLSX → письмо."""
from datetime import timedelta
from io import BytesIO

from openpyxl import load_workbook

from app.config import get_settings
from app.db import SessionLocal
from app.models import Delivery, Evidence, Recognition
from app.services import delivery
from tests.conftest import T0, WORKER, event, evidence, make_zone, post_events
from tests.test_smtp_local import _parse, smtp_server  # noqa: F401  (фикстура локального SMTP)


_SLOT = iter(range(9))


def _fixed(admin, visit, **extra):
    x = 0.1 * next(_SLOT)  # непересекающиеся зоны одной камеры
    z = make_zone(admin, "cam-y-01", points=[[x, 0.1], [x + 0.08, 0.1], [x + 0.08, 0.4], [x, 0.4]])["id"]
    det, fix = evidence(at=T0 + timedelta(minutes=2)), evidence(at=T0 + timedelta(minutes=3))
    res = post_events(admin, event("visit.entered", zone=z, visit=visit, **extra),
                      event("yellow.detected", zone=z, visit=visit, at=T0 + timedelta(minutes=2),
                            evidence_list=[det], **extra),
                      event("yellow.fixed", zone=z, visit=visit, at=T0 + timedelta(minutes=3),
                            evidence_list=[fix], **extra))
    assert {r["status"] for r in res} == {"accepted"}
    items = admin.get("/api/v1/yellow/violations").json()["items"]
    v = next(v for v in items if v["visit_id"] == visit)
    return {**v, "_evidence": [det["evidence_id"], fix["evidence_id"]]}


def test_synthetic_flag_reaches_api_evidence_and_xlsx(clients):
    admin = clients["admin"]
    real, syn = _fixed(admin, "real-1"), _fixed(admin, "syn-1", synthetic=True)
    assert real["synthetic"] is False and syn["synthetic"] is True
    db = SessionLocal()
    assert {db.get(Evidence, i).synthetic for i in syn["_evidence"]} == {True}
    assert {db.get(Evidence, i).synthetic for i in real["_evidence"]} == {False}
    db.close()
    card = admin.get(f"/api/v1/yellow/violations/{syn['id']}/export")
    assert card.status_code == 200
    first = load_workbook(BytesIO(card.content)).active["A2"].value
    assert first and "СИНТЕТИЧЕСКИЕ" in first


def test_synthetic_observation_is_marked(clients):
    obs = {"observation_id": "obs_syn_1", "camera_id": "cam-y-01", "observed_at": "2026-11-28T04:00:00Z",
           "track_id": 3, "plate": {"status": "unreadable", "text": None, "raw": "", "confidence": 0.1, "votes": 1},
           "evidence": [], "synthetic": True}
    r = clients["admin"].post("/internal/v1/recognitions", json={"observations": [obs]}, headers=WORKER)
    assert r.json()["results"][0]["status"] == "accepted"
    db = SessionLocal()
    assert db.query(Recognition).filter_by(observation_id="obs_syn_1").one().synthetic is True
    db.close()


def test_synthetic_letter_blocked_by_default_and_marked_when_allowed(clients, smtp_server):  # noqa: F811
    sink, cert, mp = smtp_server
    mp.setenv("SSL_CERT_FILE", str(cert))
    admin = clients["admin"]
    admin.post("/api/v1/recipients", json={"name": "Команда", "module": "yellow", "address": "team@example.com"})
    _fixed(admin, "syn-2", synthetic=True)
    db = SessionLocal()
    delivery.process_due(db)
    d = db.query(Delivery).one()
    assert sink.messages == [] and d.status == "failed" and d.last_error == "test_data_not_sent"

    mp.setenv("UV_DELIVER_SYNTHETIC", "true")
    get_settings.cache_clear()
    _fixed(admin, "syn-3", synthetic=True)
    delivery.process_due(db)
    assert len(sink.messages) == 1
    msg = _parse(sink.messages[0][2])
    assert msg["Subject"].startswith("[СИНТ/ТЕСТ] ")
    assert msg.get_body(("plain",)).get_content().startswith("СИНТЕТИЧЕСКИЕ ИЛИ ТЕСТОВЫЕ ДАННЫЕ")
    db.close()
