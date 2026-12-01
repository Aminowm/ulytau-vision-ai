"""M16: visit list for ANPR linking never exposes OCR text."""
import io, json, sqlite3, unittest
from cv.eval.visits import visits


class VisitListTests(unittest.TestCase):
    def test_lists_span_without_plate_text(self):
        db = sqlite3.connect(":memory:")
        db.execute("CREATE TABLE records(id TEXT, camera TEXT, epoch INT, visit TEXT, type TEXT, body TEXT)")
        for i, (kind, ms) in enumerate((("visit.entered", 100), ("parking.session_closed", 900))):
            body = {"media_time_ms": ms, "track": {"bbox": [0.1, 0.2, 0.3, 0.4]},
                    "plate": {"status": "read", "text": "123ABC02"}}
            db.execute("INSERT INTO records VALUES (?,?,?,?,?,?)", (str(i), "c", 1, "V1", kind, json.dumps(body)))
        rows = visits(db)
        self.assertEqual([(r["visit_id"], r["first_ms"], r["last_ms"]) for r in rows], [("V1", 100, 900)])
        self.assertNotIn("123ABC02", json.dumps(rows))


if __name__ == "__main__":
    unittest.main()
