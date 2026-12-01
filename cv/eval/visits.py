"""Worker visits for independent ANPR linking: time span and box per visit, WITHOUT any OCR text.

  python -m cv.eval.visits <data>/worker/<camera>/worker.sqlite3 [--csv out.csv]

The annotator links each reference vehicle to a visit by time and position while watching the original
recording, then writes `{"reference_id", "plate", "visit_id"}` lines for `cv.eval.plates`. Plate strings are
never printed here, so linking cannot be biased by the system's answer.
"""
import argparse
import csv
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path


def visits(database):
    out = {}
    for visit, kind, body in database.execute(
            "SELECT visit, type, body FROM records WHERE visit IS NOT NULL ORDER BY rowid"):
        e = json.loads(body)
        ms, box = e.get("media_time_ms"), (e.get("track") or {}).get("bbox")
        v = out.setdefault(visit, {"visit_id": visit, "first_ms": ms, "last_ms": ms, "first_box": box,
                                   "events": []})
        v["last_ms"] = ms if ms is not None else v["last_ms"]
        v["events"].append(kind)
    return [{**v, "first_box": [round(x, 3) for x in v["first_box"] or []], "events": ",".join(v["events"])}
            for v in sorted(out.values(), key=lambda v: (v["first_ms"] is None, v["first_ms"]))]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("database", type=Path)
    parser.add_argument("--csv", type=Path)
    args = parser.parse_args()
    with closing(sqlite3.connect(args.database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        rows = visits(db)
    fields = ["visit_id", "first_ms", "last_ms", "first_box", "events"]
    writer = csv.DictWriter(args.csv.open("w", newline="") if args.csv else sys.stdout, fieldnames=fields)
    writer.writeheader()
    writer.writerows(rows)
