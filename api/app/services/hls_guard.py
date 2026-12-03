"""Фильтр исходящих запросов HLS для шлюза LIVE (защита от SSRF, перенаправлений и DNS rebinding).

MediaMTX сам следует HTTP-перенаправлениям и запрашивает сегменты по абсолютным адресам из плейлиста —
проверено опытом (docs/LIVE_SOURCES.md). Поэтому HLS-источник подаётся в MediaMTX только через этот фильтр,
который слушает 127.0.0.1 и:

* разрешает имя узла при КАЖДОМ запросе, проверяет все адреса той же политикой, что и форма источника,
  и подключается именно к проверенному адресу (DNS rebinding не меняет адрес подключения);
* перенаправления не передаёт клиенту, а проверяет и выполняет сам (не более MAX_HOPS);
* переписывает плейлисты: каждая ссылка (строка URI и атрибут URI="…") заменяется подписанной HMAC ссылкой
  на этот же фильтр; неподписанные адреса не обслуживаются — фильтр не открытый прокси;
* передаёт логин/пароль источника только на тот же origin, что и адрес источника;
* ограничивает размер ответа и время ожидания.

Запуск отдельным процессом: python -m app.services.hls_guard <каталог data/live> <порт>
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import http.client
import http.server
import ipaddress
import json
import logging
import re
import socket
import ssl
import sys
import threading
from pathlib import Path
from typing import Callable
from urllib.parse import quote, unquote, urljoin, urlsplit, urlunsplit

log = logging.getLogger("ulytau.hls_guard")

MAX_HOPS = 3
MAX_PLAYLIST = 2 * 1024 * 1024
MAX_SEGMENT = 64 * 1024 * 1024
TIMEOUT = 15.0
URI_ATTR = re.compile(r'URI="([^"]*)"')
PLAYLIST_TYPES = ("mpegurl", "m3u")

Policy = Callable[[ipaddress._BaseAddress, int], "str | None"]
Resolver = Callable[[str, int], "list[str]"]


class Blocked(Exception):
    """Адрес запрещён политикой (причина — короткий код, без адреса и секретов)."""


def default_resolver(host: str, port: int) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as e:
        raise Blocked("unresolved") from e
    return sorted({i[4][0] for i in infos})


def default_policy(ip: ipaddress._BaseAddress, port: int) -> str | None:
    from .sources import _bad_ip  # та же политика, что у формы источника (учитывает UV_SOURCES_ALLOW_*)

    return _bad_ip(ip)


def _origin(u) -> tuple[str, str, int]:
    return (u.scheme.lower(), (u.hostname or "").lower(), u.port or (443 if u.scheme.lower() == "https" else 80))


class _PinnedHTTPS(http.client.HTTPSConnection):
    """HTTPS к заранее проверенному IP с проверкой сертификата по имени узла (SNI)."""

    def __init__(self, ip: str, host: str, port: int, timeout: float):
        super().__init__(host, port, timeout=timeout, context=ssl.create_default_context())
        self._ip = ip

    def connect(self):
        sock = socket.create_connection((self._ip, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


class Guard:
    def __init__(self, secret: str, sources: Callable[[], dict], policy: Policy = default_policy,
                 resolver: Resolver = default_resolver):
        self.key = secret.encode()
        self.sources = sources
        self.policy = policy
        self.resolver = resolver

    # ── подписи ──
    def sign(self, cam: str, url: str) -> str:
        raw = base64.urlsafe_b64encode(url.encode()).decode().rstrip("=")
        mac = hmac.new(self.key, f"{cam}\n{url}".encode(), hashlib.sha256).hexdigest()[:32]
        name = Path(urlsplit(url).path).name or "x"
        safe = re.sub(r"[^A-Za-z0-9._-]", "_", name)[:80]
        return f"/{quote(cam)}/u/{raw}.{mac}/{safe}"

    def unsign(self, cam: str, token: str) -> str | None:
        raw, _, mac = token.rpartition(".")
        try:
            url = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode()
        except (ValueError, UnicodeDecodeError):
            return None
        good = hmac.new(self.key, f"{cam}\n{url}".encode(), hashlib.sha256).hexdigest()[:32]
        return url if hmac.compare_digest(good, mac) else None

    # ── разбор запроса MediaMTX ──
    def resolve_request(self, path: str, query: str) -> tuple[str, str, str]:
        """→ (камера, адрес источника, адрес запроса). Исключение KeyError → 404, PermissionError → 403."""
        parts = [unquote(p) for p in path.split("/") if p]
        if len(parts) < 2:
            raise KeyError("path")
        cam = parts[0]
        src = self.sources().get(cam)
        if not src or src.get("kind") != "hls" or not src.get("url"):
            raise KeyError("camera")
        root = src["url"]
        if parts[1] == "index.m3u8" and len(parts) == 2:
            url = root
        elif parts[1] == "u" and len(parts) >= 3:
            url = self.unsign(cam, parts[2])
            if url is None:
                raise PermissionError("signature")
        else:
            raise KeyError("path")
        if query:   # LL-HLS: _HLS_msn/_HLS_part и т. п. — добавляются к адресу источника
            u = urlsplit(url)
            url = urlunsplit((u.scheme, u.netloc, u.path, f"{u.query}&{query}" if u.query else query, ""))
        return cam, root, url

    # ── исходящий запрос с проверкой каждого шага ──
    def open(self, root: str, url: str, headers: dict[str, str]) -> tuple[http.client.HTTPResponse, str]:
        for _ in range(MAX_HOPS + 1):
            u = urlsplit(url)
            scheme = (u.scheme or "").lower()
            if scheme not in ("http", "https") or not u.hostname:
                raise Blocked("scheme")
            port = u.port or (443 if scheme == "https" else 80)
            addrs = self.resolver(u.hostname, port)
            if not addrs:
                raise Blocked("unresolved")
            for a in addrs:
                why = self.policy(ipaddress.ip_address(a.split("%")[0]), port)
                if why:
                    raise Blocked(why)
            ip = addrs[0]
            path = (u.path or "/") + (f"?{u.query}" if u.query else "")
            h = {"Host": u.netloc.rpartition("@")[2], "User-Agent": "ulytau-hls-guard", "Accept-Encoding": "identity"}
            if "Range" in headers:
                h["Range"] = headers["Range"]
            r0 = urlsplit(root)
            if _origin(u) == _origin(r0) and (r0.username or r0.password):
                cred = f"{unquote(r0.username or '')}:{unquote(r0.password or '')}".encode()
                h["Authorization"] = "Basic " + base64.b64encode(cred).decode()
            conn = (_PinnedHTTPS(ip, u.hostname, port, TIMEOUT) if scheme == "https"
                    else http.client.HTTPConnection(ip, port, timeout=TIMEOUT))
            conn.request("GET", path, headers=h)
            resp = conn.getresponse()
            if resp.status in (301, 302, 303, 307, 308):
                loc = resp.getheader("Location")
                resp.close(); conn.close()
                if not loc:
                    raise Blocked("redirect")
                url = urljoin(url, loc)
                continue
            return resp, url
        raise Blocked("too_many_redirects")

    def rewrite(self, cam: str, base: str, text: str) -> str:
        out = []
        for line in text.splitlines():
            s = line.strip()
            if not s:
                out.append(line)
            elif s.startswith("#"):
                out.append(URI_ATTR.sub(lambda m: f'URI="{self.sign(cam, urljoin(base, m.group(1)))}"', line))
            else:
                out.append(self.sign(cam, urljoin(base, s)))
        return "\n".join(out) + "\n"


def _is_playlist(url: str, ctype: str, head: bytes) -> bool:
    return (any(t in ctype.lower() for t in PLAYLIST_TYPES) or urlsplit(url).path.lower().endswith(".m3u8")
            or head.lstrip().startswith(b"#EXTM3U"))


def make_handler(guard: Guard):
    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):   # адреса источников и подписи в журнал не пишутся
            pass

        def _fail(self, code: int, why: str):
            body = json.dumps({"error": why}).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path, _, query = self.path.partition("?")
            try:
                cam, root, url = guard.resolve_request(path, query)
            except KeyError:
                return self._fail(404, "not_found")
            except PermissionError:
                return self._fail(403, "bad_signature")
            try:
                resp, final = guard.open(root, url, {k: v for k, v in self.headers.items()})
            except Blocked as e:
                log.warning("hls guard: blocked %s (camera %s)", e, cam)
                return self._fail(403, f"blocked_{e}")
            except (OSError, http.client.HTTPException, ssl.SSLError):
                return self._fail(502, "upstream_unreachable")
            try:
                if resp.status >= 400:   # 401/403/404 передаются как есть: в журнале шлюза понятная причина
                    return self._fail(resp.status if resp.status in (401, 403, 404) else 502, f"upstream_{resp.status}")
                ctype = resp.getheader("Content-Type") or ""
                head = resp.read(64)
                if _is_playlist(final, ctype, head):
                    data = head + resp.read(MAX_PLAYLIST + 1 - len(head))
                    if len(data) > MAX_PLAYLIST:
                        return self._fail(502, "playlist_too_large")
                    body = guard.rewrite(cam, final, data.decode("utf-8", "replace")).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/vnd.apple.mpegurl")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "no-cache")
                    self.end_headers()
                    self.wfile.write(body)
                    return
                length = resp.getheader("Content-Length")
                if length and int(length) > MAX_SEGMENT:
                    return self._fail(502, "segment_too_large")
                self.send_response(resp.status)
                self.send_header("Content-Type", ctype or "application/octet-stream")
                for hname in ("Content-Length", "Content-Range", "Accept-Ranges"):
                    if resp.getheader(hname):
                        self.send_header(hname, resp.getheader(hname))
                if not length:
                    self.send_header("Connection", "close")
                    self.close_connection = True
                self.end_headers()
                self.wfile.write(head)
                sent = len(head)
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    sent += len(chunk)
                    if sent > MAX_SEGMENT:
                        self.close_connection = True
                        break
                    self.wfile.write(chunk)
            finally:
                resp.close()

    return Handler


def serve(live: Path, port: int, guard: Guard | None = None) -> http.server.ThreadingHTTPServer:
    if guard is None:
        secret = (live / "gateway-guard.pw").read_text().strip()

        def sources() -> dict:
            try:
                return json.loads((live / "sources.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return {}

        guard = Guard(secret, sources)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), make_handler(guard))
    srv.daemon_threads = True
    return srv


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    live, port = Path(sys.argv[1]), int(sys.argv[2])
    srv = serve(live, port)
    log.info("hls guard listening on 127.0.0.1:%d", port)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    t.join()


if __name__ == "__main__":
    main()
