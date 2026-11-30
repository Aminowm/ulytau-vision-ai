from dataclasses import dataclass
from math import isfinite

from shapely import LineString, Point, Polygon, box
from shapely.affinity import scale


def normalized(points):
    points = tuple(points)
    if any(len(p) != 2 or not all(0 <= n <= 1 for n in p) for p in points):
        raise ValueError("zone vertices must be normalized")
    return points


def polygon(vertices):
    shape = Polygon(normalized(vertices))
    if not shape.is_valid or shape.area <= 0:
        raise ValueError("invalid zone polygon")
    return shape


def line_band(vertices, side, width, aspect=1.0):
    """Width is a fraction of image height. Left/right refer to the displayed image."""
    if side not in {"left", "right", "both"} or not 0 < width <= 1 or not isfinite(aspect) or aspect <= 0:
        raise ValueError("invalid band settings")
    line = LineString(normalized(vertices))
    if line.length == 0 or not line.is_simple:
        raise ValueError("invalid zone line")
    line = scale(line, xfact=aspect, yfact=1, origin=(0, 0))
    # The image y-axis points down, opposite to Cartesian coordinates.
    if side == "both":
        band = line.buffer(width / 2, cap_style="flat", join_style="mitre", mitre_limit=3)
    else:
        band = line.buffer(width if side == "right" else -width, single_sided=True)
    clipped = scale(band, xfact=1/aspect, yfact=1, origin=(0, 0)).intersection(box(0, 0, 1, 1))
    if clipped.area <= 0:
        raise ValueError("line band outside image")
    return clipped


def validate_disjoint(zones):
    for index, zone in enumerate(zones):
        if any(zone.intersects(other) for other in zones[:index]):
            raise ValueError("intersecting yellow zones")


def foot(bbox):
    x1, y1, x2, y2 = bbox
    if not (0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1):
        raise ValueError("invalid normalized bounding box")
    return (x1 + x2) / 2, y2


@dataclass(frozen=True)
class Crossing:
    kind: str
    at: int  # First sample of the confirmed series
    last_inside: int | None


class Membership:
    def __init__(self, zone, margin=0.003, samples=2):
        if not 0 <= margin < 1 or type(samples) is not int or samples < 1:
            raise ValueError("invalid hysteresis")
        self.inner, self.outer = zone.buffer(-margin), zone.buffer(margin)
        if self.inner.is_empty:
            raise ValueError("zone narrower than entry margin")
        self.samples = samples
        self.inside = False
        self.count = 0
        self.first = self.last_inside = self.previous = None
        self.seen_outside = False

    def update(self, at, xy):
        if self.previous is not None and at <= self.previous:
            raise ValueError("timestamps must increase")
        self.previous = at
        p = Point(xy)
        present = (self.outer if self.inside else self.inner).covers(p)
        if present == self.inside:
            self.count = 0
            if present:
                self.last_inside = at
            elif not self.outer.covers(p):
                self.seen_outside = True
            return None
        if self.count == 0:
            self.first = at
        self.count += 1
        if self.count < self.samples:
            return None
        self.count = 0
        self.inside = present
        if present:
            self.last_inside = at
        else:
            self.seen_outside = True
        return Crossing("entered" if present else "left", self.first, self.last_inside)
