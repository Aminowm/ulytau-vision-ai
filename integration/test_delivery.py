import sqlite3
from contextlib import closing
from hashlib import sha256

import pytest

from cv.client import Backend, BackendError
from cv.evidence.store import Store
from cv.sender import Outbox


class Recorder:
    def __init__(self):
        self.ids = []
        self.lose_reply = True

    def send(self, record):
        self.ids.append(record["event_id"])
        if self.lose_reply:
            self.lose_reply = False
            raise BackendError("transport or response error")


def test_lost_ack_restart_and_old_evidence(tmp_path):
    state, shared = tmp_path/"state", tmp_path/"evidence"
    store = Store(state)
    body = b"test bytes for checksum"
    ref = dict(path="2020/example.jpg", sha256=sha256(body).hexdigest())
    (state/"2020").mkdir()
    (state/ref["path"]).write_bytes(body)
    client = Recorder()
    with closing(store.db) as db:
        with db:
            for key in ("first", "second"):
                store.record(dict(event_id=key, camera_id="cam", camera_epoch=1, type="visit.entered",
                                  visit_id="visit", evidence=[ref]))
        queue = Outbox(db, "cam", client, state, shared)
        assert queue.drain() == 2 and queue.pending() == 2
        assert queue.drain() == 0  # backoff
    with closing(sqlite3.connect(state/"worker.sqlite3")) as db:
        queue = Outbox(db, "cam", client, state, shared)
        db.execute("UPDATE delivery_failures SET retry_at=0 WHERE blocked_by IS NULL")
        assert queue.drain() == 1 and queue.drain() == 1 and queue.pending() == 0
        assert client.ids == ["first","first","second"]
        assert (shared/ref["path"]).read_bytes() == body
        (shared/ref["path"]).write_bytes(b"broken")
        with pytest.raises(BackendError, match="hash_mismatch"):
            queue.prepare_images({"evidence":[ref]})


@pytest.mark.parametrize("ack", [None, {"results":[]}, {"results":[{}]},
                                 {"results":[{"event_id":"other","status":"duplicate"}]},
                                 {"results":[{"event_id":"id","status":"rejected","reason":"unknown_camera"}]}])
def test_unconfirmed_ack_does_not_advance(ack, monkeypatch):
    client = Backend("http://127.0.0.1:8000", "test")
    monkeypatch.setattr(client, "request", lambda *args: (ack,None))
    with pytest.raises(BackendError):
        client.send({"event_id":"id","type":"visit.entered"})


def test_legacy_ocr_wire_id_and_raw_limit(monkeypatch):
    client = Backend("http://127.0.0.1:8000", "test")
    requests = []
    def post(path, body):
        requests.append((path, body))
        return {"results":[{"event_id":"id","status":"duplicate"}]}, None
    monkeypatch.setattr(client,"request",post)
    raw = "A"*80
    record = dict(type="recognition", event_id="id", camera_epoch=2, camera_id="cam",
                  observed_at="2020-01-01T00:00:00Z", track={"track_id":17}, evidence=[],
                  plate={"status":"unreadable","raw":raw})
    client.send(record)
    path, batch = requests[0]
    obs, = batch["observations"]
    assert path == "recognitions" and obs["observation_id"] == "id" and obs["track_id"] == 17
    assert len(obs["plate"]["raw"]) == 64 and record["plate"]["raw"] == raw
    assert "track" not in obs and "camera_epoch" not in obs


def test_api_rejection_isolates_one_visit_and_replays_after_repair(tmp_path, clients, monkeypatch):
    from api.tests.conftest import WORKER, event, make_zone, post_events

    cam = "cam-p-01"
    admin = clients["admin"]
    zone = make_zone(admin, cam)["id"]
    client = Backend("http://127.0.0.1:8000", "test")
    sent = []

    def request(path, body):
        sent.append(body["events"][0]["event_id"])
        response = admin.post(f"/internal/v1/{path}", json=body, headers=WORKER)
        response.raise_for_status()
        return response.json(), None

    monkeypatch.setattr(client, "request", request)
    update = event("plate.updated", camera=cam, zone=zone, visit="missing-entry")
    left = event("visit.left", camera=cam, zone=zone, visit="missing-entry")
    other = event("visit.entered", camera=cam, zone=zone, visit="independent")
    store = Store(tmp_path/"worker")
    with closing(store.db) as db:
        with db:
            for record in (update, left, other):
                store.record(record)
        queue = Outbox(db, cam, client, store.root, tmp_path/"evidence")
        assert queue.drain() == 3 and queue.pending() == 0
        assert sent == [update["event_id"], other["event_id"]]
        assert db.execute("SELECT reason,attempts,blocked_by FROM delivery_failures ORDER BY seq").fetchall() == [
            ("invalid_transition", 1, None), ("visit_dependency", 0, update["event_id"])]
        assert queue.drain() == 0
    with closing(sqlite3.connect(store.root/"worker.sqlite3")) as db:
        queue = Outbox(db, cam, client, store.root, tmp_path/"evidence")
        assert queue.held() == 2
        entry = event("visit.entered", camera=cam, zone=zone, visit="missing-entry")
        assert post_events(admin, entry)[0]["status"] == "accepted"
        queue.retry_failed()
        queue.retry_failed()
        assert sent == [update["event_id"], other["event_id"], update["event_id"], left["event_id"]]
        assert queue.held() == queue.pending() == 0
        assert db.execute("SELECT COUNT(*) FROM records").fetchone() == (3,)


def test_long_outage_restart_and_independent_visit(tmp_path, monkeypatch):
    from unittest.mock import Mock
    from cv import sender

    now = 1000
    monkeypatch.setattr(sender, "time", Mock(time=lambda: now))
    client = Mock()
    offline = True
    sent = []

    def send(record):
        sent.append(record["event_id"])
        if offline and record["event_id"] == "first":
            raise BackendError("HTTP 503")

    client.send.side_effect = send
    store = Store(tmp_path/"worker")
    with closing(store.db) as db:
        with db:
            for key, visit in [("first", "A"), ("middle", "A"), ("last", "A"), ("other", "B")]:
                store.record(dict(camera_id="cam", camera_epoch=1, event_id=key, type="visit.entered", visit_id=visit))
        queue = Outbox(db, "cam", client, store.root, tmp_path/"evidence")
        queue.drain()
        assert sent == ["first", "other"]
        for delay in (1, 2, 4, 8, 16, 32, 60, 60):
            assert queue.status() == dict(held_delivery=0, pending_delivery=3, next_retry_at=now+delay)
            now += delay - 0.01
            assert queue.drain() == 0
            now += 0.01
            assert queue.drain() == 1
    with closing(sqlite3.connect(store.root/"worker.sqlite3")) as db:
        queue = Outbox(db, "cam", client, store.root, tmp_path/"evidence")
        assert queue.status()["next_retry_at"] == now + 60
        assert db.execute("SELECT attempts FROM delivery_failures WHERE event_id='first'").fetchone() == (9,)
        offline = False
        assert queue.drain() == 0
        now += 60
        while queue.drain():
            pass
        assert sent == ["first", "other"] + ["first"] * 9 + ["middle", "last"]
        assert queue.status() == dict(held_delivery=0, pending_delivery=0, next_retry_at=None)


def test_upgrade_old_manual_holds_and_inflight_cursor(tmp_path, monkeypatch):
    from unittest.mock import Mock
    from cv import sender

    now = 100
    monkeypatch.setattr(sender, "time", Mock(time=lambda: now))
    client = Mock()
    store = Store(tmp_path/"worker")
    with closing(store.db) as db:
        with db:
            for key, visit in [("reject","P"), ("offline","A"), ("a2","A"), ("a3","A"),
                               ("inflight","B"), ("b2","B"), ("free",None)]:
                store.record(dict(camera_id="cam", camera_epoch=1, event_id=key, type="visit.entered", visit_id=visit))
            db.executescript("""
                CREATE TABLE delivery_cursor(camera TEXT PRIMARY KEY, ack INTEGER, attempts INTEGER, retry_at REAL,error TEXT);
                INSERT INTO delivery_cursor VALUES ('cam',4,4,106,'HTTP 503');
                CREATE TABLE delivery_failures(event_id TEXT PRIMARY KEY,camera TEXT,seq INTEGER,visit TEXT,
                    reason TEXT,attempts INTEGER,blocked_by TEXT,updated_at REAL);
                INSERT INTO delivery_failures VALUES
                    ('reject','cam',1,'P','schema',1,NULL,20),
                    ('offline','cam',2,'A','HTTP 503',5,NULL,20),
                    ('a2','cam',3,'A','visit_dependency',0,'offline',20),
                    ('a3','cam',4,'A','visit_dependency',0,'offline',20);
            """)
        queue = Outbox(db, "cam", client, store.root, tmp_path/"evidence")
        assert queue.held() == 1 and queue.pending() == 6
        while queue.drain():
            pass
        assert queue.status() == dict(held_delivery=1, pending_delivery=2, next_retry_at=106)
        assert db.execute("SELECT attempts FROM delivery_failures WHERE event_id='inflight'").fetchone() == (4,)
        now = 106
        queue = Outbox(db, "cam", client, store.root, tmp_path/"evidence")
        while queue.drain():
            pass
        assert [x.args[0]["event_id"] for x in client.send.call_args_list] == ["offline","free","a2","a3","inflight","b2"]
        assert queue.pending() == 0 and queue.held() == 1


@pytest.mark.parametrize("status,permanent", [(422, True), (429, False), (503, False)])
def test_http_error_classification(status, permanent, monkeypatch):
    import http.client
    from unittest.mock import Mock
    from cv.client import RecordRejected

    transport = Mock()
    transport.return_value.getresponse.return_value.status = status
    monkeypatch.setattr(http.client, "HTTPConnection", transport)
    client = Backend("http://127.0.0.1:8000", "test")
    with pytest.raises(BackendError) as exc:
        client.send({"event_id": "one", "type": "visit.entered"})
    assert isinstance(exc.value, RecordRejected) is permanent


def test_wrong_rejection_id_is_unconfirmed(monkeypatch):
    from cv.client import RecordRejected

    client = Backend("http://127.0.0.1:8000", "test")
    reply = {"results": [{"event_id": "other", "status": "rejected", "reason": "schema"}]}
    monkeypatch.setattr(client, "request", lambda *args: (reply, None))
    with pytest.raises(BackendError, match="unconfirmed") as exc:
        client.send({"event_id": "one", "type": "visit.entered"})
    assert not isinstance(exc.value, RecordRejected)


def test_replay_continues_other_visits_after_an_intermittent_http_503(tmp_path):
    from cv.client import RecordRejected
    from unittest.mock import Mock

    store = Store(tmp_path/"worker")
    client = Mock()
    client.send.side_effect = RecordRejected("unknown_zone")
    records = [("entry", "A"), ("left", "A"), ("other", "B")]
    with closing(store.db) as db:
        with db:
            for key, visit in records:
                store.record(dict(event_id=key, visit_id=visit, camera_id="cam", camera_epoch=1, type="visit.entered"))
        queue = Outbox(db, "cam", client, store.root, tmp_path/"evidence")
        assert queue.drain() == 3 and queue.held() == 3
        client.send.reset_mock()
        client.send.side_effect = [BackendError("HTTP 503"), None]
        queue.retry_failed()
        assert [call.args[0]["event_id"] for call in client.send.call_args_list] == ["entry", "other"]
        assert db.execute("SELECT event_id,reason FROM delivery_failures ORDER BY seq").fetchall() == [
            ("entry", "HTTP 503"), ("left", "visit_dependency")]


def test_config_startup_recovers_before_reading_frames(tmp_path, monkeypatch):
    from unittest.mock import Mock, call
    from cv import bridge
    from cv.client import BackendUnavailable

    config = {"schema": "ulytau.config.v1", "camera": {"id": "cam", "module": "yellow", "is_active": True},
              "settings": {"version": 1, "threshold_s": 120, "fix_window_s": 60}, "zones": []}
    client = Mock()
    client.config.side_effect = [BackendUnavailable("HTTP 503")] * 8 + [(config, "version")]
    clock = Mock()
    monkeypatch.setattr(bridge, "time", clock)
    worker = bridge.Bridge(client, "cam", {"source_kind": "file"}, tmp_path)
    assert worker.etag == "version"
    assert clock.sleep.call_args_list == [call(d) for d in (1, 2, 4, 8, 16, 32, 60, 60)]
    client.config.side_effect = BackendError("HTTP 404")
    with pytest.raises(BackendError, match="404"):
        bridge.Bridge(client, "cam", {"source_kind": "file"}, tmp_path)
