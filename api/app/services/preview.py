"""Read one consistent monitor generation from the local worker's private spool."""
import base64
import json
import sqlite3
import time
from contextlib import closing

from ..errors import ApiError


def read(path, run=None, ms=None):
    empty = dict(status="no_signal", source=None, run=None, frames=[])
    if not path.is_file() or path.is_symlink():
        if run is None:
            return empty
        raise ApiError(404, "preview_missing")
    try:
        with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True, timeout=.5)) as db:
            db.execute("BEGIN")
            info = db.execute("SELECT run, source, status, updated FROM stream").fetchone()
            if info is None:
                raise ApiError(404, "preview_missing")
            current, source, status, updated = info
            if status in ("starting", "processing") and time.time()-updated > 6:
                status = "no_signal"
            available = source == "file" or status == "processing"
            if run is None:
                frames = [r[0] for r in db.execute("SELECT ms FROM frames ORDER BY ms")] if available else []
                return dict(run=current, source=source, status=status, frames=frames)
            if run == current and available:
                row = db.execute("SELECT meta, jpeg FROM frames WHERE ms=?", (ms,)).fetchone()
                if row:
                    meta, jpeg = row
                    return dict(run=current, source=source, ms=ms, **json.loads(meta),
                                jpeg=base64.b64encode(jpeg).decode("ascii"))
            raise ApiError(410, "preview_expired")
    except sqlite3.OperationalError:
        raise ApiError(503, "preview_unavailable") from None


def purge(directory, cutoff, dry_run):
    """Expire preview pixels using publication wall time; coordinate with active writers."""
    removed = 0
    for path in directory.glob("*.sqlite3"):
        if path.is_symlink():
            continue
        with closing(sqlite3.connect(path.as_uri()+"?mode=rw", uri=True, timeout=2)) as db:
            db.execute("PRAGMA secure_delete=ON")
            db.execute("BEGIN" if dry_run else "BEGIN IMMEDIATE")
            row = db.execute("SELECT updated FROM stream").fetchone()
            if row and row[0] < cutoff:
                count, = db.execute("SELECT COUNT(*) FROM frames").fetchone()
                removed += count
                if count and not dry_run:
                    db.execute("DELETE FROM frames")
                    db.execute("UPDATE stream SET status='no_signal'")
            db.commit()
    return removed
