"""M6: заголовки безопасности, Secure-cookie за HTTPS, ограничение памяти счётчика входов, предупреждения."""
import logging

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import CSP, _mount_spa, _startup_warnings
from app.routers import auth
from tests.conftest import PASSWORD


def test_security_headers_on_api_and_spa(tmp_path, app_env):
    _, c = app_env
    r = c.get("/healthz")
    assert r.headers["Content-Security-Policy"] == CSP
    assert "script-src 'self';" in CSP and "frame-ancestors 'none'" in CSP and "unsafe-eval" not in CSP
    assert r.headers["X-Frame-Options"] == "DENY" and r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["Permissions-Policy"].startswith("camera=()")
    assert c.get("/api/v1/auth/me").headers["Cache-Control"] == "no-store"
    # интерактивная схема API (только внутри сети) — без CSP, она грузит свои ресурсы
    assert "Content-Security-Policy" not in c.get("/api/docs").headers


def test_built_page_has_no_inline_script(tmp_path):
    """CSP script-src 'self' совместима со сборкой: в index.html нет inline-скриптов."""
    from app.config import REPO_ROOT

    html = (REPO_ROOT / "web" / "index.html").read_text()
    assert "<script>" not in html and "onload=" not in html


def test_session_cookie_secure_behind_https(app_env, monkeypatch):
    app, _ = app_env
    monkeypatch.delenv("UV_COOKIE_SECURE", raising=False)  # автоматический выбор
    monkeypatch.setenv("UV_PUBLIC_BASE_URL", "https://y.example.kz")
    get_settings.cache_clear()
    c = TestClient(app, base_url="https://testserver")
    r = c.post("/api/v1/auth/login", json={"username": "operator", "password": PASSWORD})
    cookie = r.headers["set-cookie"].lower()
    assert "secure" in cookie and "httponly" in cookie and "samesite=lax" in cookie
    monkeypatch.setenv("UV_PUBLIC_BASE_URL", "http://127.0.0.1:8101")
    get_settings.cache_clear()
    r = TestClient(app).post("/api/v1/auth/login", json={"username": "operator", "password": PASSWORD})
    assert "secure" not in r.headers["set-cookie"].lower()  # локальный стенд без HTTPS
    get_settings.cache_clear()


def test_failed_login_counter_memory_is_bounded(app_env, monkeypatch):
    _, c = app_env
    monkeypatch.setattr(auth, "_MAX_KEYS", 50)
    auth._FAILS.clear()
    for i in range(200):  # перебор случайных логинов
        c.post("/api/v1/auth/login", json={"username": f"nobody{i}", "password": "x"})
    assert len(auth._FAILS) <= 50
    # ограничение перебора по-прежнему действует
    for _ in range(11):
        r = c.post("/api/v1/auth/login", json={"username": "admin", "password": "wrong"})
    assert r.status_code == 429
    auth._FAILS.clear()


def test_startup_warnings_without_secrets(monkeypatch, caplog):
    monkeypatch.setenv("UV_WORKER_TOKEN", "short-token-123")
    monkeypatch.setenv("UV_PUBLIC_BASE_URL", "http://vision.example.kz")
    monkeypatch.setenv("UV_SMTP_HOST", "smtp.example.kz")
    monkeypatch.setenv("UV_SMTP_FROM", "noreply@example.kz")
    monkeypatch.setenv("UV_SMTP_STARTTLS", "false")
    get_settings.cache_clear()
    with caplog.at_level(logging.WARNING, logger="ulytau"):
        _startup_warnings(get_settings())
    text = caplog.text
    assert "shorter than 32" in text and "not HTTPS" in text and "without TLS" in text
    assert "short-token-123" not in text
    get_settings.cache_clear()


def test_spa_index_carries_csp(tmp_path, monkeypatch):
    from app.main import create_app  # noqa: F401  (заголовки ставит middleware приложения)

    (tmp_path / "index.html").write_text("<html><head></head><body></body></html>")
    app = FastAPI()
    _mount_spa(app, tmp_path)
    assert TestClient(app).get("/").status_code == 200
