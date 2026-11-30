import copy
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from api.tests.conftest import WORKER, make_zone, post_events
from cv.client import worker_config
from cv.worker import zone_shapes
from domain.geometry import line_band
from shapely import Point

ROOT = Path(__file__).resolve().parents[1] / "contracts/v1"


def read(path):
    return json.loads((ROOT/path).read_text())


def validate(name, obj):
    schema = read(name + ".schema.json")
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(obj)


def test_wire_sequences_and_duplicate(clients):
    admin = clients["admin"]
    saved = {c: make_zone(admin, c)["id"] for c in ("cam-y-01", "cam-p-01")}
    events = read("fixtures/events.json")["events"]
    for e in events:
        e["zone_id"] = saved[e["camera_id"]]
        validate("events", e)
    for expected in ("accepted", "duplicate"):
        for ack in post_events(admin, *events):
            validate("result", ack)
            assert ack["status"] == expected, ack
    obs = read("fixtures/observation.json")
    validate("observation", obs)
    for status in ("accepted", "duplicate"):
        ack = admin.post("/internal/v1/recognitions", headers=WORKER, json={"observations":[obs]}).json()["results"][0]
        assert ack["status"] == status
    health = dict(camera_id="cam-p-01", camera_epoch=1, status="online")
    validate("health", health)
    assert admin.post("/internal/v1/health", headers=WORKER, json=health).json() == {"ok": True}


def test_rejections_and_corrected_replay(clients):
    admin = clients["admin"]
    zone = make_zone(admin,"cam-p-01")
    base = next(e for e in read("fixtures/events.json")["events"] if e["type"]=="parking.session_closed")
    base["zone_id"] = zone["id"]
    for reason, changes in read("fixtures/rejections.json").items():
        invalid = copy.deepcopy(base)
        for path, value in changes.items():
            obj = invalid
            fields = path.split(".")
            for field in fields[:-1]:
                obj = obj[field]
            obj[fields[-1]] = value
        assert post_events(admin, invalid)[0]["reason"] == reason
    assert post_events(admin, base)[0]["status"] == "accepted"


@pytest.mark.parametrize("side", ["left","right","both"])
def test_config_geometry(clients, side):
    c = clients["admin"]
    make_zone(c,"cam-y-01",kind="line",points=[[.1,.5],[.9,.5]],line_width=.1,line_side=side)
    path = "/internal/v1/cameras/cam-y-01/config"
    reply = c.get(path,headers=WORKER)
    wire = reply.json()
    validate("config", wire)
    cfg = worker_config(wire,"cam-y-01",{"source_kind":"file"})
    _, shape = next(iter(zone_shapes(cfg,16/9).values()))
    assert shape.symmetric_difference(line_band([[.1,.5],[.9,.5]],side,.1,16/9)).area < 1e-12
    assert shape.contains(Point(.5,.47)) == (side != "right")
    assert shape.contains(Point(.5,.53)) == (side != "left")
    assert c.get(path,headers={**WORKER,"If-None-Match":reply.headers["etag"]}).status_code==304
    parking = c.get(path.replace("cam-y","cam-p"),headers=WORKER).json()
    validate("config", parking)
    assert worker_config(parking,"cam-p-01",{"source_kind":"live"})["free_ms"]==900000
