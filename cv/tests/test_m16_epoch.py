"""M16: эпоха воркера продолжается выше принятой API (`epoch_floor`), даже если локальное состояние потеряно."""
import tempfile
import unittest

from cv.client import worker_config
from cv.evidence.store import Store
from cv.tests.test_m14_synthetic import REMOTE


class EpochTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(tmp.name)
        self.addCleanup(self.store.db.close)

    def test_fresh_state_starts_above_floor(self):
        self.assertEqual(self.store.begin_epoch("cam", 5), 6)

    def test_local_counter_wins_when_higher(self):
        for _ in range(10):
            self.store.begin_epoch("cam")
        self.assertEqual(self.store.begin_epoch("cam", 3), 11)

    def test_floor_wins_when_higher(self):
        self.store.begin_epoch("cam")
        self.assertEqual(self.store.begin_epoch("cam", 40), 41)

    def test_without_floor_behaviour_is_unchanged(self):
        self.assertEqual([self.store.begin_epoch("cam") for _ in range(3)], [1, 2, 3])

    def test_worker_config_carries_floor(self):
        remote = {**REMOTE, "camera": {**REMOTE["camera"], "epoch_floor": 9}}
        self.assertEqual(worker_config(remote, "cam-y-01", dict(source_kind="file"))["epoch_floor"], 9)
        self.assertEqual(worker_config(REMOTE, "cam-y-01", dict(source_kind="file"))["epoch_floor"], 0)


if __name__ == "__main__":
    unittest.main()
