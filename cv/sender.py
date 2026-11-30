"""Ordered durable delivery, also usable to drain a stopped camera's backlog."""
import argparse
import fcntl
import hashlib
import json
import logging
import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from cv.client import Backend, BackendError, RecordRejected, camera_key
from cv.evidence.store import atomic_bytes, identifier


LOG = logging.getLogger(__name__)
MAX_RETRY_SECONDS = 60


def retry_delay(attempts):
    return min(MAX_RETRY_SECONDS, 2 ** min(attempts - 1, MAX_RETRY_SECONDS.bit_length()))


class Outbox:
    def __init__(self, db, camera, client, state_dir, evidence_dir):
        self.db, self.camera, self.client = db, camera, client
        self.state_dir, self.evidence_dir = Path(state_dir).resolve(), Path(evidence_dir).resolve()
        with db:
            db.execute("CREATE INDEX IF NOT EXISTS records_camera ON records(camera)")
            db.execute("""CREATE TABLE IF NOT EXISTS delivery_cursor(
                camera TEXT PRIMARY KEY, ack INTEGER NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0,
                retry_at REAL NOT NULL DEFAULT 0, error TEXT)""")
            db.execute("INSERT OR IGNORE INTO delivery_cursor(camera) VALUES (?)", (camera,))

            db.execute("""CREATE TABLE IF NOT EXISTS delivery_failures(
                event_id TEXT PRIMARY KEY REFERENCES records(id), camera TEXT NOT NULL, seq INTEGER NOT NULL,
                visit TEXT, reason TEXT NOT NULL, attempts INTEGER NOT NULL, blocked_by TEXT, updated_at REAL NOT NULL,
                retry_at REAL)""")
            db.execute("CREATE INDEX IF NOT EXISTS failed_seq ON delivery_failures(camera, seq)")
            db.execute("CREATE INDEX IF NOT EXISTS failed_visit ON delivery_failures(camera, visit, seq)")

            if "retry_at" not in {r[1] for r in db.execute("PRAGMA table_info(delivery_failures)")}:
                # The cursor insert above holds the SQLite write lock during migration.
                db.execute("ALTER TABLE delivery_failures ADD COLUMN retry_at REAL")
                db.execute("""UPDATE delivery_failures SET retry_at=updated_at WHERE blocked_by IS NULL AND (
                    reason IN ('transport or response error','missing acknowledgement','unconfirmed event','evidence_unavailable')
                    OR (reason GLOB 'HTTP [0-9][0-9][0-9]' AND reason NOT IN ('HTTP 400','HTTP 413','HTTP 415','HTTP 422')))""")
                # Older senders pointed every dependent at the first failed event.
                db.execute("""UPDATE delivery_failures AS f SET blocked_by=(
                    SELECT p.event_id FROM delivery_failures p WHERE p.camera=f.camera
                    AND p.visit=f.visit AND p.seq<f.seq ORDER BY p.seq DESC LIMIT 1)
                    WHERE f.blocked_by IS NOT NULL""")
                db.execute("UPDATE delivery_failures SET retry_at=0 WHERE reason='visit_dependency' AND blocked_by IS NULL")
            db.execute("""CREATE INDEX IF NOT EXISTS delivery_due ON delivery_failures(camera,retry_at,seq)
                          WHERE blocked_by IS NULL""")
            db.execute("CREATE INDEX IF NOT EXISTS delivery_dependency ON delivery_failures(blocked_by)")
            # Preserve the next unsent row's existing legacy backoff on upgrade.
            old = db.execute("""SELECT r.id,r.rowid,r.visit,d.error,d.attempts,d.retry_at FROM delivery_cursor d
                JOIN records r ON r.camera=d.camera AND r.rowid>d.ack WHERE d.camera=? AND d.attempts>0
                ORDER BY r.rowid LIMIT 1""", (camera,)).fetchone()
            if old:
                key, seq, visit, reason, attempts, due = old
                self.defer(key, seq, visit, reason, attempts, due)
                self.advance(seq)

    def prepare_images(self, record):
        # Old standalone queues stored JPEGs alongside the database.
        for ref in record.get("evidence", []):
            relative = Path(ref["path"])
            if relative.is_absolute() or ".." in relative.parts or relative.suffix.lower() not in (".jpg", ".jpeg"):
                raise RecordRejected("bad_evidence_path")
            target = (self.evidence_dir / relative).resolve()
            source = (self.state_dir / relative).resolve()
            if not target.is_relative_to(self.evidence_dir) or not source.is_relative_to(self.state_dir):
                raise RecordRejected("bad_evidence_path")
            try:
                if target.is_file():
                    with target.open("rb") as stream:
                        digest = hashlib.file_digest(stream, "sha256").hexdigest()
                    if digest != ref["sha256"]:
                        raise RecordRejected("evidence_hash_mismatch")
                else:
                    data = source.read_bytes()
                    if hashlib.sha256(data).hexdigest() != ref["sha256"]:
                        raise RecordRejected("evidence_hash_mismatch")
                    atomic_bytes(target, data)
            except OSError as exc:
                raise BackendError("evidence_unavailable") from exc

    def transmit(self, body):
        try:
            record = json.loads(body)
            self.prepare_images(record)
            self.client.send(record)
        except (KeyError, TypeError, ValueError) as exc:
            raise RecordRejected("invalid_local_record") from exc

    def advance(self, seq):
        self.db.execute("UPDATE delivery_cursor SET ack=?,attempts=0,retry_at=0,error=NULL WHERE camera=?",
                        (seq, self.camera))

    def defer(self, key, seq, visit, reason, attempts, due, predecessor=None):
        self.db.execute("""INSERT INTO delivery_failures
            (event_id,camera,seq,visit,reason,attempts,retry_at,blocked_by,updated_at) VALUES (?,?,?,?,?,?,?,?,?)
            ON CONFLICT(event_id) DO UPDATE SET reason=excluded.reason, attempts=excluded.attempts,
            retry_at=excluded.retry_at, blocked_by=excluded.blocked_by, updated_at=excluded.updated_at""",
            (key, self.camera, seq, visit, reason, attempts, due, predecessor, time.time()))

    def deliver(self, row, *, fresh):
        seq, key, visit, body, attempts = row
        # Network I/O is outside the SQLite write transaction. A crash after
        # server commit replays the same ID and accepts the duplicate ACK.
        reason = due = None
        try:
            self.transmit(body)
        except RecordRejected as exc:
            reason = str(exc)
        except BackendError as exc:
            reason = str(exc)
            due = time.time() + retry_delay(attempts + 1)
        with self.db:
            if reason is not None:
                self.defer(key, seq, visit, reason, attempts + 1, due)
                LOG.warning("delivery camera=%s row=%s attempts=%s reason=%s next_retry_at=%s",
                            self.camera, seq, attempts + 1, reason, due)
            elif not fresh:
                self.db.execute("DELETE FROM delivery_failures WHERE event_id=?", (key,))
                self.db.execute("""UPDATE delivery_failures SET blocked_by=NULL,retry_at=?
                    WHERE blocked_by=?""", (time.time(), key))
            if fresh:
                self.advance(seq)

    def drain(self, limit=50):
        # Both lanes receive a bounded share even under continuous arrivals.
        ready = self.db.execute("""SELECT f.seq,f.event_id,f.visit,r.body,f.attempts FROM delivery_failures f
            JOIN records r ON r.id=f.event_id WHERE f.camera=? AND f.blocked_by IS NULL AND f.retry_at<=?
            ORDER BY f.retry_at,f.seq LIMIT ?""", (self.camera, time.time(), limit)).fetchall()
        for row in ready:
            self.deliver(row, fresh=False)
        rows = self.db.execute("""SELECT r.rowid,r.id,r.visit,r.body,0 FROM records r
            JOIN delivery_cursor d ON d.camera=r.camera WHERE d.camera=? AND r.rowid>d.ack
            ORDER BY r.rowid LIMIT ?""", (self.camera, limit)).fetchall()
        for row in rows:
            seq, key, visit, _, _ = row
            previous = self.db.execute("""SELECT event_id FROM delivery_failures
                WHERE camera=? AND visit=? ORDER BY seq DESC LIMIT 1""", (self.camera, visit)).fetchone()
            if previous:
                with self.db:
                    self.defer(key, seq, visit, "visit_dependency", 0, None, previous[0])
                    self.advance(seq)
            else:
                self.deliver(row, fresh=True)
        return len(ready) + len(rows)

    def retry_failed(self):
        # One explicit pass for repaired permanent failures. Scheduled retries
        # keep their deadlines. Each successful parent releases only its successor.
        seq = 0
        while True:
            row = self.db.execute("""SELECT f.seq,f.event_id,f.visit,r.body,f.attempts FROM delivery_failures f
                JOIN records r ON r.id=f.event_id WHERE f.camera=? AND f.seq>? AND f.blocked_by IS NULL
                AND (f.retry_at IS NULL OR f.retry_at<=?) ORDER BY f.seq LIMIT 1""",
                (self.camera, seq, time.time())).fetchone()
            if row is None:
                break
            seq = row[0]
            self.deliver(row, fresh=False)

    def status(self):
        # A manual hold covers its visit chain. Standalone OCR has a NULL visit.
        total, held, next_retry = self.db.execute("""SELECT count(*),
            count(*) FILTER (WHERE (blocked_by IS NULL AND retry_at IS NULL) OR visit IN (
                SELECT visit FROM delivery_failures WHERE camera=? AND blocked_by IS NULL AND retry_at IS NULL)),
            min(retry_at) FILTER (WHERE blocked_by IS NULL)
            FROM delivery_failures WHERE camera=?""", (self.camera, self.camera)).fetchone()
        unseen = self.db.execute("""SELECT count(*) FROM records r JOIN delivery_cursor d ON d.camera=r.camera
            WHERE d.camera=? AND r.rowid>d.ack""", (self.camera,)).fetchone()[0]
        return dict(pending_delivery=unseen + total - held, held_delivery=held, next_retry_at=next_retry)

    def pending(self):
        return self.status()["pending_delivery"]

    def held(self):
        return self.status()["held_delivery"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--backend", required=True)
    parser.add_argument("--camera", required=True, type=camera_key)
    parser.add_argument("--data-dir", type=Path, default=os.environ.get("UV_DATA_DIR", "data"))
    parser.add_argument("--retry-failed", action="store_true", help="replay retained records once in visit order")
    args = parser.parse_args()
    client = Backend(args.backend, os.environ.get("UV_WORKER_TOKEN"))
    uri = (args.output/"worker.sqlite3").resolve().as_uri()+"?mode=rw"
    with (args.output/(identifier(args.camera)+".lock")).open("a") as lock, closing(sqlite3.connect(uri, uri=True)) as db:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        queue = Outbox(db, args.camera, client, args.output, args.data_dir / "evidence")
        if args.retry_failed:
            queue.retry_failed()
        while queue.pending():
            if not queue.drain():
                time.sleep(1)
        status = queue.status()
        print(json.dumps(status))
        if status["held_delivery"]:
            raise SystemExit(2)


if __name__ == "__main__":
    main()
