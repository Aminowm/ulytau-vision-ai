"""Local camera worker. The database is private staging for the ingest adapter."""
import argparse
import fcntl
import json
import os
import time
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

import av
from supervision import ByteTrack

from domain.geometry import line_band, polygon, validate_disjoint
from cv.bridge import Bridge
from cv.client import Backend, camera_key
from cv.detect.yolox import VehicleDetector
from cv.events import Sample, ZoneVisit
from cv.evidence.store import Store, event_identifier, identifier, synthetic_mark, timestamp
from cv.ingest.video import Discontinuity, frames
from cv.plate.kz_format import observed_plate, voting
from cv.plate.ocr import PlateOCR
from cv.plate.yunet import YuNetOCR
from cv.preview import Preview, overlay
from cv.track.registry import Registry, Seen, overlap


def zone_shapes(config, aspect):
    if config["module"] not in {"yellow", "parking"}:
        raise ValueError("invalid camera module")
    if config.get("time_scale", 1) != 1 and config["module"] != "parking":
        raise ValueError("only parking supports time scaling")
    zones = {}
    for zone in config["zones"]:
        if zone["id"] in zones:
            raise ValueError("duplicate zone ID")
        if zone.get("side") is not None:
            if config["module"] != "yellow":
                raise ValueError("parking requires a polygon")
            shape = line_band(zone["vertices"], zone["side"], zone["width"], aspect)
        else:
            shape = polygon(zone["vertices"])
        zones[zone["id"]] = zone, shape
    if config["module"] == "yellow":
        validate_disjoint([shape for _, shape in zones.values()])
    return zones


class CameraWorker:
    def __init__(self, directory, config, store, epoch):
        self.detector = VehicleDetector(directory, provider=config.get("vehicle_provider", "cpu"))
        mode = config.get("anpr", "baseline")
        if mode not in ("baseline", "yunet"):
            raise ValueError("unknown ANPR mode")
        self.ocr = (YuNetOCR(directory, config.get("plate_provider", "cpu")) if mode == "yunet"
                    else PlateOCR(directory))
        self.config, self.store, self.epoch = config, store, epoch
        self.camera = config["camera_id"]
        self.interval = config.get("interval_ms", 200)
        self.tracker = ByteTrack(frame_rate=max(1, round(1000 / self.interval)))
        self.registry = Registry(config.get("grace_ms", 1500))
        self.visits, self.votes, self.recognized = {}, {}, {}
        self.shape = self.zones = None
        self.restart = store.parked(self.camera, epoch - 1) if config["source_kind"] == "live" else []
        self.stats = Counter()

    def reconfigure(self, config):
        if self.shape:
            h, w = self.shape
            self.zones = zone_shapes(config, w/h)
        self.config = config
        # Active visits keep their geometry and tariff until the observed departure.
        for key, state in list(self.visits.items()):
            if not state.visit:
                del self.visits[key]

    def process(self, frame, *, visual=False):
        h, w = frame.image.shape[:2]
        if self.shape is None:
            self.shape = h, w
            self.zones = zone_shapes(self.config, w/h)
        if self.shape != (h, w):
            raise Discontinuity("stream_gap")
        detections = self.detector(frame.image)
        tracks = self.tracker.update_with_detections(detections)
        seen, readings = [], []
        # ByteTrack returns the matched YOLOX rows in the original detection order.
        # Keep unmatched vehicle boxes in the ownership check too.
        matched = [] if detections.tracker_id is None else (detections.tracker_id >= 0).nonzero()[0]
        for index in matched:
            box, track = detections.xyxy[index], detections.tracker_id[index]
            reading = self.ocr.read_vehicle(frame.image, detections.xyxy, index)
            normalized = tuple(float(v) for v in box / [w, h, w, h])
            plate = observed_plate(reading, self.config)
            seen.append(Seen(int(track), normalized, plate, frame.ms))
            readings.append(reading)
        identities, expired = self.registry.match(seen, frame.ms)
        self.presence(set(identities), expired, frame)
        for identity in expired:
            self.votes.pop(identity, None)
            self.recognized.pop(identity, None)
        restored = self.restorations(seen, frame)
        for identity, observed, reading in zip(identities, seen, readings):
            if identity not in self.votes:
                self.votes[identity] = voting(self.config)
            votes = self.votes[identity]
            plate, support = votes.observe(reading, frame.ms, observed.tracker)
            sample = Sample(frame, observed.tracker, observed.box, reading, plate, support)
            if identity not in self.recognized or self.recognized[identity] != plate:
                self.recognition(identity, sample)
                self.recognized[identity] = plate
            removed = [z for i, z in self.visits if i == identity and z not in self.zones]
            for zone_id in [*self.zones, *removed]:
                key = identity, zone_id
                if key not in self.visits:
                    config, shape = self.zones[zone_id]
                    self.visits[key] = ZoneVisit(self.camera, self.epoch, self.config, config,
                                                  shape, identity, self.store)
                state = self.visits[key]
                prior = restored.get((observed.tracker, zone_id))
                if prior and not state.visit:
                    state.restored = prior
                elif not state.visit:
                    state.restored = None
                state.observe(sample)
                if prior and state.visit == prior["visit"]:
                    self.restart.remove(prior)
                if not state.visit and state.config is not self.config:
                    del self.visits[key]
        self.stats.update(frames=1, detections=len(detections), tracked_observations=len(seen))

        if visual:
            return overlay(self, frame, detections, tracks, readings, identities)

    def presence(self, visible, expired, frame):
        """M11: пропуск в пределах grace_ms приостанавливает визит, истечение — окончательный identity_lost."""
        for (identity, zone_id), state in list(self.visits.items()):
            if identity in expired:
                state.interrupt("identity_lost", frame)
                if state.visit:
                    self.store.retire(state.visit)
                del self.visits[identity, zone_id]
            elif identity not in visible:
                state.suspend("identity_lost", frame)

    def restorations(self, seen, frame):
        # Rebind only during the startup window, with a unique candidate on both sides.
        if frame.ms > self.registry.grace_ms:
            self.restart.clear()
        choices = {}
        for saved in self.restart:
            zone = self.zones.get(saved["zone_id"])
            if not zone or zone[0]["version"] != saved["zone_version"]:
                continue
            if saved["settings_version"] != self.config["settings_version"]:
                continue
            age = (frame.utc - datetime.fromisoformat(saved["last_at"])) // timedelta(milliseconds=1)
            if not 0 <= age <= self.registry.grace_ms:
                continue
            matches = [s for s in seen if overlap(s.box, saved["bbox"]) >= self.registry.iou
                       and (not saved["plate"] or saved["plate"] == s.plate)]
            if len(matches) == 1:
                key = matches[0].tracker, saved["zone_id"]
                choices.setdefault(key, []).append(saved)
        return {k: rows[0] for k, rows in choices.items() if len(rows) == 1}

    def recognition(self, identity, sample):
        frame = sample.frame
        evidence = [self.store.frame(frame)]
        if sample.reading.crop is not None:
            evidence.append(self.store.image(sample.reading.crop, "plate_crop", frame.utc))
        self.store.record(dict(event_id=event_identifier(sample.frame.utc, self.camera, self.epoch, identity, frame.ms, "ocr"),
                          type="recognition", camera_id=self.camera, camera_epoch=self.epoch,
                          observed_at=timestamp(frame.utc), media_time_ms=frame.ms,
                          source_kind=self.config["source_kind"], track=dict(track_id=sample.track,
                          bbox=sample.bbox), plate=sample.plate_fields(), evidence=evidence,
                          **synthetic_mark(self.config)))

    def finish(self, reason):
        for state in self.visits.values():
            state.interrupt(reason)


def run(config, source, start, directory, output, bridge=None):
    # Restrict FFmpeg logs too: native error messages may include the input URL.
    av.logging.set_level(av.logging.PANIC)
    if bridge:
        config = bridge.config
        if not config["is_active"]:
            raise ValueError("camera disabled")
    store = Store(output, bridge.data_dir / "evidence" if bridge else None, config["camera_id"])
    lock = store.root / (identifier(config["camera_id"]) + ".lock")
    with closing(store.db), lock.open("a") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with store.db:
            store.recover(config["camera_id"])
        worker = CameraWorker(directory, config, store, store.begin_epoch(config["camera_id"], config.get("epoch_floor", 0)))
        preview = Preview.open_optional(bridge.data_dir / "snapshots" / "preview", worker.camera, config["source_kind"]) if bridge else None
        if bridge:
            bridge.start(store.root, worker.epoch)
        reason = "stream_gap"
        file_finished = False
        processing_start = time.perf_counter()
        try:
            for frame in frames(source, start, config["source_kind"] == "live", worker.interval,
                                config.get("max_gap_ms", 2000)):
                if bridge:
                    if not bridge.config["is_active"]:
                        break
                    if bridge.config is not worker.config:
                        worker.reconfigure(bridge.config)
                    bridge.observed(frame)
                visual = preview is not None and preview.due()
                with store.db:
                    metadata = worker.process(frame, visual=visual)
                if visual:
                    started = time.perf_counter()
                    size = preview.publish(frame, metadata)
                    if size:
                        worker.stats.update(preview_frames=1, preview_jpeg_bytes=size,
                                            preview_encode_store_ms=round((time.perf_counter()-started)*1000, 2))
            else:
                file_finished = config["source_kind"] == "file"
        except Discontinuity as error:
            if bridge:
                bridge.gaps += 1
            reason = error.reason
            with store.db:
                worker.finish(reason)
            raise
        except BaseException:
            # The interrupted frame transaction rolled back. Recover only committed visits.
            with store.db:
                store.recover(config["camera_id"])
            raise
        else:
            with store.db:
                worker.finish(reason)
        finally:
            worker.stats["processing_wall_ms"] = round((time.perf_counter()-processing_start)*1000, 1)
            if preview:
                preview.finish(file_finished)
            if bridge:
                bridge.close(wait_delivery=file_finished)
        if bridge:
            worker.stats["pending_delivery"] = bridge.pending
            worker.stats["held_delivery"] = bridge.held
        return dict(worker.stats)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, help="standalone settings or local calibration")
    parser.add_argument("--backend", help="loopback API origin")
    parser.add_argument("--camera", type=camera_key)
    parser.add_argument("--data-dir", type=Path, default=os.environ.get("UV_DATA_DIR", "data"))
    parser.add_argument("--models", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="private evidence directory")
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--file", type=Path)
    inputs.add_argument("--rtsp-env", action="store_true", help="read ULYTAU_RTSP_URL")
    parser.add_argument("--synthetic", action="store_true",
                        help="SYNTHETIC input (e.g. deploy/local/synthetic_stop.py): every event is marked synthetic")
    parser.add_argument("--start", type=datetime.fromisoformat, help="file start with UTC offset")
    args = parser.parse_args()
    if args.backend and not args.camera:
        parser.error("--backend requires --camera")
    if not args.backend and not args.config:
        parser.error("standalone mode requires --config")
    config = json.loads(args.config.read_text()) if args.config else {}
    config["source_kind"] = "live" if args.rtsp_env else "file"
    if args.synthetic:
        config["synthetic"] = True
    source = os.environ["ULYTAU_RTSP_URL"] if args.rtsp_env else str(args.file)
    bridge = None
    if args.backend:
        bridge = Bridge(Backend(args.backend, os.environ.get("UV_WORKER_TOKEN")), args.camera, config, args.data_dir)
    stats = run(config, source, args.start, args.models, args.output, bridge)
    print(json.dumps(stats))
    if stats.get("pending_delivery") or stats.get("held_delivery"):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
