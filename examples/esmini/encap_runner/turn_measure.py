# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Measure E64 path tracking, turn events and contact from native OSI samples."""

from collections import Counter
from dataclasses import asdict, dataclass
from itertools import pairwise
from math import atan2, cos, hypot, isfinite, pi, remainder, sin
from pathlib import Path

from encap_kit.metrics.osi import Box
from encap_kit.metrics.swept_contact import clearance_pair, first_swept_contact
from encap_kit.metrics.turning import TestFrame, curve_entry, rotate, turning_ttt, vehicle_point

from .scheduler import _osi_frames


class TurnSampleError(ValueError):
    """An interval cannot be measured because required samples are absent or invalid."""

    def __init__(self, frame: int, message: str) -> None:
        super().__init__(f"E64 frame {frame}: {message}")
        self.frame = frame


@dataclass(frozen=True)
class Body:
    box: Box
    reported_yaw_rate_rad_s: float | None


def _body(base, seq: int, name: str) -> Body:
    if not all(base.HasField(field) for field in ("position", "orientation", "velocity", "dimension")):
        raise TurnSampleError(seq, f"missing {name} pose, velocity or dimensions")
    center = base.position.x, base.position.y
    velocity = base.velocity.x, base.velocity.y
    length, width = base.dimension.length, base.dimension.width
    yaw = base.orientation.yaw
    if not all(map(isfinite, (*center, *velocity, width, length, yaw))) or min(length, width) <= 0:
        raise TurnSampleError(seq, f"invalid {name} box")
    yaw_rate = base.orientation_rate.yaw if base.HasField("orientation_rate") else None
    return Body(Box(center, yaw, length, width, velocity), yaw_rate)


def samples(path: Path, manifest: dict, decode) -> list[tuple[float, tuple[Body, Body]]]:
    """Bind data to the declared OSI clock and fail on an unobserved interval."""
    frames = []
    role_ids = tuple(manifest["roles"][role] for role in ("VUT", "GVT"))
    step_s = manifest["step_s"]
    for seq, raw in enumerate(_osi_frames(path)):
        frame = decode(raw)
        now = frame.timestamp.seconds + frame.timestamp.nanos / 1e9
        if (not frame.HasField("timestamp") or not 0 <= frame.timestamp.nanos < 10**9
                or abs(now - seq * step_s) > 1e-6 or (frames and now <= frames[-1][0])):
            raise TurnSampleError(seq, "missing or inconsistent time bracket")
        if frame.HasField("version"):
            version = frame.version
            if (version.version_major, version.version_minor, version.version_patch) != (3, 5, 0):
                raise TurnSampleError(seq, "incorrect OSI version")
        elif seq == 0:
            raise TurnSampleError(seq, "first OSI version is missing")
        pair = []
        for role, identity in zip(("VUT", "GVT"), role_ids, strict=True):
            matches = [o.base for o in frame.moving_object if o.HasField("id") and o.id.value == identity]
            if len(matches) != 1:
                raise TurnSampleError(seq, f"{role} role has {len(matches)} samples")
            pair.append(_body(matches[0], seq, role))
        frames.append((now, tuple(pair)))
    expected = round(manifest["duration_s"] / step_s) + 1
    if len(frames) != expected:
        raise TurnSampleError(len(frames), f"expected {expected} frames for a complete trajectory")
    return frames


class PathProjection:
    def __init__(self, path: dict) -> None:
        x, y = path["front_path_world_origin_m"]
        self.path = [(s["front_m"][0] + x, s["front_m"][1] + y, s["front_tangent_rad"], s["front_arc_m"])
                     for s in path["samples"]]
        self.segment = 0

    def project(self, position) -> tuple[float, float, float]:
        px, py = position
        best = (float("inf"), 0.0, 0.0, 0.0, 0)
        # The vehicle advances at most two sample segments per tick. Keep the
        # window wide enough to report a path error around a stopped vehicle.
        for index in range(max(0, self.segment - 8), min(len(self.path) - 1, self.segment + 24)):
            ax, ay, start_heading, start_s = self.path[index]
            bx, by, end_heading, end_s = self.path[index + 1]
            dx, dy = bx - ax, by - ay
            fraction = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx**2 + dy**2)))
            ex, ey = px - (ax + fraction * dx), py - (ay + fraction * dy)
            heading = start_heading + fraction * (end_heading - start_heading)
            error = -sin(heading) * ex + cos(heading) * ey
            score = ex**2 + ey**2
            if score < best[0]:
                best = (score, error, heading, start_s + fraction * (end_s - start_s), index)
        self.segment = best[-1]
        return best[1], best[2], best[3]


def _motion(frames, seq: int, index: int) -> tuple[tuple[float, float], float]:
    i, j = max(0, seq - 1), min(len(frames) - 1, seq + 1)
    a, b = frames[i][1][index].box, frames[j][1][index].box
    elapsed = frames[j][0] - frames[i][0]
    velocity = tuple((end - start) / elapsed for start, end in zip(a.center, b.center, strict=True))
    return velocity, remainder(b.heading - a.heading, 2 * pi) / elapsed


def _front_checkpoint(trace: list[dict], expected: dict) -> dict:
    x_goal = expected["gvt_front_x_m"]
    x_desired = expected["vut_front_x_m"]
    if x_goal is None and x_desired is None and expected.get("protocol_gap"):
        return {**expected, "status": "protocol_gap", "error_m": None, "within_provisional_tolerance": None}
    for a, b in pairwise(trace):
        start, end = a["gvt_front_tst_m"][0], b["gvt_front_tst_m"][0]
        if not start > x_goal >= end:
            continue
        fraction = (start - x_goal) / (start - end)
        va, vb = a["vut_front_edge"]["position_m"][0], b["vut_front_edge"]["position_m"][0]
        actual = va + fraction * (vb - va)
        error = x_desired - actual
        return {**expected, "frames": [a["frame"], b["frame"]],
                "actual_time_s": a["time_s"] + fraction * (b["time_s"] - a["time_s"]),
                "vut_actual_front_x_m": actual, "error_m": error,
                "within_provisional_tolerance": abs(error) <= expected["protocol_tolerance_m"]}
    return {**expected, "status": "unavailable", "reason": "gvt_checkpoint_not_crossed"}


def _contact(frames: list, bracket_limit_s: float) -> dict:
    for seq, (a, b) in enumerate(pairwise(frames)):
        before, after = (tuple(actor.box for actor in sample[1]) for sample in (a, b))
        touch = first_swept_contact(before, after, b[0] - a[0])
        if touch.status == "clear":
            continue
        row = {"status": touch.status, "frames": [seq, seq + 1], "reason": touch.reason,
               "time_bracket_s": [a[0], b[0]], "raw_boxes": [list(map(asdict, pair)) for pair in (before, after)]}
        if touch.status == "contact":
            lower, upper = a[0] + touch.lower_s, a[0] + touch.upper_s
            row.update(first_contact_s=upper, contact_search_bracket_s=[lower, upper], time_uncertainty_s=upper - lower,
                       vut_raw_before_speed_kmh=before[0].speed * 3.6,
                       vut_contact_left_limit_speed_kmh=touch.pose_at_upper[0].speed * 3.6,
                       contact_normal=touch.normal, contact_features=touch.features,
                       support_points_m=touch.support_points_m, signed_gap_at_contact_m=touch.gap_m)
            if upper - lower > bracket_limit_s:
                row.update(status="unavailable", reason="contact_time_bound_exceeds_tolerance")
        return row
    return {"status": "observed_no_contact"}


def measure(frames: list, manifest: dict, path: dict, signals: list[dict]) -> tuple[dict, list[dict]]:
    tracker = PathProjection(path)
    references = manifest["vut_reference"]
    center = references["osi_center_from_rear_m"]
    offsets = (-center, references["wheelbase_m"] - center, references["front_edge_from_rear_m"] - center)
    tst = TestFrame(**manifest["tst"])
    nose_y = []
    for time_s, (vut, _) in frames:
        box = vut.box
        point = vehicle_point(box.center, (0.0, 0.0), box.heading, 0, (offsets[-1], 0))
        nose_y.append((time_s, tst.position(point.position_m)[1]))
    entry = curve_entry(nose_y)
    contact = _contact(frames, .0001)
    valid_from = entry["time_s"]
    valid_until = min(manifest["checkpoint"]["planned_front_center_crossing_s"],
                      contact.get("first_contact_s", manifest["duration_s"]))
    trace = []
    max_lateral_error = max_tangent_error = 0.0
    first_signal = first_command = first_response = stop = None
    ttt_quality = Counter()
    first_ttt = None
    previous_speed = None
    for seq, ((time_s, (vut, gvt)), signal) in enumerate(zip(frames, signals, strict=True)):
        if signal["frame"] != seq or signal["time_s"] != time_s:
            raise TurnSampleError(seq, "light and control clock differs from OSI")
        ego, target = vut.box, gvt.box
        velocity, yaw_fd = _motion(frames, seq, 0)
        heading = tst.heading(ego.heading)
        raw_speed = ego.speed
        rear, front, edge = [vehicle_point(ego.center, velocity, ego.heading, yaw_fd, (dx, 0)) for dx in offsets]
        front_error, reference_tangent, front_arc = tracker.project(front.position_m)
        front_heading = atan2(front.velocity_mps[1], front.velocity_mps[0])
        tangent_error = remainder(front_heading - reference_tangent, 2 * pi) if hypot(*front.velocity_mps) > .1 else None
        max_lateral_error = max(max_lateral_error, abs(front_error))
        if tangent_error is not None:
            max_tangent_error = max(max_tangent_error, abs(tangent_error))
        gvt_front = vehicle_point(target.center, target.velocity, target.heading, 0.0, (target.length / 2, 0))
        pair = clearance_pair(ego, target)
        dy = None if pair is None else tst.direction((pair[1][0] - pair[0][0], pair[1][1] - pair[0][1]))[1]
        forward_speed = cos(ego.heading) * rear.velocity_mps[0] + sin(ego.heading) * rear.velocity_mps[1]
        if valid_from is None or not valid_from <= time_s < valid_until:
            ttt = {"status": "out_of_window", "reason": "outside_turn_approach", "time_s": None}
        elif dy is None:
            ttt = {"status": "undefined", "reason": "boxes_in_contact", "time_s": None}
        else:
            ttt = turning_ttt(heading, vut.reported_yaw_rate_rad_s, forward_speed, dy)
        ttt_quality[ttt.get("reason") or ttt["status"]] += 1
        if ttt["status"] == "defined" and first_ttt is None:
            first_ttt = {"time_at_sample_s": time_s, "frame": seq, "dy_m": dy,
                         "heading_rad": heading, "yaw_rate_rad_s": vut.reported_yaw_rate_rad_s,
                         "speed_mps": forward_speed, **ttt}
        if first_signal is None and signal["left_indicator_mode"] == 2:
            first_signal = time_s
        if first_command is not None and first_response is None and raw_speed < previous_speed - 1e-6:
            first_response = time_s
        if first_command is None and signal["brake_probe_speed_request_mps"] is not None:
            first_command = time_s
        if first_response is not None and stop is None and raw_speed < .001:
            stop = time_s
        previous_speed = raw_speed
        record = {
            "frame": seq, "time_s": time_s, "vut_osi_center_tst_m": tst.position(ego.center),
            "vut_raw_osi_velocity_tst_mps": tst.direction(ego.velocity),
            "vut_center_velocity_from_positions_tst_mps": tst.direction(velocity),
            "vut_body_heading_tst_rad": heading, "vut_yaw_rate_rad_s": vut.reported_yaw_rate_rad_s,
            "vut_yaw_rate_from_headings_rad_s": yaw_fd,
            "vut_rear_axle": {"position_m": tst.position(rear.position_m), "velocity_mps": tst.direction(rear.velocity_mps)},
            "vut_front_axle": {"position_m": tst.position(front.position_m), "velocity_mps": tst.direction(front.velocity_mps)},
            "vut_front_edge": {"position_m": tst.position(edge.position_m), "velocity_mps": tst.direction(edge.velocity_mps)},
            "front_axle_lateral_error_m": front_error, "front_axle_arc_m": front_arc,
            "front_axle_tangent_error_rad": tangent_error, "gvt_front_tst_m": tst.position(gvt_front.position_m),
            "dy_tst_m": dy, "turning_ttt": ttt,
        }
        trace.append(record)
    lead = entry["time_s"] - first_signal if entry["time_s"] is not None and first_signal is not None else None
    result = {
        "case_id": manifest["case_id"], "run_id": manifest["run_id"], "purpose": manifest["purpose"],
        "sample_period_s": manifest["step_s"], "frames": len(frames), "tst": manifest["tst"],
        "curve_entry": entry, "left_indicator_first_flashing_s": first_signal, "indicator_lead_to_tsteer_s": lead,
        "ttt_first_defined": first_ttt, "ttt_quality_counts": dict(ttt_quality),
        "ttt_window": {"from_tsteer_s": valid_from, "exclusive_end_s": valid_until,
                       "end_rule": "earlier of witnessed contact and scheduled target conflict"},
        "front_axle_max_lateral_error_m": max_lateral_error, "front_axle_max_tangent_error_rad": max_tangent_error,
        "checkpoint": _front_checkpoint(trace, manifest["checkpoint"]),
        "contact": contact,
        "brake_probe": {"first_command_s": first_command, "first_response_s": first_response, "first_stopped_s": stop},
    }
    if manifest.get("matrix_algorithm"):
        target_limit = frames[0][1][1].box
        lateral_axis = rotate((0.0, 1.0), tst.world_heading_rad)
        path_boundary = tst.position(target_limit.center)[1] - target_limit.radius(lateral_axis)
        first_entry = None
        last_margin = None
        for item, (_, (vut, _)) in zip(trace, frames, strict=True):
            box = vut.box
            margin = path_boundary - tst.position(box.center)[1] - box.radius(lateral_axis)
            if first_entry is None and margin <= 0:
                fraction = 0 if last_margin is None else last_margin / (last_margin - margin)
                first_entry = item["time_s"] if last_margin is None else (
                    trace[item["frame"] - 1]["time_s"] + fraction * manifest["step_s"]
                )
            item["target_path_margin_m"] = margin
            last_margin = margin
        def crossing():
            target_y = tst.position(target_limit.center)[1]
            for a, b in pairwise(trace):
                ax, ay = a["vut_front_edge"]["position_m"]
                bx, by = b["vut_front_edge"]["position_m"]
                if ay < target_y <= by:
                    f = (target_y - ay) / (by - ay)
                    target_x = a["gvt_front_tst_m"][0] + f * (b["gvt_front_tst_m"][0] - a["gvt_front_tst_m"][0])
                    return {"time_s": a["time_s"] + f * (b["time_s"] - a["time_s"]),
                            "vut_front_midpoint_x_minus_gvt_front_x_m": ax + f * (bx - ax) - target_x}
            return None
        result.update(
            target_path={"inner_lateral_boundary_m": path_boundary, "entered": first_entry is not None,
                         "first_entry_s": first_entry, "minimum_margin_m": min(t["target_path_margin_m"] for t in trace)},
            approach={"vut_y_m": tst.position(frames[0][1][0].box.center)[1],
                      "target_y_m": tst.position(target_limit.center)[1],
                      "vut_speed_kmh": frames[0][1][0].box.speed * 3.6,
                      "target_speed_kmh": target_limit.speed * 3.6},
            front_midpoint_crossing=crossing(),
        )
    return result, trace
