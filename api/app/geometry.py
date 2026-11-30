"""Геометрия зон для сохранения из UI: полилиния → полигон полосы, валидация, пересечения.

Это проверка ввода на стороне API (редактор зон). Решение «ТС в зоне» принимает
domain/geometry (Codex) по полигону, который API отдаёт воркеру в конфиге.
Координаты нормированы 0..1; для изотропного смещения x масштабируется на aspect (w/h).
"""
from __future__ import annotations

import math

Point = tuple[float, float]


def _in_unit(p: Point) -> bool:
    return 0.0 <= p[0] <= 1.0 and 0.0 <= p[1] <= 1.0


def clamp01(p: Point) -> Point:
    return (min(1.0, max(0.0, p[0])), min(1.0, max(0.0, p[1])))


def line_to_polygon(points: list[Point], width: float, side: str, aspect: float) -> list[Point]:
    """Полоса шириной `width` (доля высоты кадра) слева/справа/с обеих сторон от полилинии.

    «Слева» — по ходу рисования линии в экранных координатах (y вниз).
    """
    if len(points) < 2:
        raise ValueError("line_needs_2_points")
    if width <= 0:
        raise ValueError("line_width_positive")
    # в «пиксельное» пространство: (x*aspect, y)
    pts = [(x * aspect, y) for x, y in points]

    def offsets(dist: float) -> list[Point]:
        out: list[Point] = []
        n = len(pts)
        normals = []
        for i in range(n - 1):
            dx, dy = pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]
            ln = math.hypot(dx, dy)
            if ln == 0:
                raise ValueError("line_duplicate_points")
            # левая нормаль при y вниз: (dy, -dx)
            normals.append((dy / ln, -dx / ln))
        for i in range(n):
            if i == 0:
                nx, ny = normals[0]
                scale = 1.0
            elif i == n - 1:
                nx, ny = normals[-1]
                scale = 1.0
            else:
                ax, ay = normals[i - 1]
                bx, by = normals[i]
                mx, my = ax + bx, ay + by
                ml = math.hypot(mx, my)
                if ml < 1e-9:
                    nx, ny, scale = ax, ay, 1.0
                else:
                    nx, ny = mx / ml, my / ml
                    cos = nx * ax + ny * ay
                    scale = min(1.0 / max(cos, 1e-6), 3.0)  # ограничение митры
            out.append((pts[i][0] + nx * dist * scale, pts[i][1] + ny * dist * scale))
        return out

    if side == "left":
        a, b = pts, offsets(width)
    elif side == "right":
        a, b = pts, offsets(-width)
    elif side == "both":
        a, b = offsets(width / 2), offsets(-width / 2)
    else:
        raise ValueError("line_side_invalid")
    poly = list(a) + list(reversed(b))
    return [clamp01((x / aspect, y)) for x, y in poly]


def _orient(a: Point, b: Point, c: Point) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _on_segment(a: Point, b: Point, c: Point) -> bool:
    return min(a[0], b[0]) - 1e-12 <= c[0] <= max(a[0], b[0]) + 1e-12 and min(a[1], b[1]) - 1e-12 <= c[1] <= max(
        a[1], b[1]
    ) + 1e-12


def segments_intersect(p1: Point, p2: Point, q1: Point, q2: Point) -> bool:
    d1, d2 = _orient(q1, q2, p1), _orient(q1, q2, p2)
    d3, d4 = _orient(p1, p2, q1), _orient(p1, p2, q2)
    if ((d1 > 0 > d2) or (d1 < 0 < d2)) and ((d3 > 0 > d4) or (d3 < 0 < d4)):
        return True
    if d1 == 0 and _on_segment(q1, q2, p1):
        return True
    if d2 == 0 and _on_segment(q1, q2, p2):
        return True
    if d3 == 0 and _on_segment(p1, p2, q1):
        return True
    if d4 == 0 and _on_segment(p1, p2, q2):
        return True
    return False


def point_in_polygon(pt: Point, poly: list[Point]) -> bool:
    x, y = pt
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            xin = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if x < xin:
                inside = not inside
    return inside


def _edges(poly: list[Point]):
    n = len(poly)
    return [(poly[i], poly[(i + 1) % n]) for i in range(n)]


def polygon_area(poly: list[Point]) -> float:
    s = 0.0
    for (x1, y1), (x2, y2) in _edges(poly):
        s += x1 * y2 - x2 * y1
    return abs(s) / 2


def is_simple(poly: list[Point]) -> bool:
    edges = _edges(poly)
    n = len(edges)
    for i in range(n):
        for j in range(i + 1, n):
            if j == i + 1 or (i == 0 and j == n - 1):
                continue
            if segments_intersect(*edges[i], *edges[j]):
                return False
    return True


def validate_polygon(poly: list[Point]) -> None:
    if len(poly) < 3:
        raise ValueError("polygon_needs_3_points")
    if len(poly) > 64:
        raise ValueError("polygon_too_many_points")
    if not all(_in_unit(p) for p in poly):
        raise ValueError("points_out_of_frame")
    if not is_simple(poly):
        raise ValueError("polygon_self_intersects")
    if polygon_area(poly) < 1e-5:
        raise ValueError("polygon_degenerate")


def polygons_intersect(a: list[Point], b: list[Point]) -> bool:
    for e1 in _edges(a):
        for e2 in _edges(b):
            if segments_intersect(*e1, *e2):
                return True
    return point_in_polygon(a[0], b) or point_in_polygon(b[0], a)
