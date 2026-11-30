"""Paired single-image evaluation on the frozen M8 reviewer A cohort. Output contains no plate strings."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re
from time import perf_counter

import cv2
import numpy as np
from PIL import Image

from cv.detect.yolox import VehicleDetector
from cv.eval.anpr_compare import assign, bounds, summary, tally
from cv.eval.plate_boxes import score
from cv.eval.plates import edits
from cv.plate.kz_format import observed_plate, strict_plate
from cv.plate.ocr import PlateOCR
from cv.plate.yunet import YuNetOCR
from cv.track.registry import overlap

MANIFEST = "6cbb655081b78da5c732b3c968c04df69190040174a1eb9bfeb60ba287d8c4b0"
LABELS_A = "2f54dde14556cd216c2d44ea2dcf43e4f7de3665cc3b0433f345fc0b7840ba3e"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_cohort(root):
    kit = root / "kz-test-v1"
    manifest = kit / "manifest.json"
    labels = root / "eval-A-v1/KZ-A-final.json"
    if digest(manifest) != MANIFEST or digest(labels) != LABELS_A:
        raise ValueError("frozen inputs changed")
    rows = json.loads(manifest.read_bytes())
    doc = json.loads(labels.read_bytes())
    ids = [f"KZ-{i:03}" for i in range(1, 21)]
    if (doc["reviewer"] != "A" or doc["final"] is not True or doc["manifest"] != MANIFEST
            or [r["id"] for r in rows] != ids or [r["id"] for r in doc["items"]] != ids):
        raise ValueError("invalid cohort or reviewer")
    samples = []
    for row, label in zip(rows, doc["items"]):
        if not ((label["status"] == "readable" and re.fullmatch("[A-Z0-9]+", label["plate"] or ""))
                or (label["status"] == "illegible" and label["plate"] is None)):
            raise ValueError("invalid transcription")
        path = kit / row["image"]
        source = root / "unpacked/Data"
        if digest(path) != row["sha256"] or digest(source / row["source"]) != row["sha256"]:
            raise ValueError("source image changed")
        annotation = json.loads((source / row["annotation"]).read_bytes())
        shapes = annotation["shapes"]
        if sorted(s["label"] for s in shapes) != ["car", "number plate"]:
            raise ValueError("expected one annotated car and plate")
        boxes = {s["label"]: bounds(np.array(s["points"])) for s in shapes}
        plate = boxes["number plate"]
        envelope = np.r_[np.floor(plate[:2]), np.ceil(plate[2:])].astype(int).tolist()
        with Image.open(path) as photo:
            reference = np.asarray(photo.convert("RGB").crop(envelope))
        crop = cv2.imread(str(kit / "images" / (row["id"] + "-crop.png")))
        if envelope != row["plate_xyxy"] or not np.array_equal(reference, cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)):
            raise ValueError("reference crop mismatch")
        image = cv2.imread(str(path))
        if image.shape[:2] != (annotation["imageHeight"], annotation["imageWidth"]):
            raise ValueError("annotation dimensions mismatch")
        samples.append((row["id"], image, crop, boxes["car"], plate, label["plate"]))
    return samples


class DiagnosticBaseline(PlateOCR):
    """Record native DBNet text quads for a separately marked localization proxy."""
    def regions(self, image):
        for quad in super().regions(image):
            self.text_quads.append(quad)
            yield quad


def reason(reading, mode):
    if reading.reject_reason:
        return reading.reject_reason
    if not reading.raw:
        return "empty_ocr"
    if mode == "baseline":
        if " | " in reading.raw:
            return "conflicting_readings"
        return "low_confidence" if reading.confidence < .65 else "format"
    if reading.confidence < .85 or reading.min_confidence < .65:
        return "low_confidence"
    return "sharpness" if reading.sharpness < 2 else "format"


def difference(actual, expected):
    if not actual:
        return "empty"
    if actual == expected:
        return "exact"
    if expected in actual:
        return "extra_text_around_reference"
    if actual in expected:
        return "fragment_of_reference"
    if len(actual) == len(expected) and sum(a != b for a, b in zip(actual, expected)) == 1:
        return "one_substitution"
    return "other_1_edit" if edits(expected, actual) == 1 else "other_multiple_edits"


def evaluate(root, models):
    samples = load_cohort(root)
    vehicle = VehicleDetector(models)
    baseline, yunet = DiagnosticBaseline(models), YuNetOCR(models)
    readers = {"baseline": baseline, "yunet": yunet}
    gates = {"baseline": lambda r: observed_plate(r, {}), "yunet": strict_plate}
    # Warm sessions without a test photo. Do not include startup in latency.
    blank = np.zeros((128, 256, 3), np.uint8)
    vehicle(blank)
    baseline.text_quads = []
    list(baseline.regions(blank))
    yunet.detector(blank)
    for reader in readers.values():
        reader.read_line(blank[:32])

    counts, causes = defaultdict(Counter), defaultdict(Counter)
    times, detections = defaultdict(list), defaultdict(list)
    reference, outcomes = [], {}
    differences = defaultdict(Counter)
    for i, (key, image, crop, car, plate, expected) in enumerate(samples):
        outcomes[key] = {}
        scale = np.tile(image.shape[1::-1], 2)
        reference.append(dict(frame_id=key, plates=[(plate / scale).tolist()]))

        def record(mode, value, failure, localized=True):
            tally(counts[mode], expected, value, bool(localized))
            if value is not None and expected is not None and value != expected:
                differences[mode][difference(value, expected)] += 1
            status = ("abstained" if value is None else "unverified" if expected is None
                      else "exact" if localized and value == expected else "wrong")
            outcomes[key][mode] = status
            if status != "exact":
                causes[mode][failure if status == "abstained" else
                             "wrong_location" if not localized else status] += 1

        start = perf_counter()
        reading = baseline.read_line(crop)
        ocr_seconds = perf_counter() - start
        times["crop_raw"].append(ocr_seconds)
        record("crop_raw", reading.raw or None, "empty_ocr")
        for mode in (("baseline", "yunet") if i % 2 == 0 else ("yunet", "baseline")):
            gate = gates[mode]
            start = perf_counter()
            value = gate(reading)
            times["crop_" + mode].append(ocr_seconds + perf_counter() - start)
            record("crop_" + mode, value, reason(reading, mode))

            start = perf_counter()
            boxes = vehicle(image).xyxy
            outputs = []
            for j in range(len(boxes)):
                if mode == "baseline":
                    baseline.text_quads = []
                result = readers[mode].read_vehicle(image, boxes, j)
                candidates = (baseline.text_quads if mode == "baseline" else result.detections)
                outputs.append((result, gate(result), candidates))
            times[mode].append(perf_counter() - start)

            matched = assign([{"vehicle": car}], boxes).get(0)
            proposals = []
            for j, (result, value, candidates) in enumerate(outputs):
                origin = np.floor(boxes[j, :2])
                for candidate in candidates:
                    quad = candidate if mode == "baseline" else candidate.quad
                    bbox = np.clip(bounds(quad + origin), 0, scale)
                    if (bbox[2:] > bbox[:2]).all():
                        proposals.append(dict(box=(bbox / scale).tolist(),
                                              score=1. if mode == "baseline" else candidate.score))
                if j != matched:
                    counts[mode]["extra_vehicle_reads"] += value is not None
            detections[mode].append(dict(frame_id=key, plates=proposals))
            if matched is None:
                record(mode, None, "no_matched_vehicle")
                continue
            result, value, _ = outputs[matched]
            localized = mode == "baseline" or (result.quad is not None and
                overlap(plate, bounds(result.quad + np.floor(boxes[matched, :2]))) >= .5)
            record(mode, value, reason(result, mode), localized)
            if value is None and expected is not None:
                differences[mode + "_raw_at_rejection"][difference(result.raw, expected)] += 1

    return {"manifest_sha256": MANIFEST, "labels_sha256": LABELS_A,
            "metrics": {k: summary(v) for k, v in counts.items()},
            "reasons": causes, "text_differences": differences, "outcomes": outcomes,
            "yunet_plate_detection": score(reference, detections["yunet"], .8),
            "baseline_text_proxy": score(reference, detections["baseline"], 0.),
            "latency": {k: {"mean_ms": np.mean(v)*1000, "p95_ms": np.percentile(v, 95)*1000,
                            "photos_per_s": len(v)/sum(v)} for k, v in times.items()}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="local data/m8 directory")
    parser.add_argument("models", type=Path)
    args = parser.parse_args()
    print(json.dumps(evaluate(args.root, args.models), indent=2))
