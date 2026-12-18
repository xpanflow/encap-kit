# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Frontal turn paths, rigid-body measurement points and CA 004 turning events."""

from dataclasses import dataclass
from math import acos, ceil, cos, hypot, isfinite, pi, radians, sin


Vec2 = tuple[float, float]
TURN_PATH_VERSION = "frontal-farside-front-axle-1"
# Gauss-Legendre integration on [-1, 1], with the negative nodes reflected.
_QUADRATURE = (
    (0.1834346424956498, 0.3626837833783620),
    (0.5255324099163290, 0.3137066458778873),
    (0.7966664774136267, 0.2223810344533745),
    (0.9602898564975363, 0.1012285362903763),
)


@dataclass(frozen=True)
class TurnProfile:
    """Printed radii in metres and heading changes in degrees."""

    turn_radius_m: float
    clothoid_deg: float
    circle_deg: float
    outer_radius_m: float = 1500.0

    def __post_init__(self) -> None:
        if (not all(isfinite(v) and v > 0 for v in (self.turn_radius_m, self.clothoid_deg,
                                                   self.circle_deg, self.outer_radius_m))
                or self.outer_radius_m <= self.turn_radius_m
                or abs(2 * self.clothoid_deg + self.circle_deg - 90) > .02):
            raise ValueError("Far-side turn requires positive metre radii and a total angle near 90 degrees")


_FAR_SIDE = {
    10: TurnProfile(9.00, 20.62, 48.75),
    15: TurnProfile(11.75, 20.93, 48.14),
    20: TurnProfile(14.75, 21.79, 46.42),
}


@dataclass(frozen=True)
class PathSample:
    arc_m: float
    position_m: Vec2
    heading_rad: float
    curvature_per_m: float
    section: str


@dataclass(frozen=True)
class _Segment:
    name: str
    start: PathSample
    length: float
    k0: float
    k1: float

    def heading(self, distance: float) -> float:
        return self.start.heading_rad + self.k0 * distance + (self.k1 - self.k0) * distance**2 / (2 * self.length)

    def at(self, distance: float) -> PathSample:
        angle = self.heading(distance)
        if self.k0 == self.k1:
            first = self.start.heading_rad
            dx, dy = (sin(angle) - sin(first)) / self.k0, (cos(first) - cos(angle)) / self.k0
        else:
            dx = dy = 0.0
            half = distance / 2
            for node, weight in _QUADRATURE:
                a, b = self.heading(half * (1 - node)), self.heading(half * (1 + node))
                dx += weight * (cos(a) + cos(b))
                dy += weight * (sin(a) + sin(b))
            dx *= half
            dy *= half
        x, y = self.start.position_m
        return PathSample(self.start.arc_m + distance, (x + dx, y + dy), angle,
                          self.k0 + (self.k1 - self.k0) * distance / self.length, self.name)


class TurnPath:
    """A straight, two clothoids and a circular arc referenced to the front axle."""

    def __init__(self, profile: TurnProfile) -> None:
        self.profile = profile
        outer, inner = 1 / profile.outer_radius_m, 1 / profile.turn_radius_m
        length = 2 * radians(profile.clothoid_deg) / (outer + inner)
        circle = profile.turn_radius_m * radians(profile.circle_deg)
        start = PathSample(0.0, (0.0, 0.0), 0.0, outer, "entry_clothoid")
        segments = []
        endpoints = [start]
        for name, distance, before, after in (
            ("entry_clothoid", length, outer, inner), ("circular_arc", circle, inner, inner),
            ("exit_clothoid", length, inner, outer),
        ):
            segment = _Segment(name, start, distance, before, after)
            segments.append(segment)
            start = segment.at(distance)
            endpoints.append(start)
        self._segments = tuple(segments)
        self.connections = tuple(endpoints)

    @classmethod
    def farside(cls, speed_kmh: float) -> "TurnPath":
        speed = 20 if speed_kmh == 25 else speed_kmh
        if speed not in _FAR_SIDE:
            raise ValueError("Frontal far-side path is specified at 10, 15, 20 and 25 km/h")
        return cls(_FAR_SIDE[speed])

    @property
    def length_m(self) -> float:
        return self.connections[-1].arc_m

    def at(self, distance: float) -> PathSample:
        if not isfinite(distance):
            raise ValueError("Turn arc length must be finite")
        if distance < 0:
            return PathSample(distance, (distance, 0.0), 0.0, 0.0, "approach")
        for segment, end in zip(self._segments, self.connections[1:], strict=True):
            if distance <= end.arc_m:
                return segment.at(distance - segment.start.arc_m)
        end = self.connections[-1]
        x, y = end.position_m
        angle, delta = end.heading_rad, distance - end.arc_m
        return PathSample(distance, (x + delta * cos(angle), y + delta * sin(angle)), angle, 0.0, "departure")


def rotate(point: Vec2, heading_rad: float) -> Vec2:
    x, y = point
    c, s = cos(heading_rad), sin(heading_rad)
    return c * x - s * y, s * x + c * y


@dataclass(frozen=True)
class TestFrame:
    """Rigid transform from the test station (TST) to world coordinates."""

    world_origin_m: Vec2
    world_heading_rad: float

    def position(self, world_m: Vec2) -> Vec2:
        return rotate((world_m[0] - self.world_origin_m[0], world_m[1] - self.world_origin_m[1]),
                      -self.world_heading_rad)

    def direction(self, world: Vec2) -> Vec2:
        return rotate(world, -self.world_heading_rad)

    def heading(self, world_heading_rad: float) -> float:
        return (world_heading_rad - self.world_heading_rad + pi) % (2 * pi) - pi


@dataclass(frozen=True)
class PointMotion:
    position_m: Vec2
    velocity_mps: Vec2


def vehicle_point(position: Vec2, velocity: Vec2, heading: float, yaw_rate: float, local: Vec2) -> PointMotion:
    """Transform a point and its instantaneous velocity by rigid planar motion."""
    dx, dy = rotate(local, heading)
    return PointMotion((position[0] + dx, position[1] + dy),
                       (velocity[0] - yaw_rate * dy, velocity[1] + yaw_rate * dx))


@dataclass(frozen=True)
class TrackedPose:
    rear_arc_m: float
    front_arc_m: float
    rear_m: Vec2
    front_m: Vec2
    body_heading_rad: float
    front_tangent_rad: float


def rear_axle_samples(path: TurnPath, wheelbase_m: float, start_m: float, stop_m: float,
                     *, spacing_m: float = 0.05) -> list[TrackedPose]:
    """Integrate the no-lateral-slip rear axle from the prescribed front path."""
    if not all(map(isfinite, (wheelbase_m, start_m, stop_m, spacing_m))) or not (
        wheelbase_m > 0 and spacing_m > 0 and start_m <= 0 < stop_m
    ):
        raise ValueError("Rear axle tracking requires a positive wheelbase, spacing and forward path")

    def derivative(s: float, heading: float) -> float:
        return sin(path.at(s).heading_rad - heading) / wheelbase_m

    first = path.at(start_m)
    rear = (first.position_m[0] - wheelbase_m, first.position_m[1])
    current = TrackedPose(0.0, start_m, rear, first.position_m, 0.0, first.heading_rad)
    samples = [current]
    for boundary in [*(x.arc_m for x in path.connections if start_m < x.arc_m < stop_m), stop_m]:
        start = current.front_arc_m
        count = ceil((boundary - start) / spacing_m)
        for i in range(1, count + 1):
            s = start + (boundary - start) * i / count
            s0, yaw0 = current.front_arc_m, current.body_heading_rad
            step = s - s0
            middle = (s + s0) / 2
            k1 = derivative(s0, yaw0)
            k2 = derivative(middle, yaw0 + step * k1 / 2)
            k3 = derivative(middle, yaw0 + step * k2 / 2)
            k4 = derivative(s, yaw0 + step * k3)
            yaw = yaw0 + step * (k1 + 2 * k2 + 2 * k3 + k4) / 6
            front = path.at(s)
            offset = rotate((wheelbase_m, 0), yaw)
            rear = tuple(a - b for a, b in zip(front.position_m, offset, strict=True))
            arc = current.rear_arc_m + hypot(rear[0] - current.rear_m[0], rear[1] - current.rear_m[1])
            current = TrackedPose(arc, s, rear, front.position_m, yaw, front.heading_rad)
            samples.append(current)
    return samples


def curve_entry(lateral: list[tuple[float, float]]) -> dict:
    """Measure Tsteer from the front edge's TST Y and its backward velocity."""
    if len(lateral) < 2 or any(not isfinite(t) or not isfinite(y) for t, y in lateral):
        return {"status": "missing_input", "reason": "front_edge_trajectory", "time_s": None}
    origin = lateral[0][1]
    for index, (time, y) in enumerate(lateral[1:], 1):
        if abs(y - origin) <= .05:
            continue
        for past in range(index, 0, -1):
            at, position = lateral[past]
            before, previous = lateral[past - 1]
            if at <= before:
                return {"status": "invalid_input", "reason": "front_edge_clock", "time_s": None}
            if abs((position - previous) / (at - before)) < .05:
                return {"status": "defined", "time_s": at, "threshold_frame": index,
                        "backtrack_frame": past, "threshold_time_s": time}
        return {"status": "undefined", "reason": "missing_straight_history", "time_s": None}
    return {"status": "undefined", "reason": "no_curve_entry", "time_s": None}


def turning_ttt(heading_rad: float, yaw_rate_rad_s: float | None, speed_mps: float, dy_m: float) -> dict:
    """CA 004 §3.1.7.2, on the forward branch in the signed test frame."""
    if yaw_rate_rad_s is None or not isfinite(yaw_rate_rad_s):
        return {"status": "missing_input", "reason": "yaw_rate", "time_s": None}
    if not all(map(isfinite, (heading_rad, speed_mps, dy_m))):
        return {"status": "invalid_input", "reason": "test_frame_measurement", "time_s": None}
    if speed_mps <= 0:
        return {"status": "undefined", "reason": "nonpositive_speed", "time_s": None}
    if abs(yaw_rate_rad_s) <= 1e-9:
        return {"status": "undefined", "reason": "zero_yaw_rate", "time_s": None}
    z = cos(heading_rad) - dy_m * yaw_rate_rad_s / speed_mps
    if abs(z) > 1 + 1e-12:
        return {"status": "undefined", "reason": "no_real_solution", "time_s": None}
    signed_heading = heading_rad if yaw_rate_rad_s > 0 else -heading_rad
    seconds = (acos(max(-1.0, min(1.0, z))) - signed_heading) / abs(yaw_rate_rad_s)
    if seconds < -1e-12:
        return {"status": "undefined", "reason": "no_forward_solution", "time_s": None}
    return {"status": "defined", "time_s": max(0, seconds)}
