"""Two independent local RTSP paths, genuine inference and isolated worker databases."""
import json
import hashlib
import os
import socket
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from threading import Barrier, Event

import numpy as np
import pytest

from cv.evidence.store import Store
from cv.ingest.video import Discontinuity, decode, live_frames
from cv.tests.test_rtsp import publish
from cv.worker import CameraWorker


def consume(url, module, state, models, loaded, published):
    interval = int(os.getenv("ULYTAU_TEST_RTSP_INTERVAL_MS", "400"))
    config = dict(camera_id=module, anpr=os.getenv("ULYTAU_TEST_ANPR", "baseline"), module=module, source_kind="live", interval_ms=interval,
                  vehicle_provider=os.getenv("ULYTAU_TEST_VEHICLE_PROVIDER", "cpu"),
                  plate_provider=os.getenv("ULYTAU_TEST_PLATE_PROVIDER", "cpu"),
                  settings_version=1, zones=[dict(id="lot", version=1, vertices=[
                      [.30,.54], [.60,.54], [.60,.85], [.30,.85]])])
    store = Store(state)
    with closing(store.db):
        with store.db:
            store.recover(module)
        worker = CameraWorker(models, config, store, store.begin_epoch(module))
        loaded.wait(timeout=60)
        assert published.wait(timeout=10)
        offered = 0
        latency = []
        committed = []
        sampled = []
        pts = []
        fingerprints = set()

        def decoded():
            nonlocal offered
            for frame in decode(url, None, True, interval, 2000):
                offered += 1
                sampled.append(frame.ms)
                if frame.source_pts_ms is not None:
                    pts.append(frame.source_pts_ms)
                fingerprints.add(hashlib.sha256(frame.image).digest())
                yield frame

        try:
            for frame in live_frames(decoded(), 2000):
                with store.db:
                    worker.process(frame)
                committed.append(time.monotonic())
                latency.append((datetime.now(timezone.utc)-frame.utc).total_seconds()*1000)
        except Discontinuity as exc:
            assert exc.reason == "stream_gap"  # finite publisher closes its RTSP path
        closed_before, = store.db.execute("SELECT count(*) FROM records WHERE type='parking.session_closed'").fetchone()
        with store.db:
            worker.finish("stream_gap")
        closed_after, = store.db.execute("SELECT count(*) FROM records WHERE type='parking.session_closed'").fetchone()
        assert closed_before == closed_after  # publisher disconnect cannot manufacture an exit/bill
        assert len(latency) >= 10
        assert len(fingerprints) > 1 and len(pts) > 1
        assert all(b > a for a, b in zip(pts, pts[1:]))
        return dict(module=module, epoch=worker.epoch, test_source_kind="file_republished_over_rtsp",
                    distinct_images=len(fingerprints), anpr=config['anpr'], interval_ms=interval,
                    offered=offered, processed=len(latency), dropped=offered-len(latency),
                    offered_fps=round(1000*(offered-1)/(sampled[-1]-sampled[0]), 2),
                    processed_fps=round((len(committed)-1)/(committed[-1]-committed[0]), 2),
                    receipt_to_commit_p95_ms=round(float(np.percentile(latency, 95)), 1))


@pytest.mark.skipif(not all(os.getenv(k) for k in ("ULYTAU_M1_CLIP", "ULYTAU_MODELS", "ULYTAU_TEST_MEDIAMTX"))
                    , reason="requires local RTSP server, permitted video and local models")
def test_two_rtsp_workers(tmp_path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    config = tmp_path/"rtsp.yml"
    config.write_text(f"rtspAddress: 127.0.0.1:{port}\nrtspTransports: [tcp]\n"
                      "moq: no\nrtmp: no\nhls: no\nwebrtc: no\nsrt: no\napi: no\nmetrics: no\n"
                      "playback: no\nlogLevel: warn\npaths:\n  parking: {}\n  yellow: {}\n")
    server = subprocess.Popen([Path(os.environ["ULYTAU_TEST_MEDIAMTX"]).resolve(), str(config)], cwd=config.parent)
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            assert server.poll() is None
            try:
                with socket.create_connection(("127.0.0.1", port), .2):
                    break
            except OSError:
                time.sleep(.1)
        else:
            pytest.fail("local RTSP server did not start")
        urls = {m: f"rtsp://127.0.0.1:{port}/{m}" for m in ("yellow", "parking")}
        for epoch in (1, 2):
            # Same paths and persistent worker databases, publisher disconnect
            # between phases. This exercises reopen/new epoch, not city LIVE.
            with ThreadPoolExecutor(max_workers=4) as pool:
                loaded = Barrier(3)
                published = {module: Event() for module in urls}
                jobs = [pool.submit(consume, url, m, tmp_path/m, os.environ["ULYTAU_MODELS"], loaded, published[m])
                        for m, url in urls.items()]
                loaded.wait(timeout=60)
                pubs = [pool.submit(publish, os.environ["ULYTAU_M1_CLIP"], url, published[m], 360)
                        for m, url in urls.items()]
                results = [job.result(timeout=60) for job in jobs]
                for pub in pubs:
                    pub.result()
            assert all(r['epoch'] == epoch for r in results)
            print("Two local RTSP workers", json.dumps(results))
    finally:
        server.terminate()
        server.wait(timeout=10)
