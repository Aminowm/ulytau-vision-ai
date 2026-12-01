"""M14: worker --synthetic marks every envelope; ordinary runs stay unmarked (wire format unchanged)."""
import json
import unittest

from cv.client import worker_config
from cv.tests import test_m11_grace as m11

REMOTE = dict(schema="ulytau.config.v1", camera=dict(id="cam-y-01", module="yellow", is_active=True),
              settings=dict(version=2, threshold_s=120, fix_window_s=60),
              zones=[dict(zone_id="z1", version=1, polygon=[[0, 0], [1, 0], [1, 1]])])


class SyntheticMarkTests(unittest.TestCase):
    setUp, frame, see = m11.GraceTests.setUp, m11.GraceTests.frame, m11.GraceTests.see  # same harness as M11, without its cases

    def run_visit(self):
        for at in (0, 200, m11.DETECT):
            self.see(at)
        return [json.loads(r[0]) for r in self.store.db.execute("SELECT body FROM records ORDER BY rowid")]

    def test_ordinary_run_has_no_synthetic_field(self):
        self.assertTrue(all("synthetic" not in r for r in self.run_visit()))

    def test_declared_synthetic_run_marks_every_envelope(self):
        self.config["synthetic"] = True
        records = self.run_visit()
        self.assertTrue(records and all(r["synthetic"] is True for r in records))

    def test_worker_config_carries_the_flag(self):
        self.assertTrue(worker_config(REMOTE, "cam-y-01", dict(source_kind="file", synthetic=True))["synthetic"])
        self.assertNotIn("synthetic", worker_config(REMOTE, "cam-y-01", dict(source_kind="file")))


if __name__ == "__main__":
    unittest.main()
