"""Compare single-frame OCR on identical local video frames, with optional independent labels."""
import argparse
import json
import math
from statistics import median
import re
from collections import Counter
from itertools import zip_longest
from pathlib import Path

import cv2
import numpy as np
from supervision import ByteTrack

from cv.detect.yolox import VehicleDetector
from cv.evidence.store import atomic_bytes
from cv.eval.annotate import START, manifest
from cv.eval.plate_boxes import score
from cv.eval.plates import edits, ratio
from cv.ingest.video import Frame, frames
from cv.plate.kz_format import observed_plate, strict_plate
from cv.plate.ocr import PlateOCR
from cv.plate.yunet import YuNetOCR
from cv.track.registry import overlap


def bounds(quad):
    return np.r_[quad.min(axis=0), quad.max(axis=0)]


def assign(truth, boxes):
    """One-to-one vehicle assignment, independent of OCR text."""
    pairs = sorted(((overlap(item["vehicle"], box), i, j)
                    for i, item in enumerate(truth) for j, box in enumerate(boxes)), reverse=True)
    matched, used = {}, set()
    for iou, i, j in pairs:
        if iou < .5:
            break
        if i not in matched and j not in used:
            matched[i] = j
            used.add(j)
    return matched


def tally(c, expected, predicted, localized=True):
    c["n"] += 1
    c["abstained"] += predicted is None
    c["issued_wrong_location"] += predicted is not None and not localized
    if expected is None:
        c["illegible"] += 1
        c["issued_on_illegible"] += predicted is not None
    else:
        c["readable"] += 1
        c["exact"] += expected == predicted and localized
        c["missed_readable"] += predicted is None
        c["chars"] += len(expected)
        c["edits"] += edits(expected, (predicted or "") if localized else "")


def summary(c):
    cer = ratio(c["edits"], c["chars"])
    return {**c, "exact_rate": ratio(c["exact"], c["readable"]), "cer": cer,
            "character_accuracy": None if cer is None else 1 - cer,
            "abstention": ratio(c["abstained"], c["n"]),
            "abstention_readable": ratio(c["missed_readable"], c["readable"]),
            "false_read_illegible": ratio(c["issued_on_illegible"], c["illegible"])}


def validate(items, w, h):
    if not isinstance(items, list):
        raise ValueError("plates must be an array")
    for item in items:
        x, y, r, b = item["vehicle"]
        q = np.array(item["quad"], np.float32)
        if not (0 <= x < r <= w and 0 <= y < b <= h and q.shape == (4, 2)
                and np.isfinite(q).all() and (q >= (x, y)).all() and (q < (r, b)).all()
                and cv2.isContourConvex(q)):
            raise ValueError("invalid reference geometry")
        if item["plate"] is not None and not re.fullmatch("[A-Z0-9]+", item["plate"]):
            raise ValueError("invalid canonical reference")


def compare(clip, models, annotations, diagnostics, interval, full_frame_check=False, *, adaptive=True, vehicle_provider="cpu"):
    meta = manifest(clip, interval)
    refs = None
    if annotations:
        refs = json.loads(annotations.read_text())
        if any(refs[k] != meta[k] for k in ("version", "clip_sha256", "interval_ms")):
            raise ValueError("reference manifest mismatch")
    if diagnostics:
        diagnostics.mkdir(mode=0o700, parents=True, exist_ok=False)
    vehicles, baseline, yunet = VehicleDetector(models, provider=vehicle_provider), PlateOCR(models), YuNetOCR(models)
    counts = {k: Counter() for k in ("baseline", "oracle", "yunet")}
    truth, submitted, totals = [], [], Counter()
    tracker = ByteTrack(frame_rate=max(1, round(1000 / interval)))
    vehicle_truth, proposals, score_bins, tracked_bins = [], [], Counter(), Counter()
    contrasts, highlights, widths = [], [], []
    rejected = Counter()
    if clip.suffix.lower() in (".jpg", ".jpeg", ".png"):
        still = cv2.imread(str(clip))
        if still is None:
            raise ValueError("cannot decode reference image")
        video = [Frame(0, START, still)]
    else:
        video = frames(str(clip), START, interval_ms=interval)
    rows = zip_longest(video, refs["frames"]) if refs else ((frame, None) for frame in video)
    for frame, ref in rows:
        if refs and (frame is None or ref is None or ref["ms"] != frame.ms):
            raise ValueError("incomplete or misaligned frame registry")
        image = frame.image
        h, w = image.shape[:2]
        items = ref["plates"] if refs else []
        validate(items, w, h)
        frame_id = str(frame.ms)
        display = image.copy() if diagnostics else None
        detections = vehicles(image)
        tracker.update_with_detections(detections)
        boxes = detections.xyxy
        proposals_frame = []
        for j, (box, confidence) in enumerate(zip(boxes, detections.confidence)):
            band = "0.10-0.25" if confidence < .25 else "0.25-0.50" if confidence < .5 else "0.50-1.00"
            score_bins[band] += 1
            if detections.tracker_id is not None and detections.tracker_id[j] >= 0:
                tracked_bins[band] += 1
            proposals_frame.append({"box": (box / [w,h,w,h]).tolist(), "score": float(confidence)})
        if ref is not None and "vehicles" in ref:
            # This list is explicitly exhaustive, including vehicles with no visible plate.
            vehicle_truth.append(dict(frame_id=frame_id, plates=[
                (np.asarray(v)/[w,h,w,h]).tolist() for v in ref["vehicles"]]))
            proposals.append(dict(frame_id=frame_id, plates=proposals_frame))
        per_vehicle, detected = [], []
        for index, box in enumerate(boxes):
            x, y = map(int, box[:2])
            r, b = map(math.ceil, box[2:])
            roi = image[y:b, x:r]
            baseline_reading = baseline.read_vehicle(image, boxes, index) if adaptive else baseline(roi)
            base = observed_plate(baseline_reading, {})
            reading = yunet.read_vehicle(image, boxes, index, adaptive=adaptive)
            plates = reading.detections
            totals["plate_candidates"] += len(plates)
            totals["crop_retries"] += reading.crop_retried
            totals["retry_rectified"] += reading.crop_retried and reading.crop is not None
            totals["baseline_nonempty_raw"] += bool(baseline_reading.raw)
            totals["baseline_format_and_confidence"] += base is not None
            value = strict_plate(reading)
            totals["yunet_format_and_confidence"] += value is not None
            raw = reading.raw[:32]
            if reading.reject_reason:
                rejected[reading.reject_reason] += 1
            totals["rectified"] += reading.crop is not None
            totals["nonempty_raw"] += bool(raw)
            if reading.crop is not None:
                gray = cv2.cvtColor(reading.crop, cv2.COLOR_BGR2GRAY)
                lo, hi = np.percentile(gray, [5, 95])
                contrasts.append(float(hi-lo))
                highlights.append(float(np.mean(gray >= 250)))
                widths.append(gray.shape[1])
            global_box = None
            for plate in plates:
                quad = plate.quad + (x, y)
                bbox = np.clip(bounds(quad), [0, 0, 0, 0], [w, h, w, h])
                if (bbox[2:] <= bbox[:2]).any():
                    continue
                detected.append({"box": (bbox / [w, h, w, h]).tolist(), "score": plate.score})
                global_box = bbox
                if diagnostics:
                    cv2.polylines(display, [quad.astype(np.int32)], True, (0, 230, 255), 3)
            per_vehicle.append((base, value, global_box))
            if diagnostics:
                cv2.rectangle(display, (x, y), (r, b), (255, 180, 0), 3)
                cv2.putText(display, f"B {base or '-'} / Y {value or '-'} / raw {raw or '-'}", (x, max(20, y)),
                            cv2.FONT_HERSHEY_SIMPLEX, .8, (0, 255, 0), 2)
        if full_frame_check:
            # Diagnostic control for missed vehicle crops. Never feed these detections to scores or visits.
            for plate in yunet.detector(image):
                reading = yunet.read_quad(image, plate.quad)
                totals["whole_frame_candidates"] += 1
                totals["whole_frame_nonempty"] += bool(reading.raw)
                points = plate.quad.astype(np.int32)
                cv2.polylines(display, [points], True, (200, 0, 220), 2)
                x, y = points.min(axis=0)
                cv2.putText(display, f"full-frame raw: {reading.raw[:32] or '-'}", (max(0, x), max(20, y-4)),
                            cv2.FONT_HERSHEY_SIMPLEX, .55, (200, 0, 220), 2)
        if diagnostics:
            ok, jpeg = cv2.imencode(".jpg", display)
            if not ok:
                raise OSError("diagnostic encoding failed")
            atomic_bytes(diagnostics / f"{frame.ms:09d}.jpg", jpeg)
        totals.update(frames=1, vehicle_boxes=len(boxes))
        if refs:
            matched = assign(items, boxes)
            used = set(matched.values())
            for j, (base, value, _) in enumerate(per_vehicle):
                if j not in used:
                    counts["baseline"]["extra_vehicle_reads"] += base is not None
                    counts["yunet"]["extra_vehicle_reads"] += value is not None
            truth_boxes = []
            for i, item in enumerate(items):
                q = np.float32(item["quad"])
                label_box = bounds(q)
                truth_boxes.append((label_box / [w, h, w, h]).tolist())
                oracle = strict_plate(yunet.read_quad(image, q))
                base, value, pred_box = per_vehicle[matched[i]] if i in matched else (None, None, None)
                localized = pred_box is not None and overlap(label_box, pred_box) >= .5
                for mode, pred in (("baseline", base), ("oracle", oracle), ("yunet", value)):
                    tally(counts[mode], item["plate"], pred, mode != "yunet" or localized)
            truth.append(dict(frame_id=frame_id, plates=truth_boxes))
            submitted.append(dict(frame_id=frame_id, plates=detected))
    return {**meta, "frames": totals["frames"], "observations": dict(totals),
            "adaptive": adaptive, "vehicle_provider": vehicle_provider, "crop_rejections": dict(rejected), "vehicle_score_bins": dict(score_bins),
            "matched_track_score_bins": dict(tracked_bins),
            "vehicle_detection": [score(vehicle_truth, proposals, threshold) for threshold in (.1, .25, .5)]
            if vehicle_truth and len(vehicle_truth) == totals["frames"] else None,
            "crop_medians": {"n": len(widths), "width_px": median(widths) if widths else None,
                             "p95_minus_p5": median(contrasts) if contrasts else None,
                             "fraction_near_white": median(highlights) if highlights else None},
            "plate_detection": score(truth, submitted, .8) if refs else None,
            "frame_ocr": {k: summary(v) for k, v in counts.items()} if refs else None}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("clip", type=Path)
    parser.add_argument("models", type=Path)
    parser.add_argument("--references", type=Path)
    parser.add_argument("--diagnostics", type=Path, help="new private output directory")
    parser.add_argument("--interval-ms", type=int, default=400)
    parser.add_argument("--full-frame-check", action="store_true", help="draw separate diagnostic control")
    parser.add_argument("--vehicle-provider", choices=("cpu", "coreml"), default="cpu")
    parser.add_argument("--tight", action="store_true", help="evaluate tight vehicle crops for both readers")
    args = parser.parse_args()
    if args.full_frame_check and not args.diagnostics:
        parser.error("--full-frame-check requires --diagnostics")
    print(json.dumps(compare(args.clip, args.models, args.references, args.diagnostics, args.interval_ms,
                             args.full_frame_check, adaptive=not args.tight, vehicle_provider=args.vehicle_provider)))
