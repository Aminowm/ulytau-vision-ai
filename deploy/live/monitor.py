"""M18: замеры LIVE — обработанный FPS, задержка приём→API, CPU/RAM воркеров и MediaMTX, SSE-события в реальном времени.

  source <env стенда> && api/.venv/bin/python deploy/live/monitor.py <секунд> <вывод.jsonl> --password-file <admin.pw>
Только чтение API. Камеры: cam-y-live (UV_DEMO_Y_PORT) и cam-p-live (UV_DEMO_P_PORT).
"""
import json, os, statistics as st, subprocess, sys, threading, time
from datetime import datetime, timezone
import httpx
import argparse
ap = argparse.ArgumentParser(); ap.add_argument("seconds", type=float); ap.add_argument("out"); ap.add_argument("--password-file", required=True)
A = ap.parse_args(); DUR, OUT = A.seconds, A.out
PW = open(A.password_file).read().strip()
STANDS = {"Y": (int(os.environ.get("UV_DEMO_Y_PORT", 8171)), "cam-y-live", "yellow"),
          "P": (int(os.environ.get("UV_DEMO_P_PORT", 8172)), "cam-p-live", "parking")}
DATA = {"yellow": os.environ.get("UV_DEMO_Y_DATA"), "parking": os.environ.get("UV_DEMO_P_DATA")}
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
def cli(port):
    c = httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=10)
    c.post("/api/v1/auth/login", json={"username": "admin", "password": PW}).raise_for_status(); return c
now = lambda: datetime.now(timezone.utc)
ts = lambda s: datetime.fromisoformat(s.replace("Z", "+00:00"))
log = open(OUT, "w"); sse = {k: [] for k in STANDS}
def listen(k, port):
    c = cli(port)
    try:
        with c.stream("GET", "/api/v1/feed/stream", timeout=httpx.Timeout(10, read=DUR + 30)) as r:
            for line in r.iter_lines():
                if line.startswith("data: "):
                    item = json.loads(line[6:]); got = now()
                    at = item.get("occurred_at") or item.get("observed_at") or item.get("created_at")
                    sse[k].append((got.isoformat(), item.get("kind"), (got - ts(at)).total_seconds() if at else None))
    except Exception as e:
        sse[k].append(("error", type(e).__name__, None))
for k, (port, _, _) in STANDS.items():
    threading.Thread(target=listen, args=(k, port), daemon=True).start()
def pids(cam, mod):
    run = os.path.join(DATA[mod] or "", "run")
    try: loop = open(f"{run}/cv-{cam}.pid").read().strip()
    except OSError: return []
    kids = subprocess.run(["pgrep", "-P", loop], capture_output=True, text=True).stdout.split()
    return [loop] + kids
def usage(p):
    if not p: return 0.0, 0
    o = subprocess.run(["ps", "-o", "%cpu=,rss=", "-p", ",".join(p)], capture_output=True, text=True).stdout.split()
    return sum(float(x) for x in o[0::2]), sum(int(x) for x in o[1::2]) // 1024
mtx = open(os.path.join(os.environ.get("UV_LIVE_DIR", os.path.join(ROOT, "data", "live")), "mediamtx.pid")).read().strip()
cs = {k: cli(port) for k, (port, _, _) in STANDS.items()}
rows = []; t0 = time.monotonic()
while time.monotonic() - t0 < DUR:
    row = {"t": round(time.monotonic() - t0, 1)}
    for k, (port, cam, mod) in STANDS.items():
        c = cs[k]
        h = c.get(f"/api/v1/cameras/{cam}/health").json()
        idx = c.get(f"/api/v1/cameras/{cam}/preview").json()
        age = tracks = plates = zones = None
        if idx.get("frames"):
            pk = c.get(f"/api/v1/cameras/{cam}/preview/{idx['run']}/{idx['frames'][-1]}").json()
            age = round((now() - ts(pk["captured_at"])).total_seconds(), 2)
            tracks = [t.get("track_id") for t in pk.get("tracks", [])]
            plates = [ (t.get("plate") or {}).get("status") for t in pk.get("tracks", [])]
            zones = len(pk.get("zones", []))
        cpu, rss = usage(pids(cam, mod))
        row[k] = {"status": h["status"], "fps": (h.get("health") or {}).get("fps"), "epoch": (h.get("health") or {}).get("camera_epoch"),
                  "preview_age_s": age, "tracks": tracks, "plates": plates, "zones": zones, "cpu": cpu, "rss_mb": rss}
    row["mediamtx"] = usage([mtx]); rows.append(row); log.write(json.dumps(row, ensure_ascii=False) + "\n"); log.flush()
    time.sleep(2)
time.sleep(2)
def q(v, p): v = sorted(x for x in v if x is not None); return round(v[min(len(v)-1, int(p*len(v)))], 2) if v else None
summary = {}
for k in STANDS:
    on = [r[k] for r in rows if r[k]["status"] == "online"]
    summary[k] = {"samples_online": len(on), "fps_p50": q([r["fps"] for r in on], .5), "fps_min": q([r["fps"] for r in on], 0),
                  "age_p50_s": q([r["preview_age_s"] for r in on], .5), "age_p95_s": q([r["preview_age_s"] for r in on], .95),
                  "cpu_avg": round(st.mean(r["cpu"] for r in on), 1) if on else None, "cpu_max": max((r["cpu"] for r in on), default=None),
                  "rss_max_mb": max((r["rss_mb"] for r in on), default=None), "epochs": sorted({r["epoch"] for r in on if r["epoch"]}),
                  "track_ids_seen": len({t for r in on for t in (r["tracks"] or [])}), "zones": max((r["zones"] or 0 for r in on), default=0),
                  "plate_statuses": sorted({p for r in on for p in (r["plates"] or []) if p}),
                  "sse_events": len([e for e in sse[k] if e[0] != "error"]), "sse_kinds": sorted({e[1] for e in sse[k] if e[1]}),
                  "sse_delay_p50_s": q([e[2] for e in sse[k]], .5), "sse_delay_p95_s": q([e[2] for e in sse[k]], .95),
                  "statuses_over_time": "".join({"online": "o", "degraded": "d", "offline": "x"}.get(r[k]["status"], "?") for r in rows)}
summary["mediamtx_cpu_max"] = max(r["mediamtx"][0] for r in rows); summary["mediamtx_rss_max_mb"] = max(r["mediamtx"][1] for r in rows)
print(json.dumps(summary, ensure_ascii=False, indent=1))
