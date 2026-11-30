from dataclasses import dataclass
from .tariff import nonnegative


@dataclass(frozen=True)
class YellowSettings:
    threshold_ms: int = 120_000
    fix_ms: int = 60_000

    def __post_init__(self):
        nonnegative(self.threshold_ms, "threshold_ms")
        if nonnegative(self.fix_ms, "fix_ms") == 0:
            raise ValueError("fix_ms must be positive")


class YellowVisit:
    def __init__(self, entered_at, settings=YellowSettings()):
        self.entered_at = entered_at
        self.settings = settings
        self.detected_at = None
        self.state = "in_zone"
        self.last_at = entered_at
        self.closed = False

    def _advance(self, at):
        if self.closed or at < self.last_at:
            raise ValueError("closed visit or timestamp regression")
        self.last_at = at

    def inside(self, at, still_since):
        self._advance(at)
        if not self.entered_at <= still_since <= at:
            raise ValueError("invalid stillness interval")
        if self.state == "in_zone" and at - still_since > self.settings.threshold_ms:
            self.detected_at = at
            self.state = "detected"
            return "yellow.detected"
        if self.state == "detected" and at >= self.detected_at + self.settings.fix_ms:
            self.state = "fixed"
            return "yellow.fixed"
        return None

    def leave(self, at):
        self._advance(at)
        self.closed = True
        if self.state == "detected":
            if at <= self.detected_at + self.settings.fix_ms:
                self.state = "resolved"
                return "yellow.resolved"
            # No inside frame at/after deadline, so no evidence for a fine.
            self.state = "uncertain"
            return "visit.uncertain"
        return None

    def interrupt(self):
        self.closed = True
        if self.state != "fixed":
            self.state = "uncertain"
