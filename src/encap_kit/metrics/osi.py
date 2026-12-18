# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Immutable per-job measurements for fixed-heading OSI runs."""

from __future__ import annotations

from dataclasses import dataclass, replace
from hashlib import sha256
from math import cos, hypot, isfinite, pi, remainder, sin
from typing import TYPE_CHECKING

from ..scenarios.crossing import FAMILY
from ..scenarios.longitudinal import CCRS
from ..scenarios.pedestrian import PEDESTRIAN_FAMILIES, PEDESTRIAN_KPI_VERSION, PEDESTRIAN_NOMINAL_TOLERANCE_M
from ..scenarios.turn_matrix import TURN_MATRIX_VERSION
from .road_edge import ROAD_KPI_VERSION
from ..contracts import FcwObservation, JobMeasurements, LongitudinalMeasurement, PedestrianObservation

if TYPE_CHECKING:
    from osi3.osi_groundtruth_pb2 import GroundTruth
    from osi3.osi_object_pb2 import MovingObject

    from ..scenarios.catalog import ScenarioManifest


KPI_VERSION = "cccscp-osi-1"
CCRS_KPI_VERSION = "ccrs-osi-1"
MIXED_KPI_VERSION = f"{KPI_VERSION}+{CCRS_KPI_VERSION}"
_SAMPLE_NS = 10_000_000
_TIME_TOLERANCE_NS = 1_000   # esmini serializes simulation time to integer nanoseconds.
Vec2 = tuple[float, float]


@dataclass(frozen=True)
class Box:
    center: Vec2
    heading: float
    length: float
    width: float
    velocity: Vec2

    @property
    def speed(self) -> float:
        return hypot(*self.velocity)

    def axes(self) -> tuple[Vec2, Vec2]:
        c, s = cos(self.heading), sin(self.heading)
        return (c, s), (-s, c)

    def radius(self, axis: Vec2) -> float:
        forward, left = self.axes()
        return (self.length * abs(_dot(forward, axis)) + self.width * abs(_dot(left, axis))) / 2


@dataclass(frozen=True)
class Contact:
    frames: tuple[int, int]
    time_s: float
    speed_kmh: float
    relative_speed_kmh: float | None = None


@dataclass(frozen=True)
class KpiAccumulator:
    case_id: str
    job_id: str
    testbench_id: str
    versions: tuple[tuple[str, str], ...]
    role_ids: tuple[int, int]
    finish_ns: int
    nominal_evidence: str
    family_id: str = FAMILY
    frame_digests: tuple[bytes, ...] = ()
    last_ns: int | None = None
    boxes: tuple[Box, Box] | None = None
    contact: Contact | None = None
    problem: str | None = None
    longitudinal: LongitudinalMeasurement | None = None
    fcw: FcwObservation | None = None
    pedestrian_observation: PedestrianObservation | None = None

    @property
    def last_frame(self) -> int | None:
        return len(self.frame_digests) - 1 if self.frame_digests else None


def begin_kpi(job: ScenarioManifest) -> KpiAccumulator:
    """Start at t=0 from a closed-loop manifest with runtime roles and nominal evidence."""
    family_id = job.get("family_id", FAMILY)
    pedestrian = family_id in PEDESTRIAN_FAMILIES
    target_role = "EPT" if pedestrian else "GVT"
    roles = (job["roles"].get("VUT"), job["roles"].get(target_role))
    if not all(type(role) is int and role >= 0 for role in roles) or roles[0] == roles[1]:
        raise ValueError(f"KPI requires distinct nonnegative VUT and {target_role} OSI IDs")
    if job["purpose"] != "closed_loop" or job["osi_version"] != "3.5.0":
        raise ValueError("KPI requires a closed-loop OSI 3.5.0 manifest")
    algorithms = {FAMILY: KPI_VERSION, CCRS: CCRS_KPI_VERSION,
                  **dict.fromkeys(PEDESTRIAN_FAMILIES, PEDESTRIAN_KPI_VERSION)}
    if family_id not in algorithms:
        raise ValueError(f"KPI does not support family {family_id!r}")
    algorithm = algorithms[family_id]
    selected = job["versions"]["kpi_algorithm"].split("+")
    if (algorithm not in selected or len(set(selected)) != len(selected)
            or set(selected) - {*algorithms.values(), TURN_MATRIX_VERSION, ROAD_KPI_VERSION}):
        raise ValueError(f"KPI manifest must use {algorithm}")
    duration = job["duration_s"]
    if not isfinite(duration) or duration <= 0:
        raise ValueError("KPI requires a positive finite collection window")
    if family_id == CCRS:
        contact = job.get("nominal_ccrs_contact_s")
        if not job["nominal_evidence"] or type(contact) not in (int, float) or not 0 <= contact <= duration:
            raise ValueError("CCRs KPI requires a passing nominal trace and its first-contact time")
    elif pedestrian:
        error = job.get("nominal_pedestrian_error_m")
        if not job["nominal_evidence"] or type(error) not in (int, float) or not 0 <= error <= PEDESTRIAN_NOMINAL_TOLERANCE_M:
            raise ValueError("Pedestrian KPI requires passing nominal H-point synchronization evidence")
    else:
        sync = job.get("nominal_sync_error_s")
        if not job["nominal_evidence"] or type(sync) not in (int, float) or not 0 <= sync <= 0.1:
            raise ValueError("KPI requires passing nominal evidence with synchronization error ≤ 0.1 s")
    return KpiAccumulator(
        job["case_id"], job["job_id"], job["testbench_id"], tuple(sorted(job["versions"].items())),
        roles, round(duration * 1e9), job["nominal_evidence"], family_id,
    )


def _dot(a: Vec2, b: Vec2) -> float:
    return a[0] * b[0] + a[1] * b[1]


def _separation(boxes: tuple[Box, Box], axis: Vec2) -> tuple[float, float]:
    a, b = boxes
    delta = b.center[0] - a.center[0], b.center[1] - a.center[1]
    center = _dot(delta, axis)
    extent = a.radius(axis) + b.radius(axis)
    return center - extent, -center - extent


def _contact_fraction(before: tuple[Box, Box], after: tuple[Box, Box]) -> float | None:
    """Intersect the time intervals when the projected boxes overlap on every SAT axis."""
    start, end = 0.0, 1.0
    for box in before:
        for axis in box.axes():
            for first, last in zip(_separation(before, axis), _separation(after, axis), strict=True):
                if first > 0 and last > 0:
                    return None
                if first > 0:
                    start = max(start, first / (first - last))
                elif last > 0:
                    end = min(end, -first / (last - first))
    return start if start <= end else None


def longitudinal_measurement(ego: Box, target: Box) -> LongitudinalMeasurement:
    """Measure front-to-rear gap and closing speed along the VUT heading."""
    forward, left = ego.axes()
    offset = (target.center[0] - ego.center[0], target.center[1] - ego.center[1])
    gap = _dot(offset, forward) - ego.radius(forward) - target.radius(forward)
    closing_speed = _dot(ego.velocity, forward) - _dot(target.velocity, forward)
    if not isfinite(gap) or not isfinite(closing_speed):
        raise ValueError("Non-finite CCRs gap or closing speed")
    if closing_speed <= 0:
        return LongitudinalMeasurement(gap, closing_speed, None, "not_closing")
    if abs(_dot(offset, left)) > ego.radius(left) + target.radius(left):
        return LongitudinalMeasurement(gap, closing_speed, None, "outside_path")
    if gap < 0:
        return LongitudinalMeasurement(gap, closing_speed, None, "no_forward_gap")
    ttc = gap / closing_speed
    if not isfinite(ttc):
        return LongitudinalMeasurement(gap, closing_speed, None, "undefined")
    return LongitudinalMeasurement(gap, closing_speed, ttc, "defined")


def _box(obj: MovingObject, previous: Box | None) -> Box:
    base = obj.base
    if not all(base.HasField(name) for name in ("position", "orientation", "velocity")):
        raise ValueError("a required role lacks position, orientation or velocity")
    # OSI BaseMoving.position is the bounding-box center, in world coordinates.
    # The rear-axle offset in vehicle_attributes does not shift the envelope.
    x, y = base.position.x, base.position.y
    heading = base.orientation.yaw
    if base.HasField("dimension"):
        length, width = base.dimension.length, base.dimension.width
    elif previous is not None:
        length, width = previous.length, previous.width
    else:
        raise ValueError("a required role lacks initial box dimensions")
    vx, vy = base.velocity.x, base.velocity.y
    if not all(isfinite(v) for v in (x, y, heading, length, width, vx, vy)) or min(length, width) <= 0:
        raise ValueError("non-finite kinematics or invalid box dimensions")
    if previous is not None and (
        (length, width) != (previous.length, previous.width)
        or abs(remainder(heading - previous.heading, 2 * pi)) > 1e-4
    ):
        raise ValueError("Measurements require fixed-size boxes at constant heading in each sample interval")
    return Box((x, y), heading, length, width, (vx, vy))


def _accept_frame(acc: KpiAccumulator, seq: int, gt: GroundTruth, digest: bytes) -> KpiAccumulator:
    if not gt.HasField("timestamp") or not 0 <= gt.timestamp.nanos < 1_000_000_000:
        raise ValueError("missing or invalid OSI timestamp")
    timestamp = gt.timestamp.seconds * 1_000_000_000 + gt.timestamp.nanos
    if abs(timestamp - seq * _SAMPLE_NS) > _TIME_TOLERANCE_NS or (
        acc.last_ns is not None and timestamp <= acc.last_ns
    ):
        raise ValueError(f"timestamp {timestamp} ns is inconsistent with t=0 and 100 Hz")
    if gt.HasField("version"):
        version = gt.version
        if (version.version_major, version.version_minor, version.version_patch) != (3, 5, 0):
            raise ValueError("expected OSI version 3.5.0")
    elif seq == 0:
        raise ValueError("missing first-frame OSI version")

    boxes = []
    for slot, role in enumerate(acc.role_ids):
        matches = [obj for obj in gt.moving_object if obj.HasField("id") and obj.id.value == role]
        if len(matches) != 1:
            raise ValueError(f"expected one moving object for role ID {role}, got {len(matches)}")
        boxes.append(_box(matches[0], acc.boxes[slot] if acc.boxes else None))
    pair = (boxes[0], boxes[1])
    longitudinal = longitudinal_measurement(*pair) if acc.family_id == CCRS else None
    contact = acc.contact
    if acc.boxes is None:
        if _contact_fraction(pair, pair) is not None:
            raise ValueError("VUT and GVT already overlap on the first frame")
    elif contact is None:
        fraction = _contact_fraction(acc.boxes, pair)
        if fraction is not None:
            speed = acc.boxes[0].speed + fraction * (pair[0].speed - acc.boxes[0].speed)
            relative = None
            if longitudinal is not None:
                before = acc.longitudinal.closing_speed_mps
                relative = 3.6 * (before + fraction * (longitudinal.closing_speed_mps - before))
            elif acc.family_id in PEDESTRIAN_FAMILIES:
                # Frontal §5.2 assigns a zero target longitudinal term to perpendicular crossings.
                relative = speed * 3.6
            contact = Contact((seq - 1, seq), (acc.last_ns + fraction * (timestamp - acc.last_ns)) / 1e9,
                              speed * 3.6, relative)
    return replace(acc, frame_digests=acc.frame_digests + (digest,), boxes=pair, last_ns=timestamp,
                   contact=contact, longitudinal=longitudinal)


def step(acc: KpiAccumulator, seq: int, ground_truth: GroundTruth) -> KpiAccumulator:
    """Return the updated state. Invalid data permanently marks the first failed frame."""
    if acc.problem is not None:
        return acc
    try:
        if type(seq) is not int or not 0 <= seq <= len(acc.frame_digests):
            raise ValueError(f"expected frame {len(acc.frame_digests)} or an identical repeat")
        if ground_truth.DESCRIPTOR.full_name != "osi3.GroundTruth":
            raise ValueError("expected a decoded osi3.GroundTruth message")
        digest = sha256(ground_truth.SerializeToString(deterministic=True)).digest()
        if seq < len(acc.frame_digests):
            if digest != acc.frame_digests[seq]:
                raise ValueError("conflicting repeated frame")
            return acc
        return _accept_frame(acc, seq, ground_truth, digest)
    except (AttributeError, ValueError) as exc:
        return replace(acc, problem=f"{acc.case_id} OSI frame {seq}: {exc}")


def measurements(acc: KpiAccumulator, end_reason: str) -> tuple[JobMeasurements, str | None]:
    """Extract eligible measurements only after the complete expected sampling window."""
    observed = {
        "evidence": {"nominal": acc.nominal_evidence},
        "last_frame": acc.last_frame,
        "longitudinal": acc.longitudinal,
        "fcw": acc.fcw,
        "pedestrian_observation": acc.pedestrian_observation,
    }
    if acc.problem:
        return JobMeasurements(**observed), acc.problem
    if end_reason != "completed":
        return JobMeasurements(**observed), None
    if acc.last_ns is None or abs(acc.finish_ns - acc.last_ns) > _TIME_TOLERANCE_NS:
        return JobMeasurements(**observed), f"Incomplete OSI window, expected end at {acc.finish_ns / 1e9:g} s"
    if acc.contact is None:
        return JobMeasurements(avoidance=True, v_impact_kmh=0.0,
                               vrel_impact_kmh=0.0 if acc.family_id == CCRS or acc.family_id in PEDESTRIAN_FAMILIES
                               else None, **observed), None
    return JobMeasurements(
        avoidance=False, v_impact_kmh=acc.contact.speed_kmh, t_impact_s=acc.contact.time_s,
        contact_frames=acc.contact.frames, vrel_impact_kmh=acc.contact.relative_speed_kmh, **observed,
    ), None
