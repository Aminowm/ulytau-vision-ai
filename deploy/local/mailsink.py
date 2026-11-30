"""Локальный тестовый SMTP-сервер для демонстрации и проверки внешнего канала без реальной отправки.

Слушает только 127.0.0.1, ничего не пересылает: каждое письмо сохраняется в <каталог>/<время>-<n>.eml
(права 0600). Стенд направляется на него переменными окружения:
    UV_SMTP_HOST=127.0.0.1 UV_SMTP_PORT=1025 UV_SMTP_STARTTLS=false UV_SMTP_FROM=noreply@example.com

Запуск: api/.venv/bin/python deploy/local/mailsink.py data/mailsink [--port 1025]
(нужен aiosmtpd из api/requirements-dev.txt). Остановка — Ctrl+C.
"""
from __future__ import annotations

import argparse
import itertools
import os
import time
from pathlib import Path

from aiosmtpd.controller import Controller


class Maildir:
    def __init__(self, root: Path):
        self.root, self.seq = root, itertools.count(1)
        root.mkdir(parents=True, exist_ok=True)
        os.chmod(root, 0o700)

    async def handle_DATA(self, server, session, envelope):
        path = self.root / f"{time.strftime('%Y%m%dT%H%M%S')}-{next(self.seq)}.eml"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(envelope.content)
        print(f"принято письмо для {len(envelope.rcpt_tos)} получателя(ей): {path.name}", flush=True)
        return "250 OK: stored locally, not relayed"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("directory", type=Path)
    ap.add_argument("--port", type=int, default=1025)
    a = ap.parse_args()
    ctl = Controller(Maildir(a.directory.resolve()), hostname="127.0.0.1", port=a.port, ready_timeout=15)
    ctl.start()
    print(f"SMTP-ловушка: 127.0.0.1:{a.port} → {a.directory} (ничего не пересылается)", flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
    finally:
        ctl.stop()


if __name__ == "__main__":
    main()
