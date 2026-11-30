from collections import deque
from math import dist
from statistics import median


class Stillness:
    """Input coordinates and box height must use the same spatial unit."""
    def __init__(self, window=3, jitter=0.06, drift=0.12):
        if window < 1 or not 0 < jitter <= drift:
            raise ValueError("invalid motion parameters")
        self.points = deque(maxlen=window)
        self.jitter, self.drift = jitter, drift
        self.anchor = self.previous = self.since = self.last_at = None

    def update(self, at, point, height):
        if height <= 0 or (self.last_at is not None and at <= self.last_at):
            raise ValueError("invalid motion observation")
        self.last_at = at
        self.points.append(point)
        center = tuple(median(axis) for axis in zip(*self.points))
        if (self.anchor is None or dist(center, self.previous) > self.jitter * height
                or dist(center, self.anchor) > self.drift * height
                or dist(point, self.anchor) > self.drift * height):
            self.anchor = center
            self.since = at
        self.previous = center
        return self.since
