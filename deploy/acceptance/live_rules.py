"""LIVE-проверка правил настоящим CV: кадры JPEG по HTTPS-пути браузерной камеры (POST /broadcast/frame) →
мост → MediaMTX → воркер (YOLOX, ByteTrack, OCR, зоны, таймеры) → API. Никаких подставленных событий.

Источник кадров — публичная запись CC BY-SA (техническая регрессия, номера не РК). «Стоящая машина» — кадр записи,
где машина внутри зоны, повторяемый с шумом сенсора ±2 (как у реальной камеры; без шума воркер честно считает
поток замороженным). Время — реальное: 120 с, 60 с, 15 мин идут по часам.

python live_rules.py <phase: A|B> — A: Y1,Y2,P1,P2  B: Y3,Y4,Y5
"""
import http.cookiejar
import io
import json
import sys
import threading
import time
import urllib.request
from pathlib import Path

import av
import numpy as np
from PIL import Image, ImageFilter

import os
CLIP = os.environ.get("ULYTAU_M1_CLIP") or str(Path.home() / "Projects/ulytau-release/.venv/ulytau-models/public-traffic.webm")
ZONE = [[.3, .54], [.6, .54], [.6, .85], [.3, .85]]
FPS = 5
rng = np.random.default_rng(7)


def frames():
    out = []
    with av.open(CLIP) as c:
        vs = c.streams.video[0]
        nxt = 0.0
        for fr in c.decode(vs):
            t = float(fr.pts * fr.time_base)
            if t + 1e-6 >= nxt:
                out.append((t, np.asarray(fr.to_image().resize((1280, 720)))))
                nxt += 1 / FPS
    return out


CLIPF = frames()
HOLD = min(CLIPF, key=lambda x: abs(x[0] - 8.0))[1]       # машина в зоне (въезд 6,667 с, выезд 10,417 с)
EMPTY = CLIPF[0][1]                                         # начало записи: в зоне машин нет (в конце записи в зоне стоит другая машина)


def jpeg(a, q=80):
    b = io.BytesIO(); Image.fromarray(a).save(b, "JPEG", quality=q); return b.getvalue()


def noisy(a):
    return np.clip(a.astype(np.int16) + rng.integers(-2, 3, a.shape, dtype=np.int16), 0, 255).astype(np.uint8)


def shifted(a, dx=150, dy=80):
    out = np.zeros_like(a); out[dy:, dx:] = a[:-dy, :-dx]; return out


def degraded(a):
    im = Image.fromarray((a * 0.25).astype(np.uint8)).filter(ImageFilter.GaussianBlur(6))
    return noisy(np.asarray(im))


class Api:
    def __init__(self, base, user="tester", pw=None):
        pw = pw or os.environ["UV_TEST_PASSWORD"]   # пароль учётной записи tester проверочного стенда
        self.base = base
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.csrf = ""
        self.call("POST", "/auth/login", {"username": user, "password": pw})
        self.csrf = self.call("GET", "/auth/me")["csrf_token"]

    def call(self, method, path, body=None):
        r = urllib.request.Request(self.base + "/api/v1" + path, method=method,
                                   data=None if body is None else json.dumps(body).encode(),
                                   headers={"Content-Type": "application/json", "X-CSRF-Token": self.csrf})
        try:
            with self.op.open(r, timeout=60) as resp:
                return json.loads(resp.read() or b"null")
        except urllib.error.HTTPError as e:
            return {"_status": e.code, "_body": e.read()[:300].decode("utf-8", "replace")}


def setup(api, cam, module, name):
    api.call("POST", "/cameras", {"id": cam, "module": module, "name": name, "city": "проверка"})
    api.call("PUT", f"/cameras/{cam}/source", {"kind": "browser", "url": None})
    z = api.call("POST", f"/cameras/{cam}/zones", {"name": "Зона проверки", "kind": "polygon", "points": ZONE, "frame_aspect": 16 / 9})
    assert "id" in z, z
    api.call("POST", f"/cameras/{cam}/analysis/start")
    url = api.call("POST", f"/cameras/{cam}/browser-link", {"ttl_minutes": 120})["url"]
    return url.split("#t=")[1]


def feed(base, token, plan, log):
    """plan: список (тип, секунды). тип: clip_pre | hold | leave | stop | shift_hold | degraded_empty."""
    def send(a):
        r = urllib.request.Request(base + "/api/v1/broadcast/frame", data=jpeg(a), method="POST",
                                   headers={"Authorization": f"Bearer {token}", "Content-Type": "image/jpeg"})
        try:
            urllib.request.urlopen(r, timeout=10).read()
        except Exception as e:  # noqa: BLE001
            log.append(f"send error {e}")

    def run(seq_fn, seconds):
        t0 = time.monotonic(); i = 0
        while time.monotonic() - t0 < seconds:
            send(seq_fn(i)); i += 1
            time.sleep(max(0, t0 + i / FPS - time.monotonic()))

    pre = [f for t, f in CLIPF if t <= 8.0]
    post = [f for t, f in CLIPF if t > 8.0]
    for kind, sec in plan:
        log.append(f"{time.strftime('%H:%M:%S')} {kind} {sec}")
        if kind == "warm":               # первый кадр записи (машины ещё нет в зоне): воркер успевает запуститься
            run(lambda i: noisy(CLIPF[0][1]), sec)
        elif kind == "clip_pre":
            run(lambda i: pre[min(i, len(pre) - 1)] if i < len(pre) else noisy(pre[-1]), len(pre) / FPS)
        elif kind == "hold":
            run(lambda i: noisy(HOLD), sec)
        elif kind == "shift_hold":
            run(lambda i: noisy(shifted(HOLD)), sec)
        elif kind == "leave":            # остаток записи, затем пустая сцена с шумом
            run(lambda i: post[i] if i < len(post) else noisy(EMPTY), sec)
        elif kind == "leave_slow":       # трогается с места: первые кадры движения повторяются (разгон), затем обычная скорость
            slow = [f for k, f in enumerate(post[:6]) for _ in range(max(1, 4 - k // 2))] + post[6:]
            run(lambda i: slow[i] if i < len(slow) else noisy(EMPTY), sec)
        elif kind == "degraded_empty":
            run(lambda i: degraded(EMPTY), sec)
        elif kind == "degraded_traffic":   # тёмная размытая шумная запись по кругу: машины проезжают, никто не стоит
            run(lambda i: degraded(CLIPF[i % len(CLIPF)][1]), sec)
        elif kind == "stop":
            return


def main():
    phase, names = sys.argv[1], set(sys.argv[2:])
    Y, P = "http://127.0.0.1:18243", "http://127.0.0.1:18244"
    jobs = {
        "ALL": [(Y, "yellow", "cam-y-r1", "Y1 устранение", [("warm", 20), ("clip_pre", 0), ("hold", 135), ("leave", 70), ("stop", 0)]),
              (Y, "yellow", "cam-y-r2", "Y2 фиксация", [("warm", 20), ("clip_pre", 0), ("hold", 200), ("leave", 70), ("stop", 0)]),
              (P, "parking", "cam-p-r1", "P1 бесплатно", [("warm", 20), ("clip_pre", 0), ("hold", 90), ("leave", 70), ("stop", 0)]),
              (P, "parking", "cam-p-r2", "P2 платно", [("warm", 20), ("clip_pre", 0), ("hold", 16.5 * 60), ("leave", 70), ("stop", 0)])],
        "P": [(P, "parking", "cam-p-f1", "P1 бесплатно", [("warm", 20), ("clip_pre", 0), ("hold", 90), ("leave_slow", 60), ("stop", 0)]),
              (P, "parking", "cam-p-f2", "P2 платно", [("warm", 20), ("clip_pre", 0), ("hold", 16.5 * 60), ("leave_slow", 60), ("stop", 0)])],
        "P2": [(P, "parking", "cam-p-g2", "P2 платно (отдельно)", [("warm", 20), ("clip_pre", 0), ("hold", 16.5 * 60), ("leave_slow", 60), ("stop", 0)])],
        "B": [(Y, "yellow", "cam-y-r3", "Y3 обрыв", [("warm", 20), ("clip_pre", 0), ("hold", 75), ("stop", 0)]),
              (Y, "yellow", "cam-y-r4", "Y4 плохое качество, зона пуста", [("degraded_traffic", 160), ("stop", 0)]),
              (Y, "yellow", "cam-y-r5", "Y5 сдвиг камеры", [("warm", 20), ("clip_pre", 0), ("hold", 60), ("shift_hold", 70), ("leave", 40), ("stop", 0)]),
              (P, "parking", "cam-p-r3", "P3 обрыв на стоянке", [("warm", 20), ("clip_pre", 0), ("hold", 75), ("stop", 0)])],
    }[phase]
    if names:
        jobs = [j for j in jobs if j[2] in names]
    apis = {Y: Api(Y), P: Api(P)}
    threads, logs = [], {}
    for base, module, cam, name, plan in jobs:
        tok = setup(apis[base], cam, module, name)
        logs[cam] = []
        th = threading.Thread(target=feed, args=(base, tok, plan, logs[cam]), daemon=True)
        threads.append(th)
    time.sleep(3)
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    print(json.dumps(logs, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
