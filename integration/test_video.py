"""Real public-clip test. All application traffic is loopback and SMTP is disabled."""
import base64
import hashlib
import json
import os
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from contextlib import closing
from pathlib import Path

import cv2
import pytest
import uvicorn
from PIL import Image
from io import BytesIO

from api.tests.conftest import make_zone
from cv.ingest.video import frames as media_frames

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def origin(app_env, monkeypatch, request):
    app, _ = app_env
    if os.getenv("ULYTAU_M1_BROWSER") == "1":
        from app.config import get_settings
        from app.main import create_app
        monkeypatch.setenv("UV_SERVE_WEB_DIST", "true")
        get_settings.cache_clear()
        app = create_app(run_delivery=False)
    outage_seconds = request.param
    forwarded_after_outage = False
    if outage_seconds:
        from starlette.responses import Response
        backend = app
        until = None

        async def gated_api(scope, receive, send):
            nonlocal until, forwarded_after_outage
            path = scope.get("path", "")
            if path.startswith("/internal/v1/"):
                now = time.monotonic()
                if until is None and path in ("/internal/v1/events", "/internal/v1/recognitions"):
                    until = now + outage_seconds
                if until is not None:
                    if now < until:
                        await Response(status_code=503)(scope, receive, send)
                        return
                    if path in ("/internal/v1/events", "/internal/v1/recognitions"):
                        forwarded_after_outage = True
            await backend(scope, receive, send)
        app = gated_api
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        config = uvicorn.Config(app, lifespan="off", log_level="error", access_log=False, ws="none")
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]})
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started:
                assert thread.is_alive() and time.monotonic() < deadline
                time.sleep(.05)
            yield f"http://127.0.0.1:{listener.getsockname()[1]}"
        finally:
            server.should_exit = True
            thread.join(timeout=10)
    if outage_seconds:
        assert forwarded_after_outage


@pytest.mark.skipif(not os.getenv("ULYTAU_M1_CLIP"), reason="requires pinned public clip and real local models")
@pytest.mark.parametrize("module,scale,origin,anpr", [
    ("yellow", 1, 0, "baseline"), ("parking", 1, 0, "baseline"), ("parking", 300, 0, "baseline"),
    ("yellow", 1, 0, "yunet"), ("parking", 300, 0, "yunet"),
    pytest.param("parking", 300, 20, "baseline", id="parking-outage-20s"),
], indirect=["origin"])
def test_video_to_authenticated_journal(module, scale, origin, anpr, clients, app_env, tmp_path):
    clip = Path(os.environ["ULYTAU_M1_CLIP"]).resolve()
    with clip.open("rb") as stream:
        assert hashlib.file_digest(stream, "sha256").hexdigest() == "f15a2299b70fe4f43b87e411ccc05641d34e4dd74139c3247acf61f630e3b3c0"
    if anpr == "yunet" and not (Path(os.environ["ULYTAU_MODELS"])/"plate_detector.onnx").exists():
        pytest.skip("optional pinned YuNet weights required")
    cam = "cam-y-01" if module == "yellow" else "cam-p-01"
    admin, operator = clients["admin"], clients["operator"]
    if module == "parking":
        assert admin.put("/api/v1/settings/parking",json={"time_scale": scale}).status_code == 200
        users = admin.get("/api/v1/users").json()["items"]
        recipient_id = next(u["id"] for u in users if u["username"] == "recipient")
        response = admin.post("/api/v1/recipients", json={
            "name": "M1", "module": "parking", "address": "m1@example.com",
            "user_id": recipient_id, "locale": "kk",
        })
        assert response.status_code == 201
    make_zone(admin, cam, points=[[.3,.54],[.6,.54],[.6,.85],[.3,.85]])
    calibration = tmp_path/"cv.json"
    calibration.write_text(json.dumps({"interval_ms": 400, "anpr": anpr}))
    state = tmp_path/"worker"
    proc = subprocess.run([sys.executable, "-m", "cv.worker", "--backend", origin, "--camera", cam,
                           "--config", str(calibration), "--start", "2024-01-03T00:00:00Z",
                           "--file", str(clip), "--models", os.environ["ULYTAU_MODELS"],
                           "--data-dir", str(tmp_path), "--output", str(state)],
                          cwd=ROOT, capture_output=True, text=True, timeout=240)
    assert proc.returncode == 0, (proc.stdout,proc.stderr[-800:])
    stats = json.loads(proc.stdout)
    assert stats["pending_delivery"] == stats["held_delivery"] == 0
    preview = f"/api/v1/cameras/{cam}/preview"
    index = operator.get(preview).json()
    assert index["source"] == "file" and index["status"] == "complete"
    assert len(index["frames"]) > 2 and index["frames"] == sorted(set(index["frames"]))
    prefix = f"{preview}/{index['run']}"
    target = f"{prefix}/{index['frames'][0]}"
    assert app_env[1].get(target).status_code == 401
    assert clients["recipient"].get(target).status_code == 403
    assert operator.get(f"{preview}/previous/0").status_code == 410
    # Independent PTS decode: each served JPEG must derive from the exact original frame.
    checksums = {}
    for original in media_frames(str(clip), datetime(2024,1,3,tzinfo=timezone.utc), interval_ms=400):
        if original.ms in index["frames"]:
            small = cv2.resize(original.image, (960,540), interpolation=cv2.INTER_AREA)
            ok, expected = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY,78])
            assert ok
            checksums[original.ms] = hashlib.sha256(expected).digest()
    states = []
    for ms in index["frames"]:
        response = operator.get(f"{prefix}/{ms}")
        packet = response.json()
        assert "no-store" in response.headers["cache-control"]
        assert packet["ms"] == ms and packet["run"] == index["run"] and packet["source"] == "file"
        jpeg = base64.b64decode(packet["jpeg"])
        assert hashlib.sha256(jpeg).digest() == checksums[ms]
        assert Image.open(BytesIO(jpeg)).size == (packet["width"], packet["height"])
        assert packet["zones"]
        for tracked in packet["tracks"]:
            assert 0 <= tracked["score"] <= 1
            states.extend(tracked["visits"])
    if module == "yellow":
        assert any(s.get("still_ms") is not None for s in states)
    else:
        assert any(s.get("amount_kzt") is not None and s["duration_ms"] >= 0 for s in states)
    recognitions = operator.get("/api/v1/recognitions",params={"camera":cam}).json()
    assert 0 < recognitions["total"] < stats["tracked_observations"]
    frame_url = recognitions["items"][0]["frame_url"]
    assert operator.get(frame_url).content.startswith(b"\xff\xd8")
    assert app_env[1].get(frame_url).status_code == 401
    snap = operator.get(f"/api/v1/cameras/{cam}/snapshot")
    assert Image.open(BytesIO(snap.content)).size == (3840,2160)
    health = operator.get(f"/api/v1/cameras/{cam}/health").json()
    assert health["status"] == "offline" and health["health"]["camera_epoch"] == 1
    assert health["health"]["detail"]["held_delivery"] == 0
    path = "/api/v1/yellow/visits" if module == "yellow" else "/api/v1/parking/sessions"
    items = operator.get(path).json()["items"]
    assert items
    with closing(sqlite3.connect(state/"worker.sqlite3")) as db:
        left, = [json.loads(body) for body, in db.execute("SELECT body FROM records WHERE type='visit.left'")]
    visit_id = left["visit_id"]
    assert any(row["id"] == visit_id for row in items)
    detail = operator.get(f"{path}/{visit_id}").json()
    entry = "2024-01-03T00:00:06.667Z"
    if module == "parking":
        exit_at = "2024-01-03T00:00:10.417Z"  # first confirmed outside frame
        assert detail["status"] == "closed"
        assert (detail["entry_at"], detail["exit_at"]) == (entry, exit_at)
        assert detail["real_duration_ms"] == 3750
        assert detail["amount_kzt"] == (0 if scale == 1 else 100)
        assert detail["calculation"]["matches_stored"]
        cabinet = clients["recipient"].get(f"/api/v1/cabinet/records/{visit_id}").json()
        assert (cabinet["amount_kzt"], cabinet["evidence"]) == (detail["amount_kzt"], detail["evidence"])
        assert clients["recipient2"].get(f"/api/v1/cabinet/records/{visit_id}").status_code == 404
        deliveries = operator.get("/api/v1/deliveries").json()["items"]
        assert [d["status"] for d in deliveries if d["object_id"] == visit_id] == ["pending"]
    else:
        exit_at = "2024-01-03T00:00:10.417Z"  # first frame of confirmed outside series
        assert detail["status"] == "passed"
        assert (detail["entered_at"], detail["left_at"]) == (entry, exit_at)
        assert detail["duration_ms"] == left["payload"]["duration_ms"] == 3750
    frames = [e for e in detail["evidence"] if e["kind"] == "frame"]
    assert {e["captured_at"] for e in frames} == {entry, exit_at}
    assert all(e["integrity"] == "ok" and not e["synthetic"] for e in frames)
    with closing(sqlite3.connect(state/"worker.sqlite3")) as db:
        events = db.execute("SELECT count(*) FROM records WHERE type!='recognition'").fetchone()[0]
    if os.getenv("ULYTAU_M1_BROWSER") == "1":
        subprocess.run(["node", str(ROOT/"integration/browser.cjs"), origin, path, visit_id,
                        *(e["url"] for e in frames)], cwd=ROOT/"web", check=True, timeout=75)
    print(f"{module} x{scale}: {stats}; OCR={recognitions['total']}, events={events}, journal={len(items)}")
