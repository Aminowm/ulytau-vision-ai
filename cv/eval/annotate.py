"""Local-only reference annotation on a fixed PTS grid. No model suggestions are shown."""
import argparse
import getpass
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import cv2
import numpy as np

from cv.evidence.store import atomic_bytes
from cv.ingest.video import frames

START = datetime(2000, 1, 1, tzinfo=timezone.utc)


def manifest(clip, interval):
    with clip.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return {"version": 1, "clip_sha256": digest, "interval_ms": interval, "frames": []}


def select_points(image, count, title):
    h, w = image.shape[:2]
    scale = min(1200/w, 780/h, 4)
    display = cv2.resize(image, (max(1, round(w*scale)), max(1, round(h*scale))))
    points = []

    def click(event, x, y, flags, context):
        if event == cv2.EVENT_LBUTTONDOWN and len(points) < count:
            points.append((x, y))
        if event == cv2.EVENT_RBUTTONDOWN and points:
            points.pop()

    cv2.namedWindow(title, cv2.WINDOW_AUTOSIZE)
    try:
        cv2.setMouseCallback(title, click)
        while True:
            view = display.copy()
            for i, point in enumerate(points):
                cv2.circle(view, point, 3, (0, 200, 255), -1)
                cv2.putText(view, str(i+1), point, cv2.FONT_HERSHEY_SIMPLEX, .5, (20, 200, 255))
            cv2.imshow(title, view)
            key = cv2.waitKey(30) & 255
            if key == 27 or cv2.getWindowProperty(title, cv2.WND_PROP_VISIBLE) < 1:
                raise KeyboardInterrupt
            if key in (13, 10) and len(points) in (0, count):
                return [(min(w-1, round(x*w/display.shape[1])), min(h-1, round(y*h/display.shape[0])))
                        for x, y in points]
    finally:
        cv2.destroyWindow(title)


def annotate_frame(image):
    marked = image.copy()
    labels = []
    while True:
        vehicle = select_points(marked, 2, "Vehicle TL BR / Enter without clicks to finish frame")
        if not vehicle:
            return labels
        (x, y), (right, bottom) = vehicle
        if right <= x or bottom <= y:
            continue
        quad = select_points(image[y:bottom+1, x:right+1], 4, "Plate TL TR BR BL / Enter to confirm")
        if not quad:
            continue
        points = np.int32(quad) + (x, y)
        if not cv2.isContourConvex(points.astype(np.int32)):
            print("Четыре угла должны образовывать выпуклый контур.")
            continue
        while True:
            raw = getpass.getpass("Полный номер (ASCII), Enter для нечитаемого: ").strip()
            if not raw or re.fullmatch("[0-9A-Z]+", raw):
                break
        track = input("Локальный ID автомобиля в клипе (без номера): ").strip()
        while not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", track):
            track = input("Укажите короткий локальный ID: ").strip()
        layout = input("Компоновка: 1 или 2 строки, Enter если неизвестно: ").strip()
        while layout not in ("1", "2", ""):
            layout = input("Введите 1, 2 или Enter: ").strip()
        labels.append({"vehicle": [x, y, right+1, bottom+1], "quad": points.tolist(),
                       "plate": raw or None, "local_track": track, "rows": int(layout) if layout else None})
        cv2.polylines(marked, [points.astype(np.int32)], True, (20, 200, 255), 2)


def all_vehicles(image, plates):
    boxes = [p["vehicle"] for p in plates]
    marked = image.copy()
    for x, y, r, b in boxes:
        cv2.rectangle(marked, (x, y), (r-1, b-1), (0, 200, 255), 2)
    while True:
        points = select_points(marked, 2, "Additional vehicle incl. no plate / Enter when ALL vehicles marked")
        if not points:
            return boxes
        (x, y), (r, b) = points
        if x < r and y < b:
            boxes.append([x, y, r+1, b+1])
            cv2.rectangle(marked, (x, y), (r, b), (0, 200, 255), 2)


def run(clip, output, interval, vehicles=False):
    ref = manifest(clip, interval)
    if output.exists():
        saved = json.loads(output.read_text())
        if any(saved[k] != v for k, v in ref.items() if k != "frames"):
            raise ValueError("clip or sampling changed")
        ref = saved
    for i, frame in enumerate(frames(str(clip), START, interval_ms=interval)):
        if i < len(ref["frames"]):
            if ref["frames"][i]["ms"] != frame.ms:
                raise ValueError("annotation PTS mismatch")
            if vehicles and "vehicles" not in ref["frames"][i]:
                row = ref["frames"][i]
                row["vehicles"] = all_vehicles(frame.image, row["plates"])
                atomic_bytes(output, json.dumps(ref).encode())
            continue
        print(f"Кадр {i+1}, {frame.ms} мс")
        row = {"ms": frame.ms, "plates": annotate_frame(frame.image)}
        if vehicles:
            row["vehicles"] = all_vehicles(frame.image, row["plates"])
        ref["frames"].append(row)
        atomic_bytes(output, json.dumps(ref).encode())
    print(f"Размечено кадров: {len(ref['frames'])}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("clip", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--interval-ms", type=int, default=400)
    parser.add_argument("--all-vehicles", action="store_true", help="also annotate vehicles without visible plates")
    args = parser.parse_args()
    if not sys.stdin.isatty():
        parser.error("annotation requires a local interactive terminal")
    try:
        run(args.clip, args.output, args.interval_ms, args.all_vehicles)
    except KeyboardInterrupt:
        print("Завершённые кадры сохранены.")
