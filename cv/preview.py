"""Private, bounded monitor frames. Image and overlay share a single committed SQLite row."""
import json
import logging
import os
import sqlite3
import time
import uuid

import cv2
from shapely.geometry import mapping

from cv.evidence.store import timestamp
from domain.parking_sessions import ParkingSession
from domain.tariff import tariff


def visit_view(state, ms):
    if state.departure_view is not None:
        return state.departure_view
    model = state.model
    if not state.visit or model is None:
        return None
    if isinstance(model, ParkingSession):
        # Last confirmed inside sample, including during exit hysteresis.
        duration = state.last_inside.frame.ms - model.entry_ms if state.last_inside else None
        amount = None
        if not model.reason and duration is not None:
            amount = tariff(duration * model.time_scale, model.rates.free_ms, model.rates.rate_kzt).amount_kzt
        return dict(status="uncertain" if model.reason else "parked", duration_ms=duration,
                    time_scale=model.time_scale, amount_kzt=amount)
    still = None
    if state.motion.last_at == ms and state.motion.since is not None:
        still = ms - state.motion.since
    # Только для отображения фазы и таймера устранения; решения принимает YellowVisit.
    detected = model.detected_at - ms if model.detected_at is not None else None
    return dict(status=model.state, still_ms=still, since_detected_ms=None if detected is None else -detected,
                threshold_ms=model.settings.threshold_ms, fix_ms=model.settings.fix_ms)


def overlay(worker, frame, detections, tracks, readings, identities):
    h, w = frame.image.shape[:2]
    visible = []
    zones = {(z["id"], z["version"]): shape for z, shape in worker.zones.values()}
    for index, identity in enumerate(identities):
        box = tracks.xyxy[index]
        reading = readings[index]
        visits = []
        for (owner, zid), state in worker.visits.items():
            if owner != identity:
                continue
            view = visit_view(state, frame.ms)
            if view is not None:
                version = state.zone["version"]
                zones[zid, version] = state.shape
                visits.append(dict(zone_id=zid, version=version, **view))
        plates = []
        for candidate in reading.detections:
            quad = (candidate.quad + (int(box[0]), int(box[1]))) / (w, h)
            plates.append(dict(quad=quad.tolist(), score=candidate.score))
        visible.append(dict(track_id=int(tracks.tracker_id[index]), bbox=(box/[w,h,w,h]).tolist(),
                            score=float(tracks.confidence[index]), class_id=int(tracks.class_id[index]),
                            plate=worker.recognized.get(identity), plates=plates, visits=visits,
                            ocr_confidence=reading.confidence if reading.raw else None))
    # ByteTrack labels matched detector rows in place. Unmatched detections have no ID.
    for i, box in enumerate(detections.xyxy):
        if detections.tracker_id is None or detections.tracker_id[i] < 0:
            visible.append(dict(track_id=None, bbox=(box/[w,h,w,h]).tolist(), score=float(detections.confidence[i]),
                                class_id=int(detections.class_id[i]), plate=None, plates=[], visits=[], ocr_confidence=None))
    return dict(tracks=visible, zones=[dict(id=k[0], version=k[1], shape=mapping(v)) for k, v in zones.items()],
                lost=[obs.tracker for key, obs in worker.registry.active.items() if key not in identities])


class Preview:
    @classmethod
    def open_optional(cls, directory, camera, source):
        try:
            return cls(directory, camera, source)
        except (OSError, sqlite3.Error) as exc:
            logging.getLogger(__name__).warning("preview unavailable: %s", type(exc).__name__)
            return None

    def __init__(self, directory, camera, source):
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = directory / (camera + ".sqlite3")
        fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        os.close(fd)
        self.db = sqlite3.connect(path)
        self.db.execute("PRAGMA secure_delete=ON")
        self.run = uuid.uuid4().hex
        self.source = source
        self.last = float("-inf")
        self.retry_at = 0.
        with self.db:
            self.db.execute("CREATE TABLE IF NOT EXISTS frames(ms INTEGER PRIMARY KEY, meta TEXT, jpeg BLOB)")
            self.db.execute("CREATE TABLE IF NOT EXISTS stream(run TEXT, source TEXT, status TEXT, updated REAL)")
            self.db.execute("DELETE FROM frames")
            self.db.execute("DELETE FROM stream")
            self.db.execute("INSERT INTO stream VALUES (?,?,?,?)", (self.run, source, "starting", time.time()))

    def due(self):
        return time.monotonic() >= max(self.retry_at, self.last + .5)

    def publish(self, frame, meta):
        try:
            return self._write(frame, meta)
        except (OSError, sqlite3.Error, cv2.error) as exc:
            self.retry_at = time.monotonic() + 6
            logging.getLogger(__name__).warning("preview write delayed: %s", type(exc).__name__)
            return 0

    def _write(self, frame, meta):
        h, w = frame.image.shape[:2]
        scale = min(1, 960 / max(h, w))
        small = cv2.resize(frame.image, (max(1, round(w*scale)), max(1, round(h*scale))), interpolation=cv2.INTER_AREA)
        ok, jpeg = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 78])
        if not ok:
            raise OSError("preview encoding failed")
        meta.update(captured_at=timestamp(frame.utc), width=small.shape[1], height=small.shape[0])
        with self.db:
            self.db.execute("INSERT INTO frames VALUES (?,?,?)", (frame.ms, json.dumps(meta, allow_nan=False), jpeg.tobytes()))
            self.db.execute("DELETE FROM frames WHERE ms IN (SELECT ms FROM frames ORDER BY ms DESC LIMIT -1 OFFSET ?)",
                            (120 if self.source == "file" else 2,))
            self.db.execute("UPDATE stream SET status='processing', updated=?", (time.time(),))
        self.last = time.monotonic()
        return jpeg.nbytes

    def finish(self, completed):
        try:
            with self.db:
                if self.source == "live":
                    self.db.execute("DELETE FROM frames")
                self.db.execute("UPDATE stream SET status=?, updated=?", ("complete" if completed else "no_signal", time.time()))
        except sqlite3.Error as exc:
            logging.getLogger(__name__).warning("preview close failed: %s", type(exc).__name__)
        finally:
            self.db.close()
