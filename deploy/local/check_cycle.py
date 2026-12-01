"""Проверка полного цикла Yellow Line Guard и Smart Parking по данным стенда (только чтение API).

  api/.venv/bin/python deploy/local/check_cycle.py yellow http://127.0.0.1:8171 [--camera cam-y-own] [--password-file F]
  api/.venv/bin/python deploy/local/check_cycle.py parking http://127.0.0.1:8172 [--camera cam-p-own] [--password-file F]

Yellow: для каждого нарушения проверяются таймеры по настройкам, сохранённым в нарушении (N и окно устранения):
  обнаружено ≥ N после начала неподвижности (и не позже N + шаг), зафиксировано через окно (±шаг),
  устранено — не позже окна; кадры обнаружения и фиксации (≥ 2); статус доставки.
Parking: для каждой закрытой стоянки сумма пересчитывается по тарифу, сохранённому в стоянке
  (15 мин бесплатно, 100 ₸ за начатый час), длительность = реальная × ускорение, выезд ≥ въезда, кадры въезда и выезда.
Ничего не меняет и писем не отправляет. Синтетические записи помечаются в выводе «СИНТ». Читаемость номера на кадрах
оценивает человек: скрипт печатает статус номера, но не выдаёт его за проверку точности.
"""
from __future__ import annotations

import argparse
import getpass
import sys
from datetime import datetime

import httpx

HOUR = 3_600_000


def ts(v):
    return datetime.fromisoformat(v.replace("Z", "+00:00")) if v else None


def ms(a, b):
    return round((ts(b) - ts(a)).total_seconds() * 1000)


def client(base, user, password_file):
    pw = open(password_file).read().strip() if password_file else getpass.getpass(f"Пароль {user} ({base}): ")
    c = httpx.Client(base_url=base, timeout=30)
    r = c.post("/api/v1/auth/login", json={"username": user, "password": pw})
    if r.status_code != 200:
        sys.exit(f"вход {user}: HTTP {r.status_code}")
    return c


def items(c, path, **params):
    r = c.get(path, params={k: v for k, v in params.items() if v})
    r.raise_for_status()
    return r.json()["items"]


def yellow(c, camera, step_ms):
    rows = []
    current = c.get("/api/v1/settings/yellow").json()["value"]
    for v in items(c, "/api/v1/yellow/violations", camera=camera):
        d = c.get(f"/api/v1/yellow/violations/{v['id']}").json()
        # Снимок настроек хранится в нарушении; если поля нет (например, у «устранено») — текущие настройки
        snap = v["threshold_s"] is not None and v["fix_window_s"] is not None
        n = (v["threshold_s"] if v["threshold_s"] is not None else current["threshold_s"]) * 1000
        w = (v["fix_window_s"] if v["fix_window_s"] is not None else current["fix_window_s"]) * 1000
        kinds = {e.get("event_type") for e in d.get("evidence", [])}
        checks = []
        if v["still_since"] and v["detected_at"]:
            det = ms(v["still_since"], v["detected_at"])
            checks.append((f"обнаружено через {det/1000:.1f} с (N={n//1000})", n < det <= n + step_ms + 1000))
        if v["status"] == "fixed":
            fix = ms(v["detected_at"], v["fixed_at"])
            checks.append((f"зафиксировано через {fix/1000:.1f} с", w <= fix <= w + step_ms + 1000))
            checks.append(("кадры обнаружения и фиксации", {"yellow.detected", "yellow.fixed"} <= kinds))
        elif v["status"] == "resolved":
            res = ms(v["detected_at"], v["resolved_at"])
            checks.append((f"устранено через {res/1000:.1f} с", res <= w))
        rows.append((f"Y №{v['id']} {v['status']}{' СИНТ' if v['synthetic'] else ''}{'' if snap else ' (окно из текущих настроек)'} номер={v['plate']['status']} "
                     f"доставка={v.get('delivery_status') or '-'}", checks))
    return rows


def parking(c, camera, _step):
    rows = []
    for s in items(c, "/api/v1/parking/sessions", camera=camera):
        if s["status"] != "closed":
            rows.append((f"P {s['id'][:8]} {s['status']} (требует проверки: {s.get('review_reason') or '-'})", []))
            continue
        d = c.get(f"/api/v1/parking/sessions/{s['id']}").json()
        t = d["tariff"]
        paid = max(0, d["duration_ms"] - t["free_ms"])
        amount = t["rate_kzt"] * -(-paid // HOUR)
        kinds = {e.get("event_type") for e in d.get("evidence", [])}
        scale = d.get("time_scale") or 1
        checks = [
            (f"сумма {d['amount_kzt']} ₸ = пересчёт {amount} ₸", d["amount_kzt"] == amount and d["paid_ms"] == paid),
            (f"длительность {d['duration_ms']} мс = реальная × {scale:g}",
             abs(d["duration_ms"] - round(d["real_duration_ms"] * scale)) <= scale),
            ("выезд не раньше въезда", ts(d["exit_at"]) >= ts(d["entry_at"])),
            ("кадры въезда и выезда", "visit.entered" in kinds and "parking.session_closed" in kinds),
        ]
        rows.append((f"P {s['id'][:8]} closed {d['amount_kzt']} ₸{' СИНТ' if d['synthetic'] else ''} ×{scale:g} "
                     f"номер={d['plate']['status']} доставка={d.get('delivery_status') or '-'}", checks))
    return rows


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("module", choices=["yellow", "parking"])
    ap.add_argument("base")
    ap.add_argument("--camera")
    ap.add_argument("--user", default="admin")
    ap.add_argument("--password-file")
    ap.add_argument("--step-ms", type=int, default=400, help="шаг кадров воркера (калибровка interval_ms)")
    a = ap.parse_args()
    c = client(a.base, a.user, a.password_file)
    rows = (yellow if a.module == "yellow" else parking)(c, a.camera, a.step_ms)
    bad = 0
    for title, checks in rows:
        print(title)
        for name, ok in checks:
            bad += not ok
            print(f"   {'PASS' if ok else 'FAIL'}  {name}")
    total = sum(len(ch) for _, ch in rows)
    print(f"ИТОГ: {'PASS' if bad == 0 and total else 'FAIL' if bad else 'НЕТ ДАННЫХ'} {total - bad}/{total}")
    sys.exit(1 if bad else 0)
