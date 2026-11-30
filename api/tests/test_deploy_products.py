"""M6: статическая проверка поставки двух продуктов (Docker на машине разработки недоступен)."""
import os
import re
import stat
import shutil
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
DEPLOY = ROOT / "deploy"
C = yaml.safe_load((DEPLOY / "docker-compose.products.yml").read_text())
S = C["services"]
CADDY = (DEPLOY / "Caddyfile.products").read_text()


def test_each_product_has_its_own_api_data_network_cookie_and_token():
    y, p = S["api-yellow"], S["api-parking"]
    assert (y["environment"]["UV_UI_MODULE"], p["environment"]["UV_UI_MODULE"]) == ("yellow", "parking")
    assert y["environment"]["UV_SESSION_COOKIE"] != p["environment"]["UV_SESSION_COOKIE"]
    assert y["volumes"][0] == "data-yellow:/data" and p["volumes"][0] == "data-parking:/data"
    assert y["networks"] == ["yellow"] and p["networks"] == ["parking"]  # API продуктов не видят друг друга
    assert y["secrets"][0]["source"] == "worker_token_yellow" and p["secrets"][0]["source"] == "worker_token_parking"
    assert y["env_file"] != p["env_file"]
    assert y["environment"]["UV_PUBLIC_BASE_URL"].startswith("https://")  # Secure-cookie включается сам


def test_containers_are_hardened_and_not_published():
    for name in ("api-yellow", "api-parking", "cv-yellow", "cv-parking"):
        s = S[name]
        assert s["read_only"] is True and s["cap_drop"] == ["ALL"], name
        assert "no-new-privileges:true" in s["security_opt"], name
        assert "ports" not in s, name
    assert S["caddy"]["cap_drop"] == ["ALL"] and S["caddy"]["cap_add"] == ["NET_BIND_SERVICE"]
    assert sorted(S["caddy"]["networks"]) == ["parking", "yellow"]
    assert set(S["caddy"]["ports"]) >= {"80:80", "443:443"}


def test_workers_attach_to_their_own_product_only():
    for m in ("yellow", "parking"):
        w = S[f"cv-{m}"]
        assert w["network_mode"] == f"service:api-{m}" and w["profiles"] == ["cv"]
        assert w["volumes"][0] == f"data-{m}:/data"
        assert {x["source"] for x in w["secrets"]} == {f"worker_token_{m}", f"{m}_rtsp"}
        assert any(isinstance(v, dict) and v["target"] == "/models" and v["read_only"] for v in w["volumes"])


def test_caddy_routes_two_domains_and_hides_internal_api():
    assert re.search(r"\{\$UV_Y_DOMAIN\}\s*\{[^}]*import common[^}]*reverse_proxy api-yellow:8000", CADDY, re.S)
    assert re.search(r"\{\$UV_P_DOMAIN\}\s*\{[^}]*import common[^}]*reverse_proxy api-parking:8000", CADDY, re.S)
    assert "@internal path /internal/*" in CADDY and "respond @internal 404" in CADDY
    assert "respond @docs 404" in CADDY and "Strict-Transport-Security" in CADDY
    assert "flush_interval -1" in CADDY  # живая лента SSE
    assert "log" not in re.sub(r"#.*", "", CADDY)  # журнал доступа с ГРНЗ не включён


def test_env_templates_have_no_secrets_and_real_files_are_ignored():
    for f in (DEPLOY / "products").glob("*.example"):
        for line in f.read_text().splitlines():
            if re.match(r"UV_(SMTP_PASSWORD|WORKER_TOKEN)=", line):
                assert line.split("=", 1)[1] == "", f"{f.name}: {line}"
    for path in ("deploy/products/yellow.env", "deploy/products/parking.env", "deploy/secrets/worker_token_yellow",
                 "deploy/backups/yellow/x.tar.gz", "backups/yellow/x.tar.gz", ".cache/pycache/x.pyc"):
        assert subprocess.run(["git", "check-ignore", "-q", path], cwd=ROOT).returncode == 0, path


def test_init_secrets_creates_private_tokens(tmp_path):
    work = tmp_path / "deploy"
    (work / "products").mkdir(parents=True)
    shutil.copy(DEPLOY / "products" / "init-secrets.sh", work / "products")
    for _ in range(2):  # повторный запуск не перезаписывает токены
        r = subprocess.run(["sh", str(work / "products" / "init-secrets.sh")], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
    sec = work / "secrets"
    assert stat.S_IMODE(sec.stat().st_mode) == 0o700
    ty, tp = (sec / "worker_token_yellow").read_text(), (sec / "worker_token_parking").read_text()
    assert re.fullmatch(r"[0-9a-f]{64}", ty) and re.fullmatch(r"[0-9a-f]{64}", tp) and ty != tp
    for f in sec.iterdir():
        assert stat.S_IMODE(f.stat().st_mode) == 0o600, f
    assert (sec / "yellow_rtsp").read_text() == ""
    assert os.access(DEPLOY / "products" / "init-secrets.sh", os.X_OK)


def test_cloudflared_example_blocks_internal_paths_first():
    cfg = yaml.safe_load((DEPLOY / "products" / "cloudflared.example.yml").read_text())
    rules = cfg["ingress"]
    assert rules[0]["service"] == "http_status:404" and re.match(rules[0]["path"], "/internal/v1/events")
    assert re.match(rules[0]["path"], "/api/docs") and not re.match(rules[0]["path"], "/api/v1/cameras")
    assert "(?" not in rules[0]["path"]  # RE2: без lookahead
    assert {r.get("hostname"): r["service"] for r in rules[1:3]} == {
        "yellow.example.kz": "http://127.0.0.1:8101", "parking.example.kz": "http://127.0.0.1:8102"}
    assert rules[-1] == {"service": "http_status:404"}
