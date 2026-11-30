import os
import unittest
from pathlib import Path
from unittest.mock import Mock

import numpy as np

from cv.plate.kz_format import IndependentVotes, strict_plate
from cv.plate.ocr import Reading
from cv.plate.yunet import Detection, PlateDetector, YuNetOCR, ambiguous_owner, plate_crop, priors


class GeometryTests(unittest.TestCase):
    def test_anchor_channels_letterbox_coordinates_and_nms(self):
        detector = PlateDetector.__new__(PlateDetector)
        detector.anchors = priors()
        self.assertEqual(detector.anchors.shape, (4385, 3))
        loc = np.zeros((4385, 14), np.float32)
        conf = np.zeros((4385, 2), np.float32)
        iou = np.ones((4385, 1), np.float32)
        q = np.float32([[10, 15], [110, 20], [106, 43], [12, 40]])
        # 160x80 -> 320x160 with 40px top pad. Two priors predict the same physical plate.
        for i in (19, 20):
            cx, cy, side = detector.anchors[i]
            loc[i, [4, 5, 6, 7, 10, 11, 12, 13]] = ((q*2+(0, 40)-(cx, cy))/(.1*side)).ravel()
            conf[i, 1] = .9
        detector.session = Mock()
        detector.session.run.return_value = (loc, conf, iou)
        image = np.full((80, 160, 3), (10, 20, 30), np.uint8)
        out, = detector(image)
        np.testing.assert_allclose(out.quad, q, atol=.001)
        blob = detector.session.run.call_args.args[1]["input"]
        np.testing.assert_array_equal(blob[0, :, 45, 5], (10, 20, 30))
        crop, reason = plate_crop(image, out.quad)
        self.assertIsNone(reason)
        self.assertGreater(crop.shape[1], crop.shape[0])
        self.assertEqual(plate_crop(image, q - (20, 0))[1], "outside_crop")
        self.assertEqual(plate_crop(image, q[[0, 2, 1, 3]])[1], "invalid_corners")

    def test_overlap_with_neighbor_vetoes_ownership_and_previous_votes(self):
        q = np.float32([[10, 10], [60, 10], [60, 30], [10, 30]])
        self.assertTrue(ambiguous_owner(q, [[100, 0, 180, 40], [130, 0, 230, 40]], 0))
        self.assertFalse(ambiguous_owner(q, [[100, 0, 180, 40], [170, 0, 230, 40]], 0))
        votes = IndependentVotes()
        for i in range(3):
            reading = Reading("123AB01", .95, 4, np.full((20, 80, 3), i*20, np.uint8), .95)
            result = votes.observe(reading, i*400, 1)
        self.assertEqual(result, ("123AB01", 3))
        self.assertEqual(votes.observe(Reading(reject_reason="ambiguous_owner"), 1400, 1), (None, 0))

    def test_reject_ambiguous_low_contrast_and_glare(self):
        reader = YuNetOCR.__new__(YuNetOCR)
        reader.read_line = Mock()
        q = np.float32([[0, 0], [99, 0], [99, 29], [0, 29]])
        reader.detector = Mock(return_value=[Detection(q, .95)] * 2)
        image = np.full((30, 100, 3), 100, np.uint8)
        self.assertIsNone(reader(image).crop)
        self.assertEqual(reader.read_quad(image, q).reject_reason, "low_contrast")
        image[:, :80] = 255
        self.assertEqual(reader.read_quad(image, q).reject_reason, "highlights")
        reader.read_line.assert_not_called()
        image[:, :80] = 60
        reader.read_quad(image, q)
        reader.read_line.assert_called_once()


class IndependentVotesTests(unittest.TestCase):
    def reading(self, index=0, text="123ABC20"):
        return Reading(text, .95, 3., np.full((20, 90, 3), index * 10, np.uint8), .9)

    def test_no_format_repair_or_low_confidence_character(self):
        for invalid in ("I23ABC20", "123A8C20", "123ABC2O", "000AB01", "123AB21", "123АВС20"):
            self.assertIsNone(strict_plate(self.reading(text=invalid)))
        self.assertEqual(strict_plate(self.reading(text="123 AB-01")), "123AB01")
        weak = self.reading()
        weak.min_confidence = .6
        self.assertIsNone(strict_plate(weak))

    def test_separation_duplicate_conflict_expiry_and_tracker_change(self):
        votes = IndependentVotes()
        for ms, i in [(0, 0), (100, 1), (300, 0), (400, 2)]:
            self.assertIsNone(votes.observe(self.reading(i), ms, 1)[0])
        almost_same = self.reading(2)
        almost_same.crop += 1
        self.assertIsNone(votes.observe(almost_same, 700, 1)[0])
        self.assertEqual(votes.observe(self.reading(3), 800, 1), ("123ABC20", 3))
        self.assertEqual(votes.observe(self.reading(4, "124ABC20"), 850, 1), (None, 0))
        self.assertEqual(votes.observe(self.reading(5), 3000, 1), (None, 0))
        votes.observe(self.reading(6), 3400, 1)
        self.assertEqual(votes.observe(self.reading(7), 3800, 2), (None, 0))


@unittest.skipUnless(os.getenv("ULYTAU_MODELS") and
                     (Path(os.getenv("ULYTAU_MODELS", ""))/"plate_detector.onnx").is_file(),
                     "optional pinned YuNet weights required")
class ModelTests(unittest.TestCase):
    def test_real_detector_and_reader_load_without_network(self):
        reader = YuNetOCR(os.environ["ULYTAU_MODELS"])
        image = np.zeros((80, 160, 3), np.uint8)
        self.assertFalse(reader.detector(image))
        self.assertEqual(reader(image).raw, "")
