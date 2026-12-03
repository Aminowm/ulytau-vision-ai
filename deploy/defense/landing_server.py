"""Главная страница ULYTAU VISION AI для публичной защиты.

Только стандартная библиотека Python. Слушает 127.0.0.1 (наружу публикует Tailscale Funnel по HTTPS).
Отдаёт фиксированный список статических файлов — без листинга каталогов, без чтения произвольных путей,
только GET/HEAD. Данных стендов и учётных записей не касается.

  python3 -I landing_server.py [--port 8140] [--dir landing]
"""
from __future__ import annotations

import argparse
import gzip
import http.server
import socketserver
from pathlib import Path

FILES = {
    "/": ("index.html", "text/html; charset=utf-8", "no-cache"),
    "/index.html": ("index.html", "text/html; charset=utf-8", "no-cache"),
    "/app.css": ("app.css", "text/css; charset=utf-8", "public, max-age=300"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8", "public, max-age=300"),
    "/favicon.svg": ("favicon.svg", "image/svg+xml", "public, max-age=86400"),
}
# Проверка доступности кейсов из браузера жюри: только https на портах кейсов этого же узла *.ts.net
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
       "connect-src 'self' https://*.ts.net:8443 https://*.ts.net:10000 http://127.0.0.1:8141 http://127.0.0.1:8142; "
       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Strict-Transport-Security": "max-age=86400",
}


def load(root: Path) -> dict:
    cache = {}
    for path, (name, ctype, cc) in FILES.items():
        body = (root / name).read_bytes()
        cache[path] = (body, gzip.compress(body, 9), ctype, cc)
    return cache


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "ulytau-landing"
    sys_version = ""
    cache: dict = {}

    def _send(self, head: bool):
        path = self.path.split("?", 1)[0].split("#", 1)[0]
        if path == "/healthz":
            body, gz, ctype, cc = b'{"status":"ok"}', None, "application/json", "no-store"
        elif path in self.cache:
            body, gz, ctype, cc = self.cache[path]
        else:
            body, gz, ctype, cc = b"Not found", None, "text/plain; charset=utf-8", "no-store"
            self.send_response(404)
            self._headers(ctype, cc, len(body))
            self.end_headers()
            if not head:
                self.wfile.write(body)
            return
        use_gz = gz is not None and "gzip" in (self.headers.get("Accept-Encoding") or "")
        data = gz if use_gz else body
        self.send_response(200)
        self._headers(ctype, cc, len(data))
        if use_gz:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        self.end_headers()
        if not head:
            self.wfile.write(data)

    def _headers(self, ctype: str, cc: str, length: int):
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", cc)
        for k, v in HEADERS.items():
            self.send_header(k, v)

    def do_GET(self):  # noqa: N802
        self._send(head=False)

    def do_HEAD(self):  # noqa: N802
        self._send(head=True)

    def _deny(self):
        self.send_response(405)
        self.send_header("Allow", "GET, HEAD")
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _deny  # noqa: N815

    def log_message(self, fmt, *args):  # без IP-адресов посетителей в журнале
        if args and str(args[1] if len(args) > 1 else "").startswith(("4", "5")):
            super().log_message("%s", f"{self.command} {self.path.split('?')[0][:80]} -> {args[1]}")


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=8140)
    p.add_argument("--dir", type=Path, default=Path(__file__).resolve().parent / "landing")
    a = p.parse_args()
    Handler.cache = load(a.dir.resolve())
    with Server(("127.0.0.1", a.port), Handler) as srv:
        print(f"landing: http://127.0.0.1:{a.port}", flush=True)
        srv.serve_forever()


if __name__ == "__main__":
    main()
