"""Real Claude MediaMTX gateway, RTMP publication → RTSP reception on loopback.
Input is a permitted recording, explicitly NOT a real iPhone or city LIVE test.
"""
import hashlib
import itertools
import os
from pathlib import Path
import socket
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Event

import av
import pytest

from cv.ingest.video import frames
from deploy.live.publish_test import publish


def free_ports():
    with socket.socket() as a, socket.socket() as b:
        a.bind(('127.0.0.1',0)); b.bind(('127.0.0.1',0))
        return a.getsockname()[1], b.getsockname()[1]


@pytest.mark.skipif(os.getenv('ULYTAU_ACCEPTANCE_GATEWAY') != '1', reason='opt-in real local gateway')
def test_claude_rtmp_gateway_reopens_without_reusing_frames(app_env, monkeypatch):
    from app.config import get_settings
    from app.services import sources
    rtsp, rtmp = free_ports()
    monkeypatch.setenv('UV_GATEWAY_RTSP_PORT',str(rtsp))
    monkeypatch.setenv('UV_GATEWAY_RTMP_PORT',str(rtmp))
    monkeypatch.setenv('UV_MEDIAMTX_BIN',str(Path(os.environ['ULYTAU_TEST_MEDIAMTX']).resolve()))
    get_settings.cache_clear()
    monkeypatch.setattr(sources,'lan_ip',lambda:'127.0.0.1')  # test-only bind, no LAN exposure
    sources.save({'acceptance-p':dict(kind='iphone',url=None)})
    av.logging.set_level(av.logging.PANIC)  # native URL errors must not reveal generated passwords
    live = sources.live_dir()
    script = Path(__file__).resolve().parents[1]/'deploy/live/gateway.sh'
    try:
        sources.apply()
        assert sources.gateway_running(), 'private test gateway failed to start'
        reader = sources.reader_file('acceptance-p').read_text().strip()
        publisher = sources.publish_info('acceptance-p')['rtmp_url']
        for cycle in range(2):
            ready, stop = Event(), Event()
            with ThreadPoolExecutor(max_workers=1) as pool:
                job = pool.submit(publish,Path(os.environ['ULYTAU_TEST_CLIP']),publisher,10,640,30,
                                  ready=ready,stop_event=stop)
                try:
                    assert ready.wait(timeout=10), 'publisher did not mux first packet'
                    # Wait for the gateway itself to acknowledge the path, not a
                    # guessed sleep before source decoding/encoding has finished.
                    deadline = time.monotonic()+10
                    marker = "is publishing to path 'acceptance-p'"
                    while (live/'gateway.log').read_text().count(marker) < cycle+1:
                        assert time.monotonic() < deadline, 'gateway did not acknowledge publisher'
                        time.sleep(.05)
                    with closing(frames(reader,live=True,interval_ms=200)) as stream:
                        observed = list(itertools.islice(stream,5))
                finally:
                    stop.set()
                try: job.result(timeout=20)
                except Exception:
                    raise AssertionError('local RTMP publisher failed; credentials suppressed') from None
            assert len({hashlib.sha256(f.image).digest() for f in observed}) > 1
            assert all(b.source_pts_ms > a.source_pts_ms for a,b in zip(observed,observed[1:]))
            assert all(f.clock_basis == 'receiver_monotonic' for f in observed)
            assert (time.time()-observed[-1].utc.timestamp()) < 12
            print(f'gateway cycle={cycle+1}: 5 received frames; source=recording_over_RTMP')
    finally:
        subprocess.run(['bash',str(script),'stop',str(live)],capture_output=True,timeout=15)
