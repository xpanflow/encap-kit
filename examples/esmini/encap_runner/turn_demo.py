# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Capture and replay the E64 turn capability with the locked esmini library."""

import argparse
import ctypes as c
import json
from math import hypot
import os
from pathlib import Path
from struct import pack
from uuid import uuid4

from encap_kit.contracts import COPYRIGHT, dumps_json
from encap_kit.scenarios.turning import materialize_e64

from .controllers.turn_brake import BrakeProbe
from .evidence import digest, matches_esmini_metadata
from .osi_worker import MAX_MESSAGE_BYTES, bind_roles, load_engine, osiparser
from .scheduler import _osi_frames, installed_library, read_json, write_bytes, write_json
from .turn_measure import measure, samples


CAPTURE_FILES = ("groundtruth.osi", "signals.jsonl", "esmini.log")
DERIVED_FILES = ("turn-kpis.json", "turn-measurements.jsonl")


class LightState(c.Structure):
    _fields_ = [("mode", c.c_int), ("emitting", c.c_bool)]


def _actors(gt, roles: dict):
    moving = {o.id.value: o.base for o in gt.moving_object if o.HasField("id") and o.HasField("base")}
    return moving[roles["VUT"]], moving[roles["GVT"]]


def prepare(work: Path, *, closed_loop: bool, step_s: float) -> dict:
    work.mkdir(parents=True, exist_ok=False)
    for name, data in materialize_e64(closed_loop=closed_loop).items():
        (work / name).write_bytes(data)
    manifest = read_json(work / "manifest.json")
    manifest.update(run_id=uuid4().hex, step_s=step_s, end_reason=None)
    write_json(work / "manifest.json", manifest)
    return manifest


def capture(work: Path, manifest: dict, library: Path, *, marker: str = "manifest.json") -> dict:
    os.environ.pop("ESMINI_CONFIG_FILE", None)
    engine = load_engine(library)
    engine.SE_GetObjectLightState.argtypes = (c.c_int, c.c_int, c.POINTER(LightState))
    engine.SE_GetObjectLightState.restype = c.c_int
    engine.SE_SetLogFilePath(os.fsencode(work / "esmini.log"))
    engine.SE_SetSeed(manifest["seed"])
    if engine.SE_SetOptionValue(b"traj_filter", b"0") != 0:
        raise RuntimeError("esmini rejected zero trajectory filtering")
    if engine.SE_Init(os.fsencode(work / "scenario.xosc"), 0, 0, 0, 0) != 0:
        raise RuntimeError("esmini failed to initialize E64")
    decode = osiparser(library)
    step_s, duration = manifest["step_s"], manifest["duration_s"]
    probe = BrakeProbe(manifest)
    size, lamp = c.c_int(), LightState()
    limit = round(duration / step_s)
    try:
        if engine.SE_SetOSIFrequency(1) != 0:
            raise RuntimeError("E64 OSI reporting could not be enabled")
        entities = manifest["role_entities"]
        object_ids = {role: engine.SE_GetIdByName(name.encode()) for role, name in entities.items()}
        if min(object_ids.values()) < 0 or len(set(object_ids.values())) != len(entities):
            raise RuntimeError("E64 could not bind both actors")
        ego_id = object_ids["VUT"]
        with ((work / "groundtruth.osi").open("xb") as stream,
              (work / "signals.jsonl").open("x", encoding="utf-8") as signals):
            for seq in range(limit + 2):
                data = engine.SE_GetOSIGroundTruth(c.byref(size))
                if not data or not 0 < size.value <= MAX_MESSAGE_BYTES:
                    raise ValueError(f"E64 invalid OSI packet at frame {seq}")
                raw = c.string_at(data, size.value)
                stream.write(pack("<I", len(raw)))
                stream.write(raw)
                gt = decode(raw)
                if seq == 0:
                    roles = bind_roles(gt, entities, object_ids)
                now = gt.timestamp.seconds + gt.timestamp.nanos / 1e9
                if abs(now - seq * step_s) > 1e-6:
                    raise ValueError(f"E64 timestamp mismatch at frame {seq}: {now:g} s")
                ego, target = _actors(gt, roles)
                quit_flag = engine.SE_GetQuitFlag()
                if engine.SE_GetObjectLightState(ego_id, 8, c.byref(lamp)) != 0:
                    raise RuntimeError(f"Could not read left indicator at frame {seq}")
                command = probe.command(now, hypot(ego.velocity.x, ego.velocity.y), target.position.x - ego.position.x,
                                        target.velocity.x, step_s, active=quit_flag == 0)
                item = {"frame": seq, "time_s": now, "left_indicator_mode": lamp.mode, "emitting": lamp.emitting,
                        "brake_probe_speed_request_mps": command}
                if seq == 0:
                    item["_copyright"] = COPYRIGHT
                signals.write(json.dumps(item, allow_nan=False) + "\n")
                if quit_flag == 1:
                    break
                if command is not None and engine.SE_ReportObjectSpeed(ego_id, command) != 0:
                    raise RuntimeError(f"E64 longitudinal command failed at frame {seq}")
                if quit_flag != 0 or engine.SE_StepDT(step_s) != 0:
                    raise RuntimeError(f"E64 esmini step failed at frame {seq}")
            for evidence in (stream, signals):
                evidence.flush()
                os.fsync(evidence.fileno())
        finish = engine.SE_GetSimulationTime()
        if seq != limit or quit_flag != 1 or abs(finish - duration) > 1e-6:
            raise ValueError(f"E64 early or late finish at frame {seq}, t={finish:g}, quit={quit_flag}")
    finally:
        engine.SE_Close()
    manifest.update(roles=roles, engine_object_ids=object_ids, last_frame=seq, end_reason="completed",
                    end_time_s=finish, capture_sha256={name: digest(work / name) for name in CAPTURE_FILES})
    write_json(work / marker, manifest)
    return manifest


def evaluate(work: Path, manifest: dict, library: Path) -> tuple[dict, dict[str, bytes]]:
    stream = work / "groundtruth.osi"
    decode = osiparser(library)
    frames = samples(stream, manifest, decode)
    first = decode(next(_osi_frames(stream)))
    if bind_roles(first, manifest["role_entities"], manifest["engine_object_ids"]) != manifest["roles"]:
        raise ValueError("E64 first-frame role binding differs on replay")
    signals = [json.loads(line) for line in (work / "signals.jsonl").read_text().splitlines()]
    probe = BrakeProbe(manifest)
    for seq, ((time_s, (ego, target)), signal) in enumerate(zip(frames, signals, strict=True)):
        gap_x = target.box.center[0] - ego.box.center[0]
        command = probe.command(time_s, ego.box.speed, gap_x, target.box.velocity[0], manifest["step_s"],
                                active=seq < manifest["last_frame"])
        if signal["brake_probe_speed_request_mps"] != command or signal["left_indicator_mode"] not in (0, 1, 2, 3):
            raise ValueError(f"E64 control or light evidence differs at frame {seq}")
    result, trace = measure(frames, manifest, read_json(work / "turn-path.json"), signals)
    result["_copyright"] = trace[0]["_copyright"] = COPYRIGHT
    payload = {
        DERIVED_FILES[0]: dumps_json(result).encode(),
        DERIVED_FILES[1]: "".join(json.dumps(row, allow_nan=False) + "\n" for row in trace).encode(),
    }
    return result, payload


def run(work: Path, library: Path, *, closed_loop: bool, step_s: float) -> dict:
    manifest = prepare(work, closed_loop=closed_loop, step_s=step_s)
    capture(work, manifest, library)
    result, payload = evaluate(work, manifest, library)
    for name, blob in payload.items():
        write_bytes(work / name, blob)
    manifest["derived_sha256"] = {name: digest(work / name) for name in payload}
    write_json(work / "manifest.json", manifest)
    return result


def replay(work: Path, library: Path) -> dict:
    manifest = read_json(work / "manifest.json")
    baseline = materialize_e64(closed_loop=manifest["purpose"] == "closed_loop")
    expected = json.loads(baseline["manifest.json"])
    # The original standalone turn probe did not have lifecycle versions.
    if "versions" not in manifest:
        expected.pop("versions")
    if (not matches_esmini_metadata(manifest.get("esmini"), expected.pop("esmini"))
            or any(manifest.get(key) != value for key, value in expected.items())):
        raise ValueError("E64 manifest does not match the frozen wheel inputs")
    step_s = manifest["step_s"]
    if step_s not in (.01, .005) or manifest["end_reason"] != "completed" or (
        manifest["last_frame"] != round(manifest["duration_s"] / step_s)
        or abs(manifest["end_time_s"] - manifest["duration_s"]) > 1e-6
    ):
        raise ValueError("E64 evidence lacks the required completion marker")
    for field, names in (("asset_sha256", baseline.keys() - {"manifest.json"}),
                         ("capture_sha256", CAPTURE_FILES), ("derived_sha256", DERIVED_FILES)):
        if set(manifest[field]) != set(names):
            raise ValueError(f"E64 evidence inventory differs for {field}")
        for name, fingerprint in manifest[field].items():
            if digest(work / name) != fingerprint:
                raise ValueError(f"E64 evidence SHA-256 mismatch for {name}")
    result, payload = evaluate(work, manifest, library)
    if any((work / name).read_bytes() != blob for name, blob in payload.items()):
        raise ValueError("E64 measurements differ from original OSI and event replay")
    return result


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    actions = cli.add_mutually_exclusive_group(required=True)
    actions.add_argument("--output", type=Path)
    actions.add_argument("--replay-run", type=Path)
    cli.add_argument("--closed-loop", action="store_true")
    cli.add_argument("--step-s", type=float, choices=(.01, .005), default=.01)
    args = cli.parse_args()
    work = (args.output or args.replay_run).resolve()
    try:
        _, library = installed_library()
        result = replay(work, library) if args.replay_run else run(
            work, library, closed_loop=args.closed_loop, step_s=args.step_s)
    except (KeyError, OSError, RuntimeError, ValueError) as exc:
        cli.exit(1, f"{exc}\n")
    print(dumps_json(result), end="")


if __name__ == "__main__":
    main()
