# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Run, replay and export customer-owned ENCAP Kit testbenches."""

import argparse
from collections.abc import Iterator
from contextlib import closing, contextmanager
from copy import deepcopy
from dataclasses import asdict, replace
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
from struct import unpack
import subprocess
import sys
from tempfile import NamedTemporaryFile
from uuid import uuid4

from encap_kit import (
    JobMeasurements, JobStopError, begin_kpi, complete, dumps_json, get_catalog, init_testbench,
    load_testbench, loads_json, materialize, next_job, render_ca_predictions, render_distributions,
    render_excel, render_test_cases, step, stop_job,
)
from encap_kit.scenarios.longitudinal import CCRS
from encap_kit.scenarios.pedestrian import PEDESTRIAN_FAMILIES, PEDESTRIAN_TRACE
from encap_kit.contracts import COPYRIGHT
from encap_kit.scenarios.turn_matrix import CCFTAP
from encap_kit.metrics.road_edge import ROAD_EDGE
from encap_kit.scenarios.road_settings import RoadSettings

from .controllers.ccrs_aeb import MODEL as CCRS_AEB_MODEL, AebSettings
from .controllers.ccrs_fcw import (
    CONTROL_FILE as FCW_CONTROL, DEFAULT_ALERTS_NS, EVENT_FILE as FCW_CHANNEL, MODEL as FCW_MODEL, NANO, PROFILE,
    FcwSignalError, alert_nanoseconds, is_fcw, observation as fcw_observation, read_alerts, sidecar as fcw_sidecar,
)
from .checks import CcrsProfile, CrossingProfile, PedestrianProfile, check_trace
from .dependency import get_esmini
from .evidence import RunFailure, build_checksums, digest, verify_checksums
from .osi_worker import MAX_MESSAGE_BYTES, STEP_S, bind_roles as _bind_roles
from .controllers.pedestrian_control import PedestrianCapture
from .run import check_log, expected_road, run_scenario


NATIVE_FAMILIES = {CCFTAP, ROAD_EDGE}


def _sync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_bytes(path: Path, content: bytes) -> None:
    """Replace an output atomically and synchronize its directory entry."""
    with NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", delete=False) as temp:
        name = Path(temp.name)
        try:
            temp.write(content)
            temp.flush()
            os.fsync(temp.fileno())
            name.replace(path)
            _sync_directory(path.parent)
        finally:
            name.unlink(missing_ok=True)


def write_json(path: Path, document: dict) -> None:
    write_bytes(path, dumps_json(document).encode())


def read_json(path: Path) -> dict:
    return loads_json(path.read_text(encoding="utf-8"))


@contextmanager
def project_lock(project: Path) -> Iterator[int]:
    with (project / ".writer.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError(f"Testbench has an active writer: {project}") from exc
        yield lock.fileno()


def installed_library() -> tuple[Path, Path]:
    executable = get_esmini()
    return executable, executable.with_name("libesminiLib.so")


def _frozen_bundle(job: dict, state: dict, purpose: str) -> dict[str, bytes]:
    bundle = materialize(job, purpose=purpose, testbench_id=state["testbench_id"], seed=state["seed"],
                         versions=state["versions"])
    manifest = loads_json(bundle["manifest.json"].decode())
    if job["family_id"] == CCRS and purpose == "closed_loop":
        if is_fcw(job):
            signal = fcw_sidecar(manifest, state["ccrs_fcw_alerts_ns"])
            bundle[FCW_CHANNEL] = signal
            manifest["fcw_event_sha256"] = sha256(signal).hexdigest()
            manifest["controller"].update(reference_model=FCW_MODEL, profile=PROFILE)
        else:
            settings = state["ccrs_aeb"]
            manifest["controller"].update(reference_model=CCRS_AEB_MODEL, settings=settings,
                                          aebAvailable=settings["enabled"])
    if job["family_id"] == ROAD_EDGE and purpose == "closed_loop":
        settings = state["road_control"]
        manifest["controller"].update(mode=settings["mode"], settings=settings)
    bundle["manifest.json"] = dumps_json(manifest).encode()
    return bundle


def _write_bundle(directory: Path, job: dict, state: dict, purpose: str) -> dict:
    directory.mkdir(parents=True, exist_ok=True)
    _sync_directory(directory.parent)
    for filename, data in _frozen_bundle(job, state, purpose).items():
        write_bytes(directory / filename, data)
    return read_json(directory / "manifest.json")


def _osi_frames(path: Path) -> Iterator[bytes]:
    with path.open("rb") as source:
        while prefix := source.read(4):
            if len(prefix) != 4:
                raise ValueError(f"Truncated OSI length in {path.name}")
            size, = unpack("<I", prefix)
            if not 0 < size <= MAX_MESSAGE_BYTES:
                raise ValueError(f"Invalid OSI message size {size}")
            data = source.read(size)
            if len(data) != size:
                raise ValueError(f"Truncated OSI frame in {path.name}")
            yield data


def _ground_truth_type(library: Path):
    bindings = str(library.parents[1] / "scripts")
    if bindings not in sys.path:
        sys.path.insert(0, bindings)
    from osi3.osi_groundtruth_pb2 import GroundTruth

    return GroundTruth


def _resolve_roles(directory: Path, manifest: dict, library: Path, engine_ids: dict) -> dict:
    from google.protobuf.message import DecodeError

    try:
        with closing(_osi_frames(directory / "groundtruth.osi")) as frames:
            first = _ground_truth_type(library).FromString(next(frames))
        return _bind_roles(first, manifest["role_entities"], engine_ids,
                           stationary_roles=manifest.get("geometry", {}).get("occluders", ()))
    except (DecodeError, KeyError, OSError, StopIteration, ValueError) as exc:
        raise RunFailure("osi_failed", f"OSI first-frame role binding failed: {exc}") from exc


def _fcw_signal(directory: Path, manifest: dict) -> tuple[int, ...]:
    try:
        return read_alerts(directory, manifest)
    except FcwSignalError as exc:
        raise RunFailure("fcw_signal_failed", str(exc)) from exc


def _ttc_from_bracket(before, after, fraction: float) -> tuple[float | None, str]:
    if fraction == 1:
        return after.ttc_s, after.ttc_quality
    if before is None or before.ttc_s is None or after.ttc_s is None:
        return None, "bracket_not_defined"
    gap = before.gap_m + fraction * (after.gap_m - before.gap_m)
    speed = before.closing_speed_mps + fraction * (after.closing_speed_mps - before.closing_speed_mps)
    return gap / speed, "defined"


def _measure(directory: Path, manifest: dict, library: Path):
    if manifest.get("family_id") in NATIVE_FAMILIES:
        from .asset_native import measure

        return measure(directory, manifest, library)
    from google.protobuf.message import DecodeError

    GroundTruth = _ground_truth_type(library)
    try:
        acc = begin_kpi(manifest)
    except ValueError as exc:
        raise RunFailure("osi_failed", str(exc)) from exc
    warning = None
    alert_ns = None
    if is_fcw(manifest):
        alerts = _fcw_signal(directory, manifest)
        warning = fcw_observation(alerts)
        alert_ns = alerts[0] if alerts else None
    previous = None
    step_ns = round(STEP_S * NANO)
    pedestrian = manifest.get("family_id") in PEDESTRIAN_FAMILIES
    try:
        if pedestrian:
            control = PedestrianCapture(manifest, STEP_S)
            saved = (directory / PEDESTRIAN_TRACE).read_text(encoding="utf-8").splitlines()
            if len(saved) != manifest["last_frame"] + 1:
                raise ValueError("Incomplete pedestrian visibility and control window")
        for seq, data in enumerate(_osi_frames(directory / "groundtruth.osi")):
            gt = GroundTruth.FromString(data)
            acc = step(acc, seq, gt)
            if acc.problem:
                break
            if pedestrian:
                item = control.update(seq, gt, manifest["roles"], active=seq < manifest["last_frame"])
                if item["quality_issue"]:
                    raise ValueError(f"Pedestrian observation unavailable at frame {seq}: {item['quality_issue']}")
                if seq == 0:
                    item["_copyright"] = COPYRIGHT
                if seq >= len(saved) or item != loads_json(saved[seq]):
                    raise ValueError(f"Pedestrian visibility or control differs at frame {seq}")
            tick_ns = seq * step_ns
            if alert_ns is not None and tick_ns >= alert_ns:
                fraction = 1 - (tick_ns - alert_ns) / step_ns
                ttc, quality = _ttc_from_bracket(previous, acc.longitudinal, fraction)
                warning.update(ttc_s=ttc, ttc_quality=quality)
                alert_ns = None
            previous = acc.longitudinal
        if pedestrian and acc.problem is None:
            if acc.last_frame != manifest["last_frame"]:
                raise ValueError(f"Incomplete pedestrian OSI window, expected frame {manifest['last_frame']}")
            events = control.events()
            if events != manifest["pedestrian_events"]:
                raise ValueError("Pedestrian visibility and control events differ from OSI replay")
            if events["quality_issues"]:
                return replace(acc, pedestrian_observation=events,
                               problem=f"Pedestrian observation unavailable: {events['quality_issues']}")
            return replace(acc, pedestrian_observation=events)
    except (ValueError, OSError, DecodeError) as exc:
        return replace(acc, problem=f"{acc.case_id} OSI input after frame {acc.last_frame}: {exc}")
    return replace(acc, fcw=warning)


def _play_closed(library: Path, directory: Path, manifest: dict, timeout: int, lock_fd: int | None) -> dict:
    environment = os.environ.copy()
    environment.pop("ESMINI_CONFIG_FILE", None)
    root = str(Path(__file__).resolve().parents[1])
    environment["PYTHONPATH"] = os.pathsep.join(filter(None, (root, environment.get("PYTHONPATH"))))
    native = manifest.get("family_id") in NATIVE_FAMILIES
    if native:
        from .asset_native import CAPTURE_MARKER

        args = ["-m", "encap_runner.asset_native", str(directory), str(library)]
    else:
        args = ["-m", "encap_runner.osi_worker", str(library),
                str(directory / "scenario.xosc"), str(manifest["seed"]), str(manifest["duration_s"])]
    with (directory / "console.log").open("w") as console:
        process = subprocess.run(
            [sys.executable, *args],
            cwd=directory, env=environment, stdout=console, stderr=subprocess.STDOUT,
            timeout=timeout, pass_fds=() if lock_fd is None else (lock_fd,),
        )
    if process.returncode:
        detail = (directory / "console.log").read_text(errors="replace").splitlines()
        raise RunFailure("simulation_failed", f"esmini OSI worker exited {process.returncode}: {detail[-1] if detail else ''}")
    check_log(directory / "esmini.log", expected_road(directory / "scenario.xosc"))
    return read_json(directory / (CAPTURE_MARKER if native else "worker-result.json"))


def _report(project: Path, state: dict) -> dict:
    path = project / "assessment.json"
    write_json(path, complete(state))
    write_bytes(project / "Assessment.xlsx", render_excel(read_json(path)))
    write_json(project / "checksums.json", build_checksums(project))
    return read_json(path)


def _profile(job: dict, manifest: dict) -> CrossingProfile | CcrsProfile | PedestrianProfile:
    params = job["parameters"]
    if job["family_id"] == CCRS:
        return CcrsProfile(params["ego_speed_kmh"], params["impact_location_pct"])
    if job["family_id"] in PEDESTRIAN_FAMILIES:
        return PedestrianProfile(params["ego_speed_kmh"], params["target_speed_kmh"],
                                 params["impact_location_pct"], manifest["geometry"])
    return CrossingProfile(params["ego_speed_kmh"], params["target_speed_kmh"],
                           manifest["approach"], job["range"] == "standard")


def _nominal_field(job: dict, trace: dict) -> tuple[str, float]:
    if job["family_id"] == CCRS:
        return "nominal_ccrs_contact_s", trace["nominal_contact_s"]
    if job["family_id"] in PEDESTRIAN_FAMILIES:
        return "nominal_pedestrian_error_m", trace["h_impact_error_m"]
    return "nominal_sync_error_s", trace["scp_time_error_s"]


def _job_paths(job: dict) -> dict[str, str]:
    relative = Path("jobs") / job["job_id"]
    paths = {
        "nominal": (relative / "nominal" / "results.json").as_posix(),
        "manifest": (relative / "manifest.json").as_posix(),
        "osi": (relative / "groundtruth.osi").as_posix(),
    }
    if job["family_id"] == CCRS:
        paths["control"] = (relative / (FCW_CONTROL if is_fcw(job) else "aeb-control.jsonl")).as_posix()
    elif job["family_id"] in PEDESTRIAN_FAMILIES:
        paths["control"] = (relative / PEDESTRIAN_TRACE).as_posix()
    elif job["family_id"] in NATIVE_FAMILIES:
        from .asset_native import CONTROL, RESULT, TRACE

        paths.update(control=(relative / CONTROL).as_posix(), measurements=(relative / TRACE).as_posix(),
                     kpis=(relative / RESULT).as_posix(),
                     nominal_osi=(relative / "nominal" / "groundtruth.osi").as_posix(),
                     nominal_control=(relative / "nominal" / CONTROL).as_posix())
    if is_fcw(job):
        paths["fcw_signal"] = (relative / FCW_CHANNEL).as_posix()
    return paths


def _persist_stop(project: Path, result) -> dict:
    write_json(project / "testbench.json", result.state)
    try:
        result.raise_for_error()
    except JobStopError as exc:
        print(f"{result.job['case_id']} {exc}", file=sys.stderr, flush=True)
    else:
        row = result.job["result"]
        print(f"{result.job['case_id']} {result.job['job_id']} {row['prediction_color']} {row['last_frame'] + 1} frames",
              file=sys.stderr, flush=True)
    return result.state


def _run_job(project: Path, state: dict, job: dict, executable: Path, library: Path, timeout: int, lock_fd: int):
    relative = Path("jobs") / job["job_id"]
    directory = project / relative
    evidence = {}
    try:
        nominal = directory / "nominal"
        nominal_manifest = _write_bundle(nominal, job, state, "nominal")
        if job["family_id"] in NATIVE_FAMILIES:
            from .asset_native import run_capture

            manifest = _write_bundle(directory, job, state, "closed_loop")
            paths = _job_paths(job)
            evidence["manifest"] = paths["manifest"]
            manifest = run_capture(directory, nominal_manifest, manifest, library,
                                   lambda folder, snapshot: _play_closed(library, folder, snapshot, timeout, lock_fd),
                                   paths)
            evidence.update(paths)
            return _persist_stop(project, stop_job(state, job["job_id"], _measure(directory, manifest, library),
                                                   "completed", evidence=evidence))
        profile = _profile(job, nominal_manifest)
        summary = run_scenario(executable, nominal / "scenario.xosc", nominal, nominal=True,
                               view=False, timeout=timeout, profile=profile,
                               seed=state["seed"], pass_fds=(lock_fd,))
        summary.update(_copyright=nominal_manifest["_copyright"], case_id=job["case_id"],
                       asset_sha256=nominal_manifest["asset_sha256"])
        write_json(nominal / "results.json", summary)
        evidence["nominal"] = (relative / "nominal" / "results.json").as_posix()
        manifest = _write_bundle(directory, job, state, "closed_loop")
        manifest_path = directory / "manifest.json"
        evidence["manifest"] = (relative / "manifest.json").as_posix()
        nominal_field, nominal_value = _nominal_field(job, summary)
        manifest[nominal_field] = nominal_value
        manifest.update(nominal_evidence=evidence["nominal"],
                        nominal_result_sha256=digest(nominal / "results.json"))
        write_json(manifest_path, manifest)
        paths = _job_paths(job)
        if "fcw_signal" in paths:
            if (project / paths["fcw_signal"]).is_file():
                evidence["fcw_signal"] = paths["fcw_signal"]
            _fcw_signal(directory, manifest)
        capture = _play_closed(library, directory, manifest, timeout, lock_fd)
        evidence["osi"] = (relative / "groundtruth.osi").as_posix()
        roles = _resolve_roles(directory, manifest, library, capture["roles"])
        manifest.update(roles=roles, engine_object_ids=capture["roles"], end_reason="completed",
                        last_frame=capture["last_frame"], end_time_s=capture["end_time_s"],
                        stream_sha256=digest(directory / "groundtruth.osi"))
        if "control" in paths:
            evidence["control"] = paths["control"]
            if job["family_id"] in PEDESTRIAN_FAMILIES:
                events_key = "pedestrian_events"
            else:
                events_key = "fcw_robot_events" if is_fcw(job) else "aeb_events"
            manifest[events_key] = capture[events_key]
            manifest["control_sha256"] = digest(project / evidence["control"])
        write_json(manifest_path, manifest)
        acc = _measure(directory, manifest, library)
        result = stop_job(state, job["job_id"], acc, "completed", evidence=evidence)
    except subprocess.TimeoutExpired as exc:
        result = stop_job(state, job["job_id"], JobMeasurements(evidence=evidence), "timeout", detail=str(exc))
    except (OSError, ValueError, RunFailure) as exc:
        reason = exc.reason if isinstance(exc, RunFailure) else "simulation_failed"
        if job["family_id"] in NATIVE_FAMILIES:
            evidence.update({key: value for key, value in _job_paths(job).items() if (project / value).is_file()})
        result = stop_job(state, job["job_id"], JobMeasurements(evidence=evidence), reason, detail=str(exc))
    return _persist_stop(project, result)

def _drain(project: Path, state: dict, executable: Path, library: Path, timeout: int, lock_fd: int) -> None:
    while True:
        state, job = next_job(state)
        if job is None:
            break
        write_json(project / "testbench.json", state)
        state = _run_job(project, state, job, executable, library, timeout, lock_fd)
    _report(project, state)


def _run_catalog(case_ids: list[str]) -> dict:
    # Reconstruct the same scope from ordered case IDs for replay and resume.
    families = []
    for case_id in case_ids:
        family, _, suffix = case_id.rpartition(".")
        if not family or not suffix:
            raise ValueError(f"Unknown case ID {case_id!r}")
        families.append(family)
    return get_catalog(family_ids=families)


def run(output_root: Path, case_ids: list[str], *, seed: int = 1, timeout: int = 60,
        aeb_settings: AebSettings | None = None, fcw_alerts_ns: tuple[int, ...] | None = None,
        road_control: RoadSettings | None = None) -> Path:
    if not 0 <= seed < 2**32 or timeout <= 0:
        raise ValueError("Seed must be uint32 and timeout must be positive")
    state = init_testbench(_run_catalog(case_ids), testbench_id=f"encap-{uuid4().hex}", seed=seed, case_ids=case_ids)
    ccrs_aeb = any(case["family_id"] == CCRS and not is_fcw(case) for case in state["matrix"])
    if ccrs_aeb:
        state["ccrs_aeb"] = asdict(aeb_settings or AebSettings())
    elif aeb_settings is not None:
        raise ValueError("CCRs AEB settings require a selected CCRs AEB case")
    first_fcw = next((case for case in state["matrix"] if is_fcw(case)), None)
    if first_fcw:
        state["ccrs_fcw_alerts_ns"] = list(DEFAULT_ALERTS_NS if fcw_alerts_ns is None else fcw_alerts_ns)
        # Validate the requested signal against the actual scenario window before allocating a project.
        _frozen_bundle({**first_fcw, "job_id": "job-001"}, state, "closed_loop")
    elif fcw_alerts_ns is not None:
        raise ValueError("FCW alert times require a selected CCRs FCW case")
    if any(case["family_id"] == ROAD_EDGE for case in state["matrix"]):
        state["road_control"] = asdict(road_control or RoadSettings())
    elif road_control is not None:
        raise ValueError("Road Edge settings require a selected Road Edge case")
    executable, library = installed_library()
    project = output_root.resolve() / state["testbench_id"]
    project.mkdir(parents=True, exist_ok=False)
    _sync_directory(project.parent)
    with project_lock(project) as lock_fd:
        (project / "jobs").mkdir()
        write_json(project / "testbench.json", state)
        _drain(project, state, executable, library, timeout, lock_fd)
    return project


def _snapshot(project: Path) -> dict:
    return load_testbench((project / "testbench.json").read_text(encoding="utf-8"))


def _verify_frozen(state: dict) -> None:
    case_ids = [row["case_id"] for row in state["matrix"]]
    frozen = init_testbench(_run_catalog(case_ids), testbench_id=state["testbench_id"], seed=state["seed"],
                            case_ids=case_ids)
    if frozen["versions"] != state["versions"]:
        differing = [key for key in frozen["versions"] if frozen["versions"][key] != state["versions"].get(key)]
        raise ValueError(f"Installed package does not match frozen versions: {', '.join(differing)}")
    for expected, actual in zip(frozen["matrix"], state["matrix"], strict=True):
        if any(value != actual.get(key) for key, value in expected.items()
               if key not in {"job_id", "status", "result"}):
            raise ValueError(f"{actual['case_id']}: frozen case definition differs from the current package")
    if any(row["family_id"] == CCRS and not is_fcw(row) for row in state["matrix"]):
        AebSettings(**state["ccrs_aeb"])
    if any(is_fcw(row) for row in state["matrix"]) and not isinstance(state.get("ccrs_fcw_alerts_ns"), list):
        raise ValueError("Missing frozen FCW alerts")
    if any(row["family_id"] == ROAD_EDGE for row in state["matrix"]):
        RoadSettings(**state["road_control"])


def _validate_capture(project: Path, state: dict, job: dict, library: Path) -> dict:
    paths = _job_paths(job)
    manifest = read_json(project / paths["manifest"])
    directory = (project / paths["manifest"]).parent
    candidate = _frozen_bundle(job, state, "closed_loop")
    packaged = loads_json(candidate["manifest.json"].decode())
    if job["family_id"] in NATIVE_FAMILIES:
        from .asset_native import validate_capture

        nominal = loads_json(_frozen_bundle(job, state, "nominal")["manifest.json"].decode())
        validate_capture(directory, manifest, packaged, nominal, library, paths)
        return manifest
    runtime_fields = {"roles", "nominal_evidence", "end_reason", "last_frame"}
    for key, value in packaged.items():
        if key not in runtime_fields and manifest.get(key) != value:
            raise ValueError(f"{job['case_id']}: closed-loop manifest field differs: {key}")
    if manifest["end_reason"] != "completed" or manifest["nominal_evidence"] != paths["nominal"]:
        raise ValueError(f"{job['case_id']}: missing valid completion marker or nominal reference")
    frame_count = round(manifest["duration_s"] * 100)
    if (manifest["last_frame"] != frame_count or
            abs(manifest["end_time_s"] - manifest["duration_s"]) > 1e-6):
        raise ValueError(f"{job['case_id']}: completion marker has an invalid sample window")
    for name, fingerprint in packaged["asset_sha256"].items():
        if digest(directory / name) != fingerprint:
            raise ValueError(f"{job['case_id']}: closed-loop asset SHA-256 mismatch for {name}")
    if digest(project / paths["osi"]) != manifest["stream_sha256"]:
        raise ValueError(f"{job['case_id']}: OSI stream SHA-256 mismatch")
    if "control" in paths and digest(project / paths["control"]) != manifest["control_sha256"]:
        raise ValueError(f"{job['case_id']}: control trace SHA-256 mismatch")
    if "fcw_signal" in paths:
        _fcw_signal(directory, manifest)
    nominal_path = project / paths["nominal"]
    nominal_digest = manifest.get("nominal_result_sha256")
    if digest(nominal_path) != nominal_digest:
        raise ValueError(f"{job['case_id']}: nominal result SHA-256 mismatch")
    nominal = read_json(nominal_path)
    baseline = _frozen_bundle(job, state, "nominal")
    baseline_manifest = loads_json(baseline["manifest.json"].decode())
    if read_json(nominal_path.parent / "manifest.json") != baseline_manifest:
        raise ValueError(f"{job['case_id']}: nominal manifest differs from frozen assets")
    for name, fingerprint in baseline_manifest["asset_sha256"].items():
        if digest(nominal_path.parent / name) != fingerprint:
            raise ValueError(f"{job['case_id']}: nominal asset SHA-256 mismatch for {name}")
    independent = check_trace(nominal_path.parent / "trace.csv", nominal=True,
                              profile=_profile(job, baseline_manifest))
    nominal_field, nominal_value = _nominal_field(job, independent)
    if (nominal["case_id"] != job["case_id"] or nominal["asset_sha256"] != baseline_manifest["asset_sha256"]
            or any(nominal.get(key) != value for key, value in independent.items())
            or manifest[nominal_field] != nominal_value):
        raise ValueError(f"{job['case_id']}: nominal evidence does not match the independent trace check")
    roles = _resolve_roles(directory, manifest, library, manifest["engine_object_ids"])
    if roles != manifest["roles"]:
        raise ValueError(f"{job['case_id']}: role evidence differs from first-frame OSI")
    return manifest


def _recover_running(project: Path, state: dict, job: dict, library: Path) -> dict:
    paths = _job_paths(job)
    available = {key: value for key, value in paths.items() if (project / value).is_file()}
    path = project / paths["manifest"]
    try:
        if not path.is_file() or read_json(path).get("end_reason") != "completed":
            result = stop_job(state, job["job_id"], JobMeasurements(), "interrupted", evidence=available)
        else:
            manifest = _validate_capture(project, state, job, library)
            acc = _measure(path.parent, manifest, library)
            result = stop_job(state, job["job_id"], acc, "completed", evidence=available)
    except (OSError, KeyError, TypeError, ValueError, RunFailure) as exc:
        reason = exc.reason if isinstance(exc, RunFailure) else "osi_failed"
        result = stop_job(state, job["job_id"], JobMeasurements(), reason, detail=str(exc), evidence=available)
    return _persist_stop(project, result)


def resume(project: Path, *, timeout: int = 60) -> Path:
    if timeout <= 0:
        raise ValueError("Timeout must be positive")
    project = project.resolve()
    with project_lock(project) as lock_fd:
        state = _snapshot(project)
        _verify_frozen(state)
        if (project / "checksums.json").is_file():
            verify_checksums(project, read_json(project / "checksums.json"), state["matrix"])
            _checked_assessment(project, state)
            return project
        executable, library = installed_library()
        running = next((row for row in state["matrix"] if row["status"] == "running"), None)
        if running is not None:
            state = _recover_running(project, state, running, library)
        _drain(project, state, executable, library, timeout, lock_fd)
    return project


def _checked_assessment(project: Path, state: dict) -> dict:
    assessment = read_json(project / "assessment.json")
    expected = complete(state)
    if expected != assessment:
        for row, saved in zip(expected["matrix"], assessment.get("matrix", [])):
            if row != saved:
                raise ValueError(f"{row['case_id']}: assessment differs from its terminal snapshot")
        raise ValueError("Assessment manifest or counts differ from the terminal snapshot")
    return assessment


def verify(project: Path) -> int:
    """Check the sealed file inventory and SHA-256 without invoking the simulator."""
    state = _snapshot(project)
    return verify_checksums(project, read_json(project / "checksums.json"), state["matrix"])


def replay(project: Path) -> list[str]:
    """Recompute valid closed-loop results from the saved OSI bytes and frozen versions."""
    state = _snapshot(project)
    _verify_frozen(state)
    assessment = _checked_assessment(project, state)
    _, library = installed_library()
    verified = []
    for index, row in enumerate(assessment["matrix"]):
        if row["status"] != "succeeded":
            continue
        directory = project / "jobs" / row["job_id"]
        manifest = _validate_capture(project, state, row, library)
        acc = _measure(directory, manifest, library)
        active = deepcopy(state)
        active["matrix"][index].update(status="running", result=None)
        saved = row["result"]
        stopped = stop_job(active, row["job_id"], acc, "completed", evidence=_job_paths(row))
        observed = stopped.job["result"]
        # Earlier reports could carry an empty relative-impact field for a
        # family that does not measure it. All actual measurements still match.
        if ("vrel_impact" not in observed["kpis"] and
                saved["kpis"].get("vrel_impact") == {"value": None, "unit": "km/h"}):
            saved = {**saved, "kpis": {name: measurement for name, measurement in saved["kpis"].items()
                                      if name != "vrel_impact"}}
        if observed != saved:
            raise ValueError(f"{row['case_id']}: saved result differs from OSI replay")
        verified.append(row["case_id"])
    return verified


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    start = commands.add_parser("run")
    choices = start.add_mutually_exclusive_group(required=True)
    choices.add_argument("--case-id", action="append")
    choices.add_argument("--all", action="store_true", help="run the original CCCscp catalog")
    choices.add_argument("--family", action="append", help="select a family, repeat to combine families")
    start.add_argument("--output-root", type=Path, required=True)
    start.add_argument("--seed", type=int, default=1)
    start.add_argument("--timeout", type=int, default=60)
    start.add_argument("--reaction-s", type=float, help="CCRs reference AEB reaction time (default: 0.55 s)")
    start.add_argument("--max-decel-mps2", type=float, help="CCRs reference AEB deceleration limit (default: 5 m/s²)")
    start.add_argument("--jerk-mps3", type=float, help="CCRs reference AEB deceleration build rate (default: 15 m/s³)")
    start.add_argument("--trigger-ttc-s", type=float, help="CCRs reference AEB trigger TTC (default: 1.5 s)")
    start.add_argument("--aeb-disabled", action="store_true", help="use the CCRs unbraked comparison configuration")
    warning = start.add_mutually_exclusive_group()
    warning.add_argument("--fcw-alert-s", type=float, action="append",
                         help="scripted CCRs audible-event time in seconds, repeat in time order (default: 2)")
    warning.add_argument("--fcw-no-alert", action="store_true", help="record a complete FCW channel with no alert")
    road = start.add_argument_group("Road Edge reference control")
    road.add_argument("--road-mode", choices=("off", "ldw", "elk"))
    road.add_argument("--road-warning-dtle-m", type=float, help="LDW request clearance in m")
    road.add_argument("--road-warning-latency-s", type=float, help="LDW output delay in s")
    road.add_argument("--road-elk-dtle-m", type=float, help="ELK request clearance in m")
    road.add_argument("--road-elk-latency-s", type=float, help="ELK steering delay in s")
    road.add_argument("--road-steer-rate-rad-s", type=float, help="ELK front wheel steer ramp in rad/s")
    road.add_argument("--road-max-steer-rad", type=float, help="ELK front wheel steer limit in rad")
    road.add_argument("--road-characterize-ldw", action="store_true",
                      help="also capture a same-speed 0.7 m/s warning run for eligible Extended cells")
    definitions = commands.add_parser("definitions")
    definitions.add_argument("--output", type=Path, required=True)
    definitions.add_argument("--family", action="append", help="export definitions for one or more families")
    recover = commands.add_parser("resume")
    recover.add_argument("project", type=Path)
    recover.add_argument("--timeout", type=int, default=60)
    integrity = commands.add_parser("verify")
    integrity.add_argument("project", type=Path)
    rerun = commands.add_parser("replay")
    rerun.add_argument("project", type=Path)
    export = commands.add_parser("export")
    export.add_argument("assessment", type=Path)
    export.add_argument("--output", type=Path, required=True)
    export.add_argument("--template", type=Path, help="write predictions to a pristine IVEX 5.4.10 CA template")
    args = parser.parse_args()
    try:
        if args.command == "run":
            selection = args.case_id
            if selection is None:
                selection = [case["case_id"] for case in get_catalog(family_ids=args.family)["cases"]]
            overrides = {name: getattr(args, name) for name in
                         ("reaction_s", "max_decel_mps2", "jerk_mps3", "trigger_ttc_s") if getattr(args, name) is not None}
            settings = AebSettings(enabled=not args.aeb_disabled, **overrides) if overrides or args.aeb_disabled else None
            alerts = () if args.fcw_no_alert else None
            if args.fcw_alert_s:
                alerts = alert_nanoseconds(args.fcw_alert_s)
            road_options = {key: value for key in RoadSettings.__dataclass_fields__
                            if (value := getattr(args, f"road_{key}")) is not None}
            if not road_options.get("characterize_ldw"):
                road_options.pop("characterize_ldw", None)
            print(run(args.output_root, selection, seed=args.seed, timeout=args.timeout,
                      aeb_settings=settings, fcw_alerts_ns=alerts,
                      road_control=RoadSettings(**road_options) if road_options else None), flush=True)
        elif args.command == "definitions":
            catalog = get_catalog(family_ids=args.family)
            args.output.mkdir(parents=True)
            for name, data in render_distributions(catalog).items():
                path = args.output / name
                path.parent.mkdir(parents=True, exist_ok=True)
                write_bytes(path, data)
            write_bytes(args.output / "TestCases.xlsx", render_test_cases(catalog))
        elif args.command == "resume":
            print(resume(args.project, timeout=args.timeout), flush=True)
        elif args.command == "verify":
            print(f"Verified SHA-256 for {verify(args.project)} files")
        elif args.command == "replay":
            verified = replay(args.project)
            print(f"Replayed {len(verified)} cases: {', '.join(verified)}")
        elif args.command == "export":
            assessment = read_json(args.assessment)
            if args.template:
                if args.output.resolve() == args.template.resolve():
                    raise ValueError("Official export output must differ from the template")
                report = render_ca_predictions(assessment, args.template)
            else:
                report = render_excel(assessment)
            write_bytes(args.output, report)
    except (OSError, KeyError, TypeError, ValueError, RuntimeError) as exc:
        parser.exit(1, f"{exc}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
