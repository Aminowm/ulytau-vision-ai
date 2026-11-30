"""One decoder per camera epoch. Never include stream addresses in exceptions."""
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Condition, Thread
from time import monotonic_ns

import av


class Discontinuity(Exception):
    def __init__(self, reason):
        self.reason = reason
        super().__init__(reason)


@dataclass
class Frame:
    ms: int
    utc: datetime
    image: object
    saved: dict | None = None


def decode(source, start, live, interval_ms, max_gap_ms):
    if interval_ms < 1 or max_gap_ms <= interval_ms:
        raise ValueError("invalid sampling or gap interval")
    if live:
        if not source.lower().startswith(("rtsp://", "rtsps://")):
            raise ValueError("expected an RTSP source")
    elif start is None or start.utcoffset() is None or not Path(source).is_file():
        raise ValueError("file and timezone-aware start required")
    try:
        options = {"rtsp_transport": "tcp"} if live else {"protocol_whitelist": "file"}
        with av.open(source, options=options, timeout=(10, 5)) as container:
            origin = previous = emitted = previous_pts = None
            for frame in container.decode(video=0):
                if frame.pts is not None and frame.time_base is not None:
                    pts = int(frame.pts * frame.time_base * 1000)
                    if previous_pts is not None and not 0 <= pts - previous_pts <= max_gap_ms:
                        raise Discontinuity("pts_jump")
                    previous_pts = pts
                if live:
                    stamp = monotonic_ns() // 1_000_000
                    if origin is None:
                        start = datetime.now(timezone.utc)
                else:
                    if frame.pts is None or frame.time_base is None:
                        raise Discontinuity("pts_jump")
                    stamp = int(frame.pts * frame.time_base * 1000)
                if previous is not None and (stamp < previous or stamp - previous > max_gap_ms):
                    raise Discontinuity("stream_gap" if live else "pts_jump")
                previous = stamp
                if origin is None:
                    origin = stamp
                ms = stamp - origin
                if emitted is None or ms - emitted >= interval_ms:
                    emitted = ms
                    yield Frame(ms, start.astimezone(timezone.utc) + timedelta(milliseconds=ms),
                                frame.to_ndarray(format="bgr24"))
            if live or origin is None:
                raise Discontinuity("stream_gap")
    except (av.FFmpegError, OSError):
        raise Discontinuity("stream_gap") from None


def live_frames(decoded, max_gap_ms):
    # Timestamp on the decoder thread so slow OCR cannot stretch a buffered RTSP frame.
    condition = Condition()
    pending = deque(maxlen=2)
    stopped = finished = False
    error = None

    def receive():
        nonlocal finished, error
        try:
            for frame in decoded:
                with condition:
                    if stopped:
                        break
                    pending.append(frame)
                    condition.notify()
        except Exception as exc:
            error = exc
        finally:
            with condition:
                finished = True
                condition.notify()

    thread = Thread(target=receive, name="camera-receiver", daemon=True)
    thread.start()
    previous = None
    try:
        while True:
            with condition:
                condition.wait_for(lambda: pending or finished)
                if not pending:
                    break
                frame = pending.popleft()
            if previous is not None and frame.ms - previous > max_gap_ms:
                raise Discontinuity("stream_gap")
            previous = frame.ms
            yield frame
        if error is not None:
            raise error
    finally:
        with condition:
            stopped = True
        thread.join(timeout=6)


def frames(source, start=None, live=False, interval_ms=200, max_gap_ms=2000):
    decoded = decode(source, start, live, interval_ms, max_gap_ms)
    if live:
        yield from live_frames(decoded, max_gap_ms)
    else:
        yield from decoded
