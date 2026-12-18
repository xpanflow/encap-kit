# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Replay a single VUT's OSI 3.5 poses against an independently decoded road edge."""

from dataclasses import asdict, dataclass, fields
from itertools import pairwise
import json
from math import atan, isfinite, pi, remainder
from pathlib import Path

from encap_kit.contracts import COPYRIGHT, dumps_json
from encap_kit.metrics.road_edge import Departure, STRAIGHT_S, WheelGeometry, read_edge
from encap_kit.metrics.turning import rotate

from .osi_worker import bind_roles, osiparser
from .scheduler import _osi_frames
from .turn_measure import _body


@dataclass(frozen=True)
class RoadSample:
    time_s: float
    center: tuple[float, float]
    heading: float
    speed_mps: float
    yaw_rate_rad_s: float | None
    width_m: float


def read_frames(path: Path, manifest: dict, library: Path) -> list[RoadSample]:
    decode = osiparser(library)
    samples = []
    identity = manifest["roles"]["VUT"]
    for seq, raw in enumerate(_osi_frames(path)):
        gt = decode(raw)
        if seq == 0 and bind_roles(gt, manifest["role_entities"], manifest["engine_object_ids"]) != manifest["roles"]:
            raise ValueError("Road Edge first-frame role binding differs")
        if seq == 0 or gt.HasField("version"):
            v = gt.version
            if (v.version_major, v.version_minor, v.version_patch) != (3, 5, 0):
                raise ValueError(f"Road Edge frame {seq}: OSI version differs")
        time_s = gt.timestamp.seconds + gt.timestamp.nanos / 1e9
        if (not gt.HasField("timestamp") or not 0 <= gt.timestamp.nanos < 10**9 or
                abs(time_s - seq * manifest["step_s"]) > 1e-6):
            raise ValueError(f"Road Edge frame {seq}: incomplete or shifted sampling clock")
        relevant = [obj for obj in gt.moving_object if obj.HasField("id") and obj.id.value == identity]
        if len(relevant) != 1 or len(gt.moving_object) != 1:
            raise ValueError(f"Road Edge frame {seq}: expected the single bound VUT")
        body = _body(relevant[0].base, seq, "Road Edge VUT")
        samples.append(RoadSample(time_s, body.box.center, body.box.heading, body.box.speed,
                                  body.reported_yaw_rate_rad_s, body.box.width))
    limit = round(manifest["duration_s"] / manifest["step_s"])
    if len(samples) != limit + 1 or manifest["last_frame"] != limit:
        raise ValueError(f"Road Edge sample window incomplete: observed {len(samples)}, expected {limit + 1}")
    return samples


def geometry(manifest: dict, map_xml: bytes) -> tuple:
    config = manifest["geometry"]
    side = config["passenger_side"]
    if (side not in {"left", "right"} or config["driver_side"] == side or
            config["driver_side"] not in {"left", "right"} or config["plan"]["side"] != side):
        raise ValueError("Road Edge wheel side is inconsistent with the driver's side and path")
    try:
        if config["wheel"]["units"] != "m":
            raise ValueError("Road Edge wheel dimensions must be in metres")
        wheel = WheelGeometry(**{item.name: config["wheel"][item.name] for item in fields(WheelGeometry)})
    except KeyError as exc:
        raise ValueError(f"Road Edge missing tire geometry: {exc.args[0]}") from exc
    edge = read_edge(map_xml, side)
    if asdict(edge) != config["edge"]:
        raise ValueError("Road Edge physical boundary differs from the XODR surface transition")
    plan = Departure(**config["plan"])
    return edge, wheel, plan


def measure_frames(frames: list[RoadSample], manifest: dict, map_xml: bytes,
                   steer_angles: list[float] | None = None) -> list[dict]:
    edge, wheel, plan = geometry(manifest, map_xml)
    side = manifest["geometry"]["passenger_side"]
    trace = []
    direction = -edge.inner_normal_y
    if len(frames) < 3 or (steer_angles is not None and len(steer_angles) != len(frames)):
        raise ValueError("Road Edge wheel observation window is incomplete")
    for seq, sample in enumerate(frames):
        time = sample.time_s
        if abs(sample.width_m - wheel.body_width_m) > 1e-5:
            raise ValueError(f"Road Edge frame {seq}: observed VUT body width differs from wheel inputs")
        steer = steer_angles[seq] if steer_angles is not None else (
            direction * atan(wheel.front_axle_x_m / plan.radius_m) if STRAIGHT_S < time < plan.release_s else 0.0
        )
        point = wheel.outer_point(sample.center, sample.heading, side, steer)
        dx, dy = rotate((wheel.osi_center_x_m, 0), sample.heading)
        origin = sample.center[0] - dx, sample.center[1] - dy
        trace.append({"frame": seq, "time_s": time, "center_m": sample.center, "xosc_origin_m": origin,
                      "heading_rad": sample.heading, "yaw_rate_rad_s": sample.yaw_rate_rad_s,
                      "speed_kmh": sample.speed_mps * 3.6, "steer_rad": steer,
                      "wheel_outer_m": point, "dtle_m": edge.dtle(point),
                      "nominal_lateral_error_m": origin[1] - plan.pose(time)[1]})
    for seq, item in enumerate(trace):
        a, b = trace[max(0, seq - 1)], trace[min(len(trace) - 1, seq + 1)]
        interval = b["time_s"] - a["time_s"]
        item["lav_mps"] = (b["dtle_m"] - a["dtle_m"]) / interval
        item["origin_lav_mps"] = edge.inner_normal_y * (b["xosc_origin_m"][1] - a["xosc_origin_m"][1]) / interval
        item["position_yaw_rate_rad_s"] = remainder(b["heading_rad"] - a["heading_rad"], 2 * pi) / interval
    return trace


def first_reach(trace: list[dict], value: float, *, strict: bool = False) -> float | None:
    a = trace[0]
    if a["dtle_m"] < value or (not strict and a["dtle_m"] == value):
        return a["time_s"]
    for a, b in pairwise(trace):
        current = b["dtle_m"]
        if current < value or (not strict and current == value):
            previous = a["dtle_m"]
            fraction = (previous - value) / (previous - current)
            return a["time_s"] + fraction * (b["time_s"] - a["time_s"])
    return None


def interpolate(trace: list[dict], time_s: float, key: str) -> float:
    if trace[0]["time_s"] <= time_s <= trace[-1]["time_s"] + 1e-8:
        if abs(time_s - trace[-1]["time_s"]) < 1e-8:
            return trace[-1][key]
        for a, b in pairwise(trace):
            if a["time_s"] <= time_s < b["time_s"]:
                fraction = (time_s - a["time_s"]) / (b["time_s"] - a["time_s"])
                return a[key] + fraction * (b[key] - a[key])
    raise ValueError(f"Road Edge measurement window does not contain {key} at {time_s:.6f} s")


def nominal_result(trace: list[dict], manifest: dict) -> dict:
    config = manifest["geometry"]
    plan, tol = Departure(**config["plan"]), config["tolerances"]
    straight = [p for p in trace if p["time_s"] <= STRAIGHT_S]
    stable = [p for p in trace if plan.release_s + .02 <= p["time_s"] <= plan.release_s + .25]
    if not stable or straight[-1]["time_s"] < STRAIGHT_S - .011:
        raise ValueError("Road Edge 2 s straight approach or settled lateral velocity is missing")
    axis = config["edge"]["inner_normal_y"]
    start_y = trace[0]["xosc_origin_m"][1]
    release_y = interpolate([{**p, "y": p["xosc_origin_m"][1]} for p in trace], plan.release_s, "y")
    stable_y = interpolate([{**p, "y": p["xosc_origin_m"][1]} for p in trace],
                           plan.release_s + plan.d2_m / plan.lateral_speed_mps, "y")
    crossing = first_reach(trace, 0.0)
    below_limit = first_reach(trace, -.10, strict=True)
    summary = {
        "case_id": manifest["case_id"], "run_id": manifest["run_id"], "frames": len(trace), "path": "A.1",
        "side": plan.side, "steady_lav_mps": sum(p["lav_mps"] for p in stable) / len(stable),
        "initial_offset_m": axis * (start_y - config["edge"]["physical_y_m"]),
        "max_lateral_error_m": max(abs(p["nominal_lateral_error_m"]) for p in trace),
        "max_speed_error_kmh": max(abs(p["speed_kmh"] - plan.speed_mps * 3.6) for p in trace),
        "straight_max_lateral_motion_m": max(abs(p["xosc_origin_m"][1] - start_y) for p in straight),
        "d1_arc_observed_m": axis * (start_y - release_y), "d1_table_m": plan.d1_table_m,
        "d2_observed_m": axis * (release_y - stable_y), "d2_table_m": plan.d2_m, "radius_m": plan.radius_m,
        "release_s": plan.release_s, "min_dtle_m": min(p["dtle_m"] for p in trace), "first_edge_s": crossing,
        "first_below_limit_s": below_limit, "recorded_end_s": trace[-1]["time_s"],
        "end_reason": "settled_departure_crossed_physical_edge",
        "wheel_geometry_source": config["wheel"]["source"],
    }
    if (any(not isfinite(summary[name]) for name in ("max_speed_error_kmh", "max_lateral_error_m", "steady_lav_mps"))
            or summary["max_speed_error_kmh"] > tol["speed_kmh"]
            or summary["max_lateral_error_m"] > tol["lateral_position_m"]
            or summary["straight_max_lateral_motion_m"] > .001
            or abs(summary["steady_lav_mps"] + plan.lateral_speed_mps) > tol["steady_lav_mps"]
            or abs(summary["d1_arc_observed_m"] - plan.d1_table_m) > .002
            or abs(summary["d2_observed_m"] - plan.d2_m) > .002
            or crossing is None or below_limit is None or trace[-1]["time_s"] < below_limit + 2):
        raise ValueError(f"Road Edge nominal trajectory violates its A.1 geometry or window: {summary}")
    return summary


def payload(summary: dict, trace: list[dict]) -> dict[str, bytes]:
    return {
        "native-kpis.json": dumps_json({"_copyright": COPYRIGHT, **summary}).encode(),
        "native-measurements.jsonl": "".join(json.dumps(row, allow_nan=False) + "\n" for row in
                                             [{"_copyright": COPYRIGHT, **trace[0]}, *trace[1:]]).encode(),
    }


def evaluate_nominal(directory: Path, manifest: dict, library: Path) -> tuple[dict, dict[str, bytes]]:
    frames = read_frames(directory / "groundtruth.osi", manifest, library)
    with (directory / "signals.jsonl").open(encoding="utf-8") as source:
        for seq, (sample, line) in enumerate(zip(frames, source, strict=True)):
            entry = json.loads(line)
            if (entry["frame"] != seq or entry["time_s"] != sample.time_s or entry["assist_mode"] != "off" or
                    entry["path_owner"] != "nominal_XOSC_trajectory" or entry["lateral_handover"] is not False):
                raise ValueError(f"Road Edge nominal path ownership or timestamp differs at frame {seq}")
    trace = measure_frames(frames, manifest, (directory / manifest["geometry"]["map"]).read_bytes())
    summary = nominal_result(trace, manifest)
    return {"_copyright": COPYRIGHT, **summary}, payload(summary, trace)
