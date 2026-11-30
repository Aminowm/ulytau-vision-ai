import cv2
import numpy as np
from supervision import Detections

from cv.inference import Inference


class VehicleDetector:
    def __init__(self, directory, score=0.1, iou=0.45, provider="cpu"):
        self.infer = Inference(directory, "vehicle", provider)
        self.score, self.iou = score, iou
        grids, strides = [], []
        for stride in (8, 16, 32):
            side = 640 // stride
            yy, xx = np.indices((side, side))
            grids.append(np.stack((xx, yy), axis=-1).reshape(-1, 2))
            strides.append(np.full((side * side, 1), stride))
        self.grid, self.strides = np.concatenate(grids), np.concatenate(strides)

    def __call__(self, image):
        h, w = image.shape[:2]
        ratio = min(640 / h, 640 / w)
        size = (max(1, int(w * ratio)), max(1, int(h * ratio)))
        canvas = np.full((640, 640, 3), 114, np.uint8)
        canvas[:size[1], :size[0]] = cv2.resize(image, size)[:, :, ::-1]
        raw = self.infer(canvas)[0]
        classes = raw[:, 5:].argmax(axis=1)
        scores = raw[:, 4] * raw[np.arange(len(raw)), classes + 5]
        mask = np.isin(classes, (2, 3, 5, 7)) & (scores >= self.score)
        if not mask.any():
            return Detections.empty()
        centers = (raw[mask, :2] + self.grid[mask]) * self.strides[mask] / ratio
        sides = np.exp(raw[mask, 2:4]) * self.strides[mask] / ratio
        corners = np.column_stack((centers - sides/2, centers + sides/2))
        corners = np.clip(corners, 0, (w, h, w, h)).astype(np.float32)
        xywh = corners.copy()
        xywh[:, 2:] -= corners[:, :2]
        keep = cv2.dnn.NMSBoxes(xywh.tolist(), scores[mask].tolist(), self.score, self.iou)
        indices = np.asarray(keep, dtype=int).ravel()
        indices = indices[(xywh[indices, 2:] >= 1).all(axis=1)]
        return Detections(xyxy=corners[indices], confidence=scores[mask][indices],
                          class_id=classes[mask][indices])
