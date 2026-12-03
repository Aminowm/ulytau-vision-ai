"""Replay the licensed M1 clip on the local demo site, preserving existing zones."""
import argparse
import getpass
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import warnings
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path

import httpx
from PIL import Image

SOURCE = Path(__file__).resolve().parents[2]
POINTS = [[0.30, 0.54], [0.60, 0.54], [0.60, 0.85], [0.30, 0.85]]
DIGEST = "f15a2299b70fe4f43b87e411ccc05641d34e4dd74139c3247acf61f630e3b3c0"
CAMERAS = {"parking": "cam-p-01", "yellow": "cam-y-01"}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def safe_mail(api):
    deliveries = api.get("/api/v1/deliveries", params={"limit": 1}).raise_for_status().json()
    recipients = api.get("/api/v1/recipients").raise_for_status().json()["items"]
    require(deliveries["smtp_configured"] is False and not any(r["is_active"] for r in recipients),
            "Для этой демонстрации нужен узел с отключённым SMTP и без активных получателей.")


def demo_zone(api, camera):
    path = f"/api/v1/cameras/{camera}/zones"
    for zone in api.get(path).raise_for_status().json()["items"]:
        if zone["is_active"] and zone["kind"] == "polygon" and zone["points"] == POINTS:
            return zone["id"]
    result = api.post(path, json={"name": "Демо M1 · Cars Passing by at Night",
                                  "kind": "polygon", "points": POINTS}).raise_for_status()
    return result.json()["id"]


def verify(api, module, zone, start, scale):
    origin = str(api.base_url).rstrip("/")
    parking = module == "parking"
    url = "/api/v1/parking/sessions" if parking else "/api/v1/yellow/visits"
    entry = start + timedelta(milliseconds=6667)
    # P: выезд — первый кадр подтверждённой серии вне зоны (FINAL_CV_REPORT.md), как и уход из зоны Y
    end = start + timedelta(milliseconds=10417)
    entry_field, end_field = ("entry_at", "exit_at") if parking else ("entered_at", "left_at")
    rows = api.get(url, params={"zone": zone, "from": start.isoformat(), "limit": 100}).raise_for_status().json()["items"]
    hits = [r for r in rows if r["zone"]["id"] == zone and r[entry_field]
            and datetime.fromisoformat(r[entry_field]) == entry and r["status"] == ("closed" if parking else "passed")]
    require(len(hits) == 1, f"{module}: завершённый визит этого прогона не найден однозначно.")
    item = api.get(f"{url}/{hits[0]['id']}").raise_for_status().json()
    require(datetime.fromisoformat(item[end_field]) == end, "Не совпало время выезда.")
    if parking:
        require(item["real_duration_ms"] == 3750 and item["duration_ms"] == 3750 * scale
                and item["amount_kzt"] == (0 if scale == 1 else 100) and item["calculation"]["matches_stored"],
                "Сумма или длительность расходится с контрольным расчётом.")
    else:
        require(item["duration_ms"] == 3750, "Не совпала длительность проезда.")
    frames = [e for e in item["evidence"] if e["kind"] == "frame"]
    require({datetime.fromisoformat(e["captured_at"]) for e in frames} == {entry, end}, "Нет кадров обеих границ.")
    for frame in frames:
        require(frame["integrity"] == "ok" and not frame["synthetic"], "Кадр не прошёл проверку.")
        content = api.get(frame["url"]).raise_for_status().content
        with Image.open(BytesIO(content)) as image:
            require(image.format == "JPEG" and image.size == (3840, 2160), "Неверный формат кадра.")
            image.load()
    if parking:
        print(f"Smart Parking: closed, 3750 мс, {item['amount_kzt']} ₸, ×{scale}. "
              f"{origin}/parking/sessions/{item['id']}", flush=True)
    else:
        print(f"Yellow Line Guard: passed, 3750 мс. {origin}/yellow/visits", flush=True)


def replay(api, module, data, models, mode, vehicle_provider="cpu"):
    clip = models / "public-traffic.webm"
    with clip.open("rb") as source:
        require(hashlib.file_digest(source, "sha256").hexdigest() == DIGEST, "Отличается SHA-256 видео.")
    safe_mail(api)
    token = (data / "run/worker_token").read_text().strip()
    camera = CAMERAS[module]
    path = f"/internal/v1/cameras/{camera}/config"
    headers = {"X-Worker-Token": token}
    cfg = api.get(path, headers=headers)
    if cfg.status_code == 404:
        api.post("/api/v1/cameras", json={"id": camera, "name": camera, "module": module}).raise_for_status()
        cfg = api.get(path, headers=headers)
    camera_cfg = cfg.raise_for_status().json()["camera"]
    require(camera_cfg["is_active"] and camera_cfg["module"] == module, "Проверьте назначение камеры.")
    settings = api.get(f"/api/v1/settings/{module}").raise_for_status().json()["value"]
    scale = settings.get("time_scale", 1)
    if module == "parking":
        require((settings["free_min"], settings["rate_kzt"]) == (15, 100) and scale in (1, 300),
                "Нужен тариф 15 мин, 100 ₸/ч, масштаб 1 или 300.")
    else:
        require((settings["threshold_s"], settings["fix_window_s"]) == (120,60), "Нужны таймеры 120/60 с.")
    zone = demo_zone(api, camera)
    with tempfile.TemporaryDirectory(prefix="ulytau-m4-") as directory:
        cal = Path(directory) / "sampling.json"
        cal.write_text(json.dumps({"interval_ms": 400, "anpr": mode, "vehicle_provider": vehicle_provider}))
        start = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(seconds=16)
        env = {**os.environ, "UV_WORKER_TOKEN": token, "PYTHONDONTWRITEBYTECODE": "1",
               "MPLCONFIGDIR": str(Path(directory)/"mpl")}
        print(f"{camera}: воспроизведение публичной записи · {mode}", flush=True)
        subprocess.run([sys.executable, "-m", "cv.worker", "--backend", str(api.base_url), "--camera", camera,
                        "--config", str(cal), "--models", str(models), "--file", str(clip),
                        "--start", start.isoformat(), "--data-dir", str(data),
                        "--output", str(data/"worker"/camera)], env=env, cwd=SOURCE, check=True)
        verify(api, module, zone, start, scale)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("module", choices=CAMERAS)
    parser.add_argument("--anpr", choices=("baseline", "yunet"), default="baseline")
    parser.add_argument("--vehicle-provider", choices=("cpu", "coreml"), default="cpu")
    parser.add_argument("--password-file", type=Path, help="private local admin password file")
    args = parser.parse_args()
    module = args.module
    key, default = ("Y", 8101) if module == "yellow" else ("P", 8102)
    port = int(os.getenv(f"UV_DEMO_{key}_PORT", default))
    data = Path(os.getenv(f"UV_DEMO_{key}_DATA", SOURCE / "data" / ("demo-" + module))).resolve()
    models = Path(os.getenv("UV_MODELS_DIR", SOURCE / ".venv/ulytau-models")).resolve()
    with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, follow_redirects=False, timeout=10) as api:
        html = api.get("/").raise_for_status().text
        require(f'<meta name="uv-module" content="{module}"' in html, "Порт принадлежит другому стенду.")
        if args.password_file:
            require(args.password_file.is_file() and not args.password_file.is_symlink()
                    and not args.password_file.stat().st_mode & 0o077, "Пароль должен лежать в приватном файле.")
            password = args.password_file.read_text().rstrip("\r\n")
        else:
            require(sys.stdin.isatty(), "Для скрытого ввода нужен терминал.")
            warnings.simplefilter("error", getpass.GetPassWarning)
            password = getpass.getpass(f"Пароль admin · {module} (ввод скрыт): ")
        auth = api.post("/api/v1/auth/login", json={"username": "admin", "password": password}).raise_for_status().json()
        api.headers["X-CSRF-Token"] = auth["csrf_token"]
        try:
            require(auth["user"]["role"] == "admin", "Для добавления зоны нужна роль admin.")
            replay(api, module, data, models, args.anpr, args.vehicle_provider)
        finally:
            api.post("/api/v1/auth/logout")


if __name__ == "__main__":
    try:
        main()
    except httpx.HTTPStatusError as exc:
        raise SystemExit(f"API вернул HTTP {exc.response.status_code} для {exc.request.url.path}.") from None
    except getpass.GetPassWarning:
        raise SystemExit("Скрытый ввод пароля недоступен. Используйте обычный терминал.") from None
    except httpx.RequestError:
        raise SystemExit("Ошибка соединения с локальным API.") from None
    except (RuntimeError, OSError, subprocess.CalledProcessError) as exc:
        raise SystemExit(str(exc)) from None
