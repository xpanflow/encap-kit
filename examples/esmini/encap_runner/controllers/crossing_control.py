# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Shared straight-crossing AEB policy and observation adapter."""

from dataclasses import dataclass
from math import cos, hypot, isfinite, sin

from encap_kit.metrics.visibility import Box, Pose, SensorConfig, visibility


@dataclass(frozen=True)
class Settings:
    reaction_s: float = 0.55
    max_decel_mps2: float = 5.0
    jerk_mps3: float = 15.0
    horizon_s: float = 1.5

    def __post_init__(self) -> None:
        if not isfinite(self.reaction_s) or self.reaction_s < 0:
            raise ValueError("Reaction time must be finite and nonnegative")
        for name in ("max_decel_mps2", "jerk_mps3", "horizon_s"):
            value = getattr(self, name)
            if not isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be finite and positive")


@dataclass(frozen=True)
class VehicleState:
    x_m: float
    y_m: float
    vx_mps: float
    vy_mps: float
    yaw_rad: float
    length_m: float
    width_m: float

    @property
    def speed(self) -> float:
        return hypot(self.vx_mps, self.vy_mps)

    @property
    def extents(self) -> tuple[float, float]:
        """World-axis half extents for straight CCCscp approaches."""
        c, s = abs(cos(self.yaw_rad)), abs(sin(self.yaw_rad))
        return ((c * self.length_m + s * self.width_m) / 2,
                (s * self.length_m + c * self.width_m) / 2)


def time_to_overlap(ego: VehicleState, target: VehicleState, horizon: float) -> float | None:
    enter, leave = 0.0, horizon
    bounds = zip(ego.extents, target.extents, strict=True)
    separations = (target.x_m - ego.x_m, target.y_m - ego.y_m)
    speeds = (target.vx_mps - ego.vx_mps, target.vy_mps - ego.vy_mps)
    for separation, relative_speed, (ego_bound, target_bound) in zip(separations, speeds, bounds, strict=True):
        bound = ego_bound + target_bound
        if abs(relative_speed) < 1e-8:
            if abs(separation) > bound:
                return None
            continue
        near, far = sorted(((-bound - separation) / relative_speed, (bound - separation) / relative_speed))
        enter, leave = max(enter, near), min(leave, far)
        if enter > leave:
            return None
    return enter


def _pose(base) -> Pose | None:
    if base is None or not base.HasField("position") or not base.HasField("orientation"):
        return None
    try:
        return Pose((base.position.x, base.position.y, base.position.z), base.orientation.yaw)
    except ValueError:
        return None


def _box(base) -> Box | None:
    pose = _pose(base)
    if pose is None or not base.HasField("dimension"):
        return None
    try:
        return Box(pose, (base.dimension.length, base.dimension.width, base.dimension.height))
    except ValueError:
        return None


def _vehicle(base) -> VehicleState | None:
    if base is None or not all(base.HasField(name) for name in ("position", "orientation", "velocity", "dimension")):
        return None
    values = (base.position.x, base.position.y, base.velocity.x, base.velocity.y,
              base.orientation.yaw, base.dimension.length, base.dimension.width)
    if all(map(isfinite, values)) and min(base.dimension.length, base.dimension.width) > 0:
        return VehicleState(*values)
    return None


def _bases(gt, roles: dict) -> dict:
    by_id = {}
    for obj in gt.moving_object:
        if obj.HasField("id"):
            identity = obj.id.value
            by_id[identity] = obj.base if identity not in by_id and obj.HasField("base") else None
    return {role: by_id.get(identity) for role, identity in roles.items()}


def observe_target(gt, roles: dict, sensor: SensorConfig, mode: str, *, target_role: str = "GVT") -> tuple:
    """Resolve the declared bodies and forward a state only if the observation permits it."""
    bodies = _bases(gt, roles)
    ego, target = bodies["VUT"], bodies[target_role]
    blockers = {role: _box(body) for role, body in bodies.items() if role not in ("VUT", target_role)}
    return observe_bodies(ego, target, blockers, sensor, mode)


def observe_bodies(ego, target, blockers: dict, sensor: SensorConfig, mode: str) -> tuple:
    """Separate the pose-based visibility calculation from the delivered kinematics."""
    sight = visibility(sensor, _pose(ego), _box(target), blockers)
    ego_state, target_state = _vehicle(ego), _vehicle(target)
    detected = sight.passes_threshold and target_state is not None
    allowed = mode == "truth" or detected
    return ego_state, target_state, sight, detected, target_state if allowed else None


class AebController:
    """A latched brake policy with access only to ego and the delivered target."""

    def __init__(self, settings: Settings, enabled: bool, step_s: float = 0.01) -> None:
        self.settings, self.enabled = settings, enabled
        self.step_s = step_s
        self.trigger_s = self.first_command_s = None
        self.decel = 0.0

    def tick(self, time_s: float, ego: VehicleState | None, observed: VehicleState | None,
             *, active: bool) -> tuple[float | None, float | None]:
        if ego is None:
            return None, None
        ttc = time_to_overlap(ego, observed, self.settings.horizon_s) if observed is not None else None
        if self.enabled and self.trigger_s is None and ego.speed > 0.1 and ttc is not None:
            self.trigger_s = time_s
        if active and self.trigger_s is not None and time_s + 1e-6 >= self.trigger_s + self.settings.reaction_s:
            if self.first_command_s is None:
                self.first_command_s = time_s
            self.decel = min(self.settings.max_decel_mps2, self.decel + self.settings.jerk_mps3 * self.step_s)
            return ttc, max(0.0, ego.speed - self.decel * self.step_s)
        return ttc, None
