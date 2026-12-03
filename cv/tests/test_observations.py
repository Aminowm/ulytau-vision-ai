import hashlib
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np

from cv.events import Sample, ZoneVisit
from cv.evidence.store import Store
from cv.ingest.video import Frame
from cv.plate.kz_format import Votes, normalize
from cv.track.registry import Registry, Seen
from domain.geometry import polygon


class PlateTests(unittest.TestCase):
    def test_format_by_position(self):
        for raw, result in (("123 АВС 20", "123ABC20"), ("I23 A8 2O", "123AB20"),
                            ("123ABC00", None), ("123ABC21", None), ("?23ABC20", None),
                            ("000ABC20", None), ("123ABC", None)):
            self.assertEqual(normalize(raw), result)

    def test_conflict_is_unreadable(self):
        votes = Votes(window=4)
        votes.add("123ABC20", .95, 4)
        self.assertIsNone(votes.result())
        votes.add("123ABC20", .95, 4)
        self.assertEqual(votes.result(), "123ABC20")
        votes.add("234ABC20", .95, 8)
        self.assertIsNone(votes.result())


class TrackTests(unittest.TestCase):
    def test_unique_and_ambiguous_rebind(self):
        def sample(i, x, at, plate=None):
            return Seen(i, (x, 0, x+.2, .3), plate, at)
        registry = Registry()
        first, _ = registry.match([sample(11, .1, 0), sample(12, .12, 0)], 0)
        ids, _ = registry.match([sample(13, .11, 100)], 100)
        self.assertNotIn(ids[0], first)
        registry = Registry()
        ids, _ = registry.match([sample(1, .1, 0, "123ABC20")], 0)
        registry.match([], 100)
        same, _ = registry.match([sample(2, .1, 200)], 200)
        self.assertEqual(same, ids)
        weak, _ = registry.match([sample(2, .1, 300, "321ABC20")], 300)
        self.assertEqual(weak, same)
        other, _ = registry.match([sample(2, .1, 400, "321ABC20")], 400)
        self.assertNotEqual(other, same)
        _, expired = registry.match([], 3000)
        self.assertEqual(expired, set(ids + other))


class ZoneRecordTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(tmp.name)
        self.addCleanup(self.store.db.close)
        self.zone = dict(id="zone", version=3)
        self.shape = polygon(((.2, .2), (.8, .2), (.8, .8), (.2, .8)))
        self.config = dict(source_kind="file", settings_version=4, module="yellow")
        self.start = datetime(2020, 1, 1, tzinfo=timezone.utc)

    def state(self):
        return ZoneVisit("test", 1, self.config, self.zone, self.shape, 5, self.store)

    def sample(self, at, inside=True):
        x = .5 if inside else .1
        frame = Frame(at, self.start+timedelta(milliseconds=at),
                      np.full((40, 40, 3), at % 255, dtype=np.uint8))
        reading = SimpleNamespace(raw="", confidence=0., sharpness=0., crop=None)
        return Sample(frame, 8, (x-.04, .3, x+.04, .6), reading, None, 0)

    def records(self, kind):
        return [json.loads(r[0]) for r in self.store.db.execute(
            "SELECT body FROM records WHERE type=? ORDER BY rowid", (kind,))]

    def test_votes_belong_to_individual_visit(self):
        state = self.state()
        for at, inside, raw in ((0, False, "123ABC20"), (100, True, "123ABC20"),
                                 (200, True, "123ABC20"), (300, False, ""), (400, False, ""),
                                 (500, True, ""), (600, True, "")):
            sample = self.sample(at, inside)
            sample.plate = "123ABC20"  # Established track vote from before this visit.
            sample.reading.raw = raw
            sample.reading.confidence, sample.reading.sharpness = .99, 3.
            state.observe(sample)
        self.assertEqual(self.records("plate.updated")[0]["plate"]["text"], "123ABC20")
        self.assertEqual(self.records("visit.entered")[-1]["plate"]["status"], "unreadable")

    def test_exact_exit_uses_first_outside_frame(self):
        state = self.state()
        for at, inside in ((0, True), (100, True), (120001, True),
                           (179999, True), (180001, False), (180201, False)):
            state.observe(self.sample(at, inside))
        self.assertEqual(self.records("yellow.resolved")[0]["media_time_ms"], 180001)
        self.assertEqual(self.records("yellow.fixed"), [])

    def test_fixed_evidence_hashes_and_idempotence(self):
        state = self.state()
        for at in (0, 200, 120001, 180001, 180201):
            state.observe(self.sample(at))
        event, = self.records("yellow.fixed")
        self.assertTrue(event["payload"]["evidence_incomplete"])
        self.assertEqual(len({e["captured_at"] for e in event["evidence"]}), 2)
        for evidence in event["evidence"]:
            path = self.store.root / evidence["path"]
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), evidence["sha256"])
            self.assertIsNotNone(cv2.imread(str(path)))
            self.assertEqual(path.stat().st_mode & 0o077, 0)
        self.store.record(event)
        self.assertEqual(len(self.records("yellow.fixed")), 1)
        with self.assertRaises(ValueError):
            self.store.record({**event, "payload": {}})

    def test_parking_uses_first_outside_and_preserves_entry(self):
        self.config.update(module="parking", free_ms=500)
        state = self.state()
        for at, inside in ((0, False), (100, True), (200, True), (601, True),
                           (800, False), (900, False)):
            state.observe(self.sample(at, inside))
        event, = self.records("parking.session_closed")
        self.assertEqual(event["payload"]["paid_ms"], 200)
        self.assertEqual(event["payload"]["amount_kzt"], 100)
        self.assertEqual(event["media_time_ms"], 800)
        self.assertEqual(len(event["evidence"]), 2)

    def test_restart_preserves_one_visit_without_billing_the_gap(self):
        self.config.update(module="parking", source_kind="live")
        state = self.state()
        for at, inside in ((0, False), (200, True), (400, True)):
            state.observe(self.sample(at, inside))
        prior, = self.store.parked("test", 1)
        self.store.recover("test")
        resumed = ZoneVisit("test", 2, self.config, self.zone, self.shape, 99, self.store)
        resumed.restored = prior
        self.start += timedelta(seconds=1)
        for at, inside in ((0, True), (100, True), (300, False), (400, False)):
            resumed.observe(self.sample(at, inside))
        self.assertEqual(len(self.records("visit.entered")), 1)
        left, = self.records("visit.left")
        self.assertEqual(left["visit_id"], prior["visit"])
        self.assertEqual(left["payload"]["duration_ms"], 1100)
        self.assertEqual(self.store.parked("test", 2), [])
        self.assertFalse(self.records("parking.session_closed"))

    def test_unknown_start_disappearance_and_crash(self):
        self.config["module"] = "parking"
        state = self.state()
        for at in (0, 200):
            state.observe(self.sample(at))
        self.assertEqual(self.records("visit.uncertain")[0]["payload"]["reason"], "unknown_entry")
        state.interrupt("identity_lost", self.sample(500).frame)
        for at in (5000, 5200):
            state.observe(self.sample(at, False))
        self.assertFalse(self.records("parking.session_closed"))
        state.observe(self.sample(6000))
        state.observe(self.sample(6200))
        self.store.recover("test")
        self.store.recover("test")
        gaps = [e for e in self.records("visit.uncertain") if e["payload"]["reason"] == "stream_gap"]
        self.assertEqual(len(gaps), 1)
        self.assertEqual(self.records("visit.left")[0]["media_time_ms"], 5000)
