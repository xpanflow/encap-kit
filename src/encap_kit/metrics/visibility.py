# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Geometry-only visibility for engineering reference controllers."""

from dataclasses import dataclass
from itertools import product
from math import atan2, cos, hypot, isfinite, radians, sin
from collections.abc import Mapping


Vec3 = tuple[float, float, float]
ANGLE_EPSILON_RAD = 1e-12
SAMPLE_INSET = 0.45
SAMPLE_COUNT = 9


@dataclass(frozen=True)
class Pose:
    """World center in metres and yaw in radians, positive from x toward y."""

    center_m: Vec3
    yaw_rad: float

    def __post_init__(self) -> None:
        if len(self.center_m) != 3 or not all(map(isfinite, (*self.center_m, self.yaw_rad))):
            raise ValueError("Pose requires a finite center and yaw")

    def to_world(self, point: Vec3) -> Vec3:
        x, y, z = point
        cx, cy, cz = self.center_m
        c, s = cos(self.yaw_rad), sin(self.yaw_rad)
        return cx + c * x - s * y, cy + s * x + c * y, cz + z

    def to_local(self, point: Vec3) -> Vec3:
        cx, cy, cz = self.center_m
        x, y, z = point[0] - cx, point[1] - cy, point[2] - cz
        c, s = cos(self.yaw_rad), sin(self.yaw_rad)
        return c * x + s * y, -s * x + c * y, z


@dataclass(frozen=True)
class Box:
    """Yaw-oriented opaque box with length, width and height in metres."""

    pose: Pose
    dimensions_m: Vec3

    def __post_init__(self) -> None:
        if len(self.dimensions_m) != 3 or not all(isfinite(v) and v > 0 for v in self.dimensions_m):
            raise ValueError("Box requires three finite positive dimensions")

    def samples(self) -> list[Vec3]:
        offsets = product(*((-size * SAMPLE_INSET, size * SAMPLE_INSET) for size in self.dimensions_m))
        return [self.pose.center_m, *(self.pose.to_world(offset) for offset in offsets)]


@dataclass(frozen=True)
class SensorConfig:
    name: str = "crossing-front-example-v1"
    mount_m: Vec3 = (1.70, 0.0, 0.35)
    yaw_deg: float = 0.0
    horizontal_fov_deg: float = 160.0
    vertical_fov_deg: float = 60.0
    min_range_m: float = 0.25
    max_range_m: float = 120.0
    min_visible_samples: int = 3

    def __post_init__(self) -> None:
        if (not self.name or len(self.mount_m) != 3 or
                not all(map(isfinite, (*self.mount_m, self.yaw_deg, self.horizontal_fov_deg,
                                      self.vertical_fov_deg, self.min_range_m, self.max_range_m)))):
            raise ValueError("Sensor requires a name and finite geometry")
        if not (0 < self.horizontal_fov_deg <= 360 and 0 < self.vertical_fov_deg <= 180):
            raise ValueError("Sensor fields of view must be in (0, 360] and (0, 180] degrees")
        if not (0 <= self.min_range_m < self.max_range_m):
            raise ValueError("Sensor range requires 0 <= minimum < maximum")
        if type(self.min_visible_samples) is not int or not 1 <= self.min_visible_samples <= SAMPLE_COUNT:
            raise ValueError(f"At least 1 and at most {SAMPLE_COUNT} visible samples are required")


FRONT_EXAMPLE = SensorConfig()


@dataclass(frozen=True)
class Visibility:
    state: str
    in_view_samples: int = 0
    blocked_samples: int = 0
    visible_samples: int = 0
    visible_fraction: float | None = None
    passes_threshold: bool = False
    quality_issue: str | None = None


def ray_blocked(origin: Vec3, target: Vec3, body: Box) -> bool:
    """Test the segment in the body's local coordinates, excluding the target endpoint."""
    start = body.pose.to_local(origin)
    end = body.pose.to_local(target)
    enter, leave = 0.0, 1.0
    for a, b, size in zip(start, end, body.dimensions_m, strict=True):
        half, delta = size / 2, b - a
        if delta == 0:
            if abs(a) > half:
                return False
            continue
        low, high = sorted(((-half - a) / delta, (half - a) / delta))
        enter, leave = max(enter, low), min(leave, high)
        if enter > leave:
            return False
    return enter < 1.0


def _in_view(sensor: SensorConfig, mount: Pose, sample: Vec3) -> bool:
    x, y, z = mount.to_local(sample)
    planar = hypot(x, y)
    distance = hypot(planar, z)
    return (
        sensor.min_range_m <= distance <= sensor.max_range_m
        and abs(atan2(y, x)) <= radians(sensor.horizontal_fov_deg / 2) + ANGLE_EPSILON_RAD
        and abs(atan2(z, planar)) <= radians(sensor.vertical_fov_deg / 2) + ANGLE_EPSILON_RAD
    )


def visibility(sensor: SensorConfig, ego: Pose | None, target: Box | None,
               occluders: Mapping[str, Box | None]) -> Visibility:
    """Evaluate fixed target samples. Pass a missing box for each unresolved occluder."""
    if ego is None:
        return Visibility("unavailable", quality_issue="missing_sensor_pose")
    if target is None:
        return Visibility("unavailable", quality_issue="missing_target_geometry")
    for role, box in sorted(occluders.items()):
        if box is None:
            return Visibility("unavailable", quality_issue=f"missing_occluder_geometry:{role}")

    mount = Pose(ego.to_world(sensor.mount_m), ego.yaw_rad + radians(sensor.yaw_deg))
    candidates = [sample for sample in target.samples() if _in_view(sensor, mount, sample)]
    boxes = tuple(box for box in occluders.values() if box is not None)
    blocked = sum(any(ray_blocked(mount.center_m, point, box) for box in boxes) for point in candidates)
    clear = len(candidates) - blocked
    if not candidates:
        state = "outside_view"
    elif clear == 0:
        state = "fully_occluded"
    elif clear == SAMPLE_COUNT:
        state = "clear"
    else:
        state = "partial"
    return Visibility(state, len(candidates), blocked, clear, clear / SAMPLE_COUNT,
                      clear >= sensor.min_visible_samples)
