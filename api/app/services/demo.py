"""Удалённое управление демонстрацией (M19): только заранее разрешённые сценарии этого стенда.

Сценарии задаёт владелец сервера в JSON-файле (UV_DEMO_SCENARIOS); из браузера приходит только `scenario_id`.
Воркер запускается проверенными скриптами deploy/local/worker.sh и down.sh: аргументы — списком, без shell.
На стенде одновременно идёт не больше одного демо-прогона; повторный запрос с тем же request_id
возвращает прежний ответ, слишком частые действия отклоняются.
Камеры сценариев — демонстрационные: письма по их событиям не отправляются никогда (delivery.process_due).
"""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import threading
import time
from collections import OrderedDict
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from ..config import get_settings
from ..errors import ApiError

log = logging.getLogger("ulytau.demo")
ROOT = Path(__file__).resolve().parents[3]
KINDS = ("video", "synthetic", "live")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
COOLDOWN_S = 2.0


@lru_cache(maxsize=1)
def _load(path: str, mtime: float) -> dict:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    out = {}
    for s in raw.get("scenarios", []):
        sid, kind, cam, src = s["id"], s["kind"], s["camera"], s["source"]
        if not ID_RE.match(sid) or kind not in KINDS or not ID_RE.match(cam):
            raise ValueError(f"demo scenario {sid!r}: неверный id/kind/camera")
        if not Path(src).is_file():
            raise ValueError(f"demo scenario {sid!r}: нет файла источника")
        out[sid] = {"id": sid, "kind": kind, "camera": cam, "source": src,
                    "title": s.get("title", {}), "note": s.get("note", {}),
                    "calibration": s.get("calibration")}
    return out


def scenarios() -> dict[str, dict]:
    out: dict[str, dict] = {}
    path = get_settings().demo_scenarios
    if path:
        try:
            out.update(_load(path, Path(path).stat().st_mtime))
        except (OSError, ValueError, KeyError, json.JSONDecodeError) as e:
            log.error("demo scenarios unavailable: %s", e)
    out.update(uploaded())
    return out


# ── собственные записи владельца (резервная демонстрация) ──
# Файл кладёт администратор через интерфейс; обрабатывается как запись (метка «ЗАПИСЬ», письма не отправляются).
UPLOAD_CAMERA = {"yellow": "cam-y-video", "parking": "cam-p-video"}
UPLOAD_EXT = (".mp4", ".mov", ".m4v", ".webm", ".mkv")
UPLOAD_MAX_BYTES = 2 * 1024 ** 3


def uploads_dir() -> Path:
    return Path(get_settings().data_dir) / "uploads"


def _uploads_index() -> Path:
    return uploads_dir() / "scenarios.json"


def uploaded() -> dict[str, dict]:
    try:
        raw = json.loads(_uploads_index().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {s["id"]: s for s in raw if Path(s["source"]).is_file()}


def _save_uploaded(items: dict[str, dict]) -> None:
    uploads_dir().mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = _uploads_index().with_suffix(".tmp")
    tmp.write_text(json.dumps(list(items.values()), ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, _uploads_index())
    os.chmod(_uploads_index(), 0o600)


def add_upload(module: str, title: str, src: Path) -> dict:
    items = uploaded()
    n = 1 + max([int(k.rsplit("-", 1)[1]) for k in items if re.fullmatch(r"own-[yp]-\d+", k)] or [0])
    sid = f"own-{module[0]}-{n}"
    dst = uploads_dir() / f"{sid}{src.suffix.lower()}"
    os.replace(src, dst)
    os.chmod(dst, 0o600)
    name = title.strip()[:80] or dst.name
    items[sid] = {"id": sid, "kind": "video", "camera": UPLOAD_CAMERA[module], "source": str(dst),
                  "title": {"ru": name, "kk": name}, "note": {"ru": "Собственная запись", "kk": "Өз жазбасы"},
                  "calibration": None, "uploaded": True}
    _save_uploaded(items)
    return items[sid]


def remove_upload(sid: str) -> bool:
    items = uploaded()
    sc = items.pop(sid, None)
    if sc is None:
        return False
    _save_uploaded(items)
    Path(sc["source"]).unlink(missing_ok=True)
    return True


def demo_cameras() -> set[str]:
    return {s["camera"] for s in scenarios().values()}


def _run_dir() -> Path:
    return Path(get_settings().data_dir) / "run"


def worker_alive(camera: str) -> bool:
    f = _run_dir() / f"cv-{camera}.pid"
    try:
        pid = int(f.read_text().strip())
        os.kill(pid, 0)
    except (OSError, ValueError):
        return False
    out = subprocess.run(["pgrep", "-f", r"cv\.worker|live-loop"], capture_output=True, text=True).stdout.split()
    return str(pid) in out


@lru_cache(maxsize=32)
def duration_ms(path: str) -> int | None:
    py = os.environ.get("UV_CV_PYTHON") or str(ROOT / ".venv/bin/python")
    try:
        out = subprocess.run([py, "-I", "-c", "import av,sys; c=av.open(sys.argv[1]); print(c.duration or 0)", path],
                             capture_output=True, text=True, timeout=20).stdout.strip()
        return int(out) // 1000 or None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def probe_ms(path: str) -> int | None:
    """Длительность загруженного файла без кэша (файл ещё временный)."""
    return duration_ms.__wrapped__(path)


def _env(extra: dict | None = None) -> dict:
    env = {k: v for k, v in os.environ.items()
           if k not in ("UV_ADMIN_PASSWORD", "UV_NEW_PASSWORD", "ULYTAU_RTSP_URL", "UV_RTSP_URL_FILE",
                        "UV_STOP_ONLY_CAMERA")}
    env.update(extra or {})
    return env


def _note(text: str) -> None:
    """Последняя ошибка панели — в data/run/demo.log (для разработчика; секретов в выводе скриптов нет)."""
    try:
        with open(_run_dir() / "demo.log", "a", encoding="utf-8") as f:
            f.write(f"{_now_iso()} {text.strip()[-500:]}\n")
    except OSError:
        pass


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")


class Controller:
    def __init__(self):
        self.lock = threading.Lock()
        self.phase = "idle"          # idle | starting | running | stopping | finished | stopped | failed
        self.scenario: str | None = None
        self.started_at: str | None = None
        self.by: str | None = None
        self.error: str | None = None
        self.last_action = 0.0
        self.seen: OrderedDict[str, dict] = OrderedDict()
        self.loaded = False

    # Состояние переживает перезапуск API (кто и когда запустил текущий прогон)
    def _file(self) -> Path:
        return _run_dir() / "demo-state.json"

    def _save(self):
        try:
            self._file().parent.mkdir(parents=True, exist_ok=True)
            self._file().write_text(json.dumps({"phase": self.phase, "scenario": self.scenario,
                                                "started_at": self.started_at, "by": self.by}))
        except OSError:
            pass

    def _load(self):
        if self.loaded:
            return
        self.loaded = True
        try:
            d = json.loads(self._file().read_text())
        except (OSError, ValueError):
            return
        self.scenario, self.started_at, self.by = d.get("scenario"), d.get("started_at"), d.get("by")
        # незавершённые переходы после перезапуска не продолжаются: фазу уточнит проверка процесса
        self.phase = "running" if d.get("phase") in ("starting", "running") else d.get("phase") or "idle"
        if self.phase == "stopping":
            self.phase = "stopped"

    # ── процессы (в тестах подменяются) ──
    def spawn(self, sc: dict, start_iso: str) -> tuple[int, str]:
        run = _run_dir()
        if sc["calibration"] is not None:
            (run / f"cv-{sc['camera']}.calibration.json").write_text(json.dumps(sc["calibration"]))
        cmd = ["bash", str(ROOT / "deploy/local/worker.sh"), sc["camera"]]
        extra = {}
        if sc["kind"] == "live":
            cmd.append("--rtsp-env"); extra["UV_RTSP_URL_FILE"] = sc["source"]
        else:
            cmd += ["--file", sc["source"], "--start", start_iso]
            if sc["kind"] == "synthetic":
                cmd.append("--synthetic")
        p = subprocess.run(cmd, env=_env(extra), capture_output=True, text=True, timeout=60)
        return p.returncode, (p.stdout + p.stderr)[-300:]

    def kill(self, camera: str) -> None:
        subprocess.run(["bash", str(ROOT / "deploy/local/down.sh")], env=_env({"UV_STOP_ONLY_CAMERA": camera}),
                       capture_output=True, text=True, timeout=120)

    # ── действия ──
    def _guard(self, request_id: str | None):
        if request_id and request_id in self.seen:
            return self.seen[request_id]
        if time.monotonic() - self.last_action < COOLDOWN_S:
            raise ApiError(429, "demo_too_fast")
        return None

    def _remember(self, request_id: str | None, result: dict) -> dict:
        self.last_action = time.monotonic()
        if request_id:
            self.seen[request_id] = result
            while len(self.seen) > 64:
                self.seen.popitem(last=False)
        return result

    def busy_camera(self) -> str | None:
        return next((c for c in sorted(demo_cameras()) if worker_alive(c)), None)

    def start(self, scenario_id: str, user: str, request_id: str | None, restart: bool = False) -> dict:
        sc = scenarios().get(scenario_id)
        if sc is None:
            raise ApiError(404, "demo_scenario_not_found")
        with self.lock:
            self._load()
            prev = self._guard(request_id)
            if prev is not None:
                return prev
            if self.phase in ("starting", "stopping"):
                raise ApiError(409, "demo_busy")
            busy = self.busy_camera()
            if busy and not restart:
                raise ApiError(409, "demo_already_running")
            self.phase, self.scenario, self.by, self.error = "starting", scenario_id, user, None
            self.started_at = _now_iso()
            self._save()
            threading.Thread(target=self._do_start, args=(sc, busy), daemon=True).start()
            return self._remember(request_id, {"accepted": True, "phase": "starting", "scenario": scenario_id})

    def _do_start(self, sc: dict, stop_first: str | None):
        try:
            if stop_first:
                self.kill(stop_first)
            rc, out = self.spawn(sc, self.started_at)
            ok = rc == 0 and "уже запущен" not in out
            with self.lock:
                self.phase = "running" if ok else "failed"
                self.error = None if ok else "worker_start_failed"
                self._save()
            if not ok:
                log.warning("demo start failed rc=%s", rc)
                _note(f"start {sc['id']} rc={rc}: {out}")
        except Exception as e:  # noqa: BLE001
            log.exception("demo start failed")
            _note(f"start {sc['id']}: {type(e).__name__}: {e}")
            with self.lock:
                self.phase, self.error = "failed", "worker_start_failed"
                self._save()

    def stop(self, user: str, request_id: str | None) -> dict:
        with self.lock:
            prev = self._guard(request_id)
            if prev is not None:
                return prev
            if self.phase == "stopping":
                return {"accepted": True, "phase": "stopping", "scenario": self.scenario}
            if self.phase == "starting":
                raise ApiError(409, "demo_busy")
            busy = self.busy_camera()
            if busy is None:
                raise ApiError(409, "demo_not_running")
            self.phase, self.by = "stopping", user
            self._save()
            threading.Thread(target=self._do_stop, args=(busy,), daemon=True).start()
            return self._remember(request_id, {"accepted": True, "phase": "stopping", "scenario": self.scenario})

    def _do_stop(self, camera: str):
        try:
            self.kill(camera)
        finally:
            with self.lock:
                self.phase = "stopped"
                self._save()

    def state(self) -> dict:
        with self.lock:
            self._load()
            phase, sid = self.phase, self.scenario
            busy = self.busy_camera() if phase not in ("starting", "stopping") else None
            if phase == "running" and busy is None:
                self.phase = phase = "finished"            # запись обработана до конца
                self._save()
            if phase in ("idle", "stopped", "finished", "failed") and busy is not None:
                phase = "running_external"                 # запущено не с панели (show.sh / demo.sh)
                sid = next((s["id"] for s in scenarios().values() if s["camera"] == busy), sid)
            return {"phase": phase, "scenario": sid, "started_at": self.started_at, "by": self.by,
                    "error": self.error, "busy_camera": busy}


controller = Controller()
