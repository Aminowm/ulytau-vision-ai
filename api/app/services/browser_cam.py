"""Камера в браузере: временные ссылки, приём JPEG-кадров по HTTPS и мост в шлюз LIVE.

Почему не WebRTC/WHIP: публичный доступ идёт через Tailscale Funnel — только HTTPS/TCP на портах
443/8443/10000, все заняты стендами. Медиаканалу WebRTC нужен UDP или ICE-TCP с публичным адресом
(TURN/отдельный порт) — это дополнительная инфраструктура. Кадры JPEG по HTTPS проходят через тот же
Funnel и через любой NAT телефона.

Безопасность:
* ссылка = случайный токен 256 бит; на сервере хранится только SHA-256, срок действия, камера, автор;
  в адресе страницы токен стоит после «#» — браузер не отправляет его в запросе страницы и журналах;
* кадры принимаются только для камеры этого токена, если её источник — «браузер»;
* размер ≤ MAX_BYTES, только JPEG (проверка заголовка и размеров), не чаще MIN_INTERVAL_MS;
* очередь к мосту — 1 кадр: при задержке старый кадр заменяется новым, задержка не копится;
* отметки времени ставит сервер при приёме.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import queue
import secrets
import struct
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone

from ..config import get_settings
from ..errors import ApiError
from . import sources

MAX_BYTES = 1_500_000
MIN_INTERVAL_MS = 120          # не чаще ~8 кадров/с
MIN_SIDE, MAX_SIDE = 320, 1920
DEFAULT_TTL_MIN, MAX_TTL_MIN = 240, 24 * 60
IDLE_STOP_S = 30               # мост завершается, если кадров нет 30 с


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(d: datetime) -> str:
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# ───────────────────────── ссылки ─────────────────────────

def _tokens_path():
    return sources.live_dir() / "browser-tokens.json"


def _load_tokens() -> dict:
    try:
        return json.loads(_tokens_path().read_text())
    except (OSError, ValueError):
        return {}


def _save_tokens(data: dict) -> None:
    now = _iso(_now())
    sources._write_private(_tokens_path(), json.dumps({h: v for h, v in data.items() if v["expires_at"] > now}))


def create_link(camera_id: str, user: str, ttl_min: int) -> dict:
    ttl = max(5, min(int(ttl_min or DEFAULT_TTL_MIN), MAX_TTL_MIN))
    token = secrets.token_urlsafe(32)
    exp = _now() + timedelta(minutes=ttl)
    data = _load_tokens()
    data[_hash(token)] = {"camera": camera_id, "expires_at": _iso(exp), "created_by": user, "created_at": _iso(_now())}
    _save_tokens(data)
    base = get_settings().public_base_url.rstrip("/")
    return {"url": f"{base}/broadcast#t={token}", "expires_at": _iso(exp), "ttl_minutes": ttl}


def revoke(camera_id: str) -> int:
    data = _load_tokens()
    keep = {h: v for h, v in data.items() if v["camera"] != camera_id}
    _save_tokens(keep)
    stop_bridge(camera_id)
    return len(data) - len(keep)


def active_links(camera_id: str) -> list[dict]:
    now = _iso(_now())
    return [{"expires_at": v["expires_at"], "created_by": v["created_by"], "created_at": v["created_at"]}
            for v in _load_tokens().values() if v["camera"] == camera_id and v["expires_at"] > now]


def check(token: str | None) -> str:
    """→ ID камеры. 401 — нет/неверный/истёкший токен; 409 — источник камеры уже не «браузер»."""
    if not token or len(token) > 128:
        raise ApiError(401, "broadcast_token_invalid")
    rec = _load_tokens().get(_hash(token))
    if not rec or rec["expires_at"] <= _iso(_now()):
        raise ApiError(401, "broadcast_token_invalid")
    src = sources.load().get(rec["camera"])
    if not src or src["kind"] != "browser":
        raise ApiError(409, "broadcast_source_changed")
    return rec["camera"]


def token_expires(token: str) -> str | None:
    rec = _load_tokens().get(_hash(token))
    return rec["expires_at"] if rec else None


# ───────────────────────── кадры ─────────────────────────

def validate_jpeg(data: bytes) -> tuple[int, int]:
    if len(data) > MAX_BYTES:
        raise ApiError(413, "frame_too_large")
    if not data.startswith(b"\xff\xd8"):
        raise ApiError(415, "frame_not_jpeg")
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as im:
            if im.format != "JPEG":
                raise ApiError(415, "frame_not_jpeg")
            w, h = im.size
    except ApiError:
        raise
    except Exception as e:  # noqa: BLE001 — повреждённый JPEG
        raise ApiError(415, "frame_not_jpeg") from e
    if not (MIN_SIDE <= min(w, h) and max(w, h) <= MAX_SIDE):
        raise ApiError(422, "frame_size_invalid")
    return w, h


class Bridge:
    def __init__(self, camera_id: str):
        self.camera = camera_id
        self.q: queue.Queue[bytes] = queue.Queue(maxsize=1)
        self.received = self.dropped = 0
        self.last_at = 0.0
        self.last_size = None
        env = {k: v for k, v in os.environ.items() if not k.startswith("UV_SMTP")}
        env["UV_BRIDGE_URL"] = sources.bridge_url(camera_id)
        py = os.environ.get("UV_CV_PYTHON") or str(sources.ROOT / ".venv/bin/python")
        logf = open(sources.live_dir() / f"bridge-{camera_id}.log", "ab")
        try:
            self.proc = subprocess.Popen([py, str(sources.ROOT / "deploy/live/browser_bridge.py")], stdin=subprocess.PIPE,
                                         stdout=logf, stderr=subprocess.STDOUT, env=env, start_new_session=True)
        finally:
            logf.close()
        self.thread = threading.Thread(target=self._pump, daemon=True)
        self.thread.start()

    def alive(self) -> bool:
        return self.proc.poll() is None

    def _pump(self) -> None:
        while self.alive():
            try:
                data = self.q.get(timeout=1)
            except queue.Empty:
                if self.last_at and time.monotonic() - self.last_at > IDLE_STOP_S:
                    break
                continue
            try:
                self.proc.stdin.write(struct.pack(">I", len(data)) + data)
                self.proc.stdin.flush()
            except (BrokenPipeError, OSError, ValueError):
                break
        self.close()

    def push(self, data: bytes) -> None:
        self.received += 1
        self.last_at = time.monotonic()
        try:
            self.q.put_nowait(data)
        except queue.Full:            # мост не успевает: заменяем старый кадр новым
            try:
                self.q.get_nowait()
                self.dropped += 1
            except queue.Empty:
                pass
            self.q.put_nowait(data)

    def close(self) -> None:
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()


_bridges: dict[str, Bridge] = {}
_last_frame: dict[str, float] = {}
_lock = threading.Lock()


def accept_frame(camera_id: str, data: bytes) -> dict:
    now = time.monotonic()
    with _lock:
        prev = _last_frame.get(camera_id, 0.0)
        if (now - prev) * 1000 < MIN_INTERVAL_MS:
            raise ApiError(429, "frame_rate_limited")
        _last_frame[camera_id] = now
    w, h = validate_jpeg(data)
    with _lock:
        b = _bridges.get(camera_id)
        if b is None or not b.alive():
            b = _bridges[camera_id] = Bridge(camera_id)
    b.push(data)
    b.last_size = (w, h)
    return {"ok": True, "received": b.received, "dropped": b.dropped, "width": w, "height": h,
            "min_interval_ms": MIN_INTERVAL_MS}


def status(camera_id: str) -> dict:
    b = _bridges.get(camera_id)
    if b is None:
        return {"connected": False, "received": 0, "dropped": 0, "last_frame_age_s": None, "size": None}
    age = time.monotonic() - b.last_at if b.last_at else None
    return {"connected": b.alive() and age is not None and age < 3, "received": b.received, "dropped": b.dropped,
            "last_frame_age_s": None if age is None else round(age, 1), "size": b.last_size}


def stop_bridge(camera_id: str) -> None:
    with _lock:
        b = _bridges.pop(camera_id, None)
    if b is not None:
        b.close()
