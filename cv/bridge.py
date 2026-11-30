"""Run API I/O off the decoder/inference thread; observe only committed SQLite rows."""
import logging
import os
import sqlite3
import threading
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import cv2

from cv.client import BackendError, BackendUnavailable, worker_config
from cv.evidence.store import atomic_bytes, timestamp
from cv.sender import Outbox, retry_delay


class Bridge:
    def __init__(self, client, camera, local, data_dir):
        self.client, self.camera, self.local = client, camera, local
        attempts = 0
        while True:
            try:
                wire, self.etag = client.config(camera)
                break
            except BackendUnavailable as exc:
                attempts += 1
                delay = retry_delay(attempts)
                logging.getLogger(__name__).warning("camera=%s config unavailable: %s; retry in %ss", camera, exc, delay)
                time.sleep(delay)
        self.config = worker_config(wire, camera, local)
        self.data_dir = Path(data_dir)
        self.snapshot = self.data_dir / "snapshots" / (camera + ".jpg")
        marker = os.environ.get("UV_CV_HEALTH_FILE")
        self.health_file = Path(marker) if marker else None
        self.stop = threading.Event()
        self.file_finished = threading.Event()
        self.next_retry_at = None
        self.count = self.gaps = self.pending = self.held = 0
        self.last_frame = self.next_snapshot = 0
        self.failure = None

    def start(self, state_dir, epoch):
        self.epoch = epoch
        self.thread = threading.Thread(target=self._run, args=(state_dir,), name="worker-api")
        self.thread.start()

    def observed(self, frame):
        self.last_frame = time.monotonic()
        self.count += 1
        if self.last_frame >= self.next_snapshot:
            ok, jpeg = cv2.imencode(".jpg", frame.image, [cv2.IMWRITE_JPEG_QUALITY, 85])
            if not ok:
                raise OSError("snapshot encoding failed")
            atomic_bytes(self.snapshot, jpeg)
            self.next_snapshot = self.last_frame + 30
        if self.failure:
            raise RuntimeError("worker API thread failed") from self.failure

    def health(self, status, fps=None):
        packet = dict(camera_id=self.camera, camera_epoch=self.epoch, status=status,
                      fps=fps, gaps=self.gaps, detail={"held_delivery": self.held, "pending_delivery": self.pending,
                                                      "next_retry_at": self.next_retry_at},
                      reported_at=timestamp(datetime.now(timezone.utc)))
        try:
            reply, _ = self.client.request("health", packet)
        except BackendError:
            reply = None
        if self.health_file:
            if status == "online" and reply == {"ok": True}:
                self.health_file.touch(mode=0o600)
            else:
                self.health_file.unlink(missing_ok=True)

    def queue_status(self, queue):
        status = queue.status()
        self.held = status["held_delivery"]
        self.pending = status["pending_delivery"]
        self.next_retry_at = status["next_retry_at"]

    def _run(self, state_dir):
        try:
            with closing(sqlite3.connect(Path(state_dir)/"worker.sqlite3", timeout=30)) as db:
                queue = Outbox(db, self.camera, self.client, state_dir, self.data_dir / "evidence")
                last_report, last_count, refresh = 0, 0, time.monotonic()+3
                while not self.stop.is_set():
                    now = time.monotonic()
                    if now - last_report >= 5 or (last_count == 0 and self.count > 0):
                        count = self.count
                        fps = (count-last_count)/(now-last_report) if last_report else None
                        self.queue_status(queue)
                        online = self.last_frame and now-self.last_frame < 10 and not self.held and self.next_retry_at is None
                        self.health("online" if online else "degraded", fps)
                        last_report, last_count = now, count
                    if now >= refresh:
                        try:
                            wire, tag = self.client.config(self.camera, self.etag)
                            if wire is not None:
                                self.config = worker_config(wire, self.camera, self.local)
                                self.etag = tag
                        except BackendError:
                            pass  # Continue the last verified configuration during an outage.
                        refresh = time.monotonic()+3
                    if not queue.drain(limit=8):
                        if self.file_finished.is_set() and not queue.pending():
                            break
                        self.stop.wait(.2)
                while queue.drain():
                    pass
                self.queue_status(queue)
        except Exception as exc:
            self.failure = exc
        finally:
            self.health("offline")

    def close(self, *, wait_delivery=False):
        try:
            if wait_delivery:
                self.file_finished.set()
                self.thread.join()
        finally:
            self.stop.set()
            self.thread.join()
        if self.failure:
            raise RuntimeError("worker API thread failed") from self.failure
