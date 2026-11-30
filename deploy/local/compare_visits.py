"""Сравнение визитов двух прогонов одной записи (например, шаг 400 мс и 200 мс) — методика M11.

Визиты сопоставляются по физическому автомобилю, а не по порядку и не по номеру трека ByteTrack:
  * пересечение интервалов времени ролика [въезд, последний кадр] — IoU по времени ≥ 0,3;
  * перекрытие рамок ТС на въезде — IoU ≥ 0,3;
  * пара однозначна (у каждого визита не более одного кандидата), иначе — «неоднозначно».
Сравниваются статусы, длительности и суммы только сопоставленных пар; несопоставленные визиты
перечисляются отдельно. Тариф и решения системы не пересчитываются — берутся из журнала API.

  python deploy/local/compare_visits.py <ulytau.sqlite3> --a 2026-12-02T07:00:00Z --b 2026-12-02T08:00:00Z
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime, timedelta


def overlap(a, b):
    w = max(0, min(a[2], b[2]) - max(a[0], b[0])); h = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    u = (a[2]-a[0])*(a[3]-a[1]) + (b[2]-b[0])*(b[3]-b[1]) - w*h
    return w*h/u if u > 0 else 0.


def time_iou(a, b):
    inter = max(0, min(a[1], b[1]) - max(a[0], b[0])); union = max(a[1], b[1]) - min(a[0], b[0])
    return inter/union if union > 0 else float(a == b)


def visits(db, start, window_s):
    end = start + timedelta(seconds=window_s)
    rows = db.execute("SELECT visit_id, type, envelope FROM events WHERE status='accepted' AND visit_id IS NOT NULL "
                      "AND observed_at >= ? AND observed_at < ? ORDER BY observed_at",
                      (start.strftime("%Y-%m-%d %H:%M:%S"), end.strftime("%Y-%m-%d %H:%M:%S"))).fetchall()
    out = {}
    for vid, kind, env in rows:
        e = json.loads(env); ms = e.get("media_time_ms") or 0
        v = out.setdefault(vid, dict(id=vid, start=ms, end=ms, box=(e.get("track") or {}).get("bbox"), events=[]))
        v["end"] = max(v["end"], ms); v["events"].append(kind)
    for vid, v in out.items():
        row = db.execute("SELECT status, duration_ms, amount_kzt, needs_review FROM parking_sessions WHERE id=?", (vid,)).fetchone() \
            or db.execute("SELECT status, duration_ms, NULL, needs_review FROM yellow_visits WHERE id=?", (vid,)).fetchone()
        v.update(zip(("status", "duration_ms", "amount_kzt", "review"), row or (None,)*4))
    return [v for v in out.values() if v["box"]]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("db"); ap.add_argument("--a", required=True); ap.add_argument("--b", required=True)
    ap.add_argument("--window-s", type=int, default=600)
    x = ap.parse_args()
    db = sqlite3.connect(f"file:{x.db}?mode=ro", uri=True)
    t = lambda s: datetime.fromisoformat(s.replace("Z", "+00:00")).replace(tzinfo=None)
    A, B = visits(db, t(x.a), x.window_s), visits(db, t(x.b), x.window_s)
    cand = {a["id"]: [b for b in B if time_iou((a["start"], a["end"]), (b["start"], b["end"])) >= .3
                      and overlap(a["box"], b["box"]) >= .3] for a in A}
    used = {}
    for bs in cand.values():
        for b in bs:
            used[b["id"]] = used.get(b["id"], 0) + 1
    fmt = lambda v: f"{v['status']}{' (проверка)' if v['review'] else ''}, {v['duration_ms']} мс, {v['amount_kzt']} ₸, ролик {v['start']}–{v['end']} мс"
    matched_b = set()
    for a in A:
        bs = cand[a["id"]]
        if len(bs) == 1 and used[bs[0]["id"]] == 1:
            matched_b.add(bs[0]["id"])
            print(f"ПАРА   A: {fmt(a)}\n       B: {fmt(bs[0])}")
        elif bs:
            print(f"НЕОДНОЗНАЧНО A: {fmt(a)} — кандидатов в B: {len(bs)}")
        else:
            print(f"ТОЛЬКО A: {fmt(a)}")
    for b in B:
        if b["id"] not in matched_b and not any(b in bs for bs in cand.values()):
            print(f"ТОЛЬКО B: {fmt(b)}")


if __name__ == "__main__":
    main()
