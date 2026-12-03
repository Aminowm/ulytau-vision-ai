"""Источники LIVE для камер: шлюз MediaMTX на стенде (RTSP/RTSPS, HLS, iPhone по RTMP).

Схема: источник → MediaMTX (127.0.0.1:<rtsp>) → cv.worker (--rtsp-env). CV-код не меняется: воркер
по-прежнему читает только локальный RTSP. Адреса источников с паролями хранятся в data/live/sources.json
(0600, каталог 0700), в конфигурации шлюза и в файлах адреса чтения; наружу (API, журналы, аудит)
отдаётся только маскированный адрес без учётных данных.

SSRF: администратор вводит адрес, к которому будет подключаться сервер. Разрешены только схемы
rtsp/rtsps/http(s)+.m3u8; имя узла разрешается заранее, и ни один из адресов не может быть
loopback, link-local (в т. ч. 169.254.169.254), multicast, зарезервированным, CGNAT/Tailscale (100.64/10);
частные сети — только при UV_SOURCES_ALLOW_PRIVATE=true. Проверка повторяется при каждом применении
конфигурации и запуске. Остаточный риск — смена DNS-ответа между проверкой и подключением (см. документацию).
"""
from __future__ import annotations

import concurrent.futures
import ipaddress
import json
import logging
import os
import re
import socket
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlunsplit, quote, urlsplit

from ..config import get_settings
from ..errors import ApiError

log = logging.getLogger("ulytau.sources")
ROOT = Path(__file__).resolve().parents[3]
KINDS = ("rtsp", "hls", "iphone", "browser")
PUSH_KINDS = ("iphone", "browser")   # видео присылает телефон, а не забирает шлюз
CAM_RE = re.compile(r"^[a-z0-9][a-z0-9\-_]{2,63}$")
CGNAT = ipaddress.ip_network("100.64.0.0/10")
MAX_URL = 1024


# ───────────────────────── хранение ─────────────────────────

def live_dir() -> Path:
    d = Path(get_settings().data_dir) / "live"
    d.mkdir(parents=True, exist_ok=True)
    os.chmod(d, 0o700)
    return d


def _write_private(path: Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def load() -> dict[str, dict]:
    try:
        return json.loads((live_dir() / "sources.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save(data: dict[str, dict]) -> None:
    _write_private(live_dir() / "sources.json", json.dumps(data, ensure_ascii=False, indent=1))


def _secret(name: str) -> str:
    p = live_dir() / f"{name}.pw"
    if not p.is_file() or not p.read_text().strip():
        import secrets
        _write_private(p, secrets.token_urlsafe(18))
    return p.read_text().strip()


# ───────────────────────── проверка адреса (SSRF) ─────────────────────────

def _bad_ip(ip: ipaddress._BaseAddress) -> str | None:
    s = get_settings()
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if ip.is_loopback:
        return None if s.sources_allow_loopback else "loopback"
    if ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
        return "special"
    if isinstance(ip, ipaddress.IPv4Address) and ip in CGNAT:
        return "special"
    if ip.is_private:
        return None if s.sources_allow_private else "private"
    if not ip.is_global:
        return "special"
    return None


def _resolve(host: str) -> list[str]:
    with concurrent.futures.ThreadPoolExecutor(1) as ex:
        fut = ex.submit(socket.getaddrinfo, host, None)
        try:
            infos = fut.result(timeout=5)
        except (concurrent.futures.TimeoutError, OSError) as e:
            raise ApiError(422, "source_host_unresolved") from e
    return sorted({i[4][0] for i in infos})


def validate(kind: str, url: str | None) -> dict:
    """Проверяет адрес; возвращает разобранные части (без вывода секретов)."""
    if kind not in KINDS:
        raise ApiError(422, "source_kind_invalid")
    if kind == "iphone":
        return {"scheme": "rtmp-publish", "host": "", "port": None}
    if kind == "browser":
        return {"scheme": "browser-push", "host": "", "port": None}
    if not url or len(url) > MAX_URL or re.search(r"[\s\x00-\x1f\x7f]", url):
        raise ApiError(422, "source_url_invalid")
    try:
        u = urlsplit(url)
        port = u.port
    except ValueError as e:
        raise ApiError(422, "source_url_invalid") from e
    scheme = (u.scheme or "").lower()
    allowed = ("rtsp", "rtsps") if kind == "rtsp" else ("http", "https")
    if scheme not in allowed or not u.hostname:
        raise ApiError(422, "source_url_invalid")
    if kind == "hls" and not u.path.lower().endswith(".m3u8"):
        raise ApiError(422, "source_url_invalid")
    if port is not None and not 1 <= port <= 65535:
        raise ApiError(422, "source_url_invalid")
    host = u.hostname
    try:
        addrs = [host] if ipaddress.ip_address(host) else []
    except ValueError:
        addrs = _resolve(host)
    if not addrs:
        raise ApiError(422, "source_host_unresolved")
    for a in addrs:
        why = _bad_ip(ipaddress.ip_address(a.split("%")[0]))
        if why:
            raise ApiError(422, f"source_host_forbidden_{why}")
    return {"scheme": scheme, "host": host, "port": port, "addrs": addrs}


def mask(kind: str, url: str | None) -> str:
    if kind in PUSH_KINDS or not url:
        return ""
    u = urlsplit(url)
    host = u.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    port = f":{u.port}" if u.port else ""
    return f"{u.scheme}://{'***@' if (u.username or u.password) else ''}{host}{port}{u.path}"


def public_view(camera_id: str) -> dict | None:
    s = load().get(camera_id)
    if not s:
        return None
    return {"kind": s["kind"], "url_masked": mask(s["kind"], s.get("url")),
            "has_credentials": bool(s.get("url") and (urlsplit(s["url"]).username or urlsplit(s["url"]).password)),
            "updated_at": s.get("updated_at"), "updated_by": s.get("updated_by"), "blocked": blocked_reason(camera_id)}


# ───────────────────────── шлюз MediaMTX ─────────────────────────

def lan_ip() -> str | None:
    """Адрес интерфейса маршрута по умолчанию (без отправки пакетов)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))
            ip = s.getsockname()[0]
        return None if ip.startswith("127.") else ip
    except OSError:
        return None


def _q(v: str) -> str:
    return json.dumps(v)   # строка JSON — допустимый скаляр YAML, без интерпретации спецсимволов


def guard_port() -> int:
    st = get_settings()
    return st.gateway_guard_port or st.gateway_rtsp_port + 1


def _pinned(url: str, ip: str) -> str:
    """Тот же адрес RTSP, но с уже проверенным IP вместо имени узла: MediaMTX не разрешает имя сам (DNS rebinding)."""
    u = urlsplit(url)
    user = u.netloc.rpartition("@")[0]
    host = f"[{ip}]" if ":" in ip else ip
    netloc = (f"{user}@" if user else "") + host + (f":{u.port}" if u.port else "")
    return urlunsplit((u.scheme, netloc, u.path, u.query, ""))


def _gateway_source(cam: str, s: dict, addrs: list[str] | None) -> str:
    if s["kind"] == "hls":
        return f"http://127.0.0.1:{guard_port()}/{cam}/index.m3u8"
    if urlsplit(s["url"]).scheme.lower() == "rtsp" and addrs:
        return _pinned(s["url"], addrs[0])
    return s["url"]   # rtsps: имя узла нужно для проверки сертификата; повторная проверка — в надзоре


def render_config(data: dict[str, dict], resolved: dict[str, list[str]] | None = None) -> tuple[str, str | None]:
    st = get_settings()
    resolved = resolved or {}
    read_pw, pub_pw, bridge_pw = _secret("gateway-read"), _secret("gateway-publish"), _secret("gateway-bridge")
    browser = sorted(c for c, s in data.items() if s["kind"] == "browser")
    rx_br = "~^(" + "|".join(re.escape(n) for n in browser) + ")$" if browser else "~^$"
    iphone = sorted(c for c, s in data.items() if s["kind"] == "iphone")
    lan = lan_ip() if iphone else None
    names = sorted(data)
    rx = "~^(" + "|".join(re.escape(n) for n in names) + ")$" if names else "~^$"
    rx_pub = "~^(" + "|".join(re.escape(n) for n in iphone) + ")$" if iphone else "~^$"
    lines = [
        "logLevel: info", "logDestinations: [stdout]", "authMethod: internal", "authInternalUsers:",
        "  - user: worker", f"    pass: {_q(read_pw)}", "    ips: [\"127.0.0.1\", \"::1\"]",
        f"    permissions: [{{action: read, path: {_q(rx)}}}]",
        "  - user: iphone", f"    pass: {_q(pub_pw)}", "    ips: []",
        f"    permissions: [{{action: publish, path: {_q(rx_pub)}}}]",
        "  - user: bridge", f"    pass: {_q(bridge_pw)}", "    ips: [\"127.0.0.1\", \"::1\"]",
        f"    permissions: [{{action: publish, path: {_q(rx_br)}}}]",
        "api: false", "metrics: false", "pprof: false", "playback: false",
        "rtsp: true", "rtspTransports: [tcp]", f"rtspAddress: {_q(f'127.0.0.1:{st.gateway_rtsp_port}')}",
        f"rtmp: {'true' if lan else 'false'}",
        f"rtmpAddress: {_q(f'{lan}:{st.gateway_rtmp_port}' if lan else f'127.0.0.1:{st.gateway_rtmp_port}')}",
        "hls: false", "webrtc: false", "srt: false", "moq: false",
        "paths:",
    ]
    if not names:
        lines[-1] = "paths: {}"
    for cam in names:
        s = data[cam]
        if s["kind"] in PUSH_KINDS:
            lines.append(f"  {cam}: {{}}")
        else:
            lines += [f"  {cam}:", f"    source: {_q(_gateway_source(cam, s, resolved.get(cam)))}", "    sourceOnDemand: false"]
            if s["kind"] == "rtsp":
                lines.append("    rtspTransport: tcp")
    return "\n".join(lines) + "\n", lan


def bridge_url(camera_id: str) -> str:
    """Адрес публикации моста браузерной камеры (только 127.0.0.1)."""
    pw = _secret("gateway-bridge")
    return f"rtsp://bridge:{quote(pw, safe='')}@127.0.0.1:{get_settings().gateway_rtsp_port}/{camera_id}"


def reader_file(camera_id: str) -> Path:
    return live_dir() / f"rtsp-{camera_id}.url"


def gateway_running() -> bool:
    try:
        pid = int((live_dir() / "gateway.pid").read_text().strip())
        os.kill(pid, 0)
    except (OSError, ValueError):
        return False
    out = subprocess.run(["pgrep", "-f", "mediamtx"], capture_output=True, text=True).stdout.split()
    return str(pid) in out


def apply() -> str | None:
    """Перепроверяет адреса, пишет конфигурацию шлюза и запускает/перезапускает его. Возвращает адрес сети для iPhone."""
    st = get_settings()
    data = load()
    resolved, blocked = {}, {}
    for cam, s in data.items():
        try:
            resolved[cam] = validate(s["kind"], s.get("url")).get("addrs") or []
        except ApiError as e:   # адрес стал запрещённым или не разрешается: источник исключается из шлюза
            blocked[cam] = e.code
            log.warning("live source %s excluded from gateway: %s", cam, e.code)
    active = {c: s for c, s in data.items() if c not in blocked}
    text, lan = render_config(active, resolved)
    d = live_dir()
    _write_private(d / "blocked.json", json.dumps(blocked))
    seen = _fingerprint({c: s for c, s in data.items() if c in blocked})   # фактические адреса запрещённых
    _write_private(d / "resolved.json", json.dumps(
        {c: (seen.get(c, []) if c in blocked else resolved.get(c, [])) for c in data if data[c]["kind"] == "rtsp"}))
    _secret("gateway-guard")
    if any(s["kind"] == "hls" for s in active.values()):
        start_guard()
    else:
        stop_guard()
    _write_private(d / "gateway.yml", text)
    read_pw = _secret("gateway-read")
    for cam in active:
        _write_private(reader_file(cam), f"rtsp://worker:{quote(read_pw, safe='')}@127.0.0.1:{st.gateway_rtsp_port}/{cam}")
    subprocess.run(["bash", str(ROOT / "deploy/live/gateway.sh"), "restart" if active else "stop", str(d), st.mediamtx_bin],
                   capture_output=True, text=True, timeout=30, check=False)
    return lan


def _fingerprint(data: dict[str, dict]) -> dict[str, list[str]]:
    """Текущие адреса узлов источников RTSP/RTSPS (HLS разрешается фильтром при каждом запросе)."""
    out = {}
    for cam, s in sorted(data.items()):
        if s["kind"] != "rtsp" or not s.get("url"):
            continue
        host = urlsplit(s["url"]).hostname or ""
        try:
            ipaddress.ip_address(host)
            out[cam] = [host]
        except ValueError:
            try:
                out[cam] = _resolve(host)
            except ApiError:
                out[cam] = []
    return out


def _needs_reapply(current: dict[str, list[str]], last: dict | None) -> bool:
    """Перестраивать шлюз только при существенной смене: другой состав источников, закреплённый адрес пропал
    из ответа DNS, среди адресов появился запрещённый или запрещённый источник снова стал допустимым."""
    if last is None or set(current) != set(last):
        return True
    for cam, addrs in current.items():
        prev = last.get(cam) or []
        if bool(addrs) != bool(prev):
            return True
        if prev and prev[0] not in addrs:
            return True
        for a in addrs:
            if _bad_ip(ipaddress.ip_address(a.split("%")[0])) and a not in prev:
                return True
    return False


def guard_running() -> bool:
    try:
        pid = int((live_dir() / "guard.pid").read_text().strip())
        os.kill(pid, 0)
    except (OSError, ValueError):
        return False
    out = subprocess.run(["pgrep", "-f", "app.services.hls_guard"], capture_output=True, text=True).stdout.split()
    return str(pid) in out


def start_guard() -> bool:
    if guard_running():
        return True
    import sys

    d = live_dir()
    logf = open(d / "guard.log", "ab")
    try:
        p = subprocess.Popen([sys.executable, "-m", "app.services.hls_guard", str(d), str(guard_port())],
                             cwd=str(ROOT / "api"), stdout=logf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             start_new_session=True)
    finally:
        logf.close()
    _write_private(d / "guard.pid", str(p.pid))
    return True


def stop_guard() -> None:
    import signal

    d = live_dir()
    if guard_running():
        try:
            os.kill(int((d / "guard.pid").read_text().strip()), signal.SIGTERM)
        except (OSError, ValueError):
            pass
    (d / "guard.pid").unlink(missing_ok=True)


def blocked_reason(camera_id: str) -> str | None:
    try:
        return json.loads((live_dir() / "blocked.json").read_text()).get(camera_id)
    except (OSError, ValueError):
        return None


def supervise_once() -> str:
    """Один шаг надзора: шлюз должен работать, пока есть источники; при смене адреса сети (iPhone) — перестроить.
    Возвращает действие для журнала: none | started | reconfigured | failed."""
    data = load()
    if not data:
        stop_guard()
        return "none"
    # Имена узлов RTSP/RTSPS проверяются заново: смена адресов (в т. ч. DNS rebinding) → перепроверка и перестройка
    try:
        last = json.loads((live_dir() / "resolved.json").read_text())
    except (OSError, ValueError):
        last = None
    if _needs_reapply(_fingerprint(data), last):
        apply()
        return "reconfigured"
    if any(s["kind"] == "hls" for s in data.values()) and not guard_running():
        if start_guard():
            return "guard_started"
    try:
        cfg = (live_dir() / "gateway.yml").read_text()
    except OSError:
        cfg = ""
    if any(s["kind"] == "iphone" for s in data.values()):
        lan = lan_ip()
        if lan and f'rtmpAddress: "{lan}:' not in cfg:
            apply()
            return "reconfigured"
    if gateway_running():
        return "none"
    st = get_settings()
    r = subprocess.run(["bash", str(ROOT / "deploy/live/gateway.sh"), "start", str(live_dir()), st.mediamtx_bin],
                       capture_output=True, text=True, timeout=30, check=False)
    return "started" if r.returncode == 0 else "failed"


async def supervisor(stop, interval: float = 15.0) -> None:
    """Фоновый надзор за шлюзом LIVE (автовосстановление после падения MediaMTX или перезапуска API)."""
    import asyncio

    while not stop.is_set():
        try:
            action = await asyncio.to_thread(supervise_once)
            if action != "none":
                log.warning("live gateway supervisor: %s", action)
        except Exception:  # noqa: BLE001 — надзор не должен ронять API
            log.exception("live gateway supervisor failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
        except asyncio.TimeoutError:
            pass


def publish_info(camera_id: str) -> dict:
    s = load().get(camera_id)
    if not s or s["kind"] != "iphone":
        raise ApiError(404, "source_not_iphone")
    lan = lan_ip()
    if not lan:
        raise ApiError(409, "no_network_address")
    pw = _secret("gateway-publish")
    port = get_settings().gateway_rtmp_port
    return {"rtmp_url": f"rtmp://{lan}:{port}/{camera_id}?user=iphone&pass={quote(pw, safe='')}",
            "lan_ip": lan, "port": port, "path": camera_id}


# ───────────────────────── проверка соединения ─────────────────────────

_PROBE = r"""
import av, io, json, os, sys, time
url = os.environ.pop("UV_PROBE_URL"); out = sys.argv[1]; deadline = time.monotonic() + float(sys.argv[2])
err = "timeout"
while time.monotonic() < deadline:
    t0 = time.monotonic()
    try:
        with av.open(url, options={"rtsp_transport": "tcp"}, timeout=(8, 5)) as c:
            vs = c.streams.video[0]
            first = None; n = 0; t1 = None; last = None
            for f in c.decode(vs):
                if first is None:
                    first_ms = int((time.monotonic() - t0) * 1000); t1 = time.monotonic(); first = f
                    img = f.to_image(); tmp = out + ".tmp"; img.save(tmp, "JPEG", quality=85); os.replace(tmp, out)
                n += 1; last = f
                if time.monotonic() - t1 >= 2.0 or n >= 60:
                    break
            if first is not None:
                import numpy as np
                g = first.to_ndarray(format="gray").astype("float32")
                lap = g[1:-1, :-2] + g[1:-1, 2:] + g[:-2, 1:-1] + g[2:, 1:-1] - 4 * g[1:-1, 1:-1]
                span = (last.time or 0) - (first.time or 0) if last is not None and first.time is not None else 0
                print(json.dumps({"ok": True, "width": first.width, "height": first.height, "codec": vs.codec_context.name,
                                  "fps": round(float(vs.average_rate or 0), 2), "first_frame_ms": first_ms,
                                  "measured_fps": round((n - 1) / span, 1) if n > 1 and span > 0 else None,
                                  "brightness": round(float(g.mean()), 1), "sharpness": round(float(lap.var()), 1)}))
                sys.exit(0)
        err = "no_video"
    except IndexError:
        err = "no_video"
    except Exception as e:
        m = str(e).lower()
        err = ("unauthorized" if "401" in m or "unauthor" in m else "not_found" if "404" in m or "not found" in m
               else "timeout" if "timed out" in m or "timeout" in m else "unreachable")
    time.sleep(1.5)
print(json.dumps({"ok": False, "error": err}))
"""


def probe(camera_id: str, snapshot: Path, budget_s: float = 20.0) -> dict:
    """Читает один кадр через шлюз (тот же путь, что у воркера) и сохраняет его как опорный снимок камеры."""
    if not reader_file(camera_id).is_file():
        raise ApiError(404, "source_not_configured")
    py = os.environ.get("UV_CV_PYTHON") or str(ROOT / ".venv/bin/python")
    snapshot.parent.mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("UV_SMTP", "UV_ADMIN", "UV_NEW_PASSWORD", "ULYTAU_RTSP"))}
    env["UV_PROBE_URL"] = reader_file(camera_id).read_text().strip()
    try:
        p = subprocess.run([py, "-I", "-c", _PROBE, str(snapshot), str(budget_s)], env=env,
                           capture_output=True, text=True, timeout=budget_s + 15)
        line = (p.stdout.strip().splitlines() or ["{}"])[-1]
        res = json.loads(line)
    except (subprocess.TimeoutExpired, ValueError):
        res = {"ok": False, "error": "timeout"}
    if not res.get("ok"):
        res["error"] = _gateway_reason(camera_id) or res.get("error") or "unreachable"
    res["checked_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return res


def _gateway_reason(camera_id: str) -> str | None:
    """Причина по последним строкам журнала шлюза для этой камеры (сами строки наружу не отдаются)."""
    try:
        with open(live_dir() / "gateway.log", "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 65536))
            tail = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return None
    lines = [ln.lower() for ln in tail if f"[path {camera_id}]" in ln and " err " in f" {ln.lower()} "]
    if not lines:
        return None
    m = lines[-1]
    if "401" in m or "unauthorized" in m or "authentication" in m:
        return "unauthorized"
    if "404" in m or "not found" in m:
        return "not_found"
    if "timeout" in m or "timed out" in m or "deadline" in m:
        return "timeout"
    if "refused" in m or "no route" in m or "unreachable" in m or "no such host" in m:
        return "unreachable"
    if "codec" in m or "unsupported" in m:
        return "unsupported"
    return "unreachable"


# ───────────────────────── анализ (воркер ИИ) ─────────────────────────

def analysis_running(camera_id: str) -> bool:
    from .demo import worker_alive
    return worker_alive(camera_id)


def _env() -> dict:
    return {k: v for k, v in os.environ.items()
            if k not in ("UV_ADMIN_PASSWORD", "UV_NEW_PASSWORD", "ULYTAU_RTSP_URL", "UV_RTSP_URL_FILE",
                         "UV_STOP_ONLY_CAMERA")}


def start_analysis(camera_id: str) -> None:
    if not reader_file(camera_id).is_file() or camera_id not in load():
        raise ApiError(404, "source_not_configured")
    if not gateway_running():
        apply()
    env = _env()
    env["UV_RTSP_URL_FILE"] = str(reader_file(camera_id))
    p = subprocess.run(["bash", str(ROOT / "deploy/local/worker.sh"), camera_id, "--rtsp-env"], env=env,
                       capture_output=True, text=True, timeout=60)
    if p.returncode != 0:
        log.warning("live worker start failed rc=%s", p.returncode)
        raise ApiError(500, "analysis_start_failed")


def stop_analysis(camera_id: str) -> None:
    env = _env()
    env["UV_STOP_ONLY_CAMERA"] = camera_id
    subprocess.run(["bash", str(ROOT / "deploy/local/down.sh")], env=env, capture_output=True, text=True, timeout=120)
