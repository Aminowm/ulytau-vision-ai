"""deploy/local: запуск и остановка API без Docker (воркер CV проверяется вручную, см. README)."""
import os
import shutil
import socket
import stat
import subprocess
import sys
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LOCAL = ROOT / "deploy" / "local"
pytestmark = pytest.mark.skipif(not (ROOT / "web" / "dist" / "index.html").is_file() or shutil.which("bash") is None
                                or shutil.which("curl") is None, reason="нужны web/dist, bash и curl")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_scripts_parse():
    for f in LOCAL.glob("*.sh"):
        assert subprocess.run(["bash", "-n", str(f)]).returncode == 0, f


def test_up_status_down(tmp_path):
    port = _free_port()
    env = {**os.environ, "UV_DATA_DIR": str(tmp_path / "data"), "UV_PORT": str(port),
           "UV_API_PYTHON": sys.executable, "UV_ADMIN_PASSWORD": "local-admin-pass-1"}
    run = lambda name: subprocess.run(["bash", str(LOCAL / name)], env=env, capture_output=True, text=True,
                                      timeout=90)
    try:
        up = run("up.sh")
        assert up.returncode == 0, up.stdout + up.stderr
        assert "уже запущен" in run("up.sh").stdout  # повторный запуск безопасен
        assert urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=5).status == 200
        token = tmp_path / "data" / "run" / "worker_token"
        assert stat.S_IMODE(token.stat().st_mode) == 0o600 and len(token.read_text().strip()) == 64
        assert stat.S_IMODE((tmp_path / "data").stat().st_mode) == 0o700
        pid = (tmp_path / "data" / "run" / "api.pid").read_text().strip()
        proc_env = subprocess.run(["ps", "-E", "-ww", "-o", "command=", "-p", pid], capture_output=True, text=True).stdout
        assert "UV_ADMIN_PASSWORD" not in proc_env and "local-admin-pass-1" not in proc_env  # пароль не в окружении API
        assert "api: работает" in run("status.sh").stdout
    finally:
        down = run("down.sh")
    assert "api: остановлен" in down.stdout
    assert "нет ответа" in run("status.sh").stdout


def test_two_demo_instances_are_isolated(tmp_path):
    """deploy/demo: Y и P — отдельные процессы, БД, токены воркера, cookie и режим интерфейса."""
    demo = ROOT / "deploy" / "demo" / "demo.sh"
    assert subprocess.run(["bash", "-n", str(demo)]).returncode == 0
    py, pp = _free_port(), _free_port()
    env = {**os.environ, "UV_DEMO_Y_PORT": str(py), "UV_DEMO_P_PORT": str(pp),
           "UV_DEMO_Y_DATA": str(tmp_path / "y"), "UV_DEMO_P_DATA": str(tmp_path / "p"),
           "UV_API_PYTHON": sys.executable, "UV_ADMIN_PASSWORD": "demo-admin-pass-1",
           "UV_SERVE_WEB_DIST": "true"}  # conftest отключает статику для остальных тестов
    run = lambda *a: subprocess.run(["bash", str(demo), *a], env=env, capture_output=True, text=True, timeout=120)
    import json

    def login(port):
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/auth/login", method="POST",
                                     data=json.dumps({"username": "admin", "password": "demo-admin-pass-1"}).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.headers.get("Set-Cookie", "")

    try:
        up = run("all", "up")
        assert up.returncode == 0, up.stdout + up.stderr
        for port, mode, cookie in ((py, "yellow", "uv_session_y="), (pp, "parking", "uv_session_p=")):
            html = urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5).read().decode()
            assert f'<meta name="uv-module" content="{mode}" />' in html
            assert login(port).startswith(cookie)
        assert (tmp_path / "y" / "ulytau.sqlite3").is_file() and (tmp_path / "p" / "ulytau.sqlite3").is_file()
        ty = (tmp_path / "y" / "run" / "worker_token").read_text()
        tp = (tmp_path / "p" / "run" / "worker_token").read_text()
        assert ty != tp  # воркер одного стенда не может писать в другой
        assert run("all", "status").stdout.count("api: работает") == 2
    finally:
        down = run("all", "down")
    assert down.stdout.count("api: остановлен") == 2


def test_backup_restore_scripts_on_a_real_stand(tmp_path):
    """Копия работающего стенда → восстановление на «новый сервер» → вход прежним паролем."""
    demo = ROOT / "deploy" / "demo" / "demo.sh"
    port = _free_port()
    base = {**os.environ, "UV_DEMO_Y_PORT": str(port), "UV_DEMO_P_PORT": str(_free_port()),
            "UV_DEMO_P_DATA": str(tmp_path / "p"), "UV_API_PYTHON": sys.executable, "UV_SERVE_WEB_DIST": "true",
            "UV_ADMIN_PASSWORD": "backup-admin-pass-1", "UV_BACKUP_DIR": str(tmp_path / "backups")}
    old = {**base, "UV_DEMO_Y_DATA": str(tmp_path / "y-old")}
    new = {**base, "UV_DEMO_Y_DATA": str(tmp_path / "y-new")}
    new.pop("UV_ADMIN_PASSWORD")
    run = lambda env, *a: subprocess.run(["bash", str(demo), "yellow", *a], env=env, capture_output=True, text=True,
                                         timeout=120)
    import json

    try:
        assert run(old, "up").returncode == 0
        b = run(old, "backup")  # при работающем API
        assert b.returncode == 0 and "OK" in b.stdout, b.stdout + b.stderr
        arch = next((tmp_path / "backups" / "yellow").glob("ulytau-yellow-*.tar.gz"))
        refused = run(old, "restore", str(arch))
        assert refused.returncode != 0 and "остановите" in refused.stderr  # поверх работающего — нельзя
        run(old, "down")
        r = run(new, "restore", str(arch))
        assert r.returncode == 0, r.stdout + r.stderr
        assert run(new, "up").returncode == 0
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/auth/login", method="POST",
                                     data=json.dumps({"username": "admin", "password": "backup-admin-pass-1"}).encode(),
                                     headers={"Content-Type": "application/json"})
        assert urllib.request.urlopen(req, timeout=5).status == 200
        assert not (tmp_path / "y-new" / "run" / "worker_token").read_text() == \
            (tmp_path / "y-old" / "run" / "worker_token").read_text()  # секрет не переносился, выдан новый
    finally:
        run(old, "down")
        run(new, "down")
