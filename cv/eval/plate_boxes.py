"""Score complete, frozen frame lists. Boxes are normalized XYXY in original frames."""
import argparse
import json
import math
from pathlib import Path

from cv.eval.plates import ratio
from cv.track.registry import overlap


def box(values):
    if (len(values) != 4 or not all(type(v) in (int, float) and math.isfinite(v) for v in values)
            or not (0 <= values[0] < values[2] <= 1 and 0 <= values[1] < values[3] <= 1)):
        raise ValueError("invalid normalized XYXY box")
    return values


def index(rows):
    result = {}
    for row in rows:
        key = row["frame_id"]
        if not isinstance(key, str) or not key or key in result:
            raise ValueError("missing or duplicate frame ID")
        if not isinstance(row["plates"], list):
            raise ValueError("plates must be an array")
        result[key] = row["plates"]
    return result


def score(references, predictions, threshold):
    if not 0 <= threshold <= 1:
        raise ValueError("invalid score threshold")
    truth, submitted = index(references), index(predictions)
    if truth.keys() != submitted.keys():
        raise ValueError("frame sets differ; report empty predictions explicitly")
    hits = false = missed = 0
    for key, annotations in truth.items():
        remaining = [box(b) for b in annotations]
        for pred in sorted(submitted[key], key=lambda p: p["score"], reverse=True):
            bounds, confidence = box(pred["box"]), pred["score"]
            if not 0 <= confidence <= 1:
                raise ValueError("invalid detection confidence")
            if confidence < threshold:
                continue
            ious = [overlap(bounds, gt) for gt in remaining]
            if ious and max(ious) >= .5:
                remaining.pop(ious.index(max(ious)))
                hits += 1
            else:
                false += 1
        missed += len(remaining)
    return {"frames": len(truth), "score_threshold": threshold, "iou_threshold": .5,
            "tp": hits, "fp": false, "fn": missed, "precision": ratio(hits, hits + false),
            "recall": ratio(hits, hits + missed)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("truth", type=Path)
    parser.add_argument("predictions", type=Path)
    parser.add_argument("--threshold", type=float, required=True)
    args = parser.parse_args()
    with args.truth.open() as refs, args.predictions.open() as preds:
        print(json.dumps(score(map(json.loads, refs), map(json.loads, preds), args.threshold)))
