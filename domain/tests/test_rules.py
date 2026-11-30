import unittest
from dataclasses import FrozenInstanceError

from domain.geometry import Membership, foot, line_band, polygon, validate_disjoint
from domain.parking_sessions import ParkingSession
from domain.stillness import Stillness
from domain.tariff import Tariff, tariff
from domain.yellow_fsm import YellowVisit, YellowSettings


class TariffTests(unittest.TestCase):
    def test_pdf_oracle(self):
        for minutes, paid, amount in ((15, 0, 0), (16, 1, 100), (75, 60, 100),
                                      (76, 61, 200), (135, 120, 200), (185, 170, 300)):
            with self.subTest(minutes=minutes):
                charge = tariff(minutes * 60_000)
                self.assertEqual((charge.paid_ms, charge.amount_kzt), (paid * 60_000, amount))

    def test_millisecond_boundaries(self):
        for duration, amount in ((0, 0), (899999, 0), (900001, 100), (4500001, 200)):
            self.assertEqual(tariff(duration).amount_kzt, amount)

    def test_invalid_inputs(self):
        for args in ((-1,), (1, -1), (1, 1, -1), (0.5,), (True,)):
            with self.assertRaises(ValueError):
                tariff(*args)

    def test_version_and_scale(self):
        rates = Tariff(version=4)
        session = ParkingSession(300, rates, time_scale=10)
        with self.assertRaises(FrozenInstanceError):
            rates.rate_kzt = 200
        replacement = Tariff(0, 700, 5)
        self.assertEqual(ParkingSession(0, replacement).close(1).charge.amount_kzt, 700)
        result = session.close(90301)
        self.assertEqual((result.real_duration_ms, result.charge.duration_ms,
                          result.charge.amount_kzt, result.tariff.version), (90001, 900010, 100, 4))
        with self.assertRaises(ValueError):
            session.close(90301)

    def test_unknown_and_gap(self):
        for reason in ("unknown_entry", "identity_lost", "stream_gap", "pts_jump"):
            session = ParkingSession(5, known_entry=reason != "unknown_entry")
            if reason != "unknown_entry":
                session.interrupt(reason)
            with self.assertRaises(ValueError):
                session.close(4)
            result = session.close(5000001)
            self.assertIsNone(result.charge)
            self.assertEqual(result.review_reason, reason)


class YellowTests(unittest.TestCase):
    def detected(self):
        visit = YellowVisit(0)
        for at in (0, 119000, 120000):
            self.assertIsNone(visit.inside(at, 0))
        self.assertEqual(visit.inside(121000, 0), "yellow.detected")
        return visit

    def test_departure_before_and_exactly_at_deadline(self):
        for delay in (59000, 60000):
            visit = self.detected()
            self.assertEqual(visit.leave(121000 + delay), "yellow.resolved")
            with self.assertRaises(ValueError):
                visit.inside(200000, 0)

    def test_present_at_deadline_once(self):
        visit = self.detected()
        self.assertIsNone(visit.inside(180999, 121001))
        self.assertEqual(visit.inside(181000, 121001), "yellow.fixed")
        self.assertIsNone(visit.inside(181001, 121001))
        self.assertIsNone(visit.leave(182000))

    def test_missing_deadline_evidence(self):
        self.assertEqual(self.detected().leave(181001), "visit.uncertain")
        visit = self.detected()
        visit.interrupt()
        with self.assertRaises(ValueError):
            visit.inside(190000, 0)

    def test_movement_and_new_stop(self):
        visit = YellowVisit(0, YellowSettings(120, 60))
        self.assertIsNone(visit.inside(119, 0))
        self.assertIsNone(visit.inside(121, 121))
        self.assertIsNone(visit.inside(241, 121))
        self.assertEqual(visit.inside(242, 121), "yellow.detected")

    def test_abrupt_motion_on_first_frame_after_threshold(self):
        motion = Stillness()
        visit = YellowVisit(0)
        for at in (0, 119900, 120000):
            visit.inside(at, motion.update(at, (.4, .5), .2))
        self.assertIsNone(visit.inside(120001, motion.update(120001, (.6, .5), .2)))

    def test_slow_drift(self):
        motion = Stillness()
        visit = YellowVisit(0, YellowSettings(120, 60))
        for t in range(300):
            self.assertIsNone(visit.inside(t, motion.update(t, (t * 0.002, 0.5), 0.2)))


class ZoneTests(unittest.TestCase):
    def test_foot_and_hysteresis(self):
        self.assertEqual(foot((.2, .2, .4, .7)), ((.2 + .4) / 2, .7))
        zone = polygon(((.2, .2), (.8, .2), (.8, .8), (.2, .8)))
        state = Membership(zone, margin=.02)
        for t, x in enumerate((0., .21, .4, .19, .4)):
            self.assertIsNone(state.update(t, (x, .5)))
        crossing = state.update(5, (.4, .5))
        self.assertEqual((crossing.kind, crossing.at), ("entered", 4))
        for t, x in ((6, .19), (7, .16), (8, .19), (9, .16)):
            self.assertIsNone(state.update(t, (x, .5)))
        crossing = state.update(10, (.16, .5))
        self.assertEqual((crossing.kind, crossing.at, crossing.last_inside), ("left", 9, 8))

    def test_band_side_overlap_and_invalid(self):
        line = ((.1, .5), (.9, .5))
        above = line_band(line, "left", .1, 16/9)
        below = line_band(((.1, .7), (.9, .7)), "right", .1)
        self.assertAlmostEqual(above.bounds[1], .4)
        validate_disjoint([above, below])
        with self.assertRaises(ValueError):
            validate_disjoint([above, above])
        with self.assertRaises(ValueError):
            polygon(((0, 0), (1, 1), (1, 0), (0, 1)))
