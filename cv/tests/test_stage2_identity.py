"""Adversarial identity/OCR observations, not measured tracking accuracy."""
from types import SimpleNamespace
from cv.track.registry import Registry, Seen
from cv.plate.kz_format import Votes

BOX = (.2, .2, .4, .5)
def seen(t, ms, plate=None, box=BOX):
    return Seen(t, box, plate, ms)
def reading(text):
    return SimpleNamespace(raw=text, confidence=.99, sharpness=10)


def test_conflict_followed_by_unreadable_cannot_resurrect_old_plate():
    v = Votes()
    for _ in range(10): v.observe(reading('123ABC20'))
    assert v.observe(reading('456ABC20')) == (None, 0)
    assert v.observe(reading('')) == (None, 0)
    assert v.observe(reading('123ABC20')) == (None, 0)
    assert v.observe(reading('123ABC20'))[0] == '123ABC20'


def test_repeated_new_ocr_splits_identity_without_inheriting_old_plate():
    r = Registry()
    original, _ = r.match([seen(1, 0, '123ABC20')], 0)
    same, _ = r.match([seen(1, 200, '456ABC20')], 200)
    new, _ = r.match([seen(1, 400, '456ABC20')], 400)
    assert same == original and new != original
    assert r.active[new[0]].plate == '456ABC20'


def test_conflict_before_gap_is_not_reused_after_reappearance():
    r = Registry()
    original, _ = r.match([seen(1, 0, '123ABC20')], 0)
    r.match([seen(1, 200, '456ABC20')], 200)
    r.match([], 400)
    returned, _ = r.match([seen(1, 600, '123ABC20')], 600)
    weak, _ = r.match([seen(1, 800, '456ABC20')], 800)
    assert original == returned == weak


def test_overlapping_cars_cannot_use_same_tracker_shortcut():
    r = Registry()
    old, _ = r.match([seen(1, 0)], 0)
    ids, _ = r.match([seen(1, 200), seen(2, 200)], 200)
    assert old[0] not in ids and len(set(ids)) == 2


def test_expired_identity_never_returns_with_old_plate():
    r = Registry()
    old, _ = r.match([seen(1, 0, '123ABC20')], 0)
    new, expired = r.match([seen(1, 2000)], 2000)
    assert old[0] in expired and new != old
    assert r.active[new[0]].plate is None


def test_live_startup_budget_is_separate_from_steady_state_gap():
    from time import sleep
    from datetime import datetime, timezone
    import numpy as np
    from cv.ingest.video import Frame, live_frames
    def opening():
        sleep(.08)
        yield Frame(0, datetime.now(timezone.utc), np.zeros((2,2,3), np.uint8))
    assert len(list(live_frames(opening(), 20, startup_timeout_ms=300))) == 1
