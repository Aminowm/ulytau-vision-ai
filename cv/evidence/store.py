import hashlib
import json
import os
import sqlite3
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import cv2


def timestamp(value):
    return value.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def identifier(*values):
    digest = hashlib.sha256(json.dumps(values).encode()).digest()[:16]
    return crockford(int.from_bytes(digest, "big"))


def event_identifier(utc, *values):
    ms = (utc - datetime(1970, 1, 1, tzinfo=timezone.utc)) // timedelta(milliseconds=1)
    if not 0 <= ms < (1 << 48):
        raise ValueError("event time outside ULID range")
    suffix = hashlib.sha256(json.dumps(values).encode()).digest()[:10]
    return crockford((ms << 80) | int.from_bytes(suffix, "big"))


def crockford(value):
    alphabet = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
    return "".join(alphabet[(value >> shift) & 31] for shift in range(125, -1, -5))


def atomic_bytes(path, content):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        try:
            tmp.write(content)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


class Store:
    """Private local staging. Events become visible only after their JPEGs exist."""
    def __init__(self, directory, evidence_root=None, camera=None):
        self.root = Path(directory)
        self.images = Path(evidence_root) if evidence_root else self.root
        self.camera = camera
        self.root.mkdir(parents=True, mode=0o700, exist_ok=True)
        if self.root.is_symlink() or self.root.stat().st_mode & 0o077:
            raise ValueError("evidence directory must be private (0700)")
        ignore_path = self.root / ".gitignore"
        if not ignore_path.exists():
            ignore_path.write_text("*\n")
        self.db = sqlite3.connect(self.root / "worker.sqlite3", timeout=30)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS records(
                id TEXT PRIMARY KEY, camera TEXT NOT NULL, epoch INTEGER NOT NULL,
                visit TEXT, type TEXT NOT NULL, body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS parked(visit TEXT PRIMARY KEY, camera TEXT NOT NULL,
                epoch INTEGER NOT NULL, body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS epochs(camera TEXT PRIMARY KEY, epoch INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS frame_timing(
                evidence_id TEXT PRIMARY KEY, source_pts_ms INTEGER,
                clock_basis TEXT NOT NULL, received_monotonic_ms INTEGER);
        """)

    def begin_epoch(self, camera, floor=0):
        """Next worker epoch: above the local counter and above `floor` (highest epoch the API already accepted).

        M16: after a backup is restored into a fresh data directory the local counter restarts at 1; without the
        floor, replaying the same recording reproduces earlier visit identifiers."""
        with self.db:
            self.db.execute("""INSERT INTO epochs VALUES (?, ?) ON CONFLICT(camera)
                            DO UPDATE SET epoch=MAX(epoch + 1, excluded.epoch)""", (camera, int(floor) + 1))
            epoch, = self.db.execute("SELECT epoch FROM epochs WHERE camera=?", (camera,)).fetchone()
        return epoch

    def frame(self, frame):
        if frame.saved is None:
            frame.saved = self.image(frame.image, "frame", frame.utc)
            self.db.execute("INSERT OR IGNORE INTO frame_timing VALUES (?,?,?,?)",
                            (frame.saved["evidence_id"], frame.source_pts_ms,
                             frame.clock_basis, frame.received_monotonic_ms))
        return frame.saved

    def image(self, image, kind, utc):
        ok, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 95])
        if not ok:
            raise OSError("JPEG encoding failed")
        sha = hashlib.sha256(encoded).hexdigest()
        relative = Path(utc.strftime("%Y/%m/%d")) / (sha + ".jpg")
        path = self.images / relative
        if not path.exists():
            atomic_bytes(path, encoded)
        return dict(evidence_id=identifier(self.camera, sha, kind, timestamp(utc)), kind=kind, sha256=sha,
                    path=str(relative), captured_at=timestamp(utc))

    def record(self, event):
        data = json.dumps(event, ensure_ascii=False, sort_keys=True, allow_nan=False)
        key = event["event_id"]
        self.db.execute("INSERT INTO records VALUES (?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING",
                        (key, event["camera_id"], event["camera_epoch"], event.get("visit_id"),
                         event["type"], data))
        saved, = self.db.execute("SELECT body FROM records WHERE id=?", (key,)).fetchone()
        if saved != data:
            raise ValueError("conflicting replay")

    def parked(self, camera, epoch):
        return [json.loads(body) for body, in self.db.execute(
            "SELECT body FROM parked WHERE camera=? AND epoch=?", (camera, epoch))]

    def checkpoint(self, camera, epoch, snapshot):
        self.db.execute("INSERT OR REPLACE INTO parked VALUES (?,?,?,?)",
                        (snapshot["visit"], camera, epoch, json.dumps(snapshot)))

    def retire(self, visit):
        self.db.execute("DELETE FROM parked WHERE visit=?", (visit,))

    def recover(self, camera):
        # An unclean shutdown left no witnessed departure. Preserve last confirmed evidence.
        rows = self.db.execute("""
            SELECT r.visit FROM records r WHERE r.camera=? AND r.type='visit.entered'
            AND NOT EXISTS (SELECT 1 FROM records e WHERE e.visit=r.visit
                            AND e.type IN ('visit.left','visit.uncertain'))
        """, (camera,)).fetchall()
        for (visit,) in rows:
            latest, = self.db.execute(
                "SELECT body FROM records WHERE visit=? ORDER BY rowid DESC LIMIT 1", (visit,)
            ).fetchone()
            event = json.loads(latest)
            event.update(type="visit.uncertain", event_id=event_identifier(datetime.fromisoformat(event["observed_at"]), visit, "restart"),
                         payload=dict(reason="stream_gap", gap_from=event["observed_at"],
                                      gap_to=None))
            self.record(event)


def synthetic_mark(config):
    """Envelope fields for SYNTHETIC input: `synthetic: true` only when the operator declared it."""
    return {"synthetic": True} if config.get("synthetic") else {}
