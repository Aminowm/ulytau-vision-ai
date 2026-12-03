"""Фильтр HLS: перенаправления, абсолютные адреса сегментов, DNS rebinding, подписи, передача пароля."""
import http.server
import ipaddress
import threading
import urllib.request
from urllib.error import HTTPError

import pytest

from app.services import hls_guard, sources


class Upstream:
    """Локальный HTTP-сервер: маршруты задаются словарём путь → (код, заголовки, тело); пишет обращения."""

    def __init__(self, routes):
        self.hits, self.auth, routes_ = [], [], routes
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                outer.hits.append(self.path)
                outer.auth.append(self.headers.get("Authorization"))
                code, headers, body = routes_.get(self.path.split("?")[0], (404, {}, b""))
                if callable(body):
                    body = body(outer)
                self.send_response(code)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()


@pytest.fixture
def env():
    made = []

    def make(routes):
        u = Upstream(routes)
        made.append(u)
        return u

    yield make
    for u in made:
        u.close()


def start_guard(allowed_ports, src_url, resolver=None):
    """Политика по порту: «внешние» серверы разрешены, «внутренний» — нет (все слушают 127.0.0.1)."""
    policy = lambda ip, port: None if port in allowed_ports else "private"   # noqa: E731
    g = hls_guard.Guard("k" * 24, lambda: {"cam-p-live": {"kind": "hls", "url": src_url}}, policy,
                        resolver or (lambda host, port: ["127.0.0.1"]))
    srv = hls_guard.serve(None, 0, g)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return g, srv, f"http://127.0.0.1:{srv.server_address[1]}"


def get(url):
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            return r.status, r.read()
    except HTTPError as e:
        return e.code, e.read()


def playlist(*uris):
    body = "#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:2\n#EXT-X-MEDIA-SEQUENCE:1\n"
    return (body + "".join(f"#EXTINF:2.0,\n{u}\n" for u in uris)).encode()


def test_redirect_to_internal_address_is_not_followed(env):
    internal = env({"/admin": (200, {}, b"secret")})
    public = env({"/index.m3u8": (302, {"Location": f"http://127.0.0.1:{internal.port}/admin"}, b"")})
    _, srv, base = start_guard({public.port}, f"http://127.0.0.1:{public.port}/index.m3u8")
    code, body = get(f"{base}/cam-p-live/index.m3u8")
    srv.shutdown()
    assert code == 403 and b"blocked_private" in body
    assert internal.hits == []


def test_absolute_segment_to_internal_address_is_rewritten_and_blocked(env):
    internal = env({"/admin/seg1.ts": (200, {}, b"secret")})
    public = env({"/live/index.m3u8": (200, {"Content-Type": "application/vnd.apple.mpegurl"},
                                       playlist(f"http://127.0.0.1:{internal.port}/admin/seg1.ts", "seg2.ts")),
                  "/live/seg2.ts": (200, {"Content-Type": "video/mp2t"}, b"TS" * 100)})
    g, srv, base = start_guard({public.port}, f"http://127.0.0.1:{public.port}/live/index.m3u8")
    code, body = get(f"{base}/cam-p-live/index.m3u8")
    lines = [ln for ln in body.decode().splitlines() if ln and not ln.startswith("#")]
    assert code == 200 and len(lines) == 2 and all(ln.startswith("/cam-p-live/u/") for ln in lines)
    assert "127.0.0.1:" not in body.decode()   # исходные адреса наружу не попадают
    bad, good = (get(base + ln) for ln in lines)
    srv.shutdown()
    assert bad[0] == 403 and internal.hits == []
    assert good == (200, b"TS" * 100)


def test_unsigned_or_forged_links_are_refused(env):
    internal = env({"/admin": (200, {}, b"secret")})
    public = env({"/index.m3u8": (200, {}, playlist("a.ts"))})
    g, srv, base = start_guard({public.port, internal.port}, f"http://127.0.0.1:{public.port}/index.m3u8")
    forged = g.sign("cam-p-live", f"http://127.0.0.1:{internal.port}/admin").replace("/u/", "/u/x")
    other_cam = g.sign("cam-other", f"http://127.0.0.1:{internal.port}/admin")
    results = [get(base + forged)[0], get(base + other_cam)[0], get(f"{base}/cam-unknown/index.m3u8")[0],
               get(f"{base}/cam-p-live/anything")[0]]
    srv.shutdown()
    assert results == [403, 404, 404, 404] and internal.hits == []


def test_dns_rebinding_after_validation_is_blocked(env):
    """Имя проходило проверку формы, но в момент запроса разрешается во внутренний адрес → отказ, без подключения."""
    internal = env({"/index.m3u8": (200, {}, playlist("a.ts"))})
    policy = lambda ip, port: "private" if ip == ipaddress.ip_address("10.0.0.5") else None   # noqa: E731
    g = hls_guard.Guard("k" * 24, lambda: {"cam-p-live": {"kind": "hls", "url": "http://cam.example/index.m3u8"}},
                        policy, lambda host, port: ["10.0.0.5"])
    srv = hls_guard.serve(None, 0, g)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    code, body = get(f"http://127.0.0.1:{srv.server_address[1]}/cam-p-live/index.m3u8")
    srv.shutdown()
    assert code == 403 and b"blocked_private" in body and internal.hits == []


def test_pinned_connection_uses_checked_address_not_a_second_lookup(env):
    """Подключение идёт ровно к адресу, проверенному в этом же запросе (повторного разрешения имени нет)."""
    public = env({"/index.m3u8": (200, {}, playlist("a.ts"))})
    calls = []

    def resolver(host, port):
        calls.append(host)
        return ["127.0.0.1"]

    _, srv, base = start_guard({public.port}, f"http://cam.example:{public.port}/index.m3u8", resolver)
    code, _ = get(f"{base}/cam-p-live/index.m3u8")
    srv.shutdown()
    assert code == 200 and calls == ["cam.example"] and public.hits == ["/index.m3u8"]


def test_credentials_only_to_source_origin(env):
    other = env({"/seg.ts": (200, {}, b"x")})
    public = env({"/index.m3u8": (200, {}, lambda u: playlist(f"http://127.0.0.1:{other.port}/seg.ts", "own.ts")),
                  "/own.ts": (200, {}, b"y")})
    _, srv, base = start_guard({public.port, other.port}, f"http://cam:pw-123@127.0.0.1:{public.port}/index.m3u8")
    _, body = get(f"{base}/cam-p-live/index.m3u8")
    segs = [ln for ln in body.decode().splitlines() if ln.startswith("/")]
    for s in segs:
        get(base + s)
    srv.shutdown()
    assert public.auth[0] and public.auth[0].startswith("Basic ") and public.auth[-1] == public.auth[0]
    assert other.auth == [None]


def test_redirect_chain_limited(env):
    routes = {}
    public = env(routes)
    for i in range(6):
        routes[f"/r{i}"] = (302, {"Location": f"/r{i + 1}"}, b"")
    _, srv, base = start_guard({public.port}, f"http://127.0.0.1:{public.port}/r0.m3u8")
    routes["/r0.m3u8"] = (302, {"Location": "/r0"}, b"")
    code, body = get(f"{base}/cam-p-live/index.m3u8")
    srv.shutdown()
    assert code == 403 and b"too_many_redirects" in body


def test_gateway_config_never_gives_mediamtx_the_hls_host_and_pins_rtsp(app_env, monkeypatch):
    monkeypatch.setattr(sources, "_resolve", lambda host: ["8.8.4.4"])
    data = {"cam-p-live": {"kind": "hls", "url": "https://user:pw@cams.example/live/index.m3u8"},
            "cam-y-live": {"kind": "rtsp", "url": "rtsp://admin:pw@cam.example:554/s1"},
            "cam-y-tls": {"kind": "rtsp", "url": "rtsps://admin:pw@cam.example:322/s1"}}
    cfg, _ = sources.render_config(data, {"cam-y-live": ["8.8.4.4"], "cam-y-tls": ["8.8.4.4"]})
    assert "cams.example" not in cfg and f'"http://127.0.0.1:{sources.guard_port()}/cam-p-live/index.m3u8"' in cfg
    assert '"rtsp://admin:pw@8.8.4.4:554/s1"' in cfg
    assert '"rtsps://admin:pw@cam.example:322/s1"' in cfg   # TLS: имя нужно для сертификата


def test_supervisor_reapplies_only_on_meaningful_dns_change(app_env):
    assert sources._needs_reapply({"c": ["8.8.8.8", "8.8.4.4"]}, {"c": ["8.8.8.8"]}) is False   # round-robin
    assert sources._needs_reapply({"c": ["8.8.4.4"]}, {"c": ["8.8.8.8"]}) is True               # закреплённый пропал
    assert sources._needs_reapply({"c": ["8.8.8.8", "10.0.0.5"]}, {"c": ["8.8.8.8"]}) is True    # rebinding в частную сеть
    assert sources._needs_reapply({"c": ["10.0.0.5"]}, {"c": ["10.0.0.5"]}) is False             # уже заблокирован, без цикла
    assert sources._needs_reapply({"c": ["8.8.8.8"]}, None) is True
