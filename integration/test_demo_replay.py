"""Exercise both launchers concurrently on random loopback ports and disposable data roots."""
import os
import secrets
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path

import pytest


@pytest.mark.skipif(not os.getenv("ULYTAU_M1_CLIP"), reason="requires licensed public clip and local models")
def test_separate_replays(tmp_path):
    root = Path(__file__).resolve().parents[1]
    with ExitStack() as stack:
        sockets = [stack.enter_context(socket.socket()) for _ in range(2)]
        for sock in sockets:
            sock.bind(("127.0.0.1", 0))
        ports = [str(sock.getsockname()[1]) for sock in sockets]
    password = secrets.token_urlsafe(24)
    secret = tmp_path/"admin"
    secret.touch(mode=0o600)
    secret.write_text(password)
    env = {**os.environ, "UV_DEMO_Y_PORT": ports[0], "UV_DEMO_P_PORT": ports[1],
           "UV_DEMO_Y_DATA": str(tmp_path/"y"), "UV_DEMO_P_DATA": str(tmp_path/"p"),
           "UV_CV_PYTHON": sys.executable, "UV_API_PYTHON": sys.executable,
           "UV_MODELS_DIR": str(Path(os.environ["ULYTAU_MODELS"]).resolve()),
           "UV_ADMIN_PASSWORD": password, "UV_SERVE_WEB_DIST": "true", "UV_SMTP_HOST": "", "UV_SMTP_FROM": ""}
    def run(*args):
        res = subprocess.run(["bash", str(root/"deploy/demo/demo.sh"), *args], cwd=root, env=env,
                             capture_output=True, text=True, timeout=240)
        assert res.returncode == 0, res.stderr[-1000:]
        return res.stdout
    try:
        run("all", "up")
        with ThreadPoolExecutor(max_workers=2) as workers:
            start = time.perf_counter()
            results = [workers.submit(run, module, "replay", "--password-file", str(secret),
                                      "--vehicle-provider", os.getenv("ULYTAU_TEST_VEHICLE_PROVIDER", "cpu"))
                       for module in ("yellow", "parking")]
            yellow, parking = [job.result() for job in results]
            wall = time.perf_counter()-start
        assert "passed, 3750" in yellow and "closed, 3333" in parking
        import json
        stats = [json.loads(next(l for l in out.splitlines() if l.startswith("{"))) for out in (yellow, parking)]
        assert all(s["frames"] == 38 and s["preview_frames"] > 2 for s in stats)
        print(f"M4 paired replay wall {wall:.3f} s, worker aggregates {stats}")
    finally:
        run("all", "down")
