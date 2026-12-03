"""One decoder per camera epoch. Never include stream addresses in exceptions."""
from collections import deque
import hashlib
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
    source_pts_ms: int | None = None
    clock_basis: str = "file_pts"
    received_monotonic_ms: int | None = None


class LivePacing:
    """Drain probe/startup backlog before publishing evidence; bound subsequent delay growth."""
    def __init__(self, interval_ms, max_gap_ms):
        self.window = interval_ms
        self.limit = max_gap_ms
        self.anchor = self.minimum_offset = None
        self.ready = False

    def accept(self, pts, received):
        if pts is None:
            return True  # receiver clock only; no claim of camera UTC/absolute latency
        offset = received - pts
        if not self.ready:
            if self.anchor is None:
                self.anchor = pts, received
                return False
            media_span, receive_span = pts-self.anchor[0], received-self.anchor[1]
            if abs(receive_span-media_span) > self.window:
                self.anchor = pts, received
                return False
            if receive_span < self.window:
                return False
            self.ready = True
            self.minimum_offset = offset
        self.minimum_offset = min(self.minimum_offset, offset)
        # Negative drift is catch-up, not growing delay. Keep the best observed
        # offset so a later increase still trips the original gap bound.
        if offset-self.minimum_offset > self.limit:
            raise Discontinuity("stream_gap")
        return True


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
            fingerprint = changed_at = None
            pacing = LivePacing(interval_ms, max_gap_ms)
            for frame in container.decode(video=0):
                pts = None
                if frame.pts is not None and frame.time_base is not None:
                    pts = int(frame.pts * frame.time_base * 1000)
                    if previous_pts is not None and not 0 < pts - previous_pts <= max_gap_ms:
                        raise Discontinuity("pts_jump")
                    previous_pts = pts
                if live:
                    stamp = monotonic_ns() // 1_000_000
                    if not pacing.accept(pts, stamp):
                        continue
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
                    image = frame.to_ndarray(format="bgr24")
                    if live:
                        current = hashlib.blake2b(image, digest_size=16).digest()
                        if current != fingerprint:
                            fingerprint, changed_at = current, stamp
                        elif stamp - changed_at > max(10000, max_gap_ms):
                            # Conservative: exact repeated pixels cannot establish
                            # fresh evidence, even when the server advances PTS.
                            raise Discontinuity("stream_gap")
                    yield Frame(ms, start.astimezone(timezone.utc) + timedelta(milliseconds=ms),
                                image, source_pts_ms=pts,
                                clock_basis="receiver_monotonic" if live else "file_pts",
                                received_monotonic_ms=stamp if live else None)
            if live or origin is None:
                raise Discontinuity("stream_gap")
    except (av.FFmpegError, OSError):
        raise Discontinuity("stream_gap") from None


def live_frames(decoded, max_gap_ms, startup_timeout_ms=15000):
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
                # Opening RTSP has a separate 10s connect + 5s read budget.
                # The steady-state gap limit must not abort a valid slow startup.
                timeout_ms = startup_timeout_ms if previous is None else max_gap_ms
                if not condition.wait_for(lambda: pending or finished, timeout=timeout_ms / 1000):
                    raise Discontinuity("stream_gap")
                if not pending:
                    break
                frame = pending.popleft()
            if (frame.received_monotonic_ms is not None and
                    monotonic_ns() // 1_000_000 - frame.received_monotonic_ms > max_gap_ms):
                raise Discontinuity("stream_gap")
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
