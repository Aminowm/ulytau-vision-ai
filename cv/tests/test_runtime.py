import os
import tempfile
import unittest
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path

import av
import numpy as np

from cv.ingest.video import Discontinuity, frames


class DecoderTests(unittest.TestCase):
    def test_pts_clock_and_discontinuity(self):
        # Generated pixels exercise the codec and timestamps only.
        with tempfile.TemporaryDirectory() as root:
            path = str(Path(root) / "timing.mkv")
            with av.open(path, "w") as container:
                stream = container.add_stream("ffv1", rate=25)
                stream.width = stream.height = 32
                stream.pix_fmt = "yuv420p"
                for pts in (10, 11, 12, 100):
                    frame = av.VideoFrame.from_ndarray(np.zeros((32, 32, 3), np.uint8), format="bgr24")
                    frame.pts, frame.time_base = pts, Fraction(1, 25)
                    for packet in stream.encode(frame):
                        container.mux(packet)
                for packet in stream.encode():
                    container.mux(packet)
            start = datetime(2020, 1, 1, tzinfo=timezone.utc)
            iterator = frames(path, start, interval_ms=40, max_gap_ms=200)
            decoded = [next(iterator) for _ in range(3)]
            self.assertEqual([f.ms for f in decoded], [0, 40, 80])
            self.assertEqual((decoded[-1].utc-start).microseconds, 80000)
            with self.assertRaisesRegex(Discontinuity, "pts_jump"):
                next(iterator)

    def test_invalid_source_sanitized(self):
        with self.assertRaisesRegex(ValueError, "^expected an RTSP source$"):
            next(frames("http://secret@camera", live=True))
        with self.assertRaises(ValueError):
            next(frames("/absent", start=datetime(2020, 1, 1)))


@unittest.skipUnless(os.getenv("ULYTAU_MODELS"), "local ONNX assets required")
class RealModelTests(unittest.TestCase):
    def test_actual_cpu_sessions(self):
        from cv.detect.yolox import VehicleDetector
        from cv.plate.ocr import PlateOCR
        detector = VehicleDetector(os.environ["ULYTAU_MODELS"])
        ocr = PlateOCR(os.environ["ULYTAU_MODELS"])
        blank = np.zeros((96, 320, 3), np.uint8)
        self.assertEqual(detector(blank).xyxy.shape[1], 4)
        self.assertEqual(ocr(blank).raw, "")
        self.assertIsInstance(ocr.read_line(blank).raw, str)
