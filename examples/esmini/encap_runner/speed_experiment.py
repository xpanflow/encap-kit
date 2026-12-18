# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Run and replay a local AEB experiment at a selected initial speed."""

import argparse
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from math import hypot, isclose
import os
from pathlib import Path
from shutil import move
from tempfile import TemporaryDirectory
from uuid import uuid4
import xml.etree.ElementTree as ET

from encap_kit import get_catalog, materialize
from encap_kit.contracts import COPYRIGHT, CaseSpec
from encap_kit.metrics.osi import measurements
from encap_kit.scenarios.crossing import FAMILY as CROSSING
from encap_kit.scenarios.longitudinal import CCRS

from . import aeb_demo, scheduler
from .checks import _frames, check_trace
from .controllers.ccrs_aeb import MODEL, AebSettings
from .controllers.crossing_control import Settings
from .evidence import build_checksums, digest, verify_checksums
from .osi_worker import _ControllerCapture, bind_roles
from .run import check_log, expected_road, run_scenario
from .scheduler import (
    _ground_truth_type, _measure, _nominal_field, _osi_frames, _play_closed, _profile,
    _resolve_roles, installed_library, read_json, write_json,
)


ENGINEERING_SCHEMA = "encap-engineering/1"
SCENARIO_TIMEOUT_S = 120
JOB_ID = "job-001"
RUN_RESULT = "experiment-result.json"
# I71 always uses the near side. Seed 3 also selects the near side for I72.
CROSSING_COMPARISON_SEED = 3
FAMILIES = {"CCRs": CCRS, "CCCscp": CROSSING}
SPEED_LIMITS = {CCRS: (10, 50), CROSSING: (20, 50)}
MATRIX_CELLS = {CCRS: ("G3", "G4", "G5", "G6", "G7"), CROSSING: ("I71", "I72")}
TEMPLATE_CELL = {CCRS: "G5", CROSSING: "I71"}
SHEET = "FC - Car & PTW pred."


@dataclass(frozen=True)
class SpeedSelection:
    source: CaseSpec
    tenths: int
    matrix_point: bool


def _steps(value: object, *, minimum: Decimal, maximum: Decimal, scale: int, message: str) -> int:
    if type(value) not in (int, float, Decimal):
        raise ValueError(message)
    decimal = Decimal(str(value))
    if not decimal.is_finite() or not minimum <= decimal <= maximum:
        raise ValueError(message)
    steps = int(decimal * scale)
    if Decimal(steps) / scale != decimal:
        raise ValueError(message)
    return steps


def select_speed(family: str, speed_kmh: object) -> SpeedSelection:
    if family not in SPEED_LIMITS:
        raise ValueError("Select CCRs or CCCscp")
    minimum, maximum = SPEED_LIMITS[family]
    tenths = _steps(speed_kmh, minimum=Decimal(minimum), maximum=Decimal(maximum), scale=10,
                    message=f"Use a speed from {minimum} to {maximum} km/h in 0.1 km/h steps")
    cells = MATRIX_CELLS[family]
    cases = {case["official_address"]["cell"]: case for case in get_catalog(family_ids=[family])["cases"]
             if case["official_address"]["sheet"] == SHEET and case["official_address"]["cell"] in cells}
    if set(cases) != set(cells):
        raise ValueError(f"{family}: expected matrix cases are missing")
    for case in cases.values():
        if case["parameters"]["ego_speed_kmh"] * 10 == tenths:
            return SpeedSelection(case, tenths, True)
    return SpeedSelection(cases[TEMPLATE_CELL[family]], tenths, False)


def _experiment_row(source, tenths):
    family = source["family_id"]
    parameters = {**source["parameters"], "ego_speed_kmh": tenths / 10}
    return {
        "case_id": f"{family}.engineering-{tenths}", "family_id": family, "job_id": JOB_ID,
        "parameters": parameters, "units": source["units"], "range": "engineering", "official_address": None,
        "source_case_id": source["case_id"], "status": "succeeded",
    }


def _engineering_bundle(source, row, testbench_id, purpose):
    files = materialize({**source, "job_id": JOB_ID}, testbench_id=testbench_id, purpose=purpose)
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
    document = ET.fromstring(files["scenario.xosc"], parser=parser)
    speed = document.find("./ParameterDeclarations/ParameterDeclaration[@name='EgoSpeedKmh']")
    header = document.find("FileHeader")
    if speed is None or header is None:
        raise ValueError("The materialized scenario is missing its initial speed or file header")
    speed.set("value", str(row["parameters"]["ego_speed_kmh"]))
    header.set("description", f"{row['case_id']} engineering simulation")
    files["scenario.xosc"] = ET.tostring(document, encoding="utf-8", xml_declaration=True)
    manifest = json.loads(files.pop("manifest.json"))
    manifest.update(case_id=row["case_id"], official_address=None, parameters=row["parameters"],
                    engineering={"schema": ENGINEERING_SCHEMA, "source_case_id": source["case_id"]},
                    asset_sha256={name: sha256(data).hexdigest() for name, data in files.items()})
    return files, manifest


def _write_bundle(root, source, row, testbench_id, purpose):
    files, manifest = _engineering_bundle(source, row, testbench_id, purpose)
    root.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        with (root / name).open("xb") as file:
            file.write(data)
    return manifest


def _check_speed(observed, expected, capture):
    if not isclose(observed, expected, rel_tol=0, abs_tol=.001):
        raise ValueError(f"{capture} initial VUT speed {observed:g} km/h differs from {expected:g} km/h")


def _check_nominal_speed(trace, row):
    frames = _frames(trace)
    try:
        _, actors = next(frames)
    finally:
        frames.close()
    _check_speed(actors["VUT"].speed * 3.6, row["parameters"]["ego_speed_kmh"], "Nominal CSV")


def _check_closed(directory, manifest, row, library):
    stream = _osi_frames(directory / "groundtruth.osi")
    try:
        frame = _ground_truth_type(library).FromString(next(stream))
    finally:
        stream.close()
    roles = bind_roles(frame, manifest["role_entities"], manifest["engine_object_ids"])
    if roles != manifest["roles"]:
        raise ValueError("Engineering OSI roles differ from the first-frame binding")
    ego, = (obj.base for obj in frame.moving_object if obj.HasField("id") and obj.id.value == roles["VUT"])
    _check_speed(hypot(ego.velocity.x, ego.velocity.y) * 3.6, row["parameters"]["ego_speed_kmh"], "Closed-loop OSI")


def _kpis(avoided, impact_kmh, impact_s):
    return {"avoidance": {"value": avoided, "unit": "boolean"},
            "v_impact": {"value": impact_kmh, "unit": "km/h"},
            "t_impact": {"value": impact_s, "unit": "s"}}


def _ccrs_metrics(directory, manifest, library):
    observed, problem = measurements(_measure(directory, manifest, library), "completed")
    if problem:
        raise ValueError(problem)
    return _kpis(observed.avoidance, observed.v_impact_kmh, observed.t_impact_s)


def _ccrs_capture(directory, manifest, library, reaction_s):
    settings = AebSettings(reaction_s=reaction_s)
    manifest["controller"].update(reference_model=MODEL, settings=asdict(settings), aebAvailable=True)
    write_json(directory / "manifest.json", manifest)
    captured = _play_closed(library, directory, manifest, SCENARIO_TIMEOUT_S, None)
    roles = _resolve_roles(directory, manifest, library, captured["roles"])
    manifest.update(roles=roles, engine_object_ids=captured["roles"], end_reason="completed",
                    last_frame=captured["last_frame"], end_time_s=captured["end_time_s"],
                    aeb_events=captured["aeb_events"], control_sha256=digest(directory / "aeb-control.jsonl"),
                    stream_sha256=digest(directory / "groundtruth.osi"))
    return _ccrs_metrics(directory, manifest, library)


def _crossing_capture(directory, manifest, library, row, reaction_s):
    write_json(directory / "manifest.json", manifest)
    # The demo owns a fresh directory. Transfer only its completed engineering capture.
    with TemporaryDirectory(prefix="crossing-", dir=directory.parent) as work:
        demo = Path(work) / "capture"
        result = aeb_demo.run(library, directory, demo, row, Settings(reaction_s=reaction_s), log_to_console=False)
        check_log(demo / "esmini.log", expected_road(demo / "scenario.xosc"))
        record = read_json(demo / "visibility-manifest.json")
        for path in demo.iterdir():
            move(path, directory / path.name)
    manifest.update(record["measurement_manifest"], end_reason="completed")
    manifest["controller"].update(settings=record["controller"], sensor_mode=record["sensor_mode"])
    return _kpis(result["avoided"], result["impact_kmh"], result["first_contact_s"])


def _run_engineering(project: Path, selection: SpeedSelection, reaction_s: float) -> None:
    source = selection.source
    row = _experiment_row(source, selection.tenths)
    testbench_id = f"engineering-{uuid4().hex}"
    directory = project / "jobs" / JOB_ID
    nominal = directory / "nominal"
    executable, library = installed_library()
    nominal_manifest = _write_bundle(nominal, source, row, testbench_id, "nominal")
    write_json(nominal / "manifest.json", nominal_manifest)
    summary = run_scenario(executable, nominal / "scenario.xosc", nominal, nominal=True, view=False,
                           timeout=SCENARIO_TIMEOUT_S, profile=_profile(row, nominal_manifest))
    _check_nominal_speed(nominal / "trace.csv", row)
    write_json(nominal / "results.json", {"_copyright": COPYRIGHT, **summary})
    manifest = _write_bundle(directory, source, row, testbench_id, "closed_loop")
    name, value = _nominal_field(row, summary)
    manifest.update({name: value}, nominal_evidence=f"jobs/{JOB_ID}/nominal/results.json",
                    nominal_result_sha256=digest(nominal / "results.json"))
    if row["family_id"] == CROSSING:
        kpis = _crossing_capture(directory, manifest, library, row, reaction_s)
    else:
        kpis = _ccrs_capture(directory, manifest, library, reaction_s)
    _check_closed(directory, manifest, row, library)
    write_json(directory / "manifest.json", manifest)
    row["result"] = {"prediction_color": None, "end_reason": "completed", "kpis": kpis, "error": None}
    write_json(project / "assessment.json", {"_copyright": COPYRIGHT, "schema_version": 1,
               "engineering_schema": ENGINEERING_SCHEMA, "testbench_id": testbench_id,
               "reaction_s": reaction_s, "matrix": [row]})
    write_json(project / "checksums.json", build_checksums(project))


def run(project: Path, family: str, speed_kmh: object, reaction_s: object = 0.55) -> Path:
    """Return the directory containing the result for a matrix or custom speed."""
    selection = select_speed(family, speed_kmh)
    reaction = _steps(reaction_s, minimum=Decimal(0), maximum=Decimal("1.5"), scale=20,
                      message="Use a reaction time from 0 to 1.50 seconds in 0.05-second steps") / 20
    project = project.resolve()
    project.mkdir(parents=True, exist_ok=False)
    if not selection.matrix_point:
        _run_engineering(project, selection, reaction)
        return project

    case_id = selection.source["case_id"]
    settings = AebSettings(reaction_s=reaction) if family == CCRS else None
    seed = CROSSING_COMPARISON_SEED if family == CROSSING else 1
    reference = scheduler.run(project / "reference", [case_id], seed=seed, aeb_settings=settings,
                              timeout=SCENARIO_TIMEOUT_S)
    row, = read_json(reference / "assessment.json")["matrix"]
    if row["status"] != "succeeded":
        raise RuntimeError(f"{case_id}: {row['result']['error']}. See {reference}")
    result = reference
    if family == CROSSING:
        result = project / "external-aeb"
        _, library = installed_library()
        aeb_demo.run(library, reference / "jobs" / row["job_id"], result, row, Settings(reaction_s=reaction),
                     log_to_console=False)
        check_log(result / "esmini.log", expected_road(result / "scenario.xosc"))
    write_json(project / RUN_RESULT, {"_copyright": COPYRIGHT, "result": result.relative_to(project).as_posix()})
    return result


def verify_engineering(project: Path) -> dict:
    assessment = read_json(project / "assessment.json")
    testbench_id = assessment.get("testbench_id")
    if assessment["engineering_schema"] != ENGINEERING_SCHEMA or not isinstance(testbench_id, str) or not testbench_id:
        raise ValueError("Unsupported engineering assessment identity")
    row, = assessment["matrix"]
    verify_checksums(project, read_json(project / "checksums.json"), [row])
    selection = select_speed(row["family_id"], row["parameters"]["ego_speed_kmh"])
    expected = _experiment_row(selection.source, selection.tenths)
    if (selection.matrix_point or row["result"]["prediction_color"] is not None
            or any(row.get(key) != value for key, value in expected.items())):
        raise ValueError("Engineering case differs from the selected speed and source case")
    return row


def _external_aeb_assets(files: dict[str, bytes]) -> dict[str, bytes]:
    """Apply the reference AEB scenario transform before comparing the captured assets."""
    with TemporaryDirectory() as work:
        source, capture = Path(work) / "source", Path(work) / "capture"
        source.mkdir()
        capture.mkdir()
        for name, content in files.items():
            (source / name).write_bytes(content)
        scenario, map_name = aeb_demo.configure_scenario(source, capture, delay=0, removed=())
        return {scenario.name: scenario.read_bytes(), map_name: (capture / map_name).read_bytes()}


def _verify_bundle(directory: Path, manifest: dict, expected: dict, files: dict[str, bytes],
                   *, runtime_fields: set[str]) -> None:
    for key, value in expected.items():
        if key not in runtime_fields and manifest.get(key) != value:
            raise ValueError(f"{directory.name}: engineering manifest field differs: {key}")
    fingerprints = {name: sha256(content).hexdigest() for name, content in files.items()}
    if manifest.get("asset_sha256") != fingerprints:
        raise ValueError(f"{directory.name}: engineering asset fingerprints differ from the installed Kit")
    for name, content in files.items():
        if (directory / name).read_bytes() != content:
            raise ValueError(f"{directory.name}: engineering asset differs from the installed Kit: {name}")



def _replay_ccrs(directory, manifest, library):
    control = _ControllerCapture(library, manifest)
    with (directory / "aeb-control.jsonl").open(encoding="utf-8") as signals:
        for seq, (raw, saved) in enumerate(zip(_osi_frames(directory / "groundtruth.osi"), signals, strict=True)):
            actual = control.update(seq, raw, manifest["role_entities"], manifest["engine_object_ids"],
                                    active=seq < manifest["last_frame"])
            if seq == 0:
                actual["_copyright"] = COPYRIGHT
            if actual != json.loads(saved):
                raise ValueError(f"Engineering AEB control differs at frame {seq}")
    if control.control.events() != manifest["aeb_events"]:
        raise ValueError("Engineering AEB events differ on replay")
    return _ccrs_metrics(directory, manifest, library)


def _replay_engineering(project: Path) -> dict:
    project = project.resolve()
    row = verify_engineering(project)
    directory = project / "jobs" / JOB_ID
    nominal = directory / "nominal"
    manifest = read_json(directory / "manifest.json")
    nominal_manifest = read_json(nominal / "manifest.json")
    source = select_speed(row["family_id"], row["parameters"]["ego_speed_kmh"]).source
    assessment = read_json(project / "assessment.json")
    testbench_id = assessment["testbench_id"]
    files, expected = _engineering_bundle(source, row, testbench_id, "nominal")
    _verify_bundle(nominal, nominal_manifest, expected, files, runtime_fields=set())
    files, expected = _engineering_bundle(source, row, testbench_id, "closed_loop")
    runtime_fields = {"asset_sha256", "roles", "controller", "nominal_evidence", "end_reason", "last_frame"}
    if row["family_id"] == CROSSING:
        files = _external_aeb_assets(files)
        runtime_fields.add("duration_s")
    _verify_bundle(directory, manifest, expected, files, runtime_fields=runtime_fields)
    if (manifest["end_reason"] != "completed"
            or manifest["nominal_evidence"] != f"jobs/{JOB_ID}/nominal/results.json"):
        raise ValueError("Engineering run is missing its completion marker or nominal reference")
    for path, key in ((nominal / "results.json", "nominal_result_sha256"),
                      (directory / "groundtruth.osi", "stream_sha256")):
        if manifest.get(key) != digest(path):
            raise ValueError(f"Engineering {path.name} SHA-256 mismatch")
    if row["family_id"] == CCRS and manifest.get("control_sha256") != digest(directory / "aeb-control.jsonl"):
        raise ValueError("Engineering control trace SHA-256 mismatch")
    if manifest["controller"].get("settings", {}).get("reaction_s") != assessment["reaction_s"]:
        raise ValueError("Engineering controller reaction time differs from the assessment")
    _, library = installed_library()
    trace = nominal / "trace.csv"
    _check_nominal_speed(trace, row)
    measured = check_trace(trace, nominal=True, profile=_profile(row, nominal_manifest))
    saved = read_json(nominal / "results.json")
    if any(saved[key] != value for key, value in measured.items()):
        raise ValueError("Engineering nominal measurement differs on replay")
    _check_closed(directory, manifest, row, library)
    if row["family_id"] == CROSSING:
        observed = aeb_demo.replay(library, directory)
        kpis = _kpis(observed["avoided"], observed["impact_kmh"], observed["first_contact_s"])
    else:
        kpis = _replay_ccrs(directory, manifest, library)
    if kpis != row["result"]["kpis"]:
        raise ValueError("Engineering assessment differs on OSI replay")
    return row


def replay(project: Path) -> dict:
    project = project.resolve()
    index = project / RUN_RESULT
    if index.is_file():
        result = (project / read_json(index)["result"]).resolve()
        if result == project or not result.is_relative_to(project):
            raise ValueError("Experiment result must be inside the output directory")
        project = result
    if (project / "testbench.json").is_file():
        return {"replayed": scheduler.replay(project)}
    if (project / "visibility-manifest.json").is_file():
        _, library = installed_library()
        return aeb_demo.replay(library, project)
    return _replay_engineering(project)


def _decimal_argument(text: str) -> Decimal:
    try:
        return Decimal(text)
    except InvalidOperation as error:
        raise argparse.ArgumentTypeError(f"Expected a decimal number, got {text!r}") from error


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="operation", required=True)
    capture = commands.add_parser("run")
    capture.add_argument("--family", choices=FAMILIES, required=True)
    capture.add_argument("--speed-kmh", type=_decimal_argument, required=True)
    capture.add_argument("--reaction-s", type=_decimal_argument, default=Decimal("0.55"))
    capture.add_argument("--output", type=Path, required=True)
    repeat = commands.add_parser("replay")
    repeat.add_argument("project", type=Path)
    args = parser.parse_args()
    os.environ.pop("ESMINI_CONFIG_FILE", None)
    try:
        if args.operation == "run":
            print(run(args.output, FAMILIES[args.family], args.speed_kmh, args.reaction_s))
        else:
            print(json.dumps(replay(args.project), indent=2))
    except (OSError, KeyError, TypeError, ValueError, RuntimeError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
