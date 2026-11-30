"""Приватные данные не попадают в git: оригиналы ТЗ, кадры, записи, БД, веса, секреты."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(shutil.which("git") is None or not (ROOT / ".git").exists(),
                                reason="нужен git-репозиторий")


def _git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)


@pytest.mark.parametrize("path", [
    "docs/Кейс 1. Yellow Line Guard.pdf", "docs/Кейс 2. Smart Parking.pdf",
    "data/ulytau.sqlite3", "data/evidence/2026/11/28/x.jpg", "clip.mp4", "clip.webm",
    "models/vehicle.onnx", "deploy/.env", "deploy/secrets/worker_token", "api/.venv/bin/python",
    "web/node_modules/x/index.js",
])
def test_private_paths_are_ignored(path):
    assert _git("check-ignore", "-q", path).returncode == 0, path


def test_no_private_files_tracked():
    tracked = _git("ls-files").stdout.splitlines()
    bad = [f for f in tracked if re.search(r"\.(pdf|jpe?g|png|mp4|webm|mkv|avi|mov|onnx|pt|sqlite3?|db)$|(^|/)\.env$|"
                                           r"^deploy/secrets/|^data/", f, re.I)]
    assert bad == []
