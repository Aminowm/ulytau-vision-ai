"""Совместимость с конвертом, который формирует cv/events.py (ветка ai/codex, f42a637).

Конверты повторяют ZoneVisit.emit(): ID в Crockford base32 (26 символов), payload из leave()/inside(),
parking.session_closed = asdict(Charge) + real_duration_ms + asdict(Tariff). Это фикстуры формы,
а не результаты распознавания.
"""
from datetime import timedelta

from tests.conftest import T0, evidence, iso, make_zone, minutes, post_events

ID = "01JDX3Z8K9M2N4P6Q8R0S2T4V6"  # 26 символов Crockford, как event_identifier()


def worker_event(type_, *, n, camera, zone, visit, at, payload, ev=None, plate="123ABC02", scale=1):
    return {
        "schema": "ulytau.event.v1",
        "event_id": f"{ID[:-3]}{n:03d}",
        "type": type_,
        "camera_id": camera,
        "camera_epoch": 2,
        "zone_id": zone,
        "zone_version": 1,
        "settings_version": 1,
        "visit_id": visit,
        "observed_at": iso(at),
        "media_time_ms": 1234,
        "source_kind": "file",
        "time_scale": scale,
        "track": {"track_id": 3, "bbox": [0.31, 0.52, 0.48, 0.81]},
        "plate": {"status": "read" if plate else "unreadable", "text": plate, "raw": plate or "8?X",
                  "confidence": 0.83, "votes": 4},
        "evidence": ev or [],
        "payload": payload,
    }


def test_yellow_sequence_as_emitted_by_worker(clients):
    admin = clients["admin"]
    z = make_zone(admin, "cam-y-01")["id"]
    v = "0F3K9M2N4P6Q8R0S2T4V6W8X0Y"
    t_det, t_fix = T0 + minutes(2.02), T0 + minutes(3.02)
    res = post_events(
        admin,
        worker_event("visit.entered", n=1, camera="cam-y-01", zone=z, visit=v, at=T0,
                     payload={"entered_at": iso(T0)}, ev=[evidence(at=T0)], plate=None),
        worker_event("plate.updated", n=2, camera="cam-y-01", zone=z, visit=v, at=T0 + minutes(0.1), payload={}),
        worker_event("yellow.detected", n=3, camera="cam-y-01", zone=z, visit=v, at=t_det,
                     payload={"still_since": iso(T0 + timedelta(seconds=1)), "threshold_s": 120},
                     ev=[evidence(at=t_det), evidence("plate_crop", at=t_det)]),
        worker_event("yellow.fixed", n=4, camera="cam-y-01", zone=z, visit=v, at=t_fix,
                     payload={"detected_at": iso(t_det), "fixed_at": iso(t_fix), "fix_window_s": 60,
                              "evidence_incomplete": True},
                     ev=[evidence(at=t_fix)]),
        worker_event("visit.left", n=5, camera="cam-y-01", zone=z, visit=v, at=t_fix + minutes(1),
                     payload={"entered_at": iso(T0), "left_at": iso(t_fix + minutes(1)), "duration_ms": 242_400},
                     ev=[evidence(at=t_fix + minutes(1))]),
    )
    assert [r["status"] for r in res] == ["accepted"] * 5, res
    viol = clients["operator"].get("/api/v1/yellow/violations").json()["items"][0]
    assert viol["status"] == "fixed"
    # Воркер сообщил, что номер на кадрах обнаружения/фиксации не подтверждён → карточка неполная
    assert viol["evidence_complete"] is False
    visit = clients["operator"].get("/api/v1/yellow/visits").json()["items"][0]
    assert visit["status"] == "fixed" and visit["duration_ms"] == 242_400


def test_yellow_departure_after_deadline_without_frame(clients):
    """domain.YellowVisit.leave(): уход после срока без кадра присутствия → visit.uncertain, без fixed."""
    admin = clients["admin"]
    z = make_zone(admin, "cam-y-01")["id"]
    v = "1F3K9M2N4P6Q8R0S2T4V6W8X0Y"
    res = post_events(
        admin,
        worker_event("visit.entered", n=11, camera="cam-y-01", zone=z, visit=v, at=T0, payload={}),
        worker_event("yellow.detected", n=12, camera="cam-y-01", zone=z, visit=v, at=T0 + minutes(2), payload={}),
        worker_event("visit.uncertain", n=13, camera="cam-y-01", zone=z, visit=v, at=T0 + minutes(4),
                     payload={"reason": "identity_lost", "gap_from": iso(T0 + minutes(2.5)), "gap_to": iso(T0 + minutes(4))}),
        worker_event("visit.left", n=14, camera="cam-y-01", zone=z, visit=v, at=T0 + minutes(4), payload={}),
    )
    assert [r["status"] for r in res] == ["accepted"] * 4
    viol = clients["operator"].get("/api/v1/yellow/violations").json()["items"][0]
    assert viol["status"] == "detected" and viol["fixed_at"] is None
    card = clients["operator"].get(f"/api/v1/yellow/violations/{viol['id']}").json()
    assert card["visit"]["needs_review"] is True and card["visit"]["review_reason"] == "identity_lost"
    assert clients["operator"].get("/api/v1/deliveries").json()["items"] == []


def test_parking_closed_as_emitted_by_worker(clients):
    admin = clients["admin"]
    z = make_zone(admin, "cam-p-01")["id"]
    v = "2F3K9M2N4P6Q8R0S2T4V6W8X0Y"
    exit_ = T0 + timedelta(milliseconds=3333)
    # Технический прогон Codex: 3333 мс при ×300 → 999900 мс, платно 99900 мс, 100 ₸
    res = post_events(
        admin,
        worker_event("visit.entered", n=21, camera="cam-p-01", zone=z, visit=v, at=T0, scale=300,
                     payload={"entered_at": iso(T0)}, ev=[evidence(at=T0)]),
        worker_event("parking.session_closed", n=22, camera="cam-p-01", zone=z, visit=v, at=exit_, scale=300,
                     payload={"entry_at": iso(T0), "exit_at": iso(exit_), "duration_ms": 999_900, "paid_ms": 99_900,
                              "amount_kzt": 100, "real_duration_ms": 3333,
                              "tariff": {"free_ms": 900_000, "rate_kzt": 100, "version": 1}},
                     ev=[evidence(at=T0), evidence(at=exit_)]),
        worker_event("visit.left", n=23, camera="cam-p-01", zone=z, visit=v, at=exit_, scale=300,
                     payload={"entered_at": iso(T0), "left_at": iso(exit_), "duration_ms": 3333}),
    )
    assert [r["status"] for r in res] == ["accepted"] * 3, res
    s = clients["operator"].get(f"/api/v1/parking/sessions/{v}").json()
    assert s["status"] == "closed" and s["amount_kzt"] == 100 and s["time_scale"] == 300
    assert s["calculation"]["matches_stored"] is True


def test_parking_left_without_charge_goes_to_review(clients):
    """domain.ParkingSession.close(): при разрыве/неизвестном въезде charge=None → session_closed не приходит."""
    admin = clients["admin"]
    z = make_zone(admin, "cam-p-01")["id"]
    v = "3F3K9M2N4P6Q8R0S2T4V6W8X0Y"
    res = post_events(
        admin,
        worker_event("visit.entered", n=31, camera="cam-p-01", zone=z, visit=v, at=T0, payload={}),
        worker_event("visit.uncertain", n=32, camera="cam-p-01", zone=z, visit=v, at=T0 + minutes(1),
                     payload={"reason": "stream_gap", "gap_from": iso(T0), "gap_to": None}),
        worker_event("visit.left", n=33, camera="cam-p-01", zone=z, visit=v, at=T0 + minutes(30),
                     payload={"entered_at": iso(T0), "left_at": iso(T0 + minutes(30)), "duration_ms": 1_800_000}),
    )
    assert [r["status"] for r in res] == ["accepted"] * 3
    s = clients["operator"].get(f"/api/v1/parking/sessions/{v}").json()
    assert s["status"] == "review" and s["amount_kzt"] is None and s["review_reason"] == "stream_gap"
    assert clients["operator"].get("/api/v1/parking/sessions", params={"status": "review"}).json()["total"] == 1
    # Ни кабинета, ни письма без начисления
    assert clients["operator"].get("/api/v1/deliveries").json()["items"] == []
    # Поздний session_closed после выезда без начисления не принимается
    late = post_events(admin, worker_event("parking.session_closed", n=34, camera="cam-p-01", zone=z, visit=v,
                                           at=T0 + minutes(30), payload={}))
    assert late[0]["reason"] == "invalid_transition"


def test_shared_evidence_id_across_recognition_and_events(clients):
    """cv/worker.py: recognition() сохраняет кадр раньше событий зоны; Store.frame() кэширует его,
    поэтому yellow.detected ссылается на тот же evidence_id. Кадр должен попасть в карточку."""
    from tests.conftest import WORKER

    admin = clients["admin"]
    z = make_zone(admin, "cam-y-01")["id"]
    v = "4F3K9M2N4P6Q8R0S2T4V6W8X0Y"
    shared_det, shared_fix = evidence(at=T0 + minutes(2)), evidence(at=T0 + minutes(3))
    for n, ref in ((1, shared_det), (2, shared_fix)):
        r = admin.post("/internal/v1/recognitions", headers=WORKER, json={"observations": [{
            "observation_id": f"OBS{n}", "camera_id": "cam-y-01", "observed_at": ref["captured_at"],
            "track_id": 3, "plate": {"status": "read", "text": "123ABC02", "confidence": 0.9}, "evidence": [ref]}]})
        assert r.json()["results"][0]["status"] == "accepted"
    res = post_events(
        admin,
        worker_event("visit.entered", n=41, camera="cam-y-01", zone=z, visit=v, at=T0, payload={}),
        worker_event("yellow.detected", n=42, camera="cam-y-01", zone=z, visit=v, at=T0 + minutes(2),
                     payload={"threshold_s": 120}, ev=[shared_det]),
        worker_event("yellow.fixed", n=43, camera="cam-y-01", zone=z, visit=v, at=T0 + minutes(3),
                     payload={"fix_window_s": 60}, ev=[shared_det, shared_fix]),
    )
    assert [r["status"] for r in res] == ["accepted"] * 3
    viol = clients["operator"].get("/api/v1/yellow/violations").json()["items"][0]
    assert viol["evidence_complete"] is True
    card = clients["operator"].get(f"/api/v1/yellow/violations/{viol['id']}").json()
    assert {e["event_type"] for e in card["evidence"]} == {"yellow.detected", "yellow.fixed"}
    assert len(card["evidence"]) == 2  # без дублей одного кадра
    rec = clients["operator"].get("/api/v1/recognitions").json()["items"]
    assert len(rec) == 2 and all(r["frame_url"] for r in rec)


def test_worker_journal_file_is_never_served_as_evidence(clients):
    admin = clients["admin"]
    z = make_zone(admin, "cam-y-01")["id"]
    bad = worker_event("visit.entered", n=51, camera="cam-y-01", zone=z, visit="5X", at=T0, payload={},
                       ev=[{"evidence_id": "EVBAD", "kind": "frame", "path": "worker.sqlite3"}])
    assert post_events(admin, bad)[0]["reason"] == "bad_evidence_path"
