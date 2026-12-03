"""Эмулятор iPhone (Larix): публикует разрешённую запись по кругу в локальный MediaMTX по RTMP с паролем.

  .venv/bin/python deploy/live/publish_test.py <ролик> cam-y [--fps 25] [--width 1280] [--seconds 0] [--pause-at S --pause-for S]
Адрес и пароль берутся из data/live (deploy/live/mediamtx.sh start). --pause-* имитирует потерю сигнала:
публикатор отключается на заданное время и подключается снова. Только для испытаний; источник — не камера.
"""
import argparse
import itertools
import time
from fractions import Fraction
from pathlib import Path

import av

ROOT = Path(__file__).resolve().parents[2]


def publish(clip, url, fps, width, deadline, stop_at=None, ready=None, stop_event=None):
    sent = 0
    with av.open(url, "w", format="flv") as out:
        enc = out.add_stream("libx264", rate=fps)
        enc.options = {"preset": "ultrafast", "tune": "zerolatency", "g": str(fps)}
        enc.pix_fmt = "yuv420p"
        start = time.monotonic()
        for loop in itertools.count():
            with av.open(str(clip)) as src:
                for frame in src.decode(video=0):
                    if not sent:
                        enc.width, enc.height = width, round(frame.height * width / frame.width / 2) * 2
                    img = frame.reformat(enc.width, enc.height, "yuv420p")
                    img.pts, img.time_base = sent, Fraction(1, fps)
                    for packet in enc.encode(img):
                        out.mux(packet)
                        if ready is not None:
                            ready.set()
                    sent += 1
                    time.sleep(max(0, start + sent / fps - time.monotonic()))
                    now = time.monotonic() - start
                    if stop_event is not None and stop_event.is_set():
                        return sent
                    if (deadline and now >= deadline) or (stop_at and now >= stop_at):
                        return sent


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("clip", type=Path); ap.add_argument("path", choices=["cam-y", "cam-p"])
    ap.add_argument("--fps", type=int, default=25); ap.add_argument("--width", type=int, default=1280)
    ap.add_argument("--seconds", type=float, default=0, help="0 — без ограничения")
    ap.add_argument("--pause-at", type=float); ap.add_argument("--pause-for", type=float, default=15)
    a = ap.parse_args()
    live = ROOT / "data" / "live"
    ip, pw = (live / "bind").read_text().strip(), (live / "publish.pw").read_text().strip()
    url = f"rtmp://{ip}:1935/{a.path}?user=iphone&pass={pw}"
    t0 = time.monotonic()
    n = publish(a.clip, url, a.fps, a.width, a.seconds, a.pause_at)
    print(f"{time.strftime('%T')} опубликовано кадров: {n}", flush=True)
    if a.pause_at:
        print(f"{time.strftime('%T')} ИМИТАЦИЯ ПОТЕРИ СИГНАЛА на {a.pause_for:g} с", flush=True)
        time.sleep(a.pause_for)
        rest = max(0, a.seconds - (time.monotonic() - t0)) if a.seconds else 0
        n = publish(a.clip, url, a.fps, a.width, rest or 0)
        print(f"{time.strftime('%T')} после восстановления опубликовано кадров: {n}", flush=True)
