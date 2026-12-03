"""ULYTAU VISION API: /api/v1 (публичный, по сессии), /internal/v1 (cv-worker), статика web/dist."""
from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

from . import logsafe
from .config import REPO_ROOT, get_settings
from .db import get_engine
from .errors import install_error_handlers
from .migrate import upgrade
from .routers import admin, auth, broadcast, cameras, demo, internal, misc, parking, yellow
from .services import delivery, retention

log = logging.getLogger("ulytau")

CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
       "font-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; "
       "frame-ancestors 'none'")


def _startup_warnings(s) -> None:
    """Небезопасная конфигурация видна в журнале при старте (секреты не печатаются)."""
    if s.worker_token and len(s.worker_token) < 32:
        log.warning("UV_WORKER_TOKEN is shorter than 32 characters")
    if s.public_base_url.lower().startswith("http://") and s.public_base_url.split("//", 1)[1].split(":")[0] \
            not in ("localhost", "127.0.0.1"):
        log.warning("UV_PUBLIC_BASE_URL is not HTTPS: session cookie is sent without Secure")
    if s.smtp_configured and not (s.smtp_starttls or s.smtp_ssl) and s.smtp_host not in ("127.0.0.1", "localhost"):
        log.warning("SMTP to a remote host without TLS")


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    logsafe.install()
    _startup_warnings(s)  # после dictConfig uvicorn: ГРНЗ из ?plate= не попадает в журнал доступа
    for d in (s.data_dir, s.evidence_dir, s.snapshot_dir):
        d.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(d, 0o700)  # БД и кадры доступны только владельцу процесса
        except PermissionError:
            log.warning("cannot restrict permissions of %s (not owner)", d)
    upgrade(get_engine())
    stop = asyncio.Event()
    tasks = []
    if app.state.run_delivery:
        if s.delivery_enabled:
            tasks.append(asyncio.create_task(delivery.runner(stop)))
        if s.evidence_retention_days > 0:
            tasks.append(asyncio.create_task(retention.runner(stop)))
        from .services import sources

        tasks.append(asyncio.create_task(sources.supervisor(stop)))
    yield
    stop.set()
    for task in tasks:
        await task


def create_app(run_delivery: bool = True) -> FastAPI:
    docs = get_settings().api_docs
    app = FastAPI(title="Ulytau Vision API", version="0.1.0", lifespan=lifespan,
                  docs_url="/api/docs" if docs else None, openapi_url="/api/openapi.json" if docs else None,
                  redoc_url=None)
    app.state.run_delivery = run_delivery
    install_error_handlers(app)

    api = APIRouter(prefix="/api/v1")
    for r in (auth.router, cameras.router, admin.router, yellow.router, parking.router, misc.router, demo.router,
              broadcast.router):
        api.include_router(r)
    app.include_router(api)
    app.include_router(internal.router)

    @app.get("/healthz", include_in_schema=False)
    def healthz():
        return {"status": "ok"}

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        # Камера разрешена только странице трансляции по ссылке (задняя камера, без микрофона)
        cam = "(self)" if request.url.path == "/broadcast" else "()"
        resp.headers.setdefault("Permissions-Policy", f"camera={cam}, microphone=(), geolocation=()")
        resp.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        if not request.url.path.startswith(("/api/docs", "/api/openapi.json")):
            # Только свои скрипты; data: — кадры превью CV; inline-стили — атрибуты style React
            resp.headers.setdefault("Content-Security-Policy", CSP)
        if request.url.path.startswith("/api/"):
            resp.headers.setdefault("Cache-Control", "no-store")
        return resp

    dist = REPO_ROOT / "web" / "dist"
    if get_settings().serve_web_dist and dist.is_dir():
        _mount_spa(app, dist)
    return app


def _mount_spa(app: FastAPI, dist: Path) -> None:
    # Режим экземпляра (Y, P или оба) сообщается интерфейсу метатегом: одна сборка web/dist на оба стенда.
    mode = get_settings().ui_module
    page = (dist / "index.html").read_text(encoding="utf-8").replace(
        "</head>", f'<meta name="uv-module" content="{mode}" />\n</head>', 1)
    index_headers = {"Cache-Control": "no-cache"}

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str):
        if full_path.startswith(("api/", "internal/")):
            return JSONResponse({"error": {"code": "not_found", "message_key": "errors.not_found"}}, 404)
        target = (dist / full_path).resolve()
        if full_path and full_path != "index.html" and dist.resolve() in target.parents and target.is_file():
            cache = "public, max-age=31536000, immutable" if full_path.startswith("assets/") else "no-cache"
            return FileResponse(target, headers={"Cache-Control": cache})
        return HTMLResponse(page, headers=index_headers)


app = create_app()
