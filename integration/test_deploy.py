"""Offline checks for the Compose wiring and its actual heartbeat probe."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import Mock

import pytest
import yaml

from cv.bridge import Bridge
from cv.client import BackendError

ROOT = Path(__file__).resolve().parents[1]
DEPLOY = ROOT / "deploy"
BASE = yaml.safe_load((DEPLOY / "docker-compose.yml").read_text())
CV = yaml.safe_load((DEPLOY / "docker-compose.cv.yml").read_text())


@pytest.mark.parametrize("name,secret", [("cv-yellow", "yellow_rtsp"), ("cv-parking", "parking_rtsp")])
def test_compose_worker_connections(name, secret):
    service = CV["services"][name]
    assert service["network_mode"] == "service:api"
    assert service["depends_on"]["api"]["condition"] == "service_healthy"
    assert service["user"] == "10001:10001"
    assert "data:/data" in service["volumes"] and "data:/data" in BASE["services"]["api"]["volumes"]
    assert any(isinstance(v, dict) and v["target"] == "/models" and v["read_only"] for v in service["volumes"])
    assert service["secrets"] == ["worker_token", {"source": secret, "target": "rtsp_url"}]
    assert CV["services"]["api"]["secrets"] == ["worker_token"]
    assert "ports" not in service and "env_file" not in service
    dockerfile = ROOT / service["build"]["dockerfile"]
    entry = json.loads(dockerfile.read_text().split("ENTRYPOINT ")[1])
    assert entry[:4] == ["/usr/local/bin/runtime-secrets", "python", "-m", "cv.worker"]
    cmd = entry + service["command"]
    assert cmd[cmd.index("--backend") + 1] == "http://127.0.0.1:8000"
    assert cmd[cmd.index("--output") + 1] == "/data/worker/" + cmd[cmd.index("--camera") + 1]
    assert "--rtsp-env" in cmd


def test_container_health_needs_recent_online_ack(tmp_path, monkeypatch):
    marker = tmp_path / "ack"
    monkeypatch.setenv("UV_CV_HEALTH_FILE", str(marker))
    client = Mock()
    client.config.return_value = ({"schema": "ulytau.config.v1",
        "camera": {"id": "cam", "module": "yellow", "is_active": True}, "zones": [],
        "settings": {"version": 1, "threshold_s": 120, "fix_window_s": 60}}, "tag")
    bridge = Bridge(client, "cam", {"source_kind": "live"}, tmp_path)
    bridge.epoch = 1
    probe = CV["services"]["cv-yellow"]["healthcheck"]["test"]

    def healthy():
        assert probe[:2] == ["CMD", "python"]
        return subprocess.run([sys.executable, *probe[2:]], check=False).returncode == 0

    assert not healthy()
    client.request.return_value = ({"ok": True}, None)
    bridge.health("online")
    assert healthy()
    stale = time.time() - 60
    os.utime(marker, (stale, stale))
    assert not healthy()
    bridge.health("online")
    client.request.side_effect = BackendError("HTTP 503")
    bridge.health("online")
    assert not healthy()
    client.request.side_effect = None
    bridge.health("online")
    bridge.health("degraded")
    assert not healthy()
    bridge.health("online")
    bridge.health("offline")
    assert not healthy()
