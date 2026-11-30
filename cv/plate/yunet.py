"""LPD-YuNet 2023mar. Prior sizes and landmark channels follow OpenCV's Apache-2.0 release."""
from dataclasses import dataclass

import cv2
import numpy as np

from cv.track.registry import overlap
from cv.inference import session
from cv.plate.ocr import LineReader, Reading, ambiguous_owner


@dataclass
class Detection:
    quad: np.ndarray  # vehicle ROI pixels, cyclic landmark order
    score: float


def priors():
    rows = []
    for step, sizes in ((8, (10, 16, 24)), (16, (32, 48)), (32, (64, 96)), (64, (128, 192, 256))):
        for y in range(240 // step):
            for x in range(320 // step):
                for side in sizes:
                    rows.append(((x + .5) * step, (y + .5) * step, side))
    return np.asarray(rows, dtype=np.float32)


class PlateDetector:
    def __init__(self, directory, provider="cpu", options=None):
        self.session = session(directory, "plate_detector", provider, options)
        self.anchors = priors()

    def __call__(self, image):
        h, w = image.shape[:2]
        ratio = min(320 / w, 240 / h)
        rw, rh = max(1, round(w * ratio)), max(1, round(h * ratio))
        dx, dy = (320 - rw) // 2, (240 - rh) // 2
        canvas = np.zeros((240, 320, 3), np.uint8)
        canvas[dy:dy+rh, dx:dx+rw] = cv2.resize(image, (rw, rh))
        batch = cv2.dnn.blobFromImage(canvas)  # unscaled BGR per publisher
        loc, conf, iou = self.session.run(["loc", "conf", "iou"], {"input": batch})
        scores = np.sqrt(conf[:, 1] * np.clip(iou[:, 0], 0, 1))
        ids = np.flatnonzero(scores >= .8)
        offsets = loc[ids][:, [4, 5, 6, 7, 10, 11, 12, 13]].reshape(-1, 4, 2)
        points = self.anchors[ids, None, :2] + offsets * .1 * self.anchors[ids, None, 2:]
        points -= (dx, dy)
        points /= (rw / w, rh / h)
        candidates, boxes = [], []
        for quad, score in zip(np.ascontiguousarray(points), scores[ids]):
            if np.isfinite(quad).all() and cv2.isContourConvex(quad):
                lo, hi = quad.min(axis=0), quad.max(axis=0)
                boxes.append([*lo.tolist(), *(hi - lo).tolist()])
                candidates.append(Detection(quad, float(score)))
        kept = cv2.dnn.NMSBoxes(boxes, [d.score for d in candidates], 0., .3)
        return [candidates[i] for i in np.asarray(kept, dtype=int).ravel()]


def plate_crop(image, quad):
    """Preserve the four measured corners. Reject incomplete or undersampled crops."""
    quad = np.asarray(quad, np.float32)
    h, w = image.shape[:2]
    if quad.shape != (4, 2) or not np.isfinite(quad).all() or not cv2.isContourConvex(quad):
        return None, "invalid_corners"
    if (quad < 0).any() or (quad > (w-1, h-1)).any():
        return None, "outside_crop"
    # Preserve cyclic adjacency under perspective. Independent x/y sorting can
    # join diagonal vertices when the projection is strongly sheared.
    edges = np.roll(quad, -1, axis=0) - quad
    lengths = np.linalg.norm(edges, axis=1)
    opposite = lengths[:2] + lengths[2:]
    if max(opposite) < 1.25 * min(opposite):
        opposite = abs(edges[:2, 0]) + abs(edges[2:, 0])
    side = int(np.argmax(opposite))
    if quad[[side, (side+1) % 4], 1].sum() > quad[[(side+2) % 4, (side+3) % 4], 1].sum():
        side += 2
    tl, tr, br, bl = np.roll(quad, -side, axis=0)
    if tr[0] < tl[0]:
        tl, tr, br, bl = tr, tl, bl, br
    sides = np.linalg.norm(np.array([tr-tl, br-bl, bl-tl, br-tr]), axis=1)
    if sides[:2].min() < 24 or sides[2:].min() < 8:
        return None, "undersampled"
    width, height = round(max(sides[:2])), round(max(sides[2:]))
    src = np.float32([tl, tr, br, bl])
    dst = np.float32([[0, 0], [width-1, 0], [width-1, height-1], [0, height-1]])
    return cv2.warpPerspective(image, cv2.getPerspectiveTransform(src, dst), (width, height)), None


class YuNetOCR(LineReader):
    def __init__(self, directory, provider="cpu"):
        super().__init__(directory)
        self.detector = PlateDetector(directory, provider)

    def read_quad(self, image, quad):
        crop, reason = plate_crop(image, quad)
        if crop is None:
            return Reading(reject_reason=reason)
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        low, high = np.percentile(gray, [5, 95])
        # Reject extreme clipping and flat crops before CTC. Preserve original pixels for evidence.
        if np.mean(gray >= 250) > .65:
            return Reading(crop=crop, reject_reason="highlights")
        if np.mean(gray <= 5) > .75:
            return Reading(crop=crop, reject_reason="shadows")
        if high - low < 20:
            return Reading(crop=crop, reject_reason="low_contrast")
        return self.read_line(crop)

    def read_vehicle(self, image, boxes, index, *, adaptive=True):
        """Return landmarks relative to the tight vehicle box, also after a retry."""
        box = boxes[index]
        origin = np.floor(box[:2]).astype(int)
        end = np.ceil(box[2:]).astype(int)
        x, y = origin
        r, b = end
        reading = self(image[y:b, x:r])
        if reading.quad is None:
            return reading
        if ambiguous_owner(reading.quad, boxes, index):
            return Reading(reject_reason="ambiguous_owner", detections=reading.detections)
        if not adaptive or reading.reject_reason != "outside_crop":
            return reading

        # Predictions extending beyond the sensor do not provide four observed corners.
        sensor = np.array([image.shape[1], image.shape[0]])
        initial = reading.quad + origin
        low, high = initial.min(axis=0), initial.max(axis=0)
        if (low < 0).any() or (high > sensor-1).any():
            return reading
        # Add context on the clipped sides only, bounded by the candidate's measured
        # dimensions. Run LPD again so extrapolated landmarks alone cannot authorize OCR.
        margin = np.maximum(4, np.ceil((high-low) * .5)).astype(int)
        start = np.where(low < origin, np.maximum(0, np.floor(low).astype(int)-margin), origin)
        stop = np.where(high > end-1, np.minimum(sensor, np.ceil(high).astype(int)+margin+1), end)
        roi = image[start[1]:stop[1], start[0]:stop[0]]
        found = self.detector(roi)
        candidates = tuple(Detection(d.quad + (start-origin), d.score) for d in found)
        if len(found) != 1:
            return Reading(reject_reason="multiple_plates" if found else "retry_no_plate",
                           detections=candidates, crop_retried=True)
        candidate = candidates[0]
        if ambiguous_owner(candidate.quad, boxes, index):
            return Reading(reject_reason="ambiguous_owner", detections=candidates, crop_retried=True)
        a, z = reading.quad, candidate.quad
        if overlap((*a.min(axis=0), *a.max(axis=0)), (*z.min(axis=0), *z.max(axis=0))) < .5:
            return Reading(reject_reason="ambiguous_owner", detections=candidates, crop_retried=True)
        result = self.read_quad(roi, found[0].quad)
        result.quad, result.detections, result.crop_retried = candidate.quad, candidates, True
        return result

    def __call__(self, image):
        plates = self.detector(image)
        if len(plates) != 1:
            return Reading(reject_reason="multiple_plates" if plates else "no_plate", detections=tuple(plates))
        reading = self.read_quad(image, plates[0].quad)
        reading.quad = plates[0].quad
        reading.detections = tuple(plates)
        return reading
