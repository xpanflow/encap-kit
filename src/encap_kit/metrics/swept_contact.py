# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Bound the first contact of two translating and rotating planar rectangles."""

from dataclasses import dataclass
from math import hypot, isfinite, pi, remainder

from .osi import Box
from .turning import Vec2, rotate


CONTACT_VERSION = "swept-yaw-box-1"
SPACE_TOLERANCE_M = 1e-10
LEAF_TIME_S = 1e-7


def _dot(a: Vec2, b: Vec2) -> float:
    return a[0] * b[0] + a[1] * b[1]


def _subtract(a: Vec2, b: Vec2) -> Vec2:
    return a[0] - b[0], a[1] - b[1]


def _gap(a: Box, b: Box) -> tuple[float, Vec2]:
    delta = _subtract(b.center, a.center)
    best = (-float("inf"), (0.0, 0.0))
    for axis in (*a.axes(), *b.axes()):
        projection = _dot(delta, axis)
        gap = abs(projection) - a.radius(axis) - b.radius(axis)
        if gap > best[0]:
            best = gap, axis if projection >= 0 else (-axis[0], -axis[1])
    return best


def _interpolate(a: Box, b: Box, delta_yaw: float, fraction: float) -> Box:
    def blend(start, end):
        return tuple(x + (y - x) * fraction for x, y in zip(start, end, strict=True))

    return Box(blend(a.center, b.center), a.heading + fraction * delta_yaw,
               a.length, a.width, blend(a.velocity, b.velocity))


def _support(box: Box, normal: Vec2) -> tuple[str, Vec2]:
    f, l = (_dot(axis, normal) for axis in box.axes())
    forward = "" if abs(f) <= 1e-8 else "front" if f > 0 else "rear"
    lateral = "" if abs(l) <= 1e-8 else "left" if l > 0 else "right"
    feature = f"{forward}_{lateral}_corner" if forward and lateral else forward or lateral
    x = box.length / 2 if forward == "front" else -box.length / 2 if forward else 0.0
    y = box.width / 2 if lateral == "left" else -box.width / 2 if lateral else 0.0
    dx, dy = rotate((x, y), box.heading)
    return feature, (box.center[0] + dx, box.center[1] + dy)


@dataclass(frozen=True)
class SweptContact:
    status: str
    lower_s: float | None = None
    upper_s: float | None = None
    reason: str | None = None
    gap_m: float | None = None
    normal: Vec2 | None = None
    features: tuple[str, str] | None = None
    support_points_m: tuple[Vec2, Vec2] | None = None
    pose_at_upper: tuple[Box, Box] | None = None


def _valid_box(box: Box) -> bool:
    return all(map(isfinite, (*box.center, *box.velocity, box.heading, box.length, box.width))) and min(
        box.length, box.width
    ) > 0


def first_swept_contact(before: tuple[Box, Box], after: tuple[Box, Box], duration_s: float) -> SweptContact:
    """Return the earliest possible time and a witnessed SAT contact, or a quality state.

    Centers vary linearly and yaw follows the shortest arc between the samples.
    The separating axis at an interval midpoint provides a lower bound on the
    clearance over that interval. Bounds use relative translation and each
    box's corner radius times its maximum angular excursion.
    """
    if not isfinite(duration_s) or duration_s <= 0:
        return SweptContact("unavailable", reason="invalid_sample_interval")
    if not all(map(_valid_box, (*before, *after))):
        return SweptContact("unavailable", reason="invalid_box")
    changes = []
    for a, b in zip(before, after, strict=True):
        if (a.length, a.width) != (b.length, b.width):
            return SweptContact("unavailable", reason="changed_box_dimensions")
        delta = remainder(b.heading - a.heading, 2 * pi)
        if abs(delta) >= pi - 1e-12:
            return SweptContact("unavailable", reason="ambiguous_yaw_arc")
        changes.append(delta)
    relative = _subtract(_subtract(after[1].center, before[1].center), _subtract(after[0].center, before[0].center))
    motion = hypot(*relative) + sum(hypot(a.length, a.width) / 2 * abs(delta)
                                    for a, delta in zip(before, changes, strict=True))

    def sample(fraction: float) -> tuple[Box, Box]:
        return tuple(_interpolate(a, b, delta, fraction) for a, b, delta in zip(before, after, changes, strict=True))

    def witnessed(lower: float, upper: float, boxes: tuple[Box, Box], gap: float, axis: Vec2) -> SweptContact:
        side_a, point_a = _support(boxes[0], axis)
        side_b, point_b = _support(boxes[1], (-axis[0], -axis[1]))
        return SweptContact("contact", lower * duration_s, upper * duration_s, gap_m=gap, normal=axis,
                            features=(side_a, side_b), support_points_m=(point_a, point_b), pose_at_upper=boxes)

    gap, axis = _gap(*before)
    if gap <= SPACE_TOLERANCE_M:
        return witnessed(0.0, 0.0, before, gap, axis)
    stack = [(0.0, 1.0)]
    earliest = None
    while stack:
        lo, hi = stack.pop()
        mid = (lo + hi) / 2
        boxes = sample(mid)
        gap, axis = _gap(*boxes)
        if gap > motion * (hi - lo) / 2 + SPACE_TOLERANCE_M:
            continue
        if (hi - lo) * duration_s > LEAF_TIME_S:
            stack.extend(((mid, hi), (lo, mid)))
            continue
        if earliest is None:
            earliest = lo
        for fraction in (lo, mid, hi):
            candidate = boxes if fraction == mid else sample(fraction)
            signed, normal = _gap(*candidate)
            if signed <= SPACE_TOLERANCE_M:
                return witnessed(earliest, fraction, candidate, signed, normal)
    if earliest is not None:
        return SweptContact("unavailable", earliest * duration_s, duration_s,
                            reason="possible_contact_without_geometric_witness")
    return SweptContact("clear")


def clearance_pair(a: Box, b: Box) -> tuple[Vec2, Vec2] | None:
    """Find closest points on separated rectangles for the signed TST D_y term."""
    if not (_valid_box(a) and _valid_box(b)):
        raise ValueError("Clearance requires finite boxes with positive dimensions")
    if _gap(a, b)[0] <= SPACE_TOLERANCE_M:
        return None

    def corners(box):
        half_x, half_y = box.length / 2, box.width / 2
        points = []
        for x, y in ((half_x, half_y), (-half_x, half_y), (-half_x, -half_y), (half_x, -half_y)):
            dx, dy = rotate((x, y), box.heading)
            points.append((box.center[0] + dx, box.center[1] + dy))
        return points

    def candidates(vertices, polygon):
        for p in vertices:
            for start, end in zip(polygon, (*polygon[1:], polygon[0]), strict=True):
                line = _subtract(end, start)
                fraction = max(0.0, min(1.0, _dot(_subtract(p, start), line) / _dot(line, line)))
                yield p, (start[0] + fraction * line[0], start[1] + fraction * line[1])

    pa, pb = corners(a), corners(b)
    pairs = (*candidates(pa, pb), *((p, q) for q, p in candidates(pb, pa)))
    return min(pairs, key=lambda pair: hypot(*_subtract(*pair)))
