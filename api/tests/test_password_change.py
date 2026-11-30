"""M8: смена пароля после возможного раскрытия — старые сессии не переживают смену."""
from fastapi.testclient import TestClient

from app.cli import main
from tests.conftest import PASSWORD, login


def test_admin_own_password_change_ends_other_sessions(app_env, clients):
    app, _ = app_env
    admin = clients["admin"]
    stolen = login(app, "admin")  # сессия того, кто узнал раскрытый пароль
    me = admin.get("/api/v1/auth/me").json()["user"]["id"]
    assert admin.patch(f"/api/v1/users/{me}", json={"password": "new-admin-pass-123"}).status_code == 200
    assert admin.get("/api/v1/auth/me").status_code == 200      # текущая сессия сохранена
    assert stolen.get("/api/v1/auth/me").status_code == 401     # прочие завершены
    bad = TestClient(app).post("/api/v1/auth/login", json={"username": "admin", "password": PASSWORD})
    assert bad.status_code == 401
    ok = TestClient(app).post("/api/v1/auth/login", json={"username": "admin", "password": "new-admin-pass-123"})
    assert ok.status_code == 200


def test_cli_set_password_ends_all_sessions(app_env, clients, monkeypatch, capsys):
    app, _ = app_env
    s1, s2 = login(app, "admin"), clients["admin"]
    monkeypatch.setenv("UV_NEW_PASSWORD", "cli-reset-pass-123")
    assert main(["set-password", "admin"]) == 0
    assert "OK" in capsys.readouterr().out and "cli-reset-pass-123" not in capsys.readouterr().out
    assert s1.get("/api/v1/auth/me").status_code == 401 and s2.get("/api/v1/auth/me").status_code == 401
    assert TestClient(app).post("/api/v1/auth/login", json={"username": "admin", "password": "cli-reset-pass-123"}).status_code == 200
    monkeypatch.setenv("UV_NEW_PASSWORD", "short")
    assert main(["set-password", "admin"]) == 2
    assert main(["set-password", "nobody"]) in (1, 2)
