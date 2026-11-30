"""Журнал доступа без персональных данных: строка запроса (?plate=…, from/to) не пишется в лог.

ГРНЗ попадает в query-string поиска и выгрузок. Uvicorn пишет полный путь в журнал доступа,
поэтому фильтр отрезает всё после «?». Caddy access-лог по умолчанию не ведёт (директивы log нет).
"""
from __future__ import annotations

import logging


def redact_path(path: str) -> str:
    return path.split("?", 1)[0] + ("?…" if "?" in path else "")


class RedactQuery(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        # uvicorn.access: (client_addr, method, full_path, http_version, status_code)
        if isinstance(args, tuple) and len(args) == 5 and isinstance(args[2], str):
            record.args = (args[0], args[1], redact_path(args[2]), args[3], args[4])
        return True


def install() -> None:
    logger = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, RedactQuery) for f in logger.filters):
        logger.addFilter(RedactQuery())
