from dataclasses import dataclass
from itertools import combinations
from math import ceil, log1p

import cv2
import numpy as np
import yaml

from cv.inference import Inference
from cv.models import asset
from .kz_format import normalize


@dataclass
class Reading:
    raw: str = ""
    confidence: float = 0.
    sharpness: float = 0.
    crop: object = None
    min_confidence: float = 0.
    reject_reason: str | None = None
    quad: object = None
    detections: tuple = ()
    crop_retried: bool = False


def rectify(image, points):
    # Sort into left/right pairs then top/bottom. Plate lines are approximately horizontal.
    left, right = np.split(points[np.argsort(points[:, 0])], 2)
    tl, bl = left[np.argsort(left[:, 1])]
    tr, br = right[np.argsort(right[:, 1])]
    width = max(2, round(max(np.linalg.norm(tr-tl), np.linalg.norm(br-bl))))
    height = max(2, round(max(np.linalg.norm(bl-tl), np.linalg.norm(br-tr))))
    src = np.float32([tl, tr, br, bl])
    dst = np.float32([[0, 0], [width-1, 0], [width-1, height-1], [0, height-1]])
    return cv2.warpPerspective(image, cv2.getPerspectiveTransform(src, dst), (width, height),
                               borderMode=cv2.BORDER_REPLICATE)


def ambiguous_owner(quad, boxes, index):
    """The landmark centre must belong to exactly one detected vehicle in the original frame."""
    x, y = quad.mean(axis=0) + np.floor(boxes[index][:2])
    l, t, r, b = boxes[index]
    if not (l <= x < r and t <= y < b):
        return True
    return any(j != index and left <= x < right and top <= y < bottom
               for j, (left, top, right, bottom) in enumerate(boxes))


class LineReader:
    def __init__(self, directory):
        self.recognize = Inference(directory, "text_reader")
        cfg = yaml.safe_load(asset(directory, "dictionary").read_text())
        self.alphabet = [""] + cfg["PostProcess"]["character_dict"] + [" "]

    def read_line(self, crop):
        h, w = crop.shape[:2]
        width = min(1280, max(1, ceil(48 * w / h)))
        line = np.zeros((48, max(320, width), 3), np.float32)
        line[:, :width] = cv2.resize(crop, (width, 48)).astype(np.float32) / 127.5 - 1
        probs = self.recognize(line)[0]
        if probs.shape[1] != len(self.alphabet):
            raise ValueError("OCR dictionary incompatible with weights")
        ids = probs.argmax(axis=1)
        keep = (ids != 0) & np.r_[True, ids[1:] != ids[:-1]]
        raw = "".join(self.alphabet[i] for i in ids[keep])
        conf = float(probs[np.arange(len(ids))[keep], ids[keep]].mean()) if keep.any() else 0.
        sharpness = log1p(cv2.Laplacian(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var())
        minimum = float(probs[np.arange(len(ids))[keep], ids[keep]].min()) if keep.any() else 0.
        return Reading(raw, conf, sharpness, crop, minimum)


class PlateOCR(LineReader):
    def __init__(self, directory):
        super().__init__(directory)
        self.detect = Inference(directory, "text_detector")

    def read_vehicle(self, image, boxes, index):
        x, y, r, b = boxes[index]
        vehicle = image[int(y):ceil(b), int(x):ceil(r)]
        return self._read(vehicle, image, boxes, index)

    def regions(self, image):
        h, w = image.shape[:2]
        ratio = min(1., 960/max(h, w))
        size = tuple(max(32, round(side * ratio / 32) * 32) for side in (w, h))
        inp = cv2.resize(image, size).astype(np.float32) / 255.
        inp = (inp - [.485, .456, .406]) / [.229, .224, .225]
        prob = self.detect(inp)[0, 0]
        contours, _ = cv2.findContours((prob > .3).astype(np.uint8), cv2.RETR_LIST,
                                        cv2.CHAIN_APPROX_SIMPLE)
        for contour in sorted(contours, key=cv2.contourArea, reverse=True)[:64]:
            (cx, cy), (width, height), angle = cv2.minAreaRect(contour)
            if min(width, height) < 3:
                continue
            x, y, cw, ch = cv2.boundingRect(contour)
            mask = np.zeros((ch, cw), np.uint8)
            cv2.drawContours(mask, [contour - (x, y)], -1, 1, cv2.FILLED)
            if cv2.mean(prob[y:y+ch, x:x+cw], mask=mask)[0] < .6:
                continue
            pad = 1.5 * width * height / (2 * (width + height))
            quad = cv2.boxPoints(((cx, cy), (width + 2*pad, height + 2*pad), angle))
            quad *= (w / prob.shape[1], h / prob.shape[0])
            yield quad

    def __call__(self, vehicle):
        return self._read(vehicle, vehicle, None, None)

    def _read(self, vehicle, image, boxes, index):
        origin = np.floor(boxes[index][:2]).astype(np.float32) if boxes is not None else (0, 0)
        h, w = vehicle.shape[:2]
        parts, candidates = [], []
        for quad in self.regions(vehicle):
            # Ownership must be unique even when all text corners fit inside
            # this crop: overlapping cars may contain the same plate pixels.
            if boxes is not None and ambiguous_owner(quad, boxes, index):
                continue
            if boxes is not None and ((quad < 0).any() or (quad > (w-1, h-1)).any()):
                # DBNet pads observed text contours. Read the actual pixels across a
                # vehicle boundary only when still on-sensor and owned by this car.
                points = quad + origin
                ih, iw = image.shape[:2]
                if (points < 0).any() or (points > (iw-1, ih-1)).any():
                    continue
                crop = rectify(image, points)
            else:
                crop = rectify(vehicle, quad)
            reading = self.read_line(crop)
            candidates.append(reading)
            if reading.raw:
                parts.append((cv2.boundingRect(np.float32(quad + origin)), reading))
        for (a, first), (b, second) in combinations(sorted(parts, key=lambda p: p[0][0]), 2):
            x, y, w, h = a
            xx, yy, ww, hh = b
            inline = abs(y+h/2-yy-hh/2) < max(h, hh)*.55 and -h <= xx-x-w < h*2
            stacked = (min(x+w, xx+ww) > max(x, xx) and
                       abs(y+h/2-yy-hh/2) < 1.8*max(h, hh))
            if not (inline or stacked):
                continue
            raw = second.raw + first.raw if stacked and yy < y else first.raw + second.raw
            if normalize(raw):
                crop = image[max(0, min(y, yy)):max(y+h, yy+hh),
                               max(0, min(x, xx)):max(x+w, xx+ww)]
                candidates.append(Reading(raw, min(first.confidence, second.confidence),
                                          min(first.sharpness, second.sharpness), crop))
        valid = [r for r in candidates if normalize(r.raw) and r.confidence >= .65]
        if len({normalize(r.raw) for r in valid}) > 1:
            best = max(valid, key=lambda r: r.confidence * r.sharpness)
            alternatives = " | ".join(sorted({r.raw for r in valid}))
            return Reading(alternatives, best.confidence, best.sharpness, best.crop)
        return max(valid or candidates, key=lambda r: (r.confidence, r.sharpness), default=Reading())
