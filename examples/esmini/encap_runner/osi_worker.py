# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Capture an esmini run in a subprocess that owns the native library."""

from collections.abc import Callable
from contextlib import ExitStack
import ctypes as C
import json
import os
from pathlib import Path
from struct import pack
import sys

from encap_kit.metrics.osi import _box
from encap_kit.scenarios.pedestrian import PEDESTRIAN_MODEL, PEDESTRIAN_TRACE

from .controllers.ccrs_aeb import MODEL, AebSettings, ReferenceAeb
from .controllers.ccrs_fcw import CONTROL_FILE, MODEL as FCW_MODEL, BrakeRobot, read_alerts
from .controllers.pedestrian_control import PedestrianCapture

COPYRIGHT = "Copyright (c) 2026 Xiao Pan. All rights reserved."
MAX_MESSAGE_BYTES = 64 * 1024 * 1024
STEP_S = 0.01


def load_engine(library: Path) -> C.CDLL:
    """Load the native API signatures shared by the capture and demo entry points."""
    engine = C.CDLL(str(library))
    signatures = {
        "SE_SetLogFilePath": (None, C.c_char_p),
        "SE_SetSeed": (None, C.c_uint),
        "SE_SetOptionValue": (C.c_int, C.c_char_p, C.c_char_p),
        "SE_Init": (C.c_int, C.c_char_p, C.c_int, C.c_int, C.c_int, C.c_int),
        "SE_Close": (None,),
        "SE_SetOSIFrequency": (C.c_int, C.c_int),
        "SE_GetOSIGroundTruth": (C.c_void_p, C.POINTER(C.c_int)),
        "SE_GetIdByName": (C.c_int, C.c_char_p),
        "SE_GetQuitFlag": (C.c_int,),
        "SE_StepDT": (C.c_int, C.c_double),
        "SE_GetSimulationTime": (C.c_double,),
        "SE_ReportObjectSpeed": (C.c_int, C.c_int, C.c_double),
    }
    for symbol, (result, *arguments) in signatures.items():
        fn = getattr(engine, symbol)
        fn.restype, fn.argtypes = result, arguments
    return engine


def bind_roles(first, entities: dict[str, str], engine_ids: dict[str, int], *, stationary_roles=()) -> dict[str, int]:
    roles = {}
    for role, name in entities.items():
        required = {f"entity_id:{engine_ids[role]}", f"entity_name:{name}"}
        objects = [*first.moving_object, *first.stationary_object] if role in stationary_roles else first.moving_object
        matches = [
            obj.id.value for obj in objects if obj.HasField("id")
            and any(ref.type == "net.asam.openscenario" and required <= set(ref.identifier)
                    for ref in obj.source_reference)
        ]
        if len(matches) != 1 or matches[0] in roles.values():
            raise ValueError(f"Cannot bind {role} {name!r} to a unique OSI moving object")
        roles[role] = matches[0]
    if not first.HasField("host_vehicle_id") or first.host_vehicle_id.value != roles["VUT"]:
        raise ValueError("First-frame OSI host vehicle is not the VUT")
    return roles


def osiparser(library: Path):
    bindings = str(library.parents[1] / "scripts")
    if bindings not in sys.path:
        sys.path.insert(0, bindings)
    from osi3.osi_groundtruth_pb2 import GroundTruth

    return GroundTruth.FromString


class _ControllerCapture:
    """Read only the bound ego and target data, and log the request before stepping."""

    def __init__(self, library: Path, manifest: dict) -> None:
        self.decode = osiparser(library)
        self.fcw = manifest["controller"]["reference_model"] == FCW_MODEL
        if self.fcw:
            self.control = BrakeRobot(read_alerts(Path.cwd(), manifest), STEP_S)
        else:
            self.control = ReferenceAeb(AebSettings(**manifest["controller"]["settings"]), STEP_S)
        self.osi_ids = None
        self.previous = {}

    def update(self, seq: int, data: bytes, entities: dict, engine_ids: dict, *, active: bool) -> dict:
        gt = self.decode(data)
        if seq == 0:
            self.osi_ids = bind_roles(gt, entities, engine_ids)
        time_s = gt.timestamp.seconds + gt.timestamp.nanos / 1e9
        if (not gt.HasField("timestamp") or not 0 <= gt.timestamp.nanos < 1_000_000_000
                or abs(time_s - seq * STEP_S) > 1e-6):
            raise ValueError(f"CCRs controller observation clock mismatch at frame {seq}")
        for role, osi_id in self.osi_ids.items():
            matches = [obj for obj in gt.moving_object if obj.HasField("id") and obj.id.value == osi_id]
            if len(matches) != 1:
                raise ValueError(f"CCRs AEB requires one observation for {role} at frame {seq}")
            self.previous[role] = _box(matches[0], self.previous.get(role))
        if self.fcw:
            # The sample index defines the actuation tick. OSI timestamps may round by 1 ns.
            entry = self.control.update(seq * round(STEP_S * 1e9), self.previous["VUT"].speed, active=active)
        else:
            entry = self.control.update(time_s, self.previous["VUT"], self.previous["GVT"], active=active)
        return {"frame": seq, **entry}


def capture(library: Path, scenario: Path, seed: int, duration: float, *,
            on_frame: Callable[[int, bytes, dict[str, int]], None] | None = None) -> None:
    manifest = json.loads(Path("manifest.json").read_bytes())
    engine = load_engine(library)
    engine.SE_SetLogFilePath(b"esmini.log")
    engine.SE_SetSeed(seed)
    threshold = manifest.get("geometry", {}).get("esmini_trajectory_filter")
    if threshold is not None and engine.SE_SetOptionValue(b"traj_filter", str(threshold).encode()) != 0:
        raise RuntimeError("esmini rejected the declared trajectory filter")
    if engine.SE_Init(os.fsencode(scenario), 0, 0, 0, 0) != 0:
        raise RuntimeError("esmini scenario initialization failed")
    try:
        if engine.SE_SetOSIFrequency(1) != 0:
            raise RuntimeError("esmini OSI reporting could not be enabled")
        roles = {role: engine.SE_GetIdByName(name.encode()) for role, name in manifest["role_entities"].items()}
        if -1 in roles.values() or len(set(roles.values())) != len(roles):
            raise RuntimeError(f"esmini did not resolve distinct document roles: {roles}")
        reference = manifest["controller"].get("reference_model")
        if reference is not None and reference not in (MODEL, FCW_MODEL, PEDESTRIAN_MODEL):
            raise ValueError(f"Unsupported esmini reference controller {reference!r}")
        size = C.c_int()
        limit = round(duration / STEP_S)
        pedestrian = reference == PEDESTRIAN_MODEL
        controller = PedestrianCapture(manifest, STEP_S) if pedestrian else (
            _ControllerCapture(library, manifest) if reference else None)
        decode = osiparser(library) if pedestrian else None
        with ExitStack() as files:
            stream = files.enter_context(Path("groundtruth.osi").open("xb"))
            if controller:
                name = PEDESTRIAN_TRACE if pedestrian else CONTROL_FILE if controller.fcw else "aeb-control.jsonl"
                controls = files.enter_context(Path(name).open("x", encoding="utf-8"))
            for seq in range(limit + 2):
                address = engine.SE_GetOSIGroundTruth(C.byref(size))
                if not address or not 0 < size.value <= MAX_MESSAGE_BYTES:
                    raise ValueError(f"esmini returned an empty or invalid OSI frame {seq} ({size.value} bytes)")
                raw = C.string_at(address, size.value)
                stream.write(pack("<I", size.value))
                stream.write(raw)
                if on_frame is not None:
                    on_frame(seq, raw, roles)
                quit_flag = engine.SE_GetQuitFlag()
                if controller:
                    if pedestrian:
                        gt = decode(raw)
                        if seq == 0:
                            pedestrian_roles = bind_roles(gt, manifest["role_entities"], roles,
                                                          stationary_roles=manifest["geometry"].get("occluders", ()))
                        item = controller.update(seq, gt, pedestrian_roles, active=quit_flag == 0)
                    else:
                        item = controller.update(seq, raw, manifest["role_entities"], roles, active=quit_flag == 0)
                    if seq == 0:
                        item["_copyright"] = COPYRIGHT
                    controls.write(json.dumps(item, allow_nan=False) + "\n")
                    command = item["command_speed_mps"]
                    if command is not None and engine.SE_ReportObjectSpeed(roles["VUT"], command) != 0:
                        raise RuntimeError(f"esmini rejected VUT longitudinal command at frame {seq}")
                if quit_flag == 1:
                    break
                if quit_flag != 0 or engine.SE_StepDT(STEP_S) != 0:
                    raise RuntimeError(f"esmini failed to advance after frame {seq}")
            stream.flush()
            os.fsync(stream.fileno())
            if controller:
                controls.flush()
                os.fsync(controls.fileno())
        finish = engine.SE_GetSimulationTime()
        if quit_flag != 1 or abs(finish - duration) > 1e-6 or seq != limit:
            raise RuntimeError(f"unexpected esmini termination at t={finish:.9f} s, frame {seq}, quit={quit_flag}")
    finally:
        engine.SE_Close()

    with Path("worker-result.json").open("x", encoding="utf-8") as report:
        result = {"_copyright": COPYRIGHT, "roles": roles, "last_frame": seq, "end_time_s": finish}
        if controller:
            if pedestrian:
                result["pedestrian_events"] = controller.events()
            else:
                result["fcw_robot_events" if controller.fcw else "aeb_events"] = controller.control.events()
        json.dump(result, report, allow_nan=False)
        report.write("\n")
        report.flush()
        os.fsync(report.fileno())


if __name__ == "__main__":
    capture(Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3]), float(sys.argv[4]))
