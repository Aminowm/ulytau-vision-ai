"""Regenerate wire contracts using PYTHONPATH=api python contracts/v1/generate.py."""
import json
from pathlib import Path

from app.schemas_internal import EventEnvelope, EventResult, Observation, WorkerHealth
from app.services.settings_store import ParkingSettings, YellowSettings


def obj(fields, required=None):
    return {"type": "object", "properties": fields, "required": list(fields) if required is None else required}


def save(name, schema):
    schema = {"$schema": "https://json-schema.org/draft/2020-12/schema", **schema}
    Path(__file__).with_name(name + ".schema.json").write_text(json.dumps(schema, indent=2) + "\n")


def generate():
    stamp = {"type": "string", "format": "date-time"}
    integer = {"type": "integer", "minimum": 0}
    gap = {"anyOf": [stamp, {"type": "null"}]}
    payloads = {
        "visit.entered": {"entered_at": stamp},
        "visit.left": {"entered_at": stamp, "left_at": stamp, "duration_ms": integer},
        "yellow.detected": {"still_since": stamp, "threshold_s": integer},
        "yellow.resolved": {"detected_at": stamp, "left_at": stamp},
        "yellow.fixed": {"detected_at": stamp, "fixed_at": stamp, "fix_window_s": integer,
                         "evidence_incomplete": {"type": "boolean"}},
        "visit.uncertain": {"reason": {"enum": ["identity_lost", "unknown_entry", "stream_gap", "pts_jump"]},
                            "gap_from": stamp, "gap_to": gap},
        "plate.updated": {},
        "parking.session_closed": {"entry_at": stamp, "exit_at": stamp, "duration_ms": integer,
                                   "real_duration_ms": integer, "paid_ms": integer, "amount_kzt": integer,
                                   "tariff": obj(dict.fromkeys(("version", "free_ms", "rate_kzt"), integer))},
    }
    event = EventEnvelope.model_json_schema()
    event["allOf"] = [
        {"if": {"properties": {"type": {"const": kind}}},
         "then": {"required": ["payload"], "properties": {"payload": obj(fields)}}}
        for kind, fields in payloads.items()
    ]
    save("events", event)
    save("observation", Observation.model_json_schema())
    save("health", WorkerHealth.model_json_schema())
    save("result", EventResult.model_json_schema())
    coord = {"type": "number", "minimum": 0, "maximum": 1}
    points = {"type": "array", "items": {"type": "array", "minItems": 2, "maxItems": 2, "items": coord}}
    zone = obj({"zone_id": {"type": "string"}, "version": {"type": "integer", "minimum": 1},
                "name": {"type": "string"}, "kind": {"enum": ["line", "polygon"]},
                "points": {**points, "minItems": 2}, "polygon": {**points, "minItems": 3},
                "line_side": {"enum": [None, "left", "right", "both"]},
                "line_width": {"type": ["null", "number"]}})
    config = obj({"schema": {"const": "ulytau.config.v1"}, "camera": obj({
        "id": {"type": "string"}, "module": {"enum": ["parking", "yellow"]}, "is_active": {"type": "boolean"}}),
        "zones": {"type": "array", "items": zone}, "settings": {"type": "object"}})
    config["allOf"] = []
    for module, model in (("yellow", YellowSettings), ("parking", ParkingSettings)):
        settings = model.model_json_schema()["properties"]
        settings["version"] = {"type": "integer", "minimum": 1}
        config["allOf"].append({"if": {"properties": {"camera": {"properties": {"module": {"const": module}}}}},
                                "then": {"properties": {"settings": obj(settings)}}})
    save("config", config)


if __name__ == "__main__":
    generate()
