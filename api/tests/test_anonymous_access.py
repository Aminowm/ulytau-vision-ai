"""M9: анонимный посетитель онлайн-демо не получает журналы, кадры, настройки и API."""
import re

from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import create_app

PUBLIC = {("POST", "/api/v1/auth/login")}


def _url(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "x1", path)


def test_every_api_route_requires_login(app_env):
    app, c = app_env
    checked = 0
    for path, ops in app.openapi()["paths"].items():
        if not path.startswith(("/api/", "/internal/")):
            continue
        for m in ops:
            if (m.upper(), path) in PUBLIC:
                continue
            resp = c.request(m.upper(), _url(path), json={})
            assert resp.status_code in (401, 403), (m, path, resp.status_code)
            assert '"items"' not in resp.text and "password" not in resp.text.lower(), (m, path)
            checked += 1
    assert checked >= 50, checked  # обойдены все маршруты схемы, а не выборка


def test_api_docs_can_be_disabled_for_online_demo(monkeypatch):
    monkeypatch.setenv("UV_API_DOCS", "false")
    monkeypatch.setenv("UV_SERVE_WEB_DIST", "false")
    get_settings.cache_clear()
    c = TestClient(create_app(run_delivery=False))
    assert c.get("/api/docs").status_code == 404 and c.get("/api/openapi.json").status_code == 404
    get_settings.cache_clear()


def test_login_page_is_public_but_reveals_no_data(app_env):
    _, c = app_env
    assert c.post("/api/v1/auth/login", json={"username": "admin", "password": "wrong"}).status_code == 401
    assert c.get("/api/v1/auth/me").status_code == 401
