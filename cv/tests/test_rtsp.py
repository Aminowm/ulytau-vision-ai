"""Opt-in loopback test with a local MediaMTX binary and a permitted source clip."""
import itertools
import os
import socket
import subprocess
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from fractions import Fraction
from pathlib import Path
from threading import Event

import av

from cv.ingest.video import frames


def publish(clip, url, ready=None, source_frames=180):
    with av.open(clip) as source, av.open(url, "w", format="rtsp",
                                          options={"rtsp_transport": "tcp"}) as output:
        encoder = output.add_stream("libx264", rate=10)
        encoder.width, encoder.height, encoder.pix_fmt = 640, 360, "yuv420p"
        encoder.options = {"preset": "ultrafast", "tune": "zerolatency", "g": "10"}
        start = time.monotonic()
        for index, frame in enumerate(itertools.islice(source.decode(video=0), 0, source_frames, 2)):
            image = frame.reformat(640, 360, "yuv420p")
            image.pts, image.time_base = index, Fraction(1, 10)
            for packet in encoder.encode(image):
                output.mux(packet)
                if ready is not None and not ready.is_set():
                    ready.set()
            time.sleep(max(0, start + (index+1)*.1 - time.monotonic()))


@unittest.skipUnless(os.getenv("ULYTAU_TEST_MEDIAMTX") and os.getenv("ULYTAU_TEST_CLIP"),
                     "requires local MediaMTX and a permitted clip")
class RTSPTests(unittest.TestCase):
    def test_tcp_live_clock(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        with tempfile.TemporaryDirectory() as root:
            config = Path(root) / "rtsp.yml"
            config.write_text(f"rtspAddress: 127.0.0.1:{port}\nrtspTransports: [tcp]\n"
                              "rtmp: no\nhls: no\nwebrtc: no\nsrt: no\nmoq: no\n"
                              "api: no\nmetrics: no\npprof: no\nplayback: no\n"
                              "logLevel: warn\npaths:\n  test: {}\n")
            server = subprocess.Popen([os.environ["ULYTAU_TEST_MEDIAMTX"], str(config)])
            try:
                until = time.monotonic() + 10
                while time.monotonic() < until:
                    self.assertIsNone(server.poll())
                    try:
                        with socket.create_connection(("127.0.0.1", port), .2):
                            break
                    except OSError:
                        time.sleep(.1)
                else:
                    self.fail("loopback server startup timed out")
                url = f"rtsp://127.0.0.1:{port}/test"
                with ThreadPoolExecutor(max_workers=1) as pool:
                    ready = Event()
                    publisher = pool.submit(publish, os.environ["ULYTAU_TEST_CLIP"], url, ready)
                    self.assertTrue(ready.wait(timeout=10), "RTSP publisher did not mux first packet")
                    with closing(frames(url, live=True, interval_ms=150)) as stream:
                        received = list(itertools.islice(stream, 4))
                    publisher.result()
                self.assertEqual(len(received), 4)
                self.assertEqual(received[0].image.shape, (360, 640, 3))
                for before, after in zip(received, received[1:]):
                    self.assertGreater(after.ms, before.ms)
                    self.assertEqual((after.utc-before.utc).total_seconds(), (after.ms-before.ms)/1000)
            finally:
                server.terminate()
                server.wait(timeout=5)
