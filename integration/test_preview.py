"""Atomic monitor packets and failure states, independent of the operational databases."""
import base64
from datetime import datetime, timezone
from io import BytesIO
import stat
from types import SimpleNamespace

import numpy as np
from PIL import Image

from app.services import preview
from cv.ingest.video import Frame
from cv.preview import Preview, visit_view
from domain.parking_sessions import ParkingSession
from domain.tariff import Tariff


def test_live_preview_is_private_expires_and_invalidates_old_runs(tmp_path):
    directory = tmp_path/"preview"
    path = directory/"test.sqlite3"
    assert preview.read(path)["status"] == "no_signal"
    writer = Preview(directory, "test", "live")
    try:
        for ms in (0, 500, 1000):
            frame = Frame(ms, datetime.now(timezone.utc), np.full((12, 24, 3), ms//10, np.uint8))
            writer.publish(frame, {"tracks": [], "zones": [], "lost": [3] if ms else []})
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert preview.read(path)["frames"] == [500, 1000]
        packet = preview.read(path, writer.run, 1000)
        image = Image.open(BytesIO(base64.b64decode(packet["jpeg"])))
        assert packet["captured_at"].endswith("Z") and packet["lost"] == [3] and image.getextrema()[0] == (100,100)
        with writer.db:
            writer.db.execute("UPDATE stream SET updated=0")
        assert preview.read(path)["frames"] == []
    finally:
        writer.finish(False)
    old = writer.run
    writer = Preview(directory, "test", "file")
    try:
        assert old != writer.run and preview.read(path)["frames"] == []
        for ms in range(121):
            frame.ms = ms
            writer.publish(frame, {"tracks": [], "zones": [], "lost": []})
    finally:
        writer.finish(True)
    index = preview.read(path)
    assert index["status"] == "complete" and index["frames"] == list(range(1,121))
    assert preview.purge(directory.resolve(), 0, False) == 0
    assert preview.purge(directory.resolve(), float("inf"), True) == 120
    assert preview.purge(directory.resolve(), float("inf"), False) == 120
    assert preview.read(path)["frames"] == []


def test_display_uses_confirmed_media_time_and_withholds_uncertain_price():
    model = ParkingSession(200, Tariff(free_ms=1000, rate_kzt=100), time_scale=2)
    state = SimpleNamespace(model=model, visit="v", last_inside=SimpleNamespace(frame=SimpleNamespace(ms=700)),
                            departure_view=None)
    assert visit_view(state, 2000)["amount_kzt"] == 0
    state.last_inside.frame.ms += 1
    assert visit_view(state, 2000)["amount_kzt"] == 100
    model.interrupt("stream_gap")
    assert visit_view(state, 2000)["amount_kzt"] is None
    assert visit_view(state, 2000)["status"] == "uncertain"


def test_real_yunet_landmarks_in_frame_coordinates(tmp_path):
    import hashlib
    import math
    import os
    from contextlib import closing
    from pathlib import Path

    import cv2
    import pytest

    from cv.evidence.store import Store
    from cv.worker import CameraWorker

    models = Path(os.environ.get("ULYTAU_MODELS", ""))
    photo = models/"yunet-publisher-result-4.jpg"
    if not photo.is_file() or not (models/"plate_detector.onnx").is_file():
        pytest.skip("requires the pinned OpenCV illustration and optional YuNet weights")
    assert hashlib.sha256(photo.read_bytes()).hexdigest() == "6257486bd6e08c6c1fd80874ad7cc8be2d1ed06e288d16670a04b9b8acb18530"
    image = cv2.imread(str(photo))
    h, w = image.shape[:2]
    cfg = dict(anpr="yunet", camera_id="local-test", source_kind="file", module="parking", zones=[],
               settings_version=1, interval_ms=400)
    store = Store(tmp_path/"worker")
    with closing(store.db):
        worker = CameraWorker(models, cfg, store, 1)
        frame = Frame(0, datetime.now(timezone.utc), image)
        with store.db:
            result = worker.process(frame, visual=True)
        track, = [row for row in result["tracks"] if row["track_id"] is not None]
        detected, = track["plates"]
        box = worker.detector(image).xyxy[0]
        x, y = map(int, box[:2])
        right, bottom = map(math.ceil, box[2:])
        direct, = worker.ocr.detector(image[y:bottom, x:right])
        np.testing.assert_allclose(detected["quad"], (direct.quad + (x,y))/(w,h))
        assert detected["score"] == direct.score and .8 <= direct.score <= 1
        assert track["ocr_confidence"] is not None and track["plate"] is None


def test_yunet_recovers_partial_vehicle_crop_from_real_photo():
    """Counterfactual vehicle-box errors on publisher image 4, with original sensor pixels."""
    import hashlib
    import os
    from pathlib import Path
    import cv2
    import pytest
    from cv.detect.yolox import VehicleDetector
    from cv.plate.yunet import YuNetOCR

    models = Path(os.environ.get("ULYTAU_MODELS", ""))
    photo = models / "yunet-publisher-result-4.jpg"
    if not photo.is_file() or not (models / "plate_detector.onnx").is_file():
        pytest.skip("requires pinned OpenCV example and YuNet")
    assert hashlib.sha256(photo.read_bytes()).hexdigest() == "6257486bd6e08c6c1fd80874ad7cc8be2d1ed06e288d16670a04b9b8acb18530"
    image = cv2.imread(str(photo))
    boxes = VehicleDetector(models)(image).xyxy
    reader = YuNetOCR(models)
    full = reader.read_vehicle(image, boxes, 0)
    quad = full.quad + np.floor(boxes[0,:2])
    lo, hi = quad.min(axis=0), quad.max(axis=0)
    for axis in (0, 1):
        for side in (0, 2):
            partial = boxes.copy()
            partial[0,axis+side] = round(lo[axis]+.05*(hi-lo)[axis] if side == 0 else hi[axis]-.05*(hi-lo)[axis])
            assert reader.read_vehicle(image, partial, 0, adaptive=False).reject_reason == "outside_crop"
            recovered = reader.read_vehicle(image, partial, 0)
            assert recovered.crop_retried and recovered.raw and recovered.crop is not None
            np.testing.assert_allclose(recovered.quad + np.floor(partial[0,:2]), quad, atol=5)
