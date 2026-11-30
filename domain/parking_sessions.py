from dataclasses import dataclass
from .tariff import Charge, Tariff, nonnegative, tariff


@dataclass(frozen=True)
class SessionResult:
    entry_ms: int
    exit_ms: int
    real_duration_ms: int
    time_scale: int
    tariff: Tariff
    charge: Charge | None
    review_reason: str | None


class ParkingSession:
    def __init__(self, entry_ms, rates=Tariff(), time_scale=1, known_entry=True):
        self.entry_ms = nonnegative(entry_ms, "entry_ms")
        if nonnegative(time_scale, "time_scale") < 1:
            raise ValueError("time_scale must be positive")
        self.time_scale = time_scale
        self.rates = rates
        self.reason = None if known_entry else "unknown_entry"
        self.closed = False

    def interrupt(self, reason):
        self.reason = self.reason or reason

    def close(self, last_inside_ms):
        if self.closed:
            raise ValueError("session already closed")
        real = nonnegative(last_inside_ms - self.entry_ms, "real_duration_ms")
        charge = None if self.reason else tariff(real * self.time_scale, self.rates.free_ms, self.rates.rate_kzt)
        self.closed = True
        return SessionResult(self.entry_ms, last_inside_ms, real, self.time_scale,
                             self.rates, charge, self.reason)
