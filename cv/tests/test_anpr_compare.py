from collections import Counter
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from supervision import Detections

from cv.eval.annotate import annotate_frame, manifest
from cv.eval.anpr_compare import assign, compare, summary, tally, validate
from cv.plate.ocr import Reading


class AnnotationTests(unittest.TestCase):
    def test_manual_points_map_back_to_original(self):
        image = np.zeros((50, 120, 3), np.uint8)
        clicks = [[(10, 5), (100, 40)], [(3, 3), (80, 1), (80, 20), (3, 20)], []]
        with (patch("cv.eval.annotate.select_points", side_effect=clicks),
              patch("getpass.getpass", return_value=""), patch("builtins.input", side_effect=["track1", "1"])):
            refs = annotate_frame(image)
        validate(refs, 120, 50)
        self.assertEqual(refs[0]["quad"][0], [13, 8])
        self.assertIsNone(refs[0]["plate"])
        self.assertEqual(assign(refs, [[10, 5, 101, 41]]), {0: 0})
        self.assertEqual(assign(refs, []), {})
        with self.assertRaises(ValueError):
            validate(refs, 20, 20)

    def test_missed_and_false_read_stay_visible(self):
        c = Counter()
        tally(c, "123AB01", None)
        tally(c, None, "123AB01")
        result = summary(c)
        self.assertEqual(result["abstention_readable"], 1)
        self.assertEqual(result["character_accuracy"], 0)
        self.assertEqual(result["false_read_illegible"], 1)

    def test_false_vehicle_requires_exhaustive_reference(self):
        with tempfile.TemporaryDirectory() as root:
            photo, ref = Path(root)/"input.png", Path(root)/"ref.json"
            cv2.imwrite(str(photo), np.zeros((60, 120, 3), np.uint8))
            labels = manifest(photo, 400)
            labels["frames"] = [{"ms": 0, "plates": []}]
            detections = Detections(xyxy=np.float32([[10,10,50,55], [60,10,95,40]]),
                                    confidence=np.float32([.85, .18]), class_id=np.array([2,2]))
            with (patch("cv.eval.anpr_compare.VehicleDetector") as detector,
                  patch("cv.eval.anpr_compare.PlateOCR") as base, patch("cv.eval.anpr_compare.YuNetOCR") as lpd):
                detector.return_value.return_value = detections
                base.return_value.read_vehicle.return_value = Reading()
                lpd.return_value.read_vehicle.return_value = Reading()
                ref.write_text(json.dumps(labels))
                self.assertIsNone(compare(photo, Path(root), ref, None, 400)["vehicle_detection"])
                labels["frames"][0]["vehicles"] = [[10,10,50,55]]
                ref.write_text(json.dumps(labels))
                low, mid, _ = compare(photo, Path(root), ref, None, 400)["vehicle_detection"]
                self.assertEqual((low["tp"], low["fp"], mid["tp"], mid["fp"]), (1, 1, 1, 0))

    def test_identical_registry_scores_miss_and_oracle_separately(self):
        # Scorer fixture only. Model quality is never estimated from this test.
        with tempfile.TemporaryDirectory() as root:
            photo, ref = Path(root)/"fixture.png", Path(root)/"labels.json"
            self.assertTrue(cv2.imwrite(str(photo), np.zeros((40, 80, 3), np.uint8)))
            labels = manifest(photo, 400)
            labels["frames"] = [{"ms": 0, "plates": [{"vehicle": [0, 0, 80, 40],
                "quad": [[3, 3], [63, 3], [63, 25], [3, 25]], "plate": "123AB01"}]}]
            ref.write_text(json.dumps(labels))
            with (patch("cv.eval.anpr_compare.VehicleDetector") as vehicles,
                  patch("cv.eval.anpr_compare.PlateOCR"), patch("cv.eval.anpr_compare.YuNetOCR") as reader):
                vehicles.return_value.return_value = Detections.empty()
                reader.return_value.read_quad.return_value = Reading("123AB01", .95, 4, None, .9)
                result = compare(photo, Path(root), ref, None, 400)
                self.assertEqual(result["plate_detection"]["fn"], 1)
                self.assertEqual(result["frame_ocr"]["oracle"]["exact_rate"], 1)
                self.assertEqual(result["frame_ocr"]["yunet"]["abstention_readable"], 1)
                labels["frames"] = []
                ref.write_text(json.dumps(labels))
                with self.assertRaisesRegex(ValueError, "registry"):
                    compare(photo, Path(root), ref, None, 400)
