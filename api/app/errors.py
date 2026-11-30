"""Единый формат ошибок: {"error": {"code", "message_key", "details"?}}; message_key переводится на клиенте."""
from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException


class ApiError(Exception):
    def __init__(self, status: int, code: str, message_key: str | None = None, details: Any = None):
        self.status = status
        self.code = code
        self.message_key = message_key or f"errors.{code}"
        self.details = details


def _body(code: str, key: str, details: Any = None) -> dict:
    err: dict[str, Any] = {"code": code, "message_key": key}
    if details is not None:
        err["details"] = details
    return {"error": err}


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(_req: Request, exc: ApiError):
        return JSONResponse(_body(exc.code, exc.message_key, exc.details), status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def _validation(_req: Request, exc: RequestValidationError):
        details = [
            {"loc": [str(p) for p in e.get("loc", ())], "type": e.get("type")} for e in exc.errors()
        ]
        return JSONResponse(_body("validation", "errors.validation", details), status_code=422)

    @app.exception_handler(Exception)
    async def _unexpected(req: Request, exc: Exception):
        # Подробности — только в журнал сервера, клиенту — код без деталей
        logging.getLogger("ulytau").exception("unhandled error on %s %s", req.method, req.url.path)
        return JSONResponse(_body("internal", "errors.internal"), status_code=500)

    @app.exception_handler(StarletteHTTPException)
    async def _http(_req: Request, exc: StarletteHTTPException):
        code = {401: "unauthorized", 403: "forbidden", 404: "not_found", 405: "method_not_allowed"}.get(
            exc.status_code, "http_error"
        )
        return JSONResponse(_body(code, f"errors.{code}"), status_code=exc.status_code)
