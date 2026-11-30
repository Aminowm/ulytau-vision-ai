"""Y6: аналитика против ручного эталона (две камеры, повторный номер, оба исхода, неизвестный номер,
переход через полночь, пустой период) = ответ API = XLSX. Доставка: отказ → failed → повтор → sent."""
import io
from datetime import timedelta

from openpyxl import load_workbook

from app.db import SessionLocal
from app.services import delivery
from tests.conftest import T0, event, evidence, make_zone, minutes, post_events


def _episode(admin, zone, camera, visit, at, outcome, text="123ABC02", plate="read"):
    evs = [event("visit.entered", camera=camera, zone=zone, visit=visit, at=at, plate=plate, text=text),
           event("yellow.detected", camera=camera, zone=zone, visit=visit, at=at + minutes(2), plate=plate, text=text,
                 evidence_list=[evidence(at=at + minutes(2))])]
    if outcome == "fixed":
        evs.append(event("yellow.fixed", camera=camera, zone=zone, visit=visit, at=at + minutes(3), plate=plate,
                         text=text, evidence_list=[evidence(at=at + minutes(3))]))
    elif outcome == "resolved":
        evs.append(event("yellow.resolved", camera=camera, zone=zone, visit=visit, at=at + minutes(2.5),
                         plate=plate, text=text))
    assert all(r["status"] == "accepted" for r in post_events(admin, *evs))


def _dataset(clients):
    admin = clients["admin"]
    z1 = make_zone(admin, "cam-y-01")["id"]
    z2 = make_zone(admin, "cam-y-02")["id"]
    # 28.11 09:00 local: камера 1 — фиксировано 777, устранено 111
    _episode(admin, z1, "cam-y-01", "a1", T0, "fixed", "777AAA02")
    _episode(admin, z1, "cam-y-01", "a2", T0 + minutes(30), "resolved", "111BBB02")
    # 28.11 23:58 local (18:58Z) → обнаружено 29.11 00:00 local: переход через полночь
    _episode(admin, z2, "cam-y-02", "a3", T0 + timedelta(hours=14, minutes=58), "fixed", "777AAA02")
    # 29.11: нечитаемый номер, фиксировано; и ещё одно в отсчёте (detected)
    _episode(admin, z2, "cam-y-02", "a4", T0 + timedelta(days=1, hours=2), "fixed", plate="unreadable")
    _episode(admin, z1, "cam-y-01", "a5", T0 + timedelta(days=1, hours=3), "detected", "888CCC02")
    return admin


def test_yellow_analytics_matches_manual_reference(clients):
    _dataset(clients)
    r = clients["operator"].get("/api/v1/yellow/analytics",
                                params={"from": "2026-11-28", "to": "2026-11-30", "granularity": "day"}).json()
    assert r["totals"] == {"total": 5, "detected": 1, "resolved": 1, "fixed": 3}
    assert r["resolved_share"] == {"numerator": 1, "denominator": 4, "value": 0.25}
    series = {s["bucket"]: s["total"] for s in r["series"]}
    assert series == {"2026-11-28": 2, "2026-11-29": 3, "2026-11-30": 0}  # пустой день = 0
    assert {c["camera_id"]: c["total"] for c in r["by_camera"]} == {"cam-y-01": 3, "cam-y-02": 2}
    hours = {h["hour"]: h["total"] for h in r["by_hour"] if h["total"]}
    assert hours == {9: 2, 0: 1, 11: 1, 12: 1}  # местное время UTC+5
    # повторный нарушитель — только уверенно прочитанный номер с ≥2 фиксациями
    assert [(o["plate"], o["count"]) for o in r["repeat_offenders"]] == [("777AAA02", 2)]
    # неделя
    w = clients["operator"].get("/api/v1/yellow/analytics",
                                params={"from": "2026-11-23", "to": "2026-11-29", "granularity": "week"}).json()
    assert w["series"] == [{"bucket": "2026-11-23", "total": 5, "detected": 1, "resolved": 1, "fixed": 3}]


def test_empty_period_has_no_data_share(clients):
    r = clients["operator"].get("/api/v1/yellow/analytics", params={"from": "2025-01-01", "to": "2025-01-02"}).json()
    assert r["totals"]["total"] == 0 and r["resolved_share"]["value"] is None


def test_summary_xlsx_equals_api(clients):
    _dataset(clients)
    params = {"from": "2026-11-28", "to": "2026-11-30", "lang": "ru"}
    api = clients["operator"].get("/api/v1/yellow/analytics", params=params).json()
    r = clients["operator"].get("/api/v1/yellow/reports/summary", params=params)
    assert r.status_code == 200
    wb = load_workbook(io.BytesIO(r.content))
    summary = {row[0]: row[1] for row in wb.worksheets[0].iter_rows(values_only=True) if row and row[0]}
    assert summary["Всего нарушений (обнаружено)"] == api["totals"]["total"]
    assert summary["зафиксировано"] == api["totals"]["fixed"]
    assert "25.0% (1/4)" in summary["Доля устранённых за отведённое время"]
    by_cam = {row[0]: row[1] for row in wb.worksheets[2].iter_rows(min_row=2, values_only=True) if row[0]}
    assert by_cam == {c["name"]: c["total"] for c in api["by_camera"]}


def test_delivery_failure_then_retry_single_message(clients):
    admin = clients["admin"]
    admin.post("/api/v1/recipients", json={"name": "Сотрудник", "module": "yellow", "address": "insp@example.com"})
    z = make_zone(admin, "cam-y-01")["id"]
    _episode(admin, z, "cam-y-01", "d1", T0, "fixed", "777AAA02")

    sent = []

    def broken(_msg):
        raise ConnectionRefusedError("smtp down")

    delivery.set_transport(broken)
    db = SessionLocal()
    assert delivery.process_due(db) == 1
    d = clients["operator"].get("/api/v1/deliveries").json()["items"][0]
    assert d["status"] == "failed" and "smtp down" in d["last_error"] and d["attempts"] == 1

    delivery.set_transport(sent.append)
    assert clients["operator"].post(f"/api/v1/deliveries/{d['id']}/retry").status_code == 200
    delivery.process_due(db)
    db.close()
    d = clients["operator"].get("/api/v1/deliveries").json()["items"][0]
    assert d["status"] == "sent" and len(sent) == 1
    msg = sent[0]
    assert msg["To"] == "insp@example.com"
    assert msg["Message-ID"].startswith("<evt_")
    body = msg.get_body(("plain",)).get_content()
    assert "777AAA02" in body and "https://demo.example/yellow/violations/" in body
    assert any(p.get_content_type() == "image/jpeg" for p in msg.iter_attachments())
    assert clients["operator"].post(f"/api/v1/deliveries/{d['id']}/retry").status_code == 409


def test_parking_mail_has_all_p3_fields_in_kk(clients):
    from tests.test_parking import _close, _setup

    admin, z = _setup(clients)
    _close(admin, z, "pm1", 76, text="999BBB02")
    sent = []
    delivery.set_transport(sent.append)
    db = SessionLocal()
    delivery.process_due(db)
    db.close()
    body = sent[0].get_body(("plain",)).get_content()
    for needle in ("999BBB02", "Платная зона А", "Кіру", "Шығу", "1 сағ 16 мин", "1 сағ 1 мин", "200 ₸"):
        assert needle in body, needle
    assert len(list(sent[0].iter_attachments())) == 2  # кадры въезда и выезда
