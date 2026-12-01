"""M18: LIVE — перезапуск воркера после потери сигнала и безопасная конфигурация локального MediaMTX."""
import os
import sys
import signal
import stat
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_live_loop_restarts_after_exit_and_stops_on_term(tmp_path):
    counter = tmp_path / "runs"
    cmd = f'echo x >> {counter}; sleep 0.2; exit 1'
    proc = subprocess.Popen(["bash", str(ROOT / "deploy/local/live-loop.sh"), "bash", "-c", cmd],
                            stdout=subprocess.PIPE, text=True, start_new_session=True)
    time.sleep(7.5)  # паузы 2 + 4 (+ запуски): не менее трёх попыток
    os.kill(proc.pid, signal.SIGTERM)
    out, _ = proc.communicate(timeout=15)
    assert len(counter.read_text().split()) >= 3
    assert "повтор через 2 с" in out and "повтор через 4 с" in out and "live: остановлен" in out


def test_live_loop_forwards_int_to_worker_on_term(tmp_path):
    mark = tmp_path / "got-int"
    # как настоящий воркер (worker.sh): Python восстанавливает обработчик SIGINT, игнорируемый в фоне
    child = ("import signal, sys, time, pathlib\n"
             "def stop(*_): pathlib.Path(sys.argv[1]).write_text('int'); sys.exit(0)\n"
             "signal.signal(signal.SIGINT, stop)\n"
             "while True: time.sleep(0.1)\n")
    proc = subprocess.Popen(["bash", str(ROOT / "deploy/local/live-loop.sh"), sys.executable, "-c", child, str(mark)],
                            stdout=subprocess.PIPE, text=True, start_new_session=True)
    time.sleep(1)
    os.kill(proc.pid, signal.SIGTERM)
    out, _ = proc.communicate(timeout=15)
    assert mark.read_text().strip() == "int"      # воркер получает SIGINT → досылает очередь
    assert "повтор" not in out                     # после остановки не перезапускается


def test_mediamtx_config_is_local_authenticated_and_minimal(tmp_path):
    fake = tmp_path / "mediamtx"
    fake.write_text("#!/bin/bash\nexec -a mediamtx-fake sleep 30\n"); fake.chmod(0o755)
    env = {**os.environ, "UV_LIVE_DIR": str(tmp_path / "live"), "UV_MEDIAMTX": str(fake)}
    try:
        out = subprocess.run(["bash", str(ROOT / "deploy/live/mediamtx.sh"), "start"], env=env,
                             capture_output=True, text=True, timeout=20)
        assert out.returncode == 0, out.stderr
        live = tmp_path / "live"
        yml = (live / "mediamtx.yml").read_text()
        for key in ("hls", "webrtc", "srt", "moq", "api", "metrics", "pprof", "playback"):
            assert f"\n{key}: false" in yml, key
        assert "rtspAddress: 127.0.0.1:8554" in yml and "rtmpAddress: 127.0.0.1:1935" in yml
        assert "user: any" not in yml and "0.0.0.0" not in yml
        assert 'permissions: [{action: publish, path: "~^(cam-y|cam-p)$"}]' in yml
        assert 'permissions: [{action: read, path: "~^(cam-y|cam-p)$"}]' in yml
        for f in ("publish.pw", "read.pw", "rtsp-cam-y.url", "rtsp-cam-p.url", "mediamtx.yml"):
            assert stat.S_IMODE((live / f).stat().st_mode) == 0o600, f
        assert stat.S_IMODE(live.stat().st_mode) == 0o700
        assert (live / "publish.pw").read_text() not in out.stdout  # пароль печатает только `show`
    finally:
        subprocess.run(["bash", str(ROOT / "deploy/live/mediamtx.sh"), "stop"], env=env, capture_output=True)


def test_stale_pid_of_foreign_process_is_not_alive(tmp_path):
    """После перезагрузки номер из старого pid-файла может принадлежать чужому процессу: up.sh не должен
    считать стенд запущенным, down.sh не должен его убивать."""
    foreign = subprocess.Popen(["sleep", "30"])
    try:
        (tmp_path / "run").mkdir(); pid = tmp_path / "run" / "api.pid"; pid.write_text(str(foreign.pid))
        sh = f'source "{ROOT}/deploy/local/common.sh"; alive "{pid}" && echo yes || echo no'
        env = {**os.environ, "UV_DATA_DIR": str(tmp_path)}
        out = subprocess.run(["bash", "-c", sh], env=env, capture_output=True, text=True, timeout=10)
        assert out.stdout.strip() == "no", out.stderr
        dn = subprocess.run(["bash", str(ROOT / "deploy/local/down.sh")], env=env,
                            capture_output=True, text=True, timeout=10)
        assert dn.returncode == 0 and foreign.poll() is None   # чужой процесс жив
    finally:
        foreign.kill()


def test_alive_sees_ancestor_process(tmp_path):
    """worker.sh, запущенный панелью показа из API, проверяет, что API жив: API — его предок (macOS pgrep без -a не видит)."""
    common = ROOT / "deploy/local/common.sh"
    inner = f'source "{common}"; alive "{tmp_path}/run/api.pid" && echo yes || echo no'
    outer = f'echo $$ > "{tmp_path}/run/api.pid"; bash -c \'{inner}\''
    (tmp_path / "run").mkdir()
    out = subprocess.run(["bash", "-c", f'exec -a live-loop-fake bash -c "{outer.replace(chr(34), chr(92) + chr(34))}"'],
                         env={**os.environ, "UV_DATA_DIR": str(tmp_path)}, capture_output=True, text=True, timeout=10)
    assert out.stdout.strip() == "yes", out.stderr
