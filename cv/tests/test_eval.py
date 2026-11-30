import json
import sqlite3
import unittest

from cv.eval.plates import evaluate


class EvaluationTests(unittest.TestCase):
    def test_missed_and_unreadable_stay_in_denominator(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE records(visit TEXT, body TEXT)")
        db.execute("INSERT INTO records VALUES (?,?)", ("seen", json.dumps({
            "plate": {"status": "read", "text": "123ABC20"}})))
        refs = [dict(reference_id="r1", visit_id="seen", plate="123ABC20"),
                dict(reference_id="r2", visit_id=None, plate="321AB20"),
                dict(reference_id="r3", visit_id=None, plate=None)]
        counts = evaluate(db, refs)
        self.assertEqual((counts["visits"], counts["readable"], counts["exact_on_readable"]), (3, 2, 1))
        with self.assertRaises(ValueError):
            evaluate(db, refs + [dict(reference_id="r4", visit_id="seen", plate=None)])


class AnprMetricTests(unittest.TestCase):
    def test_edit_distance_and_missing_prediction(self):
        from cv.eval.plates import edits, metrics
        self.assertEqual(edits("123ABC20", "12BAC20X"), 3)
        self.assertEqual(edits("123ABC20", ""), 8)
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE records(visit TEXT, body TEXT)")
        c = evaluate(db, [dict(reference_id="miss", visit_id=None, plate="123ABC20")])
        self.assertEqual(metrics(c)["character_accuracy"], 0)
        self.assertEqual(metrics(c)["no_output_readable"], 1)
        self.assertIsNone(metrics(evaluate(db, []))["exact_readable"])

    def test_duplicate_detection_negative_frame_and_missed_plate(self):
        from cv.eval.plate_boxes import score
        b = [0, 0, 1, 1]
        pred = {"box": b, "score": .8}
        refs = [{"frame_id": "a", "plates": [b]}, {"frame_id": "b", "plates": []},
                {"frame_id": "c", "plates": [b]}]
        preds = [{"frame_id": "a", "plates": [pred, pred]}, {"frame_id": "b", "plates": [pred]},
                 {"frame_id": "c", "plates": []}]
        result = score(refs, preds, .7)
        self.assertEqual((result["tp"], result["fp"], result["fn"]), (1, 2, 1))
        with self.assertRaises(ValueError):
            score(refs, preds[:-1], .7)
        with self.assertRaises(ValueError):
            score(refs, preds[:-1] + [{"frame_id": "c", "plates": {}}], .7)
