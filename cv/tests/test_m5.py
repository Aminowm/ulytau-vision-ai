import unittest
from unittest.mock import Mock

import cv2
import numpy as np

from cv.plate.ocr import PlateOCR, Reading, rectify
from cv.plate.yunet import Detection, YuNetOCR, plate_crop
from cv.track.registry import Registry, Seen


class CropTests(unittest.TestCase):
    def setUp(self):
        self.image = np.zeros((100, 200, 3), np.uint8)
        self.boxes = [[40, 20, 140, 80]]
        self.quad = np.float32([[-5, 20], [55, 17], [55, 38], [-5, 40]])
        self.reader = YuNetOCR.__new__(YuNetOCR)
        self.reader.read_line = Mock(return_value=Reading())
        self.image[:, ::2] = 230

    def test_retry_preserves_tight_origin_and_uses_measured_pixels(self):
        # The expanded left edge is at x=5 (40 - 5 - half the 60px span).
        redetected = self.quad + np.float32([35, 0])
        self.reader.detector = Mock(side_effect=[[Detection(self.quad, .91)], [Detection(redetected, .89)]])
        result = self.reader.read_vehicle(self.image, self.boxes, 0)
        self.assertTrue(result.crop_retried)
        np.testing.assert_allclose(result.quad, self.quad)
        self.assertEqual(result.detections[0].score, .89)
        expected, _ = plate_crop(self.image, self.quad + [40, 20])
        np.testing.assert_array_equal(self.reader.read_line.call_args.args[0], expected)

    def test_frame_edge_and_untracked_neighbor_never_reach_reader(self):
        self.reader.detector = Mock(return_value=[Detection(self.quad, .95)])
        for boxes, reason in (([[0, 20, 100, 80]], "outside_crop"),
                              (self.boxes + [[58, 40, 108, 67]], "ambiguous_owner")):
            with self.subTest(reason=reason):
                self.assertEqual(self.reader.read_vehicle(self.image, boxes, 0).reject_reason, reason)
        self.assertEqual(self.reader.detector.call_count, 2)
        self.reader.read_line.assert_not_called()

    def test_retry_vetoes_substitution_and_multiple_candidates(self):
        other = Detection(self.quad + [80, 0], .99)
        for found, reason in (([], "retry_no_plate"), ([other], "ambiguous_owner"), ([other, other], "multiple_plates")):
            self.reader.detector = Mock(side_effect=[[Detection(self.quad, .9)], found])
            result = self.reader.read_vehicle(self.image, self.boxes, 0)
            self.assertEqual(result.reject_reason, reason)
            self.assertFalse(result.raw)
        self.reader.read_line.assert_not_called()

    def test_baseline_text_margin_uses_original_pixels_or_abstains(self):
        reader = PlateOCR.__new__(PlateOCR)
        reader.regions = Mock(return_value=[self.quad])
        reader.read_line = Mock(return_value=Reading())
        reader.read_vehicle(self.image, self.boxes, 0)
        np.testing.assert_array_equal(reader.read_line.call_args.args[0],
                                      rectify(self.image, self.quad + np.float32([40, 20])))
        reader.read_line.reset_mock()
        for boxes in ([[0, 20, 100, 80]], self.boxes + [[58, 40, 108, 67]]):
            self.assertFalse(reader.read_vehicle(self.image, boxes, 0).raw)
        reader.read_line.assert_not_called()

    def test_baseline_internal_plate_shared_by_two_vehicles_is_rejected(self):
        # The plate is fully inside the first vehicle crop, but its centre is
        # also inside a second detected car (including an untracked detection).
        reader = PlateOCR.__new__(PlateOCR)
        reader.regions = Mock(return_value=[np.float32([[20, 25], [60, 25], [60, 40], [20, 40]])])
        reader.read_line = Mock(return_value=Reading('123ABC20', .99, 10))
        result = reader.read_vehicle(self.image, self.boxes + [[58, 40, 108, 67]], 0)
        self.assertFalse(result.raw)
        reader.read_line.assert_not_called()

    def test_baseline_internal_plate_with_unique_owner_is_kept(self):
        reader = PlateOCR.__new__(PlateOCR)
        reader.regions = Mock(return_value=[np.float32([[20, 25], [60, 25], [60, 40], [20, 40]])])
        reader.read_line = Mock(return_value=Reading('123ABC20', .99, 10))
        result = reader.read_vehicle(self.image, self.boxes + [[150, 20, 195, 80]], 0)
        self.assertEqual(result.raw, '123ABC20')
        reader.read_line.assert_called_once()

    def test_tilted_plate_keeps_all_four_corners_under_cyclic_reordering(self):
        q = np.float32([[65, 10], [195, 37], [163, 65], [10, 44]])
        image = self.image.copy()
        for i, point in enumerate(q):
            cv2.circle(image, tuple(point.astype(int)), 3, (20+i*50,)*3, -1)
        for contour in (q, np.roll(q, 1, axis=0), q[::-1]):
            crop, reason = plate_crop(image, contour)
            self.assertIsNone(reason)
            self.assertEqual(crop[[0,0,-1,-1],[0,-1,-1,0],0].tolist(), [20,70,120,170])


class IdentityTests(unittest.TestCase):
    def test_loss_at_grace_boundary_and_ambiguous_reappearance(self):
        def seen(track, x, ms):
            return Seen(track, (x, 0., x+.4, .4), None, ms)
        registry = Registry(grace_ms=1000)
        (first,), _ = registry.match([seen(1, 0., 0)], 0)
        registry.match([], 400)
        ids, _ = registry.match([seen(4, .01, 1000)], 1000)
        self.assertEqual(ids, [first])
        registry.match([], 1400)
        ids, _ = registry.match([seen(4, .01, 1800), seen(5, .02, 1800)], 1800)
        self.assertNotIn(first, ids)
        registry.match([], 2200)
        ids, expired = registry.match([seen(4, .01, 2801)], 2801)
        self.assertTrue(expired)
        self.assertNotIn(ids[0], expired)
