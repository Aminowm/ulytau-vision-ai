"""M16: восстановление копии в новый каталог (состояние воркера потеряно) + повторный прогон той же записи.

Раньше эпоха воркера начиналась заново, идентификаторы визитов совпадали, и API перезаписывал время въезда уже
закрытой стоянки. Теперь воркер продолжает эпоху выше принятой API, а прежние записи остаются неизменными."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from api.tests.conftest import make_zone
from integration.test_video import ROOT, origin  # noqa: F401  (фикстура loopback-API)


def _run(origin, cam, clip, calibration, data_dir, state):  # noqa: F811
    proc = subprocess.run([sys.executable, "-m", "cv.worker", "--backend", origin, "--camera", cam,
                           "--config", str(calibration), "--start", "2024-01-03T00:00:00Z", "--file", str(clip),
                           "--models", os.environ["ULYTAU_MODELS"], "--data-dir", str(data_dir), "--output", str(state)],
                          cwd=ROOT, capture_output=True, text=True, timeout=240)
    assert proc.returncode == 0, proc.stderr[-800:]
    return json.loads(proc.stdout)


@pytest.mark.skipif(not os.getenv("ULYTAU_M1_CLIP"), reason="requires pinned public clip and real local models")
@pytest.mark.parametrize("origin", [0], indirect=True)
def test_replay_after_lost_worker_state_keeps_closed_sessions(origin, clients, tmp_path):  # noqa: F811
    clip = Path(os.environ["ULYTAU_M1_CLIP"]).resolve()
    admin = clients["admin"]
    make_zone(admin, "cam-p-01", points=[[.3, .54], [.6, .54], [.6, .85], [.3, .85]])
    calibration = tmp_path / "cv.json"
    calibration.write_text(json.dumps({"interval_ms": 400, "anpr": "baseline"}))
    _run(origin, "cam-p-01", clip, calibration, tmp_path, tmp_path / "worker-1")
    first = {s["id"]: s for s in admin.get("/api/v1/parking/sessions").json()["items"]}
    assert any(s["status"] == "closed" for s in first.values())
    # «Восстановление в новый каталог»: БД API та же, локального состояния воркера нет.
    stats = _run(origin, "cam-p-01", clip, calibration, tmp_path, tmp_path / "worker-restored")
    assert stats["pending_delivery"] == stats["held_delivery"] == 0
    after = {s["id"]: s for s in admin.get("/api/v1/parking/sessions").json()["items"]}
    for sid, before in first.items():  # прежние записи не изменились
        assert {k: after[sid][k] for k in ("entry_at", "exit_at", "status", "amount_kzt")} == \
               {k: before[k] for k in ("entry_at", "exit_at", "status", "amount_kzt")}
    new = set(after) - set(first)
    assert len(new) == len(first), "второй прогон создал собственные записи, а не переписал старые"
    for s in after.values():
        if s["exit_at"]:
            assert s["exit_at"] >= s["entry_at"]
