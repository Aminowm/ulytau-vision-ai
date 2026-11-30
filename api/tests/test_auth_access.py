"""Доступ: всё за логином (C3), CSRF, роли (TEST_PLAN «C3, Y5, P3»)."""
from tests.conftest import PASSWORD, WORKER, evidence, event, make_zone, post_events, minutes, T0, iso


def test_healthz_public_and_minimal(anon):
    assert anon.get("/healthz").json() == {"status": "ok"}


def test_everything_requires_login(anon):
    for path in ["/api/v1/cameras", "/api/v1/yellow/violations", "/api/v1/parking/sessions",
                 "/api/v1/evidence/ev_1", "/api/v1/feed", "/api/v1/cabinet/records", "/api/v1/settings/yellow",
                 "/api/v1/yellow/reports/summary", "/api/v1/parking/sessions/export"]:
        r = anon.get(path)
        assert r.status_code == 401, path
        assert r.json()["error"]["code"] == "unauthorized"


def test_bad_password_and_error_format(anon):
    r = anon.post("/api/v1/auth/login", json={"username": "admin", "password": "nope"})
    assert r.status_code == 401
    assert r.json() == {"error": {"code": "bad_credentials", "message_key": "errors.bad_credentials"}}
    r = anon.post("/api/v1/auth/login", json={"username": "ghost", "password": "nope"})
    assert r.status_code == 401


def test_cookie_is_httponly_and_me(app_env):
    app, c = app_env
    r = c.post("/api/v1/auth/login", json={"username": "operator", "password": PASSWORD, "locale": "kk"})
    assert "httponly" in r.headers["set-cookie"].lower()
    assert r.json()["user"]["locale"] == "kk"
    me = c.get("/api/v1/auth/me").json()
    assert me["user"]["role"] == "operator" and me["csrf_token"]


def test_csrf_required_for_mutations(app_env, clients):
    admin = clients["admin"]
    token = admin.headers.pop("X-CSRF-Token")
    r = admin.put("/api/v1/settings/yellow", json={"threshold_s": 100, "fix_window_s": 60})
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf"
    admin.headers["X-CSRF-Token"] = token
    assert admin.put("/api/v1/settings/yellow", json={"threshold_s": 100, "fix_window_s": 60}).status_code == 200


def test_logout_invalidates_session(clients):
    op = clients["operator"]
    assert op.post("/api/v1/auth/logout").status_code == 200
    assert op.get("/api/v1/auth/me").status_code == 401


def test_role_matrix(clients):
    # оператор и сотрудник не меняют настройки
    for who in ("operator", "inspector", "recipient"):
        assert clients[who].put("/api/v1/settings/yellow", json={"threshold_s": 1, "fix_window_s": 1}).status_code == 403
        assert clients[who].post("/api/v1/cameras/cam-y-01/zones", json={}).status_code in (403, 422)
    # получатель не видит журналы оператора
    assert clients["recipient"].get("/api/v1/parking/sessions").status_code == 403
    assert clients["recipient"].get("/api/v1/yellow/violations").status_code == 403
    # сотрудник видит нарушения, но не парковку
    assert clients["inspector"].get("/api/v1/yellow/violations").status_code == 200
    assert clients["inspector"].get("/api/v1/parking/sessions").status_code == 403
    # оператор не видит кабинет
    assert clients["operator"].get("/api/v1/cabinet/records").status_code == 403
    # пользователи — только admin
    assert clients["operator"].get("/api/v1/users").status_code == 403
    assert clients["admin"].get("/api/v1/users").status_code == 200


def test_internal_requires_worker_token(anon):
    r = anon.post("/internal/v1/events", json={"events": []})
    assert r.status_code == 401
    r = anon.post("/internal/v1/events", json={"events": []}, headers={"X-Worker-Token": "wrong"})
    assert r.status_code == 401
    assert anon.post("/internal/v1/events", json={"events": []}, headers=WORKER).status_code == 200


def test_camera_list_never_exposes_stream_secrets(clients):
    body = clients["admin"].get("/api/v1/cameras").text.lower()
    for word in ("rtsp", "password", "stream_url"):
        assert word not in body


def test_evidence_access_by_role_and_object(clients):
    admin = clients["admin"]
    yz = make_zone(admin, "cam-y-01")
    pz = make_zone(admin, "cam-p-01")
    # получатель recipient привязан к P
    uid = next(u["id"] for u in admin.get("/api/v1/users").json()["items"] if u["username"] == "recipient")
    admin.post("/api/v1/recipients", json={"name": "Команда", "module": "parking", "address": "team@example.com",
                                           "user_id": uid})
    ye = evidence()
    post_events(admin, event("visit.entered", zone=yz["id"], visit="vy1", evidence_list=[ye]))
    pe1, pe2 = evidence(), evidence()
    post_events(admin,
                event("visit.entered", camera="cam-p-01", zone=pz["id"], visit="vp1", evidence_list=[pe1]),
                event("parking.session_closed", camera="cam-p-01", zone=pz["id"], visit="vp1",
                      at=T0 + minutes(10), evidence_list=[pe2],
                      payload={"entry_at": iso(T0), "exit_at": iso(T0 + minutes(10)), "duration_ms": 600000,
                               "real_duration_ms": 600000, "paid_ms": 0, "amount_kzt": 0,
                               "tariff": {"free_ms": 900000, "rate_kzt": 100, "version": 1}}))
    url_y, url_p = f"/api/v1/evidence/{ye['evidence_id']}", f"/api/v1/evidence/{pe2['evidence_id']}"
    assert clients["operator"].get(url_y).status_code == 200
    assert clients["operator"].get(url_y).headers["content-type"] == "image/jpeg"
    assert clients["inspector"].get(url_y).status_code == 200
    assert clients["inspector"].get(url_p).status_code == 403
    assert clients["recipient"].get(url_p).status_code == 200
    assert clients["recipient"].get(url_y).status_code == 403
    assert clients["recipient2"].get(url_p).status_code == 403  # чужой кабинет
    assert clients["recipient2"].get("/api/v1/cabinet/records/vp1").status_code == 404
