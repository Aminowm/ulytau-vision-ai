"""Synthetic timing regressions for startup buffering and accumulated delay."""
import pytest
from cv.ingest.video import LivePacing, Discontinuity


def test_startup_probe_backlog_is_dropped_not_published_or_rejected():
    clock = LivePacing(200,2000)
    # 5 seconds of valid PTS drained in 50ms after av.open probes the stream.
    for pts in range(0,5000,100):
        assert not clock.accept(pts,10000+pts//100)
    # Normal camera pacing resumes; evidence starts only after a paced window.
    assert not clock.accept(5000,10050)
    assert not clock.accept(5100,10150)
    assert clock.accept(5200,10250)
    assert clock.accept(5300,10350)


def test_increasing_delay_still_terminates_stream():
    clock=LivePacing(200,2000)
    assert not clock.accept(0,10000)
    assert clock.accept(200,10200)
    # Each arrival gap is under 2 s, but accumulated delay exceeds the bound.
    assert clock.accept(300,11100)
    assert clock.accept(400,12000)
    with pytest.raises(Discontinuity,match='stream_gap'):
        clock.accept(500,12900)


def test_catchup_does_not_disable_later_delay_detection():
    clock=LivePacing(200,2000)
    clock.accept(0,10000); clock.accept(200,10200)
    assert clock.accept(3000,10300)
    with pytest.raises(Discontinuity):
        clock.accept(3100,12500)
