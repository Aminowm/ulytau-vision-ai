"""M16: целостность при коллизии идентификаторов визитов (восстановление копии без состояния воркера)."""
from datetime import timedelta

from tests.conftest import T0, WORKER, event, evidence, make_zone, post_events

PAY = {"entry_at": "2026-11-28T04:00:00Z", "exit_at": "2026-11-28T04:05:00Z", "duration_ms": 300_000,
       "real_duration_ms": 300_000, "paid_ms": 0, "amount_kzt": 0,
       "tariff": {"free_ms": 15 * 60_000, "rate_kzt": 100, "version": 1}}


def _closed_parking(admin, visit="col-p"):
    z = make_zone(admin, "cam-p-01")["id"]
    res = post_events(admin, event("visit.entered", camera="cam-p-01", zone=z, visit=visit, evidence_list=[evidence()]),
                      event("parking.session_closed", camera="cam-p-01", zone=z, visit=visit,
                            at=T0 + timedelta(minutes=5), evidence_list=[evidence(at=T0 + timedelta(minutes=5))],
                            payload=PAY))
    assert [r["status"] for r in res] == ["accepted", "accepted"]
    return z


def test_colliding_entry_does_not_rewrite_closed_parking_session(clients):
    admin = clients["admin"]
    z = _closed_parking(admin)
    before = admin.get("/api/v1/parking/sessions/col-p").json()
    later = T0 + timedelta(days=3)
    res = post_events(admin, event("visit.entered", camera="cam-p-01", zone=z, visit="col-p", at=later))
    assert res[0]["status"] == "rejected" and res[0]["reason"] == "visit_closed"
    after = admin.get("/api/v1/parking/sessions/col-p").json()
    assert (after["entry_at"], after["exit_at"], after["amount_kzt"], after["status"]) == \
           (before["entry_at"], before["exit_at"], before["amount_kzt"], "closed")
    assert after["exit_at"] >= after["entry_at"]


def test_colliding_entry_does_not_reopen_finished_yellow_visit(clients):
    admin = clients["admin"]
    z = make_zone(admin, "cam-y-01")["id"]
    post_events(admin, event("visit.entered", zone=z, visit="col-y"),
                event("visit.left", zone=z, visit="col-y", at=T0 + timedelta(seconds=4)))
    before = admin.get("/api/v1/yellow/visits/col-y").json()
    assert before["status"] == "passed"
    res = post_events(admin, event("visit.entered", zone=z, visit="col-y", at=T0 + timedelta(days=3)))
    assert res[0]["reason"] == "visit_closed"
    after = admin.get("/api/v1/yellow/visits/col-y").json()
    assert (after["entered_at"], after["left_at"], after["status"]) == (before["entered_at"], before["left_at"], "passed")


def test_repeated_entry_of_open_session_is_still_accepted(clients):
    admin = clients["admin"]
    z = make_zone(admin, "cam-p-01")["id"]
    res = post_events(admin, event("visit.entered", camera="cam-p-01", zone=z, visit="open-p"),
                      event("visit.entered", camera="cam-p-01", zone=z, visit="open-p", at=T0 + timedelta(seconds=1)))
    assert [r["status"] for r in res] == ["accepted", "accepted"]


def test_camera_config_reports_highest_accepted_epoch(clients):
    admin = clients["admin"]
    cfg = admin.get("/internal/v1/cameras/cam-p-01/config", headers=WORKER).json()
    assert cfg["camera"]["epoch_floor"] == 0
    z = make_zone(admin, "cam-p-01")["id"]
    post_events(admin, event("visit.entered", camera="cam-p-01", zone=z, visit="ep-1", camera_epoch=7))
    post_events(admin, event("visit.entered", camera="cam-p-01", zone=z, visit="ep-2", camera_epoch=3))
    cfg = admin.get("/internal/v1/cameras/cam-p-01/config", headers=WORKER).json()
    assert cfg["camera"]["epoch_floor"] == 7
    assert admin.get("/internal/v1/cameras/cam-y-01/config", headers=WORKER).json()["camera"]["epoch_floor"] == 0
