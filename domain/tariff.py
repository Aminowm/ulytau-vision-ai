from dataclasses import dataclass


def nonnegative(value, name):
    if type(value) is not int or value < 0:
        raise ValueError(f"{name} must be a non-negative integer")
    return value


@dataclass(frozen=True)
class Tariff:
    free_ms: int = 900_000
    rate_kzt: int = 100
    version: int = 1

    def __post_init__(self):
        for name in ("free_ms", "rate_kzt", "version"):
            nonnegative(getattr(self, name), name)


@dataclass(frozen=True)
class Charge:
    duration_ms: int
    paid_ms: int
    amount_kzt: int


def tariff(duration_ms: int, free_ms: int = 900_000, rate_kzt: int = 100) -> Charge:
    """Shared integer calculation for the worker and the API verifier."""
    nonnegative(duration_ms, "duration_ms")
    nonnegative(free_ms, "free_ms")
    nonnegative(rate_kzt, "rate_kzt")
    paid = max(0, duration_ms - free_ms)
    hours_started = (paid + 3_599_999) // 3_600_000
    return Charge(duration_ms, paid, rate_kzt * hours_started)
