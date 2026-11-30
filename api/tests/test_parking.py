"""P1–P4: тариф по таблице PDF, двойная проверка суммы, кабинет, журнал, экспорт."""
import io

import pytest
from openpyxl import load_workbook

from app import tariff
from tests.conftest import T0, evidence, event, iso, make_zone, minutes, post_events

MIN = 60_000

# Smart Parking §4.2 — все шесть строк + дополнительные границы из TEST_PLAN
PDF_TABLE = [
    (15 * MIN, 0, 0),
    (16 * MIN, 1 * MIN, 100),
    (75 * MIN, 60 * MIN, 100),
    (76 * MIN, 61 * MIN, 200),
    (135 * MIN, 120 * MIN, 200),
    (185 * MIN, 170 * MIN, 300),
    (0, 0, 0),
    (15 * MIN - 1, 0, 0),
    (15 * MIN + 1, 1, 100),
    (75 * MIN + 1, 60 * MIN + 1, 200),
]


@pytest.mark.parametrize("duration,paid,amount", PDF_TABLE)
def test_tariff_pdf_table(duration, paid, amount):
    r = tariff.compute(duration, 15 * MIN, 100)
    assert (r.paid_ms, r.amount_kzt) == (paid, amount)


def test_tariff_negative_rejected():
    with pytest.raises(ValueError):
        tariff.compute(-1, 15 * MIN, 100)


def _setup(clients):
    admin = clients["admin"]
    z = make_zone(admin, "cam-p-01", name="Платная зона А")
    uid = next(u["id"] for u in admin.get("/api/v1/users").json()["items"] if u["username"] == "recipient")
    admin.post("/api/v1/recipients", json={"name": "Команда", "module": "parking",
                                           "address": "team@example.com", "user_id": uid, "locale": "kk"})
    return admin, z


def _close(admin, z, visit, dur_min, *, amount=None, paid=None, scale=1, text="321XYZ02", version=1, t0=T0):
    real_ms = round(dur_min * MIN)
    dur = real_ms * scale
    r = tariff.compute(dur, 15 * MIN, 100)
    exit_ = t0 + minutes(dur_min)
    return post_events(
        admin,
        event("visit.entered", camera="cam-p-01", zone=z["id"], visit=visit, at=t0, text=text,
              evidence_list=[evidence(at=t0)], time_scale=scale),
        event("parking.session_closed", camera="cam-p-01", zone=z["id"], visit=visit, at=exit_, text=text,
              evidence_list=[evidence(at=exit_)], time_scale=scale,
              payload={"entry_at": iso(t0), "exit_at": iso(exit_), "duration_ms": dur,
                       "real_duration_ms": real_ms,
                       "paid_ms": r.paid_ms if paid is None else paid,
                       "amount_kzt": r.amount_kzt if amount is None else amount,
                       "tariff": {"free_ms": 15 * MIN, "rate_kzt": 100, "version": version}}),
    )


def test_free_and_paid_sessions_flow(clients):
    admin, z = _setup(clients)
    assert [r["status"] for r in _close(admin, z, "p-free", 10)] == ["accepted", "accepted"]
    assert [r["status"] for r in _close(admin, z, "p-paid", 76, text="999BBB02")] == ["accepted", "accepted"]
    op = clients["operator"]
    rows = {s["id"]: s for s in op.get("/api/v1/parking/sessions").json()["items"]}
    assert rows["p-free"]["amount_kzt"] == 0 and rows["p-free"]["delivery_status"] == "pending"
    assert rows["p-paid"]["amount_kzt"] == 200 and rows["p-paid"]["paid_ms"] == 61 * MIN
    detail = op.get("/api/v1/parking/sessions/p-paid").json()
    calc = detail["calculation"]
    assert calc["billable_hours"] == 2 and calc["matches_stored"] is True
    assert len([e for e in detail["evidence"] if e["kind"] == "frame"]) == 2  # кадры въезда и выезда
    # кабинет получателя: обе записи, сумма за период
    cab = clients["recipient"].get("/api/v1/cabinet/records").json()
    assert cab["total"] == 2 and cab["amount_total_kzt"] == 200
    assert clients["recipient2"].get("/api/v1/cabinet/records").json()["total"] == 0
    # письмо ставится в очередь и для 0 ₸
    ds = op.get("/api/v1/deliveries").json()["items"]
    assert {d["object_id"] for d in ds} == {"p-free", "p-paid"}


def test_wrong_amount_is_rejected(clients):
    admin, z = _setup(clients)
    res = _close(admin, z, "p-bad", 76, amount=100)
    assert res[1]["reason"] == "tariff_mismatch"
    s = clients["operator"].get("/api/v1/parking/sessions/p-bad").json()
    assert s["status"] == "open" and s["amount_kzt"] is None


def test_tariff_version_mismatch(clients):
    admin, z = _setup(clients)
    admin.put("/api/v1/settings/parking", json={"free_min": 10, "rate_kzt": 300})  # версия 2
    res = _close(admin, z, "p-ver", 30, version=2)  # событие заявляет F=15/R=100 с версией 2
    assert res[1]["reason"] == "tariff_version_mismatch"
    assert _close(admin, z, "p-ver1", 30, version=1)[1]["status"] == "accepted"


def test_time_scale_demo(clients):
    admin, z = _setup(clients)
    # 2 реальные минуты при ×60 = 2 расчётных часа → (120−15)=105 мин → 2 ч → 200 ₸
    assert _close(admin, z, "p-scale", 2, scale=60)[1]["status"] == "accepted"
    s = clients["operator"].get("/api/v1/parking/sessions/p-scale").json()
    assert s["time_scale"] == 60 and s["real_duration_ms"] == 2 * MIN and s["amount_kzt"] == 200
    # ускорение, не совпадающее с реальным временем, отклоняется
    bad = post_events(admin, event("parking.session_closed", camera="cam-p-01", zone=z["id"], visit="p-sc2",
                                   time_scale=60, payload={
                                       "entry_at": iso(T0), "exit_at": iso(T0 + minutes(2)),
                                       "duration_ms": 2 * MIN, "paid_ms": 0, "amount_kzt": 0,
                                       "tariff": {"free_ms": 15 * MIN, "rate_kzt": 100}}))
    assert bad[0]["reason"] == "duration_mismatch"


def test_negative_duration_rejected(clients):
    admin, z = _setup(clients)
    res = post_events(admin, event("parking.session_closed", camera="cam-p-01", zone=z["id"], visit="p-neg",
                                   payload={"entry_at": iso(T0), "exit_at": iso(T0 - minutes(1)),
                                            "duration_ms": 0, "paid_ms": 0, "amount_kzt": 0,
                                            "tariff": {"free_ms": 15 * MIN, "rate_kzt": 100}}))
    assert res[0]["reason"] == "negative_duration"


def test_journal_search_filters_and_export_match(clients):
    admin, z = _setup(clients)
    _close(admin, z, "p-a", 20, text="111AAA02")
    _close(admin, z, "p-b", 200, text="222BBB02", t0=T0 + minutes(60 * 24 * 2))
    op = clients["operator"]
    q = {"plate": "111 ааа", "from": "2026-11-28", "to": "2026-11-28"}
    table = op.get("/api/v1/parking/sessions", params=q).json()
    assert table["total"] == 1 and table["items"][0]["id"] == "p-a"
    r = op.get("/api/v1/parking/sessions/export", params={**q, "lang": "ru"})
    ws = load_workbook(io.BytesIO(r.content)).active
    plates = [row[0] for row in ws.iter_rows(values_only=True) if row and row[0] and "AAA" in str(row[0])]
    assert plates == ["111AAA02"]
    assert op.get("/api/v1/parking/sessions", params={"delivery_status": "pending"}).json()["total"] == 2
    assert op.get("/api/v1/parking/sessions", params={"delivery_status": "sent"}).json()["total"] == 0


def test_occupancy_and_analytics(clients):
    admin, z = _setup(clients)
    admin.put("/api/v1/settings/parking", json={"free_min": 15, "rate_kzt": 100, "capacity": 10})
    post_events(admin, event("visit.entered", camera="cam-p-01", zone=z["id"], visit="p-open"))
    _close(admin, z, "p-c", 76)
    occ = clients["operator"].get("/api/v1/parking/occupancy").json()
    assert occ["occupied"] == 1 and occ["free_estimate"] == 9 and occ["estimate"] is True
    an = clients["operator"].get("/api/v1/parking/analytics", params={"from": "2026-11-28", "to": "2026-11-28"}).json()
    assert an["totals"]["sessions"] == 1 and an["totals"]["amount_kzt"] == 200
    assert sum(h["avg_occupied"] for h in an["by_hour"]) == pytest.approx(76 / 60, abs=0.01)
