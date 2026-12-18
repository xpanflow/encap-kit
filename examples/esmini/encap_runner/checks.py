# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Validate the wide CSV produced by esmini's --csv_logger."""

import csv
from dataclasses import dataclass
import math
from pathlib import Path
from typing import NamedTuple


class Pose(NamedTuple):
    x: float
    y: float
    speed: float
    heading: float
    lane: float
    road_s: float
    bb_x: float
    bb_y: float
    length: float
    width: float


_FIELDS = (
    "World_Position_X [m]", "World_Position_Y [m]", "Current_Speed [m/s]",
    "World_Heading_Angle [rad]", "lane_id", "Distance_Travelled_Along_Road_Segment [m]",
    "bb_x [m]", "bb_y [m]",
    "bb_length [m]", "bb_width [m]",
)


def _frames(path: Path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.reader(stream, skipinitialspace=True)
        header = next((r for r in rows if r[:2] == ["Index [-]", "TimeStamp [s]"]), None)
        if header is None:
            raise ValueError("Missing esmini CSV header")
        # esmini appends one block per active entity and a trailing comma.
        columns = [c.removeprefix("#1 ") for c in header if c.startswith("#1 ")]
        name_index = columns.index("Entity_Name [-]")
        indices = [columns.index(field) for field in _FIELDS]
        for row in rows:
            if row and row[-1] == "":
                row.pop()
            if len(row) <= 2 or (len(row) - 2) % len(columns):
                raise ValueError(f"Incomplete entity data at CSV line {rows.line_num}")
            actors = {}
            time = float(row[1])
            if not math.isfinite(time):
                raise ValueError(f"Invalid timestamp at CSV line {rows.line_num}")
            for start in range(2, len(row), len(columns)):
                name = row[start + name_index]
                pose = Pose(*(float(row[start + i]) for i in indices))
                if not name or name in actors or not all(map(math.isfinite, pose)):
                    raise ValueError(f"Invalid state for {name!r} at t={time:.3f}s")
                actors[name] = pose
            yield time, actors


@dataclass(frozen=True)
class CrossingProfile:
    ego_kmh: int = 20
    target_kmh: int = 70
    approach: str = "nearside"
    obstructed: bool = False
    # The oracle derives the ramp from the design's independent target speed requirement.
    ramp_s: float | None = None


@dataclass(frozen=True)
class CcrsProfile:
    ego_kmh: int
    impact_location_pct: int


@dataclass(frozen=True)
class PedestrianProfile:
    ego_kmh: int
    target_kmh: int
    impact_location_pct: int
    geometry: dict


_OBSTRUCTIONS = ("ObstructionLarge", "ObstructionSmall", "ObstructionPassenger")


def _check_parked(actors, sign):
    target_x = sign * 1.75
    distance = 24.0 if sign == 1 else 21.0
    edge = target_x - distance
    for name in _OBSTRUCTIONS:
        parked = actors[name]
        next_edge = parked.x + parked.bb_x + parked.length / 2
        lateral = abs(parked.y + parked.bb_y + 1.75) - parked.width / 2
        if (abs(next_edge - edge) > 0.02 or abs(lateral - (2 if sign == 1 else 5.5)) > 0.02
                or abs(parked.speed) > 0.001 or abs(math.remainder(parked.heading, math.tau)) > 0.01
                or (parked.y + 1.75) * sign >= 0):
            raise ValueError(f"Incorrect Standard obstruction geometry: {name}")
        edge = next_edge - parked.length - 1.0


def _check_crossing(frames, *, ego_kmh=20, target_kmh=70, ramp_s=6, approach="nearside", obstructed=False):
    # Independent oracle using actual trajectory and body data from the engine CSV.
    sign = 1 if approach == "nearside" else -1
    first_time, first = frames[0]
    last_time, last = frames[-1]
    if abs(first_time) > 0.001 or abs(last_time - 16.0) > 0.05:
        raise ValueError(f"Expected the full 0–16s crossing, got {first_time:g}–{last_time:g}s")
    arrivals = {}
    previous_gaps = {}
    previous_time = first_time
    speed_samples = {}
    actor_names = {"VUT", "GVT", *(_OBSTRUCTIONS if obstructed else ())}
    for time, actors in frames:
        if set(actors) != actor_names:
            raise ValueError(f"Unexpected entities at t={time:.3f}s: {sorted(actors)}")
        vut, gvt = actors["VUT"], actors["GVT"]
        if (vut.lane != -1 or abs(vut.y + 1.75) > 0.05
                or abs(math.remainder(vut.heading, math.tau)) > 0.01):
            raise ValueError(f"VUT left its eastbound lane at t={time:.3f}s")
        expected_lane = -1 if sign == 1 or abs(gvt.y) < 6 else 1
        if ((abs(abs(gvt.y) - 6) > 0.001 and gvt.lane != expected_lane)
                or abs(gvt.x - sign * 1.75) > 0.05
                or abs(math.remainder(gvt.heading - sign * math.pi / 2, math.tau)) > 0.01):
            raise ValueError(f"GVT left its {approach} lane at t={time:.3f}s")
        # The CSV omits road IDs. The road-local s changes at each boundary.
        if abs(abs(vut.x) - 6) > 0.001:
            vut_origin = -300 if vut.x < -6 else (-6 if vut.x < 6 else 6)
            if abs(vut.x - vut.road_s - vut_origin) > 0.05:
                raise ValueError(f"VUT wrong road segment at t={time:.3f}s")
        if abs(abs(gvt.y) - 6) > 0.001:
            if sign == -1 and abs(gvt.y) < 6:
                road_s = 6 - gvt.y
            else:
                origin = -300 if gvt.y < -6 else (-6 if gvt.y < 6 else 6)
                road_s = gvt.y - origin
            if abs(gvt.road_s - road_s) > 0.05:
                raise ValueError(f"GVT wrong road segment at t={time:.3f}s")
        target_speed = (target_kmh / 3.6) * min(1.0, max(0.0, (time - 1) / ramp_s))
        if abs(vut.speed - ego_kmh / 3.6) > 0.1 or abs(gvt.speed - target_speed) > 0.25:
            raise ValueError(f"Speed regression at t={time:.3f}s: VUT={vut.speed:g}, GVT={gvt.speed:g} m/s")
        speed_samples[time] = gvt.speed
        if obstructed:
            _check_parked(actors, sign)

        # Use the west-facing GVT side 75% from the rear and the center of the VUT front.
        gaps = {
            "VUT": (vut.x + vut.bb_x + vut.length / 2) - (gvt.x - sign * gvt.bb_y - gvt.width / 2),
            "GVT": sign * (gvt.y - vut.y - vut.bb_y) + gvt.bb_x + gvt.length / 4,
        }
        elapsed = time - previous_time
        if elapsed > 0.051:
            raise ValueError(f"Missing crossing samples near t={time:.3f}s")
        for actor, gap in gaps.items():
            before = previous_gaps.get(actor, gap)
            max_speed = (ego_kmh if actor == "VUT" else target_kmh) / 3.6
            if not -0.001 <= gap - before <= max_speed * elapsed + 0.01:
                raise ValueError(f"{actor} moved discontinuously near t={time:.3f}s")
            if before < 0 <= gap:
                arrivals[actor] = previous_time - before * elapsed / (gap - before)
        previous_gaps, previous_time = gaps, time

    if not (first["VUT"].x < -6 and last["VUT"].x > 6 and
            sign * first["GVT"].y < -6 and sign * last["GVT"].y > 6):
        raise ValueError("Both vehicles must traverse the junction from entry to exit")
    if len(arrivals) != 2 or any(abs(t - 12.0) > 0.1 for t in arrivals.values()):
        raise ValueError(f"Expected nominal reference-point crossings near t=12s, got {arrivals}")
    sync_error = abs(arrivals["VUT"] - arrivals["GVT"])
    if sync_error > 0.1:
        raise ValueError(f"SCP timing error {sync_error:.4f}s exceeds 0.1s")

    ramp_start = min(speed_samples, key=lambda time: abs(time - 1.05))
    ramp_end = min(speed_samples, key=lambda time: abs(time - (1 + ramp_s - 0.05)))
    acceleration = (speed_samples[ramp_end] - speed_samples[ramp_start]) / (ramp_end - ramp_start)
    stable_end = min(arrivals.values()) - 3.5
    steady = [speed for time, speed in speed_samples.items() if 1 + ramp_s <= time <= stable_end]
    if acceleration <= 1 or stable_end - (1 + ramp_s) < 0.5 or not steady or (
        max(abs(speed - target_kmh / 3.6) for speed in steady) > 0.25
    ):
        raise ValueError("GVT acceleration or 0.5 s stabilization before TTC 3.5 s is invalid")
    return {"reference_point_times_s": arrivals, "scp_time_error_s": sync_error, "approach": approach,
            "obstruction_count": len(_OBSTRUCTIONS) if obstructed else 0,
            "target_acceleration_mps2": acceleration, "stabilization_available_s": stable_end - (1 + ramp_s)}


def _check_ccrs(frames, profile: CcrsProfile) -> dict:
    # Independent oracle for the straight proving ground, using axle poses from the engine CSV.
    if abs(frames[0][0]) > 0.001 or abs(frames[-1][0] - 10.0) > 0.015:
        raise ValueError("CCRs trace did not cover the 0–10 s collection window")
    expected_speed = profile.ego_kmh / 3.6
    last_t = last_gap = contact = gap_at_ttc4 = None
    for time, actors in frames:
        if set(actors) != {"VUT", "GVT"}:
            raise ValueError(f"Unexpected CCRs roles at t={time:g}s: {sorted(actors)}")
        vut, gvt = actors["VUT"], actors["GVT"]
        if abs(gvt.speed) > 0.01 or abs(gvt.x - frames[0][1]["GVT"].x) > 0.01:
            raise ValueError(f"GVT must remain stationary at t={time:g}s")
        if any(abs(pose.x - pose.road_s + 220) > 0.01 or not 0 < pose.road_s < 400
               or abs(math.remainder(pose.heading, math.tau)) > 0.001 for pose in (vut, gvt)):
            raise ValueError(f"Invalid CCRs straight road station or heading at t={time:g}s")
        if vut.lane != -1 or abs(vut.y + 1.75) > 0.01 or abs(vut.speed - expected_speed) > 0.02:
            raise ValueError(f"VUT lane, pose or nominal speed is incorrect at t={time:g}s")
        vut_center = vut.y + vut.bb_y
        gvt_center = gvt.y + gvt.bb_y
        q = 100 * ((gvt_center - vut_center) / vut.width + 0.5)
        if abs(q - profile.impact_location_pct) > 0.1:
            raise ValueError(f"CCRs lateral position {q:g}% differs from {profile.impact_location_pct}%")
        if any(abs(pose.y + pose.bb_y) + pose.width / 2 > 4.5 for pose in (vut, gvt)):
            raise ValueError("CCRs vehicle envelope extends past the paved straight zone")
        rear = gvt.x + gvt.bb_x - gvt.length / 2
        if abs(rear) > 0.01:
            raise ValueError(f"GVT rear is not at the x=0 reference station: {rear:g}")
        gap = rear - (vut.x + vut.bb_x + vut.length / 2)
        if last_t is not None:
            elapsed = time - last_t
            if elapsed > 0.011 or abs(last_gap - gap - elapsed * expected_speed) > 0.01:
                raise ValueError(f"CCRs sampling or VUT translation is incorrect near t={time:g}s")
            if last_t < 2 <= time:
                gap_at_ttc4 = last_gap + (gap - last_gap) * (2 - last_t) / elapsed
            overlap = (vut.width + gvt.width) / 2 - abs(gvt_center - vut_center)
            if contact is None and last_gap > 0 >= gap and overlap >= 0:
                contact = last_t + elapsed * last_gap / (last_gap - gap)
        last_t, last_gap = time, gap
    if gap_at_ttc4 is None or abs(gap_at_ttc4 - 4 * expected_speed) > 0.03:
        raise ValueError(f"CCRs gap at TTC 4 s disagrees with the constant-speed baseline: {gap_at_ttc4}")
    if contact is None or abs(contact - 6.0) > 0.02:
        raise ValueError(f"CCRs expected nominal first contact at 6.0 s, got {contact}")
    return {"gap_at_ttc4_m": gap_at_ttc4, "nominal_contact_s": contact,
            "longitudinal_relative_speed_kmh": frames[0][1]["VUT"].speed * 3.6, "impact_location_pct": q}


def _check_pedestrian_obstructions(actors: dict[str, Pose], path_x: float) -> None:
    small, large = actors["ObstructionSmall"], actors["ObstructionLarge"]
    if (not 4.1 <= small.length <= 4.4 or not 4.3 <= large.length <= 4.7
            or not 1.7 <= small.width <= 1.9 or not 1.75 <= large.width <= 1.9
            or any(abs(a.heading) > .001 or abs(a.speed) > .001 for a in (small, large))):
        raise ValueError("Child crossing obstruction footprint or motion is invalid")
    vut = actors["VUT"]
    small_front = small.x + small.bb_x + small.length / 2
    small_rear = small.x + small.bb_x - small.length / 2
    large_front = large.x + large.bb_x + large.length / 2
    large_inner_y = large.y + large.bb_y + large.width / 2
    distances = (path_x - small_front, small_rear - large_front,
                 (vut.y + vut.bb_y - vut.width / 2) - large_inner_y)
    if any(abs(distance - 1.0) > .002 for distance in distances) or abs(small.y - large.y) > .002:
        raise ValueError(f"Child crossing obstruction order or clearance differs from Fig. 3-24: {distances}")


def _check_pedestrian(frames, profile: PedestrianProfile) -> dict:
    """Check the H point and vehicle front from measured poses in their own local frames."""
    g = profile.geometry
    obstructed = "occluders" in g
    names = {"VUT", "EPT"}
    if obstructed:
        names.update(("ObstructionSmall", "ObstructionLarge"))
    if len(frames) != 1001 or frames[0][0] != 0 or frames[-1][0] != 10:
        raise ValueError("Pedestrian trace must cover 0–10 s at 100 Hz")
    offset_x, offset_y, _ = g["engineering_target"]["h_from_carrier_m"]
    start_time, cruise_time = g["target_motion_start_s"], g["target_steady_speed_s"]
    cruise_speed = profile.target_kmh / 3.6
    last = hit = None
    max_error = 0.0
    ramp_error = None
    for seq, (time_s, actors) in enumerate(frames):
        if set(actors) != names or abs(time_s - seq / 100) > 1e-6:
            raise ValueError(f"Unexpected pedestrian actors or clock at {time_s:.2f} s")
        vut, ept = actors["VUT"], actors["EPT"]
        if (vut.lane != -1 or abs(vut.y + 1.75) > .001 or abs(vut.speed - profile.ego_kmh / 3.6) > .002
                or abs(math.remainder(vut.heading, math.tau)) > .001 or abs(ept.heading - math.pi / 2) > .001):
            raise ValueError(f"Pedestrian trace departed its straight test paths at {time_s:.2f} s")
        c, s = math.cos(ept.heading), math.sin(ept.heading)
        h_x, h_y = ept.x + c * offset_x - s * offset_y, ept.y + s * offset_x + c * offset_y
        if obstructed:
            _check_pedestrian_obstructions(actors, h_x)
            if seq == 0:
                initial_h_offset = h_y - (vut.y + vut.bb_y)
        ramp_delta = min(max(time_s - start_time, 0.0), cruise_time - start_time)
        displacement = .5 * cruise_speed * ramp_delta**2 / (cruise_time - start_time)
        displacement += max(time_s - cruise_time, 0.0) * cruise_speed
        expected_y = -1.75 - 4 + displacement
        max_error = max(max_error, abs(h_x), abs(h_y - expected_y))
        if time_s >= cruise_time + .02 and abs(ept.speed - cruise_speed) > .005:
            raise ValueError(f"EPT is not at {profile.target_kmh:g} km/h in the steady sample at {time_s:.2f} s")
        if ramp_error is None and time_s >= cruise_time:
            ramp_error = (h_y - cruise_speed * (time_s - cruise_time)) - (-1.75 - 4) - 1
        front_x = vut.x + vut.bb_x + vut.length / 2
        relative_y = h_y - (vut.y + vut.bb_y)
        if last is not None and last[1] < 0 <= front_x and hit is None:
            fraction = -last[1] / (front_x - last[1])
            hit = (last[0] + fraction * (time_s - last[0]), last[2] + fraction * (relative_y - last[2]))
        last = time_s, front_x, relative_y
    if hit is None:
        raise ValueError("VUT front did not pass the pedestrian H-point path")
    t_contact_reference, measured_y = hit
    hit_width = frames[0][1]["VUT"].width
    expected_y = -hit_width / 2 + hit_width * profile.impact_location_pct / 100
    error = abs(measured_y - expected_y)
    if max_error > .015 or error > .015 or abs(t_contact_reference - 6.0) > .01 or abs(ramp_error) > .006:
        raise ValueError(f"Pedestrian H-point synchronization failed: reference {error:.6f} m, "
                         f"trajectory {max_error:.6f} m, ramp {ramp_error:.6f} m, time {t_contact_reference:.6f} s")
    summary = {
        "nominal_reference_s": t_contact_reference, "h_impact_offset_m": measured_y,
        "h_impact_error_m": error, "h_path_max_error_m": max_error,
        "ramp_distance_m": 1 + ramp_error, "target_stable_window_from_s": cruise_time + .5,
        "impact_location_pct": profile.impact_location_pct,
    }
    if obstructed:
        summary.update(obstruction_count=2, h_start_to_impact_m=measured_y - initial_h_offset)
    return summary


def check_trace(trace_path: Path, *, nominal: bool = False,
                profile: CrossingProfile | CcrsProfile | PedestrianProfile | None = None) -> dict:
    """Check a complete engine trace, optionally validating the built-in case."""
    count = 0
    first_time = None
    last_time = None
    names = set()
    crossing_frames = []
    for time, actors in _frames(trace_path):
        if last_time is not None and time <= last_time:
            raise ValueError(f"Simulation time did not advance at t={time:.3f}s")
        if first_time is None:
            first_time = time
        last_time = time
        names.update(actors)
        count += 1
        if nominal:
            if time > 16.05:
                raise ValueError(f"Crossing continued past the 16s stop condition (t={time:g}s)")
            crossing_frames.append((time, actors))
    if count < 2:
        raise ValueError("Expected at least two simulation frames")
    summary = {"frames": count, "start_time_s": first_time, "end_time_s": last_time, "actors": sorted(names)}
    if nominal:
        if isinstance(profile, CcrsProfile):
            summary.update(_check_ccrs(crossing_frames, profile))
        elif isinstance(profile, PedestrianProfile):
            summary.update(_check_pedestrian(crossing_frames, profile))
        elif profile is None:
            summary.update(_check_crossing(crossing_frames))
        else:
            ramp = profile.ramp_s if profile.ramp_s is not None else min(6.0, profile.target_kmh / 7.2)
            summary.update(_check_crossing(crossing_frames, ego_kmh=profile.ego_kmh, target_kmh=profile.target_kmh,
                                           ramp_s=ramp, approach=profile.approach, obstructed=profile.obstructed))
    return summary
