"""Translate observed track/zone crossings into private worker records."""
from collections import deque
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta

from domain.geometry import Membership, foot
from domain.parking_sessions import ParkingSession
from domain.stillness import Stillness
from domain.tariff import Tariff
from domain.yellow_fsm import YellowSettings, YellowVisit
from cv.evidence.store import event_identifier, identifier, synthetic_mark, timestamp
from cv.plate.kz_format import observed_plate, voting


@dataclass
class Sample:
    frame: object
    track: int
    bbox: tuple
    reading: object
    plate: str | None
    votes: int

    def plate_fields(self):
        return dict(status="read" if self.plate else "unreadable", text=self.plate,
                    raw=self.reading.raw, confidence=self.reading.confidence, votes=self.votes)


class ZoneVisit:
    def __init__(self, camera, epoch, config, zone, shape, identity, store):
        self.camera, self.epoch, self.config = camera, epoch, config
        self.zone, self.identity, self.store = zone, identity, store
        self.shape = shape
        self.membership = Membership(shape, config.get("margin", .003), config.get("confirm_frames", 2))
        self.pending = deque(maxlen=self.membership.samples)
        self.last = self.last_inside = None
        self.visit = self.entry = self.detected = None
        self.model = None
        self.motion = Stillness(**config.get("motion", {}))
        self.restored = None
        self.votes = voting(self.config)
        self.plate = (None, 0)
        self.missing = False
        self.suspended = None  # последний наблюдённый сэмпл перед кратким пропуском (Y, в пределах grace_ms)
        self.departure_view = None
        self.recent = deque(maxlen=8)

    def evidence(self, sample):
        result = [self.store.frame(sample.frame)]
        if sample.reading.crop is not None:
            result.append(self.store.image(sample.reading.crop, "plate_crop", sample.frame.utc))
        return result

    def emit(self, kind, sample, payload, evidence=None):
        event = dict(schema="ulytau.event.v1", event_id=event_identifier(sample.frame.utc, self.camera, self.epoch,
                     self.identity, self.visit, kind, sample.frame.ms, payload.get("reason")), type=kind, camera_id=self.camera,
                     camera_epoch=self.epoch, zone_id=self.zone["id"], zone_version=self.zone["version"],
                     settings_version=self.config["settings_version"], visit_id=self.visit,
                     observed_at=timestamp(sample.frame.utc), media_time_ms=sample.frame.ms,
                     source_kind=self.config["source_kind"], time_scale=self.config.get("time_scale", 1),
                     track=dict(track_id=sample.track, bbox=sample.bbox), plate=sample.plate_fields(),
                     evidence=self.evidence(sample) if evidence is None else evidence, payload=payload,
                     **synthetic_mark(self.config))
        self.store.record(event)

    def enter(self, first):
        if self.restored:
            saved, self.restored = self.restored, None
            self.visit = saved["visit"]
            self.entry = (first.frame.ms, saved["entry_at"], saved["entry_evidence"])
            rates = Tariff(**saved["tariff"])
            self.model = ParkingSession(first.frame.ms, rates, saved["time_scale"])
            self.model.interrupt("stream_gap")
            self.emit("visit.uncertain", first, dict(reason="stream_gap", gap_from=saved["last_at"],
                                                     gap_to=timestamp(first.frame.utc)))
            return
        self.visit = identifier(self.camera, self.epoch, self.identity, self.zone["id"], first.frame.ms)
        self.entry = (first.frame.ms, timestamp(first.frame.utc), self.evidence(first))
        if self.config["module"] == "yellow":
            self.model = YellowVisit(first.frame.ms, YellowSettings(
                self.config.get("threshold_s", 120)*1000, self.config.get("fix_window_s", 60)*1000))
        else:
            rates = Tariff(self.config.get("free_ms", 900000), self.config.get("rate_kzt", 100),
                           self.config["settings_version"])
            self.model = ParkingSession(first.frame.ms, rates, self.config.get("time_scale", 1),
                                        self.membership.seen_outside)
        self.emit("visit.entered", first, dict(entered_at=self.entry[1]), self.entry[2])
        if isinstance(self.model, ParkingSession) and self.model.reason:
            self.uncertain(first, first, self.model.reason)

    def uncertain(self, sample, last, reason):
        self.emit("visit.uncertain", sample, dict(reason=reason, gap_from=timestamp(last.frame.utc),
                                                  gap_to=timestamp(sample.frame.utc)))

    def suspend(self, reason, at_frame):
        """Краткий пропуск идентичности (M11). Открытый визит Y не закрывается: решений нет, пока реестр
        однозначно не вернёт ту же идентичность в пределах grace_ms. Иначе — окончательный interrupt()
        при истечении grace_ms, конце потока или разрыве. Парковка и визит без модели — как раньше."""
        if self.visit and isinstance(self.model, YellowVisit) and not self.model.closed and not self.missing:
            if self.suspended is None:
                self.suspended = self.last
                if self.model.state == "in_zone":
                    # Before detection, 120 seconds must be continuously observed.
                    # An occlusion cannot contribute unobserved stillness time.
                    self.motion = Stillness(**self.config.get("motion", {}))
            return
        self.interrupt(reason, at_frame)

    def interrupt(self, reason, at_frame=None):
        self.suspended = None
        self.pending.clear()
        self.membership.count = 0
        if not self.membership.inside:
            self.membership.seen_outside = False
        self.motion = Stillness(**self.config.get("motion", {}))
        self.recent.clear()
        if self.visit and self.last and not self.missing:
            # The gap end can be later than the last image. Keep its real capture time.
            self.emit("visit.uncertain", self.last, dict(reason=reason,
                      gap_from=timestamp(self.last.frame.utc),
                      gap_to=timestamp(at_frame.utc) if at_frame else None))
            if isinstance(self.model, ParkingSession):
                self.model.interrupt(reason)
            elif self.model and self.model.state == "detected":
                self.model.interrupt()
        self.missing = True

    def inside(self, sample):
        self.last_inside = sample
        if isinstance(self.model, ParkingSession) and self.config["source_kind"] == "live":
            self.store.checkpoint(self.camera, self.epoch, dict(visit=self.visit,
                zone_id=self.zone["id"], zone_version=self.zone["version"],
                settings_version=self.config["settings_version"], bbox=sample.bbox, plate=sample.plate,
                last_at=timestamp(sample.frame.utc), entry_at=self.entry[1], entry_evidence=self.entry[2],
                tariff=asdict(self.model.rates), time_scale=self.model.time_scale))
        if not isinstance(self.model, YellowVisit) or self.model.closed:
            return
        frame = sample.frame
        xy = foot(sample.bbox)
        h, w = frame.image.shape[:2]
        since = self.motion.update(frame.ms, (xy[0]*w, xy[1]*h),
                                   (sample.bbox[3]-sample.bbox[1])*h)
        transition = self.model.inside(frame.ms, since)
        if not transition:
            return
        evidence = self.evidence(sample)
        read_on_frame = observed_plate(sample.reading, self.config)
        candidates = [s for s in self.recent if 0 <= frame.ms-s.frame.ms <= 800 and
                      s.reading.crop is not None and s.plate and observed_plate(s.reading, self.config, baseline_minimum=0.) == s.plate]
        if candidates:
            best = max(candidates, key=lambda s: s.reading.confidence*s.reading.sharpness)
            if best.frame.ms != frame.ms:
                evidence.append(self.store.image(best.reading.crop, "plate_crop", best.frame.utc))
        if transition == "yellow.detected":
            self.detected = (timestamp(frame.utc), evidence, read_on_frame)
            payload = dict(still_since=timestamp(frame.utc-timedelta(milliseconds=frame.ms-since)),
                           threshold_s=self.config.get("threshold_s", 120))
        else:
            when, first_evidence, first_text = self.detected
            evidence = first_evidence + evidence
            payload = dict(detected_at=when, fixed_at=timestamp(frame.utc),
                           fix_window_s=self.config.get("fix_window_s", 60),
                           evidence_incomplete=not (first_text and first_text == read_on_frame == sample.plate))
        self.emit(transition, sample, payload, evidence)

    def leave(self, first_outside):
        end = self.last_inside
        if isinstance(self.model, ParkingSession):
            # The first confirmed outside observation is the witnessed exit.
            # The preceding inside frame only bounds the crossing from below.
            end = first_outside
            result = self.model.close(end.frame.ms)
            self.departure_view = dict(status="closed" if result.charge else "uncertain",
                                       duration_ms=result.real_duration_ms, time_scale=result.time_scale,
                                       amount_kzt=result.charge.amount_kzt if result.charge else None)
            if result.charge is not None:
                self.emit("parking.session_closed", end, dict(entry_at=self.entry[1],
                          exit_at=timestamp(end.frame.utc), **asdict(result.charge),
                          real_duration_ms=result.real_duration_ms, tariff=asdict(result.tariff)),
                          self.entry[2] + self.evidence(end))
        elif not self.model.closed:
            transition = self.model.leave(first_outside.frame.ms)
            if transition == "yellow.resolved":
                self.emit(transition, first_outside, dict(detected_at=self.detected[0],
                          left_at=timestamp(first_outside.frame.utc)))
            elif transition == "visit.uncertain":
                self.uncertain(first_outside, end, "identity_lost")
        if isinstance(self.model, YellowVisit):
            self.departure_view = dict(status="passed" if self.model.state == "in_zone" else self.model.state,
                                       still_ms=None)
        left = first_outside
        elapsed = left.frame.utc - datetime.fromisoformat(self.entry[1])
        duration_ms = elapsed // timedelta(milliseconds=1)
        self.emit("visit.left", left, dict(entered_at=self.entry[1], left_at=timestamp(left.frame.utc),
                  duration_ms=duration_ms), self.entry[2] + self.evidence(left))
        self.store.retire(self.visit)
        self.visit = self.model = self.entry = self.detected = self.last_inside = None
        self.recent.clear()
        self.motion = Stillness(**self.config.get("motion", {}))

    def voted(self, sample):
        previous = self.plate
        self.plate = self.votes.observe(sample.reading, sample.frame.ms, sample.track)
        voted = replace(sample, plate=self.plate[0], votes=self.plate[1])
        if self.visit and self.plate[0] != previous[0]:
            self.emit("plate.updated", voted, {})
        self.recent.append(voted)
        return voted

    def observe(self, sample):
        self.departure_view = None
        self.suspended = None  # идентичность однозначно вернулась в пределах grace_ms: продолжаем визит
        if self.missing and self.visit:
            self.uncertain(replace(sample, plate=self.plate[0], votes=self.plate[1]),
                           self.last, "identity_lost")
        self.missing = False
        self.pending.append(sample)
        crossing = self.membership.update(sample.frame.ms, foot(sample.bbox))
        if crossing and crossing.kind == "entered":
            self.votes = voting(self.config)
            self.plate = (None, 0)
            self.recent.clear()
            for index, observed in enumerate(self.pending):
                sample = self.voted(observed)
                if index == 0:
                    self.enter(sample)
                self.inside(sample)
        elif crossing:
            self.leave(replace(self.pending[0], plate=self.plate[0], votes=self.plate[1]))
        elif self.membership.inside and self.membership.count == 0:
            sample = self.voted(sample)
            self.inside(sample)
        elif self.visit:
            sample = replace(sample, plate=self.plate[0], votes=self.plate[1])
        self.last = sample
