"""Safety regressions; generated frames are not a LIVE/ANPR quality benchmark."""
from datetime import datetime, timezone
from fractions import Fraction
from unittest.mock import patch
from types import SimpleNamespace
import tempfile

import numpy as np
import pytest

from cv.ingest.video import Discontinuity, Frame, decode, live_frames
from cv.evidence.store import Store
from cv.track.registry import Registry, Seen


def test_recycled_tracker_cannot_transfer_identity():
    r = Registry()
    a, _ = r.match([Seen(1, (0, 0, .2, .2), '123ABC20', 0)], 0)
    b, _ = r.match([Seen(1, (.7, .7, .9, .9), None, 200)], 200)
    assert a != b
    assert r.active[b[0]].plate is None


def test_duplicate_tracker_does_not_assign_one_identity_twice():
    r = Registry()
    r.match([Seen(1, (0, 0, .2, .2), None, 0)], 0)
    ids, _ = r.match([Seen(1, (0, 0, .2, .2), None, 200)] * 2, 200)
    assert len(set(ids)) == 2


def test_old_queued_frame_is_not_processed():
    f = Frame(0, datetime.now(timezone.utc), np.zeros((8, 8, 3), np.uint8),
              received_monotonic_ms=0, clock_basis='receiver_monotonic')
    with pytest.raises(Discontinuity):
        next(live_frames(iter([f]), 100))


class Container:
    def __init__(self, pts):
        self.pts = pts
    def __enter__(self):
        return self
    def __exit__(self, *args):
        pass
    def decode(self, **kwargs):
        for p in self.pts:
            yield SimpleNamespace(pts=p, time_base=Fraction(1, 1000),
                to_ndarray=lambda **kw: np.zeros((8, 8, 3), np.uint8))


def test_frozen_pts_never_advance_evidence_time():
    with patch('cv.ingest.video.av.open', return_value=Container([0, 0])):
        stream = decode('rtsp://test', None, True, 100, 2000)
        with pytest.raises(Discontinuity, match='pts_jump'):
            next(stream)


def test_startup_buffer_does_not_become_evidence():
    pts = list(range(0, 5400, 100))
    arrivals = [10000+p//100 if p <= 5000 else 10050+p-5000 for p in pts]
    with patch('cv.ingest.video.av.open', return_value=Container(pts)), patch(
            'cv.ingest.video.monotonic_ns', side_effect=[t*1000000 for t in arrivals]):
        stream = decode('rtsp://test', None, True, 200, 2000)
        first = next(stream)
        assert first.source_pts_ms == 5200
        assert first.ms == 0 and first.received_monotonic_ms == 10250
        assert first.clock_basis == 'receiver_monotonic'
        stream.close()


@pytest.mark.parametrize('pts', [[100, 0], [0, 2001]])
def test_startup_does_not_hide_pts_discontinuity(pts):
    with patch('cv.ingest.video.av.open', return_value=Container(pts)):
        with pytest.raises(Discontinuity, match='pts_jump'):
            next(decode('rtsp://test', None, True, 100, 2000))


def test_pts_and_clock_provenance_preserved_locally():
    with tempfile.TemporaryDirectory() as d:
        store = Store(d)
        f = Frame(0, datetime.now(timezone.utc), np.zeros((8, 8, 3), np.uint8),
                  source_pts_ms=1234, clock_basis='receiver_monotonic', received_monotonic_ms=4567)
        store.frame(f)
        assert store.db.execute('SELECT source_pts_ms, clock_basis, received_monotonic_ms FROM frame_timing').fetchone() == (1234, 'receiver_monotonic', 4567)
        store.db.close()


def test_advancing_pts_with_identical_pixels_is_not_proof_of_freshness():
    pts = list(range(0, 12001, 1000))
    with patch('cv.ingest.video.av.open', return_value=Container(pts)), patch(
            'cv.ingest.video.monotonic_ns', side_effect=[(50000+p)*1000000 for p in pts]):
        stream = decode('rtsp://test', None, True, 100, 2000)
        for _ in range(11):
            next(stream)
        with pytest.raises(Discontinuity, match='stream_gap'):
            next(stream)  # reject repeated pixels before reaching EOF


def test_conflicting_ocr_immediately_withdraws_historical_certainty():
    from cv.plate.kz_format import Votes
    votes = Votes()
    reading = SimpleNamespace(raw='123ABC20', confidence=.99, sharpness=10)
    for _ in range(10):
        result, _ = votes.observe(reading)
    assert result == '123ABC20'
    assert votes.observe(SimpleNamespace(raw='456ABC20', confidence=.99, sharpness=10)) == (None, 0)


def test_weak_conflict_does_not_fragment_identity_or_rewrite_raw_observation():
    r = Registry()
    box = (.1,.1,.3,.4)
    first, _ = r.match([Seen(1, box, '123ABC20', 0)], 0)
    weak = Seen(1, box, '456ABC20', 200)
    same, _ = r.match([weak], 200)
    assert same == first and weak.plate == '456ABC20'
    assert r.active[first[0]].plate == '123ABC20'
    unreadable = Seen(1, box, None, 400)
    same, _ = r.match([unreadable], 400)
    assert same == first and unreadable.plate is None
