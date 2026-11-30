"""M11: краткий пропуск идентичности не закрывает визит Yellow Line Guard раньше grace_ms.

Наблюдения заданы вручную (не результаты ИИ). Пороги ТЗ: N = 120 с, время на устранение 60 с.
"""
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import numpy as np

from cv.events import Sample, ZoneVisit
from cv.evidence.store import Store
from cv.ingest.video import Frame
from cv.track.registry import Registry, Seen
from cv.worker import CameraWorker
from domain.geometry import polygon

DETECT, DEADLINE = 120_001, 180_001  # кадр обнаружения и срок фиксации (detected + 60 000)


class GraceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(tmp.name)
        self.addCleanup(self.store.db.close)
        self.config = dict(source_kind="file", settings_version=4, module="yellow")
        self.shape = polygon(((.2, .2), (.8, .2), (.8, .8), (.2, .8)))
        self.start = datetime(2020, 1, 1, tzinfo=timezone.utc)
        self.state = ZoneVisit("test", 1, self.config, dict(id="zone", version=3), self.shape, 5, self.store)
        self.worker = SimpleNamespace(visits={(5, "zone"): self.state}, store=self.store)

    def frame(self, at):
        return Frame(at, self.start + timedelta(milliseconds=at), np.full((40, 40, 3), at % 255, dtype=np.uint8))

    def see(self, at, inside=True):
        x = .5 if inside else .1
        reading = SimpleNamespace(raw="", confidence=0., sharpness=0., crop=None)
        self.state.observe(Sample(self.frame(at), 8, (x - .04, .3, x + .04, .6), reading, None, 0))

    def gap(self, at, expired=False):
        CameraWorker.presence(self.worker, set(), {5} if expired else set(), self.frame(at))

    def records(self, kind):
        return [json.loads(r[0]) for r in self.store.db.execute(
            "SELECT body FROM records WHERE type=? ORDER BY rowid", (kind,))]

    def detected(self):
        for at in (0, 200, DETECT):
            self.see(at)
        self.assertEqual(len(self.records("yellow.detected")), 1)

    def test_brief_gap_then_confirmed_exit_before_deadline_is_resolved(self):
        self.detected()
        self.see(152_000)
        self.gap(152_200)                       # трек отсутствует один кадр
        self.see(152_400)                       # та же идентичность в пределах grace_ms
        self.see(170_000, False), self.see(170_200, False)
        self.assertEqual(self.records("yellow.resolved")[0]["media_time_ms"], 170_000)
        self.assertEqual(self.records("visit.uncertain"), [])
        self.assertEqual(self.records("yellow.fixed"), [])

    def test_brief_gap_then_presence_at_deadline_is_fixed(self):
        self.detected()
        self.gap(179_800)
        self.see(DEADLINE)
        self.assertEqual(self.records("yellow.fixed")[0]["media_time_ms"], DEADLINE)
        self.assertEqual(self.records("visit.uncertain"), [])

    def test_grace_expiry_is_final_identity_lost_without_fine(self):
        self.detected()
        self.see(150_000)
        self.gap(150_200)
        self.gap(151_800, expired=True)         # grace_ms истёк
        lost, = self.records("visit.uncertain")
        self.assertEqual(lost["payload"]["reason"], "identity_lost")
        self.assertEqual(lost["media_time_ms"], 150_000)  # последний реальный кадр присутствия
        self.assertNotIn((5, "zone"), self.worker.visits)
        self.assertEqual(self.records("yellow.resolved") + self.records("yellow.fixed"), [])

    def test_gap_across_deadline_then_seen_outside_is_uncertain(self):
        self.detected()
        self.see(179_000)
        self.gap(179_200)
        self.see(181_000, False), self.see(181_200, False)   # ушёл, но когда — до или после срока, неизвестно
        self.assertEqual(self.records("yellow.resolved") + self.records("yellow.fixed"), [])
        self.assertEqual(len(self.records("visit.uncertain")), 1)

    def test_gap_across_deadline_then_seen_inside_fixes_on_observed_frame(self):
        self.detected()
        self.gap(179_800)
        self.see(181_000)                        # присутствие наблюдается после срока
        self.assertEqual(self.records("yellow.fixed")[0]["media_time_ms"], 181_000)

    def test_stream_loss_during_gap_is_final(self):
        self.detected()
        self.see(150_000)
        self.gap(150_200)
        self.state.interrupt("stream_gap", self.frame(150_400))
        lost, = self.records("visit.uncertain")
        self.assertEqual(lost["payload"]["reason"], "stream_gap")
        self.see(150_600), self.see(171_000, False), self.see(171_200, False)
        self.assertEqual(self.records("yellow.resolved") + self.records("yellow.fixed"), [])

    def test_parking_keeps_immediate_review_on_gap(self):
        self.config.update(module="parking", free_ms=500)
        self.state = ZoneVisit("test", 1, self.config, dict(id="zone", version=3), self.shape, 5, self.store)
        self.worker.visits = {(5, "zone"): self.state}
        self.see(0, False), self.see(100), self.see(200)
        self.gap(400)
        self.assertEqual(self.records("visit.uncertain")[0]["payload"]["reason"], "identity_lost")


class IdentityTests(unittest.TestCase):
    """Одинаковый номер трека ByteTrack после пропуска не доказывает идентичность."""

    def test_same_tracker_far_away_is_a_new_identity(self):
        r = Registry(grace_ms=1500)
        (a,), _ = r.match([Seen(1, (.40, .40, .50, .60), None, 0)], 0)
        r.match([], 200)
        (b,), _ = r.match([Seen(1, (.70, .40, .80, .60), None, 400)], 400)
        self.assertNotEqual(a, b)

    def test_ambiguous_candidates_do_not_restore_identity(self):
        r = Registry(grace_ms=1500)
        (a,), _ = r.match([Seen(1, (.40, .40, .50, .60), None, 0)], 0)
        r.match([], 200)
        ids, _ = r.match([Seen(1, (.40, .40, .50, .60), None, 400), Seen(2, (.41, .40, .51, .60), None, 400)], 400)
        self.assertNotIn(a, ids)

    def test_unique_overlap_within_grace_restores_identity(self):
        r = Registry(grace_ms=1500)
        (a,), _ = r.match([Seen(1, (.40, .40, .50, .60), None, 0)], 0)
        r.match([], 200)
        (b,), _ = r.match([Seen(1, (.40, .40, .50, .60), None, 400)], 400)
        self.assertEqual(a, b)

    def test_restoration_after_grace_is_not_allowed(self):
        r = Registry(grace_ms=1500)
        (a,), _ = r.match([Seen(1, (.40, .40, .50, .60), None, 0)], 0)
        _, expired = r.match([], 1600)
        self.assertIn(a, expired)
        (b,), _ = r.match([Seen(1, (.40, .40, .50, .60), None, 1800)], 1800)
        self.assertNotEqual(a, b)


if __name__ == "__main__":
    unittest.main()
