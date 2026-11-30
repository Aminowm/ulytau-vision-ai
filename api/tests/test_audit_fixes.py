"""Регрессии по независимому аудиту (D2, D3, D5, журналы доступа, хранение кадров, права каталога)."""
import logging
import stat
import threading
import time
from datetime import timedelta

from fastapi.testclient import TestClient

from app.config import get_settings
from app.db import SessionLocal
from app.logsafe import RedactQuery, redact_path
from app.models import Delivery, Evidence, utcnow
from app.services import delivery, retention
from tests.conftest import T0, event, evidence, make_zone, minutes, post_events


# ───────────── D2: незавершённая стоянка без выдуманного выезда ─────────────

def test_uncertain_open_session_not_counted_as_occupied(clients):
    admin = clients["admin"]
    admin.put("/api/v1/settings/parking", json={"free_min": 15, "rate_kzt": 100, "capacity": 10})
    z = make_zone(admin, "cam-p-01")["id"]
    post_events(admin,
                event("visit.entered", camera="cam-p-01", zone=z, visit="po-ok"),
                event("visit.entered", camera="cam-p-01", zone=z, visit="po-gap"),
                event("visit.uncertain", camera="cam-p-01", zone=z, visit="po-gap",
                      payload={"reason": "identity_lost", "gap_from": "2026-11-28T04:00:00Z", "gap_to": None}))
    occ = clients["operator"].get("/api/v1/parking/occupancy").json()
    assert (occ["occupied"], occ["uncertain"], occ["free_estimate"]) == (1, 1, 9)
    s = clients["operator"].get("/api/v1/parking/sessions/po-gap").json()
    # ни выезда, ни суммы, ни письма — только пометка для оператора
    assert s["status"] == "open" and s["needs_review"] and s["exit_at"] is None and s["amount_kzt"] is None
    assert clients["operator"].get("/api/v1/deliveries").json()["items"] == []
    an = clients["operator"].get("/api/v1/parking/analytics", params={"from": "2026-11-28", "to": "2026-11-28"}).json()
    assert an["totals"]["sessions"] == 0  # незавершённые не попадают в начисления


# ───────────── D3: SSE закрывается после отзыва сессии ─────────────

def _stream_until_closed(app, cookies, revoke) -> bool:
    """True, если поток закрылся сервером после revoke() (не позже 10 с)."""
    c = TestClient(app)
    c.cookies = cookies
    done = threading.Event()

    def reader():
        with c.stream("GET", "/api/v1/feed/stream") as r:
            assert r.status_code == 200
            for _ in r.iter_lines():
                pass
        done.set()

    t = threading.Thread(target=reader, daemon=True)
    t.start()
    time.sleep(1.5)
    assert not done.is_set()  # поток жив, пока сессия действительна
    revoke()
    return done.wait(10)


def test_sse_closes_after_logout(app_env, clients):
    app, _ = app_env
    op = clients["operator"]
    assert _stream_until_closed(app, op.cookies, lambda: op.post("/api/v1/auth/logout"))


def test_sse_closes_after_deactivation_and_password_change(app_env, clients):
    app, _ = app_env
    insp = clients["inspector"]
    iid = insp.get("/api/v1/auth/me").json()["user"]["id"]
    assert _stream_until_closed(app, insp.cookies,
                                lambda: clients["admin"].patch(f"/api/v1/users/{iid}", json={"is_active": False}))
    op = clients["operator"]
    oid = op.get("/api/v1/auth/me").json()["user"]["id"]
    assert _stream_until_closed(app, op.cookies,
                                lambda: clients["admin"].patch(f"/api/v1/users/{oid}",
                                                               json={"password": "another-pass-123"}))


# ───────────── D5: одно задание — одна отправка при нескольких процессах ─────────────

def _fixed_with_recipient(admin):
    admin.post("/api/v1/recipients", json={"name": "S", "module": "yellow", "address": "s@example.com"})
    z = make_zone(admin, "cam-y-01")["id"]
    post_events(admin, event("visit.entered", zone=z, visit="vd-1"),
                event("yellow.detected", zone=z, visit="vd-1"), event("yellow.fixed", zone=z, visit="vd-1"))


def test_concurrent_runners_send_once(clients):
    _fixed_with_recipient(clients["admin"])
    sent, lock = [], threading.Lock()

    def slow(msg):
        time.sleep(0.4)
        with lock:
            sent.append(msg["Message-ID"])

    delivery.set_transport(slow)
    barrier = threading.Barrier(4)

    def run():
        db = SessionLocal()
        try:
            barrier.wait()
            delivery.process_due(db)
        finally:
            db.close()

    threads = [threading.Thread(target=run) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(15)
    assert len(sent) == 1
    d = clients["operator"].get("/api/v1/deliveries").json()["items"][0]
    assert d["status"] == "sent" and d["attempts"] == 1


def test_active_lease_is_respected_and_expires(clients):
    _fixed_with_recipient(clients["admin"])
    db = SessionLocal()
    d = db.query(Delivery).one()
    d.lease_owner, d.lease_until = "other-process", utcnow() + timedelta(minutes=1)
    db.commit()
    sent = []
    delivery.set_transport(sent.append)
    assert delivery.process_due(db) == 0 and sent == []  # чужая аренда действует
    d.lease_until = utcnow() - timedelta(seconds=1)  # процесс-владелец упал
    db.commit()
    assert delivery.process_due(db) == 1 and len(sent) == 1
    db.refresh(d)
    assert d.status == "sent" and d.lease_owner is None
    db.close()


# ───────────── ГРНЗ не попадает в журнал доступа ─────────────

def test_access_log_redacts_query_string(app_env):
    assert redact_path("/api/v1/yellow/violations?plate=123ABC02&from=2026-11-01") == "/api/v1/yellow/violations?…"
    assert redact_path("/api/v1/cameras") == "/api/v1/cameras"
    rec = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
                            ("127.0.0.1:5", "GET", "/api/v1/parking/sessions?plate=777KZA02", "1.1", 200), None)
    RedactQuery().filter(rec)
    assert "777KZA02" not in rec.getMessage()
    # фильтр установлен на логгер uvicorn при старте приложения
    assert any(isinstance(f, RedactQuery) for f in logging.getLogger("uvicorn.access").filters)


# ───────────── Права каталога данных ─────────────

def test_data_dirs_are_private(app_env):
    s = get_settings()
    for d in (s.data_dir, s.evidence_dir, s.snapshot_dir):
        assert stat.S_IMODE(d.stat().st_mode) == 0o700, d


# ───────────── Политика хранения кадров ─────────────

def test_retention_purges_old_frames_but_keeps_unreviewed_fixed_cards(clients):
    admin = clients["admin"]
    z = make_zone(admin, "cam-y-01")["id"]
    old = T0 - timedelta(days=40)
    pass_ev, fixed_ev = evidence(at=old), evidence(at=old)
    post_events(admin,
                event("visit.entered", zone=z, visit="vr-pass", at=old, evidence_list=[pass_ev]),
                event("visit.left", zone=z, visit="vr-pass", at=old + minutes(0.2)),
                event("visit.entered", zone=z, visit="vr-fix", at=old),
                event("yellow.detected", zone=z, visit="vr-fix", at=old, evidence_list=[fixed_ev]),
                event("yellow.fixed", zone=z, visit="vr-fix", at=old + minutes(1)))
    root = get_settings().evidence_dir
    db = SessionLocal()
    assert retention.purge(db, 30, dry_run=True) == {"purged": 1, "kept_pending_review": 1, "files_missing": 0}
    assert (root / pass_ev["path"]).is_file()  # dry-run ничего не удаляет
    assert retention.purge(db, 30)["purged"] == 1
    assert not (root / pass_ev["path"]).is_file() and (root / fixed_ev["path"]).is_file()
    r = clients["operator"].get(f"/api/v1/evidence/{pass_ev['evidence_id']}")
    assert r.status_code == 410 and r.json()["error"]["code"] == "evidence_purged"
    visit = clients["operator"].get("/api/v1/yellow/visits/vr-pass").json()
    assert visit["evidence"][0]["integrity"] == "purged" and visit["duration_ms"] is not None
    # после решения сотрудника кадры карточки тоже подпадают под срок хранения
    vid = clients["operator"].get("/api/v1/yellow/violations").json()["items"][0]["id"]
    clients["inspector"].post(f"/api/v1/yellow/violations/{vid}/review", json={"decision": "confirmed"})
    assert retention.purge(db, 30)["purged"] == 1
    assert db.get(Evidence, fixed_ev["evidence_id"]).integrity == "purged"
    # свежие кадры не трогаются
    assert retention.purge(db, 30)["purged"] == 0
    db.close()
