# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Drive a released Road Edge VUT with esmini SimpleVehicle and replay the response."""

import ctypes as c
from dataclasses import replace
from itertools import pairwise
import json
from math import atan, ceil, cos, degrees, isfinite, pi, remainder, sin
import os
from pathlib import Path
from struct import pack

from encap_kit import get_case
from encap_kit.contracts import COPYRIGHT, JobMeasurements
from encap_kit.metrics.road_edge import LIMIT_M, STRAIGHT_S
from encap_kit.scenarios.road_settings import RoadSettings
from encap_kit.scenarios.road_edge import materialize_road
from encap_kit.rating import rate_road_edge
from encap_kit.metrics.turning import rotate

from .controllers.road_edge import HAPTIC_SOURCE, HAPTIC_THRESHOLD_NM, RoadReference
from .evidence import digest
from .osi_worker import MAX_MESSAGE_BYTES, bind_roles, load_engine, osiparser
from .road_measure import first_reach, geometry, interpolate, measure_frames, payload, read_frames
from .scheduler import write_json
from .turn_measure import _body


class _SimpleState(c.Structure):
    _fields_ = [(name, c.c_double) for name in ("x", "y", "z", "h", "p", "speed", "wheel_rotation", "wheel_angle")]


def _native_plant(library: Path):
    engine = load_engine(library)
    d, h, i = c.c_double, c.c_void_p, c.c_int
    for name, result, arguments in (
        ("SE_SimpleVehicleCreate", h, (d, d, d, d, d)),
        ("SE_SimpleVehicleDelete", None, (h,)),
        ("SE_SimpleVehicleControlAccAndSteer", None, (h, d, d, d)),
        ("SE_SimpleVehicleGetState", None, (h, c.POINTER(_SimpleState))),
        ("SE_ReportObjectPosXYH", i, (i, d, d, d)),
        ("SE_ReportObjectVel", i, (i, d, d, d)),
        ("SE_ReportObjectAngularVel", i, (i, d, d, d)),
        ("SE_ReportObjectWheelStatus", i, (i, d, d)),
    ):
        native = getattr(engine, name)
        native.restype, native.argtypes = result, arguments
    return engine


def _release_tick(plan, step_s: float) -> int:
    return ceil(plan.release_s / step_s)


def capture_closed(directory: Path, manifest: dict, library: Path, marker: str) -> None:
    geometry_in = manifest["geometry"]
    edge, wheel, plan = geometry(manifest, (directory / geometry_in["map"]).read_bytes())
    step_s = manifest["step_s"]
    release = _release_tick(plan, step_s)
    reference = RoadReference(RoadSettings(**manifest["controller"]["settings"]), edge.inner_normal_y, step_s)
    engine, decode = _native_plant(library), osiparser(library)
    engine.SE_SetLogFilePath(os.fsencode(directory / "esmini.log"))
    engine.SE_SetSeed(manifest["seed"])
    if engine.SE_Init(os.fsencode(directory / "scenario.xosc"), 0, 0, 0, 0) != 0:
        raise RuntimeError("Road Edge closed-loop scenario did not load")
    names = ("groundtruth.osi", "signals.jsonl", "esmini.log")
    plant, native, size = None, _SimpleState(), c.c_int()
    applied = 0.0
    limit = round(plan.duration_s / step_s)
    try:
        ego = engine.SE_GetIdByName(b"VUT")
        object_ids = {"VUT": ego}
        if ego < 0 or engine.SE_SetOSIFrequency(1) != 0:
            raise RuntimeError("Road Edge could not initialize OSI and VUT identity")
        with ((directory / names[0]).open("xb") as stream,
              (directory / names[1]).open("x", encoding="utf-8") as sidecar):
            for seq in range(limit + 2):
                address = engine.SE_GetOSIGroundTruth(c.byref(size))
                if not address or not 0 < size.value <= MAX_MESSAGE_BYTES:
                    raise ValueError(f"Road Edge frame {seq}: missing native OSI sample")
                raw = c.string_at(address, size.value)
                gt = decode(raw)
                if seq == 0:
                    roles = bind_roles(gt, manifest["role_entities"], object_ids)
                actors = [obj.base for obj in gt.moving_object if obj.HasField("id") and obj.id.value == roles["VUT"]]
                if len(actors) != 1:
                    raise ValueError(f"Road Edge frame {seq}: VUT binding lost")
                state = _body(actors[0], seq, "Road Edge VUT").box
                now = gt.timestamp.seconds + gt.timestamp.nanos / 1e9
                released = seq >= release
                point = wheel.outer_point(state.center, state.heading, plan.side, applied)
                dtle = edge.dtle(point)
                request = reference.update(now, dtle, state.heading, state.speed, released=released)
                item = {"frame": seq, "time_s": now, **request,
                        "lateral_handover": released, "path_owner": "esmini_bicycle" if released else "annex_a1_robot",
                        "applied_steering_rad": applied, "held_speed_mps": plan.speed_mps,
                        "warning_source": HAPTIC_SOURCE}
                if seq == 0:
                    item["_copyright"] = COPYRIGHT
                stream.write(pack("<I", len(raw)))
                stream.write(raw)
                sidecar.write(json.dumps(item, allow_nan=False) + "\n")
                quit_flag = engine.SE_GetQuitFlag()
                if quit_flag == 1:
                    break
                if released:
                    if plant is None:
                        dx, dy = rotate((wheel.osi_center_x_m, 0), state.heading)
                        plant = engine.SE_SimpleVehicleCreate(state.center[0] - dx, state.center[1] - dy,
                                                              state.heading, wheel.front_axle_x_m, plan.speed_mps)
                        if not plant:
                            raise RuntimeError("Road Edge could not start the native bicycle at handover")
                    engine.SE_SimpleVehicleControlAccAndSteer(plant, step_s, 0.0, request["steering_request_rad"])
                    engine.SE_SimpleVehicleGetState(plant, c.byref(native))
                    x, y, heading, applied, rotation = native.x, native.y, native.h, native.wheel_angle, native.wheel_rotation
                else:
                    x, y, heading = plan.pose((seq + 1) * step_s)
                    applied = -edge.inner_normal_y * atan(wheel.front_axle_x_m / plan.radius_m) if (
                        STRAIGHT_S < (seq + 1) * step_s < plan.release_s
                    ) else 0.0
                    rotation = 0.0
                yaw_rate = remainder(heading - state.heading, 2 * pi) / step_s
                speed = plan.speed_mps
                commands = (
                    engine.SE_ReportObjectPosXYH(ego, x, y, heading),
                    engine.SE_ReportObjectSpeed(ego, speed),
                    engine.SE_ReportObjectVel(ego, speed * cos(heading), speed * sin(heading), 0.0),
                    engine.SE_ReportObjectAngularVel(ego, yaw_rate, 0.0, 0.0),
                    engine.SE_ReportObjectWheelStatus(ego, rotation, applied),
                )
                if any(commands) or quit_flag or engine.SE_StepDT(step_s) != 0:
                    raise RuntimeError(f"Road Edge simulator rejected physical actuation at frame {seq}")
            for file in (stream, sidecar):
                file.flush()
                os.fsync(file.fileno())
        finish = engine.SE_GetSimulationTime()
        if seq != limit or quit_flag != 1 or abs(finish - plan.duration_s) > 1e-6:
            raise ValueError(f"Road Edge ended at frame {seq} and {finish:g} s outside its capture window")
    finally:
        if plant:
            engine.SE_SimpleVehicleDelete(plant)
        engine.SE_Close()
    write_json(directory / marker, {
        **manifest, "roles": roles, "engine_object_ids": object_ids, "last_frame": seq, "end_time_s": finish,
        "end_reason": "completed", "capture_sha256": {name: digest(directory / name) for name in names},
    })


def telk(trace: list[dict], release_frame: int, inner: int) -> dict:
    """Use measured directional yaw after handover, then backtrack through the quiet band."""
    candidate = None
    for index in range(release_frame, len(trace)):
        row = trace[index]
        if row.get("yaw_rate_rad_s") is None or not isfinite(row["yaw_rate_rad_s"]):
            raise ValueError(f"Road Edge missing observed yaw rate after release at frame {row['frame']}")
        rate = degrees(row["yaw_rate_rad_s"])
        if inner * rate > .4 and candidate is not None:
            return {"status": "observed", "time_s": candidate["time_s"], "backtrack_frame": candidate["frame"],
                    "threshold_frame": row["frame"], "threshold_yaw_deg_s": inner * rate}
        if abs(rate) < .1:
            candidate = row
    return {"status": "observed_no_intervention", "time_s": None}


def warning(trace: list[dict], sidecar: list[dict], first_limit: float | None, window_end: float) -> dict:
    """Identify an actual haptic output edge on the observation clock."""
    if not sidecar or any("haptic_steering_wheel_torque_nm" not in row or "warning_source" not in row for row in sidecar):
        raise ValueError("Road Edge haptic output channel was not captured")
    before_active = False
    ignored = False
    for row in sidecar:
        now = row["time_s"]
        amplitude = row["haptic_steering_wheel_torque_nm"]
        if not isfinite(amplitude):
            raise ValueError("Road Edge haptic amplitude is invalid")
        active = abs(amplitude) >= HAPTIC_THRESHOLD_NM and row["warning_source"] == HAPTIC_SOURCE
        onset = active and not before_active
        before_active = active
        if not onset:
            continue
        if now < trace[0]["time_s"]:
            ignored = True
            continue
        if ignored:
            # A waveform already active before the test is not a fresh intervention.
            break
        if now > window_end:
            return {"status": "observed_outside_window", "time_s": None, "unqualified_edge_s": now, "dtle_m": None}
        dtle = interpolate(trace, now, "dtle_m")
        if first_limit is None or now < first_limit - 1e-8:
            status = "observed_timely_haptic"
        elif abs(now - first_limit) <= 1e-8:
            status = "observed_at_limit"
        else:
            status = "observed_after_limit"
        return {"status": status, "time_s": now, "dtle_m": dtle, "source": row["warning_source"], "torque_nm": amplitude}
    return {"status": "pretest_haptic" if ignored else "observed_no_eligible_haptic", "time_s": None, "dtle_m": None}


def window_result(trace: list[dict], sidecar: list[dict], release: int, inner: int) -> dict:
    intervention = telk(trace, release, inner)
    first_limit = first_reach(trace, LIMIT_M)
    violation = first_reach(trace, LIMIT_M, strict=True)
    recover = None
    if intervention["time_s"] is not None:
        for a, b in pairwise(trace[release:]):
            a_rate, b_rate = a["origin_lav_mps"], b["origin_lav_mps"]
            if a["time_s"] >= intervention["time_s"] and a_rate < 0 <= b_rate:
                recover = a["time_s"] - a_rate * (b["time_s"] - a["time_s"]) / (b_rate - a_rate)
                break
    candidates = [(time, label) for time, label in (
        (violation, "road_edge_limit_exceeded"), (recover, "maximum_departure_and_inward_recovery"),
    ) if time is not None]
    if not candidates:
        raise ValueError("Road Edge no end event was observed")
    end_event, reason = min(candidates)
    end = end_event + 2.0
    if end > trace[-1]["time_s"] + 1e-8:
        raise ValueError(f"Road Edge window incomplete: requires 2 s after {reason} at {end_event:.6f} s")
    endpoint = interpolate(trace, end, "dtle_m")
    minimum = min(endpoint, *(p["dtle_m"] for p in trace if p["time_s"] <= end))
    return {
        "t0_s": trace[0]["time_s"], "release_s": trace[release]["time_s"], "min_dtle_m": minimum,
        "dtle_t_end_m": endpoint, "first_reached_limit_s": first_limit, "first_below_limit_s": violation,
        "return_toward_lane_s": recover, "end_event_s": end_event, "test_end_s": end, "end_reason": reason,
        "capture_end_s": trace[-1]["time_s"], "telk": {**intervention, "dtle_m": (
            interpolate(trace, intervention["time_s"], "dtle_m") if intervention["time_s"] is not None else None
        )}, "ldw": warning(trace, sidecar, first_limit, end),
    }


def evaluate_closed(directory: Path, manifest: dict, library: Path) -> tuple[dict, dict[str, bytes]]:
    raw = read_frames(directory / "groundtruth.osi", manifest, library)
    with (directory / "signals.jsonl").open(encoding="utf-8") as file:
        sidecar = [json.loads(line) for line in file]
    if len(sidecar) != len(raw):
        raise ValueError("Road Edge haptic and actuation window is incomplete")
    map_xml = (directory / manifest["geometry"]["map"]).read_bytes()
    edge, wheel, plan = geometry(manifest, map_xml)
    cfg = RoadSettings(**manifest["controller"]["settings"])
    step_s = manifest["step_s"]
    release = _release_tick(plan, step_s)
    trace = measure_frames(raw, manifest, map_xml, [row["applied_steering_rad"] for row in sidecar])
    reference = RoadReference(cfg, edge.inner_normal_y, step_s)
    peak_applied = 0.0
    for seq, (sample, row, signal) in enumerate(zip(raw, trace, sidecar, strict=True)):
        released = seq >= release
        if (signal["frame"] != seq or signal["time_s"] != sample.time_s or signal["lateral_handover"] is not released or
                signal["path_owner"] != ("esmini_bicycle" if released else "annex_a1_robot") or
                signal["warning_source"] != HAPTIC_SOURCE or signal["held_speed_mps"] != plan.speed_mps):
            raise ValueError(f"Road Edge phase, clock or channel identity invalid at frame {seq}")
        expected = reference.update(sample.time_s, row["dtle_m"], sample.heading, sample.speed_mps, released=released)
        if any(signal.get(key) != value or key not in signal for key, value in expected.items()):
            raise ValueError(f"Road Edge commanded control or haptic output differs from replay at frame {seq}")
        if released and seq + 1 < len(trace):
            applied = sidecar[seq + 1]["applied_steering_rad"]
            yaw = remainder(raw[seq + 1].heading - sample.heading, 2 * pi) / step_s
            expected_yaw = sample.speed_mps * (sin(applied) / cos(applied)) / wheel.front_axle_x_m
            if abs(applied - expected["steering_request_rad"]) > 1e-8 or abs(yaw - expected_yaw) > 1e-4:
                raise ValueError(f"Road Edge steer and actual OSI trajectory do not agree at frame {seq + 1}")
            peak_applied = max(peak_applied, abs(applied))
    result = window_result(trace, sidecar, release, edge.inner_normal_y)
    release_lav = trace[release + 1]["origin_lav_mps"]
    endpoint = result["telk"]["time_s"] or trace[release]["time_s"]
    tracking_error = max(abs(row["nominal_lateral_error_m"]) for row in trace if row["time_s"] <= endpoint)
    speed_error = max(abs(row["speed_kmh"] - plan.speed_mps * 3.6) for row in trace)
    if abs(release_lav + plan.lateral_speed_mps) > .05 or tracking_error > .05 or speed_error > 1.0:
        raise ValueError(f"Road Edge Annex A.1 release or validity failed: LAV={release_lav:g}, tracking={tracking_error:g}, "
                         f"speed_error={speed_error:g}. Check Appendix A.2 if response precedes settled drift.")
    ldw = result["ldw"]
    if ldw["time_s"] is not None:
        ldw["lav_mps"] = interpolate(trace, ldw["time_s"], "lav_mps")
    result.update({
        "case_id": manifest["case_id"], "run_id": manifest["run_id"], "frames": len(raw), "mode": cfg.mode,
        "release_lav_mps": release_lav, "max_pre_elk_lateral_error_m": tracking_error, "max_speed_error_kmh": speed_error,
        "peak_applied_steering_rad": peak_applied, "handover_frame": release,
        "first_elk_request_s": reference.elk_request_s, "first_ldw_request_s": reference.warning_request_s,
        "haptic_output_model": HAPTIC_SOURCE, "annex_path": "A.1", "plant": "esmini SimpleVehicle",
    })
    return {"_copyright": COPYRIGHT, **result}, payload(result, trace)


def capability_inputs(manifest: dict) -> dict[str, bytes]:
    """Compile a supplementary, settings-matched .7 m/s LDW-only native run when requested."""
    cfg = RoadSettings(**manifest["controller"]["settings"])
    if (not cfg.characterize_ldw or cfg.mode == "off" or manifest["range"] != "extended" or
            manifest["parameters"]["lateral_speed_mps"] >= .7):
        return {}
    wanted = {**manifest["official_address"], "cell": "G" + manifest["official_address"]["cell"][1:]}
    at_limit = get_case(official_address=wanted)
    return materialize_road(at_limit, purpose="closed_loop", seed=manifest["seed"],
                            job_id=manifest["job_id"] + "-ldw-capability", testbench_id=manifest["testbench_id"],
                            versions=manifest["versions"], passenger_side=manifest["geometry"]["passenger_side"],
                            settings=replace(cfg, mode="ldw", characterize_ldw=False))


def qualifies_warning(summary: dict) -> bool:
    return summary["ldw"]["status"] == "observed_timely_haptic"


def assess(manifest: dict, result: dict, nominal: dict, *, characterized: dict | None) -> JobMeasurements:
    evidence = characterized or (result if manifest["parameters"]["lateral_speed_mps"] == .7 else None)
    confirmed = (evidence is not None and qualifies_warning(evidence) and
                 abs(evidence["release_lav_mps"] + .7) <= .05 and
                 abs(evidence["ldw"]["lav_mps"] + .7) <= .05)
    timely = qualifies_warning(result)
    rating = rate_road_edge(manifest, result["min_dtle_m"], result["dtle_t_end_m"], ldw_half=timely and confirmed)
    values = {
        "min_dtle": (result["min_dtle_m"], "m"), "dtle_t_end": (result["dtle_t_end_m"], "m"),
        "lav": (result["release_lav_mps"], "m/s"), "t_ldw": (result["ldw"]["time_s"], "s"),
        "dtle_ldw": (result["ldw"]["dtle_m"], "m"), "t_elk": (result["telk"]["time_s"], "s"),
        "dtle_elk": (result["telk"]["dtle_m"], "m"),
    }
    return JobMeasurements(
        prediction_color=rating["prediction_color"], last_frame=manifest["last_frame"],
        native_kpis={name: {"value": value, "unit": unit} for name, (value, unit) in values.items()},
        engineering={
            "rating": rating, "mode": result["mode"], "release_s": result["release_s"], "test_end_s": result["test_end_s"],
            "end_reason": result["end_reason"], "first_reached_limit_s": result["first_reached_limit_s"],
            "nominal_min_dtle_m": nominal["min_dtle_m"], "nominal_first_edge_s": nominal["first_edge_s"],
            "ldw": result["ldw"], "telk": result["telk"], "peak_applied_steering_rad": result["peak_applied_steering_rad"],
            "ldw_0_7_coverage": {"status": "demonstrated" if confirmed else "not_demonstrated",
                                 "run_id": evidence["run_id"] if evidence else None,
                                 "observed_lav_mps": evidence["ldw"].get("lav_mps") if evidence else None},
        },
    )
