"""Y2–Y6 через контракт событий: визиты, оба исхода, карточка, лента, доставка, идемпотентность."""
import io

from openpyxl import load_workbook

from tests.conftest import T0, event, evidence, make_zone, minutes, post_events


def _setup(clients):
    admin = clients["admin"]
    z = make_zone(admin, "cam-y-01", name="Школа №5", address="пр. Абая, 10")
    admin.post("/api/v1/recipients", json={"name": "Сотрудник", "module": "yellow", "address": "insp@example.com"})
    return admin, z


def _fixed_episode(admin, z, visit="v-fixed", text="123ABC02", t0=T0, camera="cam-y-01"):
    det_frame, det_crop = evidence(at=t0 + minutes(2)), evidence("plate_crop", at=t0 + minutes(2))
    fix_frame = evidence(at=t0 + minutes(3))
    evs = [
        event("visit.entered", camera=camera, zone=z["id"], visit=visit, at=t0, plate="pending", text=text),
        event("yellow.detected", camera=camera, zone=z["id"], visit=visit, at=t0 + minutes(2), text=text,
              evidence_list=[det_frame, det_crop], payload={"still_since": t0.isoformat(), "threshold_s": 120}),
        event("yellow.fixed", camera=camera, zone=z["id"], visit=visit, at=t0 + minutes(3), text=text,
              evidence_list=[fix_frame], payload={"detected_at": (t0 + minutes(2)).isoformat(),
                                                  "fixed_at": (t0 + minutes(3)).isoformat(), "fix_window_s": 60}),
    ]
    _fixed_episode.last = evs
    return post_events(admin, *evs)


def test_pass_through_is_visit_not_violation(clients):
    admin, z = _setup(clients)
    res = post_events(admin,
                      event("visit.entered", zone=z["id"], visit="v-pass", evidence_list=[evidence()]),
                      event("visit.left", zone=z["id"], visit="v-pass", at=T0 + minutes(0.2),
                            payload={"left_at": (T0 + minutes(0.2)).isoformat(), "duration_ms": 12000}))
    assert [r["status"] for r in res] == ["accepted", "accepted"]
    visits = clients["operator"].get("/api/v1/yellow/visits").json()["items"]
    assert visits[0]["status"] == "passed" and visits[0]["duration_ms"] == 12000
    assert visits[0]["camera"]["address"] == "ул. Тестовая, 1" and visits[0]["zone"]["name"] == "Школа №5"
    assert clients["operator"].get("/api/v1/yellow/violations").json()["total"] == 0


def test_resolved_outcome_has_no_card_mail(clients):
    admin, z = _setup(clients)
    res = post_events(admin,
                      event("visit.entered", zone=z["id"], visit="v-res"),
                      event("yellow.detected", zone=z["id"], visit="v-res", at=T0 + minutes(2),
                            evidence_list=[evidence()]),
                      event("yellow.resolved", zone=z["id"], visit="v-res", at=T0 + minutes(2.5),
                            payload={"left_at": (T0 + minutes(2.5)).isoformat()}))
    assert all(r["status"] == "accepted" for r in res)
    v = clients["operator"].get("/api/v1/yellow/violations").json()["items"][0]
    assert v["status"] == "resolved" and v["resolved_at"] and v["fixed_at"] is None
    assert clients["operator"].get("/api/v1/deliveries").json()["items"] == []
    kinds = [f["kind"] for f in clients["operator"].get("/api/v1/feed").json()["items"]]
    assert kinds == ["yellow.resolved", "yellow.detected"]


def test_fixed_outcome_card_feed_delivery(clients):
    admin, z = _setup(clients)
    assert all(r["status"] == "accepted" for r in _fixed_episode(admin, z))
    op = clients["operator"]
    v = op.get("/api/v1/yellow/violations").json()["items"][0]
    assert v["status"] == "fixed" and v["plate"]["text"] == "123ABC02"
    assert v["evidence_complete"] is True
    card = op.get(f"/api/v1/yellow/violations/{v['id']}").json()
    assert [s["kind"] for s in card["timeline"]] == ["entered", "still_since", "detected", "fixed"]
    kinds = {e["event_type"] for e in card["evidence"] if e["kind"] == "frame"}
    assert kinds == {"yellow.detected", "yellow.fixed"}  # Y4: ≥2 кадра в моменты обнаружения и фиксации
    assert card["deliveries"][0]["status"] == "pending"
    feed = op.get("/api/v1/feed").json()["items"]
    assert feed[0]["kind"] == "yellow.fixed" and feed[0]["severity"] == "alert"
    # сотрудник по умолчанию видит только зафиксированные
    assert clients["inspector"].get("/api/v1/yellow/violations").json()["total"] == 1


def test_idempotent_events(clients):
    admin, z = _setup(clients)
    e = event("visit.entered", zone=z["id"], visit="v-dup")
    assert post_events(admin, e)[0]["status"] == "accepted"
    assert post_events(admin, e)[0]["status"] == "duplicate"
    fixed = _fixed_episode(admin, z, visit="v-dup2")
    assert all(r["status"] == "accepted" for r in fixed)
    # повтор всей пачки (воркер не получил ответ) не создаёт второй карточки и второго письма
    assert [r["status"] for r in post_events(admin, *_fixed_episode.last)] == ["duplicate"] * 3
    assert len(clients["operator"].get("/api/v1/deliveries").json()["items"]) == 1
    assert clients["operator"].get("/api/v1/yellow/violations").json()["total"] == 1


def test_invalid_transitions_rejected(clients):
    admin, z = _setup(clients)
    r = post_events(admin, event("yellow.fixed", zone=z["id"], visit="v-x"))
    assert r[0] == {"event_id": r[0]["event_id"], "status": "rejected", "reason": "invalid_transition"}
    post_events(admin, event("visit.entered", zone=z["id"], visit="v-y"),
                event("yellow.detected", zone=z["id"], visit="v-y"),
                event("yellow.resolved", zone=z["id"], visit="v-y"))
    assert post_events(admin, event("yellow.fixed", zone=z["id"], visit="v-y"))[0]["reason"] == "invalid_transition"


def test_reject_reasons(clients):
    admin, z = _setup(clients)
    pz = make_zone(admin, "cam-p-01")
    assert post_events(admin, {"event_id": "x"})[0]["reason"] == "schema"
    assert post_events(admin, event("visit.entered", camera="cam-zz", zone=z["id"], visit="a"))[0]["reason"] == "unknown_camera"
    assert post_events(admin, event("visit.entered", zone=pz["id"], visit="a"))[0]["reason"] == "unknown_zone"
    assert post_events(admin, event("yellow.detected", camera="cam-p-01", zone=pz["id"], visit="a"))[0]["reason"] == "module_mismatch"
    bad = event("visit.entered", zone=z["id"], visit="a", evidence_list=[
        {"evidence_id": "evx", "kind": "frame", "path": "../../etc/passwd"}])
    assert post_events(admin, bad)[0]["reason"] == "bad_evidence_path"
    rejected = clients["operator"].get("/api/v1/yellow/events/rejected").json()["items"]
    assert len(rejected) >= 3


def test_unreadable_plate_and_incomplete_evidence(clients):
    admin, z = _setup(clients)
    post_events(admin,
                event("visit.entered", zone=z["id"], visit="v-u", plate="unreadable"),
                event("yellow.detected", zone=z["id"], visit="v-u", plate="unreadable", evidence_list=[evidence()]),
                event("yellow.fixed", zone=z["id"], visit="v-u", plate="unreadable",
                      evidence_list=[evidence(exists=False)]))
    v = clients["operator"].get("/api/v1/yellow/violations").json()["items"][0]
    assert v["plate"]["status"] == "unreadable" and v["plate"]["text"] is None
    assert v["evidence_complete"] is False
    card = clients["operator"].get(f"/api/v1/yellow/violations/{v['id']}").json()
    assert any(e["integrity"] == "missing" for e in card["evidence"])


def test_search_by_plate_normalized_and_period(clients):
    admin, z = _setup(clients)
    _fixed_episode(admin, z, visit="v-s1", text="777KZA02")
    _fixed_episode(admin, z, visit="v-s2", text="555ABC02", t0=T0 + minutes(60 * 24 * 3))
    op = clients["operator"]
    # кириллица и пробелы в запросе
    r = op.get("/api/v1/yellow/violations", params={"plate": "777 кza"}).json()
    assert r["total"] == 1 and r["items"][0]["plate"]["text"] == "777KZA02"
    r = op.get("/api/v1/yellow/violations", params={"from": "2026-11-28", "to": "2026-11-28"}).json()
    assert r["total"] == 1
    r = op.get("/api/v1/yellow/violations", params={"status": "fixed,resolved"}).json()
    assert r["total"] == 2
    assert op.get("/api/v1/yellow/violations", params={"status": "bogus"}).status_code == 422


def test_card_export_xlsx_contains_fields_and_images(clients):
    admin, z = _setup(clients)
    _fixed_episode(admin, z, visit="v-card")
    vid = clients["operator"].get("/api/v1/yellow/violations").json()["items"][0]["id"]
    r = clients["inspector"].get(f"/api/v1/yellow/violations/{vid}/export", params={"lang": "kk"})
    assert r.status_code == 200
    wb = load_workbook(io.BytesIO(r.content))
    ws = wb.active
    values = [c.value for row in ws.iter_rows() for c in row if c.value]
    assert "МТНБ" in values and "123ABC02" in values
    assert len(ws._images) >= 2


def test_review_by_inspector_audited(clients):
    admin, z = _setup(clients)
    _fixed_episode(admin, z, visit="v-rev")
    vid = clients["operator"].get("/api/v1/yellow/violations").json()["items"][0]["id"]
    assert clients["operator"].post(f"/api/v1/yellow/violations/{vid}/review",
                                    json={"decision": "confirmed"}).status_code == 403
    r = clients["inspector"].post(f"/api/v1/yellow/violations/{vid}/review",
                                  json={"decision": "confirmed", "manual_plate": "123abc02", "comment": "ok"})
    assert r.status_code == 200 and r.json()["review_status"] == "confirmed"
    assert r.json()["plate"]["raw"] == "123ABC02"  # исходный ответ OCR сохранён


def test_plate_updated_propagates(clients):
    admin, z = _setup(clients)
    post_events(admin, event("visit.entered", zone=z["id"], visit="v-pu", plate="pending"),
                event("yellow.detected", zone=z["id"], visit="v-pu", plate="pending"))
    post_events(admin, event("plate.updated", zone=z["id"], visit="v-pu", text="111AAA01"))
    v = clients["operator"].get("/api/v1/yellow/violations").json()["items"][0]
    assert v["plate"] == {"status": "read", "text": "111AAA01", "raw": "111AAA01", "confidence": 0.9, "votes": 5}


def test_uncertain_marks_review(clients):
    admin, z = _setup(clients)
    post_events(admin, event("visit.entered", zone=z["id"], visit="v-unc"),
                event("visit.uncertain", zone=z["id"], visit="v-unc", payload={"reason": "stream_gap"}))
    v = clients["operator"].get("/api/v1/yellow/visits").json()["items"][0]
    assert v["needs_review"] is True and v["review_reason"] == "stream_gap"
