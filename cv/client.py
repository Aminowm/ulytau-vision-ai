"""Worker side of the loopback /internal/v1 contract."""
import http.client
import ipaddress
import json
import re
from urllib.parse import urlsplit

from cv.evidence.store import synthetic_mark


class BackendError(Exception):
    pass


class BackendUnavailable(BackendError):
    """Connection or service failure that can recover without changing the request."""


class RecordRejected(BackendError):
    """Sending the identical record again cannot correct this refusal."""


def camera_key(value):
    if not re.fullmatch("[a-z0-9][a-z0-9_-]{2,63}", value):
        raise ValueError("invalid camera ID")
    return value


class Backend:
    def __init__(self, url, token):
        parts = urlsplit(url)
        host = parts.hostname
        if (parts.scheme != "http" or not host or parts.username is not None or parts.password is not None
                or parts.path not in ("", "/") or parts.query or parts.fragment):
            raise ValueError("expected loopback HTTP origin")
        if host != "localhost" and not ipaddress.ip_address(host).is_loopback:
            raise ValueError("backend must be on loopback")
        if not token:
            raise ValueError("UV_WORKER_TOKEN required")
        self.host, self.port, self.token = host, parts.port, token

    def request(self, path, body=None, etag=None):
        headers = {"X-Worker-Token": self.token, "Content-Type": "application/json"}
        if etag:
            headers["If-None-Match"] = etag
        conn = http.client.HTTPConnection(self.host, self.port, timeout=4)
        try:
            payload = json.dumps(body, allow_nan=False).encode() if body is not None else None
            conn.request("POST" if payload is not None else "GET", "/internal/v1/" + path, payload, headers)
            response = conn.getresponse()
            if response.status == 304 and etag:
                return None, etag
            if response.status != 200:
                if body is not None and response.status in (400, 413, 415, 422):
                    raise RecordRejected(f"HTTP {response.status}")
                if response.status >= 500 or response.status in (408, 425, 429):
                    raise BackendUnavailable(f"HTTP {response.status}")
                raise BackendError(f"HTTP {response.status}")
            return json.load(response), response.getheader("ETag")
        except (OSError, http.client.HTTPException, ValueError) as exc:
            raise BackendUnavailable("transport or response error") from exc
        finally:
            conn.close()

    def config(self, camera, etag=None):
        return self.request(f"cameras/{camera_key(camera)}/config", etag=etag)

    def send(self, record):
        # Historical records can contain the full multi-candidate OCR trace.
        record = dict(record)
        if record.get("plate") and record["plate"].get("raw") is not None:
            record["plate"] = {**record["plate"], "raw": record["plate"]["raw"][:64]}
        key = record["event_id"]
        if record["type"] == "recognition":
            observation = {field: record[field] for field in ("camera_id", "observed_at", "plate", "evidence")}
            observation.update(observation_id=key, track_id=record["track"]["track_id"])
            if record.get("synthetic"):
                observation["synthetic"] = True
            path, batch = "recognitions", {"observations": [observation]}
        else:
            path, batch = "events", {"events": [record]}
        reply, _ = self.request(path, batch)
        results = reply.get("results") if isinstance(reply, dict) else None
        if not isinstance(results, list) or len(results) != 1 or not isinstance(results[0], dict):
            raise BackendError("missing acknowledgement")
        ack = results[0]
        if ack.get("event_id") == key and ack.get("status") == "rejected":
            reason = ack.get("reason")
            raise RecordRejected(reason if isinstance(reason, str) and re.fullmatch(r"[a-z_:]{1,80}", reason)
                                 else "rejected")
        if ack.get("event_id") != key or ack.get("status") not in ("accepted", "duplicate"):
            raise BackendError("unconfirmed event")


CALIBRATION = {"interval_ms", "max_gap_ms", "grace_ms", "anpr", "plate_provider", "vehicle_provider", "motion", "margin", "confirm_frames"}


def worker_config(remote, camera, local):
    cam, settings = remote["camera"], remote["settings"]
    if remote["schema"] != "ulytau.config.v1" or cam["id"] != camera or cam["module"] not in ("yellow", "parking"):
        raise ValueError("incompatible camera configuration")
    cfg = {k: v for k, v in local.items() if k in CALIBRATION}
    cfg.update(camera_id=camera, module=cam["module"], is_active=cam["is_active"],
               settings_version=settings["version"], source_kind=local["source_kind"], **synthetic_mark(local),
               epoch_floor=int(cam.get("epoch_floor") or 0),
               zones=[dict(id=z["zone_id"], version=z["version"], vertices=z["polygon"])
                      for z in remote["zones"]])
    if cam["module"] == "parking":
        cfg.update(free_ms=round(settings["free_min"] * 60_000), rate_kzt=settings["rate_kzt"],
                   time_scale=settings["time_scale"])
    else:
        cfg.update(threshold_s=settings["threshold_s"], fix_window_s=settings["fix_window_s"])
    return cfg
