"""Replay one missing observation against uninterrupted ByteTrack IDs on the pinned clip."""
import hashlib
import os
from pathlib import Path

import pytest
from supervision import ByteTrack

from cv.detect.yolox import VehicleDetector
from cv.eval.annotate import START
from cv.ingest.video import frames
from cv.track.registry import Registry, Seen


@pytest.mark.skipif(not os.getenv("ULYTAU_M1_CLIP") or not os.getenv("ULYTAU_MODELS"),
                    reason="requires pinned video and local vehicle detector")
def test_missing_observation_on_real_vehicle_tracks():
    clip = Path(os.environ["ULYTAU_M1_CLIP"])
    with clip.open("rb") as stream:
        assert hashlib.file_digest(stream, "sha256").hexdigest() == "f15a2299b70fe4f43b87e411ccc05641d34e4dd74139c3247acf61f630e3b3c0"
    detector = VehicleDetector(os.environ["ULYTAU_MODELS"])
    tracker = ByteTrack(frame_rate=2)
    history = []
    retained = refused = switched = 0
    for frame in frames(str(clip), START, interval_ms=400):
        tracked = tracker.update_with_detections(detector(frame.image))
        h, w = frame.image.shape[:2]
        obs = [Seen(int(t), tuple(box/[w,h,w,h]), None, frame.ms)
               for t, box in zip(tracked.tracker_id, tracked.xyxy)]
        history.append((frame.ms, obs))
        if len(history) < 3:
            continue
        before_ms, before = history.pop(0)
        missing_ms, _ = history[0]
        registry = Registry()
        original, _ = registry.match(before, before_ms)
        prior = {ob.tracker: key for ob, key in zip(before, original)}
        registry.match([], missing_ms)
        after, _ = registry.match(obs, frame.ms)
        for ob, key in zip(obs, after):
            if ob.tracker in prior:
                if key == prior[ob.tracker]:
                    retained += 1
                elif key in original:
                    switched += 1
                else:
                    refused += 1
    print(f"One omitted sample at 400ms: rebound={retained} new_identity={refused} different_prior={switched}")
    # ByteTrack is a continuity reference here, not independently labelled identity.
    assert retained > 0 and refused > 0
    assert switched == 0
