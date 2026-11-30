"""СИНТЕТИЧЕСКАЯ запись для приёмки таймеров Yellow Line Guard (M10).

Из двух кадров разрешённого ролика собирается видео: кадр `--hold-ms` (автомобиль в зоне) повторяется
`--hold-s` секунд, затем кадр `--then-ms` (зона пуста) — `--then-s` секунд. Видео обрабатывают штатные
модели и воркер; результат — проверка таймеров N и времени на устранение на реальном детекторе, а не
оценка качества ИИ на реальной стоянке. Файл помечается как синтетический в имени и метаданных.

  python deploy/local/synthetic_stop.py <ролик> <выход.mp4> --hold-ms 8000 --hold-s 200
  python deploy/local/synthetic_stop.py <ролик> <выход.mp4> --hold-ms 8000 --hold-s 150 --play-to-ms 12000 --then-ms 2000 --then-s 30
`--play-to-ms` вставляет после стоянки настоящий фрагмент ролика [hold-ms, play-to-ms]: автомобиль
физически уезжает из зоны (исход «устранено» засчитывается только при наблюдаемом уходе).
"""
from __future__ import annotations

import argparse
from fractions import Fraction

import av


def frame_at(path: str, ms: int, width: int):
    with av.open(path) as c:
        s = c.streams.video[0]
        c.seek(int(ms / 1000 / s.time_base), stream=s, backward=True)
        for f in c.decode(s):
            if f.time is not None and f.time * 1000 >= ms:
                h = round(f.height * width / f.width / 2) * 2
                return f.reformat(width=width, height=h, format="yuv420p")
    raise SystemExit(f"кадр {ms} мс не найден")


def frames_between(path: str, start_ms: int, end_ms: int, width: int, fps: int):
    out, step, nxt = [], 1000 / fps, start_ms
    with av.open(path) as c:
        s = c.streams.video[0]
        c.seek(int(start_ms / 1000 / s.time_base), stream=s, backward=True)
        for f in c.decode(s):
            t = (f.time or 0) * 1000
            if t > end_ms:
                break
            if t >= nxt:
                h = round(f.height * width / f.width / 2) * 2
                out.append(f.reformat(width=width, height=h, format="yuv420p"))
                nxt += step
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("clip"), ap.add_argument("out")
    ap.add_argument("--hold-ms", type=int, required=True), ap.add_argument("--hold-s", type=float, required=True)
    ap.add_argument("--play-to-ms", type=int, help="после стоянки — реальный фрагмент ролика до этого момента")
    ap.add_argument("--then-ms", type=int), ap.add_argument("--then-s", type=float, default=0)
    ap.add_argument("--fps", type=int, default=5), ap.add_argument("--width", type=int, default=1920)
    a = ap.parse_args()
    parts = [(frame_at(a.clip, a.hold_ms, a.width), a.hold_s)]
    if a.play_to_ms:
        parts += [(f, 1 / a.fps) for f in frames_between(a.clip, a.hold_ms, a.play_to_ms, a.width, a.fps)]
    if a.then_ms is not None and a.then_s > 0:
        parts.append((frame_at(a.clip, a.then_ms, a.width), a.then_s))
    with av.open(a.out, "w", options={"movflags": "+faststart"}) as out:
        out.metadata["comment"] = "SYNTHETIC test video built from licensed clip frames (Ulytau Vision M10)"
        st = out.add_stream("libx264", rate=a.fps)
        st.width, st.height, st.pix_fmt = parts[0][0].width, parts[0][0].height, "yuv420p"
        st.time_base = Fraction(1, a.fps)
        n = 0
        for frame, seconds in parts:
            for _ in range(round(seconds * a.fps)):
                f = frame.reformat(format="yuv420p")
                f.pts, f.time_base = n, Fraction(1, a.fps)
                for p in st.encode(f):
                    out.mux(p)
                n += 1
        for p in st.encode():
            out.mux(p)
    print(f"{a.out}: {n} кадров, {n / a.fps:.0f} с, СИНТЕТИКА")


if __name__ == "__main__":
    main()
