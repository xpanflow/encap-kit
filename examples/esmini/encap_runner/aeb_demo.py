# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Tunable CCCscp simulator-only AEB with IVEX scoring for matrix cases."""

import argparse
from collections import Counter
import csv
import ctypes as c
from dataclasses import asdict
from itertools import islice
import json
import os
from pathlib import Path
import shutil
from struct import pack
from uuid import uuid4
import xml.etree.ElementTree as ET

from euroncap_rating_2026.common import (
    CliCommand, PREDICTION_COLOR_MAP, PredictionColor, check_protocol, check_version, load_sheet_with_bg_colors,
)
from openpyxl import load_workbook
from openpyxl.comments import Comment
from openpyxl.styles import PatternFill
from openpyxl.worksheet.views import Selection

from encap_kit import begin_kpi, dumps_json, get_catalog, rate_cccscp, step
from encap_kit.contracts import COPYRIGHT
from encap_kit.metrics.osi import measurements
from encap_kit.metrics.visibility import FRONT_EXAMPLE, SAMPLE_COUNT, SAMPLE_INSET, SensorConfig

from .controllers.crossing_control import AebController, Settings, VehicleState, observe_target, time_to_overlap
from .evidence import digest
from .osi_worker import MAX_MESSAGE_BYTES, STEP_S, load_engine
from .scheduler import (
    _bind_roles, _checked_assessment, _ground_truth_type, _osi_frames, _snapshot, _verify_frozen,
    installed_library, read_json, verify, write_json,
)


DURATION = 20.0


def configure_scenario(source: Path, work: Path, delay: float, removed: tuple[str, ...]) -> tuple[Path, str]:
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
    tree = ET.parse(source / "scenario.xosc", parser=parser)
    actor = tree.find(".//ScenarioObject[@name='VUT']")
    object_controller = actor.find("ObjectController")
    object_controller.set("name", "ExternalController")
    controller = object_controller.find("Controller")
    controller.set("name", "ExternalController")
    properties = controller.find("Properties")
    properties.clear()
    ET.SubElement(properties, "Property", name="esminiController", value="ExternalController")
    ET.SubElement(properties, "Property", name="mode", value="additive")
    activation = tree.find(".//Private[@entityRef='VUT']//ActivateControllerAction")
    activation.set("objectControllerRef", "ExternalController")
    end = tree.find("./Storyboard/StopTrigger//SimulationTimeCondition")
    end.set("value", str(DURATION))
    if delay:
        start = tree.find(".//SimulationTimeCondition[@value='$TargetStartTimeS']")
        initial_time = tree.find(".//ParameterDeclaration[@name='TargetStartTimeS']")
        start.set("value", str(float(initial_time.attrib["value"]) + delay))
    for parent, element, key in (("./Entities", "ScenarioObject", "name"),
                                 ("./Storyboard/Init/Actions", "Private", "entityRef")):
        container = tree.find(parent)
        for entity in removed:
            node = container.find(f"{element}[@{key}='{entity}']")
            if node is None:
                raise ValueError(f"Required obstruction {entity!r} is missing from {parent}")
            container.remove(node)
    filename = work / "scenario.xosc"
    tree.write(filename, encoding="utf-8", xml_declaration=True)
    map_name = tree.find("./RoadNetwork/LogicFile").get("filepath")
    shutil.copyfile(source / map_name, work / map_name)
    return filename, map_name


class _Evaluation:
    def __init__(self, record: dict) -> None:
        self.record = record
        self.manifest, self.row = record["measurement_manifest"], record["case"]
        self.sensor = SensorConfig(**record["sensor"])
        self.mode = record["sensor_mode"]
        if self.mode not in ("truth", "gated"):
            raise ValueError("Unsupported visibility observation mode")
        self.controller = AebController(Settings(**record["controller"]), record["braking_enabled"])
        self.acc = begin_kpi(self.manifest)
        self.first_times = dict.fromkeys(("first_geometric_visibility_s", "first_detection_s",
                                         "first_observation_s", "first_brake_response_s"))
        self.samples = Counter()
        self.stopped = self.sampled_contact = None
        self.speed = 0.0

    def update(self, seq: int, gt, *, active: bool) -> tuple[dict, tuple]:
        time_s = gt.timestamp.seconds + gt.timestamp.nanos * 1e-9
        self.acc = step(self.acc, seq, gt)
        if self.acc.problem is not None:
            raise ValueError(self.acc.problem)
        ego, target, sight, detected, observation = observe_target(gt, self.manifest["roles"], self.sensor, self.mode)
        if ego is None or target is None:
            raise ValueError(f"Full GT lacks the kinematics required by the CCCscp evaluator at frame {seq}")
        previous_decel = self.controller.decel
        commanded = self.controller.first_command_s is not None
        ttc, command = self.controller.tick(time_s, ego, observation, active=active)
        for name, happened in (("first_geometric_visibility_s", sight.visible_samples > 0),
                               ("first_detection_s", detected), ("first_observation_s", observation is not None),
                               ("first_brake_response_s", commanded and ego.speed < self.speed - 1e-6)):
            if happened and self.first_times[name] is None:
                self.first_times[name] = time_s
        if self.sampled_contact is None and time_to_overlap(ego, target, 0.0) is not None:
            self.sampled_contact = time_s
        if self.first_times["first_brake_response_s"] is not None and self.stopped is None and ego.speed < 1e-3:
            clearance = target.x_m - ego.x_m - ego.extents[0] - target.extents[0]
            self.stopped = (time_s, ego.x_m, clearance)
        self.speed = ego.speed
        self.samples[sight.state] += 1
        frame = {
            "seq": seq, "time_s": time_s, **asdict(sight), "detected": detected,
            "evaluation_target_present": True, "ego_state": asdict(ego),
            "observation_source": self.mode if observation is not None else None,
            "observation": asdict(observation) if observation is not None else None,
            "predicted_ttc_s": ttc, "trigger_s": self.controller.trigger_s,
            "command_speed_mps": command, "brake_response_s": self.first_times["first_brake_response_s"],
        }
        if seq == 0:
            frame["_copyright"] = COPYRIGHT
        trace = (time_s, ego.x_m, ego.speed * 3.6, target.y_m, target.speed * 3.6, ttc, previous_decel)
        return frame, trace

    def result(self) -> dict:
        observed, problem = measurements(self.acc, "completed")
        if problem is not None:
            raise ValueError(problem)
        row = self.row
        stopped_s, stopped_x, clearance = self.stopped or (None, None, None)
        result = {
            "run_id": self.record["run_id"], "variant_id": self.record["variant_id"],
            "case_id": row["case_id"], "official_address": row["official_address"],
            "ego_setpoint_kmh": row["parameters"]["ego_speed_kmh"], "tier": row["range"],
            "approach": self.manifest["approach"], "sensor_mode": self.mode,
            "lighting": self.record["lighting"], "samples": sum(self.samples.values()),
            "visibility_counts": dict(self.samples), **self.first_times,
            "trigger_s": self.controller.trigger_s, "brake_command_s": self.controller.first_command_s,
            "brake_start_s": self.first_times["first_brake_response_s"],
            "stopped_time_s": stopped_s, "stopped_center_x_m": stopped_x,
            "stopped_clearance_to_target_lane_m": clearance,
            "sampled_contact_s": self.sampled_contact, "final_speed_kmh": self.speed * 3.6,
            "avoided": observed.avoidance, "first_contact_s": observed.t_impact_s, "impact_kmh": observed.v_impact_kmh,
        }
        if "engineering" not in self.manifest and not self.record["target_delay_s"] and not self.record["removed_obstructions"]:
            reference_impact = row["result"]["kpis"]["v_impact"]["value"]
            result.update(reference_impact_kmh=reference_impact, impact_speed_reduction_kmh=(
                None if observed.avoidance else reference_impact - observed.v_impact_kmh))
            if self.mode == "truth":
                result["ivex_color"] = rate_cccscp(row, observed.v_impact_kmh, valid=True)
        return result


def _seed_record(manifest: dict, row: dict, settings: Settings, sensor: SensorConfig, mode: str,
                 lighting: str, enabled: bool, delay: float, removed: tuple[str, ...], map_name: str) -> dict:
    scene = "late-target" if delay else "clear-road" if removed else "original"
    source_fields = ("testbench_id", "job_id", "asset_sha256", "nominal_result_sha256")
    if "engineering" not in manifest:
        source_fields += ("stream_sha256",)
    return {
        "_copyright": COPYRIGHT, "schema_version": 1, "run_id": uuid4().hex,
        "variant_id": f"{row['case_id']}:{scene}:{mode}:{sensor.name}:{lighting}",
        "measurement_manifest": manifest, "case": row, "controller": asdict(settings), "sensor": asdict(sensor),
        "sensor_mode": mode, "target_delay_s": delay, "braking_enabled": enabled, "removed_obstructions": removed,
        "lighting": lighting, "lighting_effect": "metadata_only", "sensor_validation": "engineering_example",
        "geometry": {"linear_unit": "m", "yaw_unit": "rad", "sample_count": SAMPLE_COUNT,
                     "sample_corner_offset_fraction": SAMPLE_INSET, "shape": "yaw_oriented_opaque_box"},
        "sources": {"geometry": "osi_box_rays", "detection": "visible_sample_threshold",
                    "brake_command": "reference_aeb", "brake_response": "osi_vut_speed", "evaluation": "full_osi_gt"},
        "source_capture": {name: manifest[name] for name in source_fields},
        "map_file": map_name,
    }


def run(library: Path, source: Path, work: Path, row: dict, settings: Settings, *,
        enabled: bool = True, delay: float = 0.0, mode: str = "truth", sensor: SensorConfig = FRONT_EXAMPLE,
        remove_obstructions: bool = False, lighting: str = "unspecified", log_to_console: bool = True) -> dict:
    if mode not in ("truth", "gated") or lighting not in ("unspecified", "day", "night"):
        raise ValueError("Unknown sensor mode or lighting label")
    manifest = read_json(source / "manifest.json")
    entities = manifest["role_entities"]
    removed = tuple(role for role in entities if role.startswith("Obstruction")) if remove_obstructions else ()
    if remove_obstructions and not removed:
        raise ValueError("The selected case has no obstructions to remove")
    work.mkdir()
    xosc, map_name = configure_scenario(source, work, delay, removed)
    entities = {role: name for role, name in entities.items() if role not in removed}
    record = _seed_record(manifest, row, settings, sensor, mode, lighting, enabled, delay, removed, map_name)
    manifest.update(role_entities=entities, duration_s=DURATION, run_id=record["run_id"],
                    controller={"entity": "VUT", "type": "ExternalController",
                                "longitudinal": True, "lateral": False, "model": "CCCscp AEB demo"},
                    asset_sha256={name: digest(work / name) for name in ("scenario.xosc", map_name)})
    lib = load_engine(library)
    lib.SE_LogToConsole.argtypes = [c.c_bool]
    lib.SE_LogToConsole.restype = None
    lib.SE_LogToConsole(log_to_console)
    decode = _ground_truth_type(library).FromString
    lib.SE_SetLogFilePath(os.fsencode(work / "esmini.log"))
    lib.SE_SetSeed(manifest["seed"])
    if lib.SE_Init(os.fsencode(xosc), 0, 0, 0, 0) != 0:
        raise RuntimeError("esmini scenario initialization failed")
    try:
        if lib.SE_SetOSIFrequency(1) != 0:
            raise RuntimeError("esmini OSI reporting could not be enabled")
        engine_ids = {role: lib.SE_GetIdByName(name.encode()) for role, name in entities.items()}
        if min(engine_ids.values()) < 0:
            raise ValueError(f"esmini could not resolve the declared roles: {engine_ids}")
        ego_engine = engine_ids["VUT"]
        size = c.c_int()
        with ((work / "trace.csv").open("w", newline="") as file,
              (work / "groundtruth.osi").open("wb") as osi,
              (work / "visibility.jsonl").open("w", encoding="utf-8") as observations):
            out = csv.writer(file)
            out.writerow(("time_s", "vut_x_m", "vut_speed_kmh", "gvt_y_m", "gvt_speed_kmh",
                          "predicted_ttc_s", "prev_step_decel_command_mps2"))
            limit = round(DURATION / STEP_S)
            for seq in range(limit + 2):
                data = lib.SE_GetOSIGroundTruth(c.byref(size))
                if not data or not 0 < size.value <= MAX_MESSAGE_BYTES:
                    raise ValueError(f"Invalid OSI packet at frame {seq}")
                raw = c.string_at(data, size.value)
                osi.write(pack("<I", len(raw)))
                osi.write(raw)
                gt = decode(raw)
                if seq == 0:
                    manifest.update(roles=_bind_roles(gt, entities, engine_ids), engine_object_ids=engine_ids)
                    evaluation = _Evaluation(record)
                quit_flag = lib.SE_GetQuitFlag()
                if quit_flag not in (0, 1):
                    raise RuntimeError(f"esmini quit flag is invalid at frame {seq}")
                frame, trace = evaluation.update(seq, gt, active=quit_flag == 0)
                out.writerow(trace)
                observations.write(json.dumps(frame, allow_nan=False) + "\n")
                if quit_flag == 1:
                    if seq != limit:
                        raise RuntimeError(f"Unexpected esmini termination at frame {seq}")
                    break
                command = frame["command_speed_mps"]
                if command is not None and lib.SE_ReportObjectSpeed(ego_engine, command) != 0:
                    raise RuntimeError(f"esmini rejected VUT speed at frame {seq}")
                if lib.SE_StepDT(STEP_S) != 0:
                    raise RuntimeError(f"esmini failed to advance frame {seq}")
            else:
                raise RuntimeError("esmini did not reach the stop trigger")
    finally:
        lib.SE_Close()

    result = evaluation.result()
    write_json(work / "result.json", {"_copyright": COPYRIGHT, **result})
    record["sha256"] = {name: digest(work / name) for name in (
        "scenario.xosc", map_name, "groundtruth.osi", "visibility.jsonl", "trace.csv", "esmini.log", "result.json",
    )}
    manifest.update(last_frame=seq, end_time_s=frame["time_s"], stream_sha256=record["sha256"]["groundtruth.osi"])
    record["last_frame"] = seq
    write_json(work / "visibility-manifest.json", record)
    return result


def replay(library: Path, work: Path) -> dict:
    record = read_json(work / "visibility-manifest.json")
    limit = round(DURATION / STEP_S)
    if record["schema_version"] != 1 or record["last_frame"] != limit:
        raise ValueError("Unsupported visibility evidence or incomplete collection window")
    map_name = record["map_file"]
    required = {"scenario.xosc", map_name, "groundtruth.osi", "visibility.jsonl", "trace.csv", "esmini.log", "result.json"}
    if set(record["sha256"]) != required or Path(map_name).name != map_name:
        raise ValueError("Visibility evidence has missing or invalid file names")
    for name, expected in record["sha256"].items():
        if digest(work / name) != expected:
            raise ValueError(f"Visibility evidence SHA-256 mismatch: {name}")
    manifest = record["measurement_manifest"]
    decode = _ground_truth_type(library).FromString
    evaluation = _Evaluation(record)
    with (work / "visibility.jsonl").open(encoding="utf-8") as log:
        # Include one extra item to detect excess frames without processing an unbounded stream.
        frames = islice(zip(_osi_frames(work / "groundtruth.osi"), log, strict=True), limit + 2)
        count = 0
        for seq, (raw, saved) in enumerate(frames):
            gt = decode(raw)
            if seq == 0 and _bind_roles(gt, manifest["role_entities"], manifest["engine_object_ids"]) != manifest["roles"]:
                raise ValueError("Visibility evidence OSI roles differ from the recorded binding")
            actual, _ = evaluation.update(seq, gt, active=seq < limit)
            if actual != json.loads(saved):
                raise ValueError(f"Visibility or control replay differs at frame {seq}")
            count += 1
    result = evaluation.result()
    if count != limit + 1 or read_json(work / "result.json") != {"_copyright": COPYRIGHT, **result}:
        raise ValueError("Visibility run result or collection window differs on replay")
    return result


def export_workbook(template: Path, output: Path, results: list[dict], settings: Settings) -> None:
    """Write only valid measured colors to their original official coordinates."""
    check_version(str(template), CliCommand.GENERATE_TEMPLATE)
    check_protocol(str(template))
    workbook = load_workbook(template)
    workbook.active = workbook.index(workbook["FC - Car & PTW pred."])
    workbook.active.sheet_view.topLeftCell = "A66"
    selected = results[0]["official_address"]["cell"]
    workbook.active.sheet_view.selection = [Selection(activeCell=selected, sqref=selected)]
    expected = {}
    for item in results:
        address = item["official_address"]
        sheet = workbook[address["sheet"]]
        cell = sheet[address["cell"]]
        if cell.value is not None or (address["sheet"], cell.coordinate) in expected:
            raise ValueError(f"Template has an existing prediction or duplicate selection at {cell.coordinate}")
        if not any(cell.coordinate in rule.sqref for rule in sheet.data_validations.dataValidation):
            raise ValueError(f"Template has no prediction input at {cell.coordinate}")
        color = item["ivex_color"]
        rgb = PREDICTION_COLOR_MAP[PredictionColor(color.lower())]
        cell.value = color
        cell.fill = PatternFill(patternType="solid", fgColor="FF" + "".join(f"{round(v * 255):02X}" for v in rgb))
        after_braking = (
            f"Impact speed reduction: {item['impact_speed_reduction_kmh']:.3f} km/h"
            if not item["avoided"] else "No contact (avoided)"
        )
        lines = [
            f"CCCscp demo: {item['case_id']}",
            f"IVEX 5.4.10 measured colour: {color}",
            f"VUT impact speed for scoring: {item['impact_kmh']:.3f} km/h",
            after_braking,
            f"Reaction {settings.reaction_s:g} s, decel {settings.max_decel_mps2:g} m/s²",
            f"Jerk {settings.jerk_mps3:g} m/s³, horizon {settings.horizon_s:g} s",
            COPYRIGHT,
        ]
        cell.comment = Comment("\n".join(lines), "ENCAP Kit simulation")
        cell.comment.width, cell.comment.height = 375, 150
        expected[address["sheet"], address["cell"]] = color
    workbook.save(output)
    verified = load_workbook(output)
    colors = load_sheet_with_bg_colors(verified, "FC - Car & PTW pred.")
    for (name, address), expected_color in expected.items():
        cell = verified[name][address]
        if (cell.value != expected_color or
                colors.iat[cell.row - 2, cell.column - 1] != PredictionColor(expected_color.lower())):
            raise ValueError(f"Export verification failed at {name}!{address}")


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__, argument_default=argparse.SUPPRESS)
    inputs = cli.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--reference-run", type=Path, help="Sealed scheduler run directory")
    inputs.add_argument("--replay-run", type=Path, help="Replay one demo case directory without running esmini")
    cli.add_argument("--output", type=Path, help="New directory for a live run")
    selection = cli.add_mutually_exclusive_group()
    selection.add_argument("--case", type=str.upper, help="Official CCCscp cell, e.g. I71")
    selection.add_argument("--all", action="store_true", help="Evaluate all 33 CCCscp cells")
    cli.add_argument("--reaction-s", type=float)
    cli.add_argument("--max-decel-mps2", type=float)
    cli.add_argument("--jerk-mps3", type=float)
    cli.add_argument("--horizon-s", type=float)
    cli.add_argument("--baseline", action="store_true", help="Run selected case(s) with braking disabled")
    cli.add_argument("--late-target-control", action="store_true", help="Delay I71 target by 4 s and skip official scoring")
    cli.add_argument("--sensor-mode", choices=("truth", "gated"), help="Target input to AEB")
    cli.add_argument("--lighting", choices=("unspecified", "day", "night"),
                     help="Scenario metadata label")
    cli.add_argument("--remove-obstructions", action="store_true", help="Remove parked obstructions in one case")
    cli.add_argument("--template", type=Path, help="Official Euro NCAP / IVEX 5.4.10 CA template")
    options = vars(cli.parse_args())
    if "replay_run" in options:
        incompatibilities = sorted("--" + name.replace("_", "-") for name in options if name != "replay_run")
        if incompatibilities:
            cli.error("--replay-run cannot be combined with " + ", ".join(incompatibilities))
        try:
            _, library = installed_library()
            result = replay(library, options["replay_run"].resolve())
        except (OSError, ValueError, KeyError) as exc:
            cli.error(str(exc))
        print(dumps_json({"replayed": result}), end="")
        return
    if "output" not in options:
        cli.error("--reference-run requires --output")
    defaults = asdict(Settings()) | {
        "case": "I71", "all": False, "baseline": False, "late_target_control": False,
        "sensor_mode": "truth", "lighting": "unspecified", "remove_obstructions": False, "template": None,
    }
    args = argparse.Namespace(**(defaults | options))
    if args.baseline and args.template:
        cli.error("Unbraked baseline runs cannot be exported to a prediction template")
    try:
        settings = Settings(args.reaction_s, args.max_decel_mps2, args.jerk_mps3, args.horizon_s)
    except ValueError as exc:
        cli.error(str(exc))
    if args.late_target_control and (args.all or args.case != "I71" or args.template):
        cli.error("--late-target-control requires a single I71 case without template export")
    if args.remove_obstructions and (args.all or args.template or args.late_target_control):
        cli.error("--remove-obstructions requires a single case without another variant or a template")
    if args.sensor_mode == "gated" and args.template:
        cli.error("Gated engineering runs do not support template export")
    project = args.reference_run.resolve()
    output = args.output.resolve()
    if output.is_relative_to(project):
        cli.error("Demo output must be outside the sealed reference run")
    try:
        verify(project)
        assessment = _checked_assessment(project, _snapshot(project))
        _verify_frozen(assessment)
    except (OSError, ValueError) as exc:
        cli.error(str(exc))
    rows = [row for row in assessment["matrix"] if row.get("family_id", "frontal.CCCscp") == "frontal.CCCscp"
            and (args.all or row["official_address"]["cell"] == args.case)]
    if not rows:
        cli.error(f"Unknown CCCscp cell {args.case}")
    if args.all and {row["case_id"] for row in rows} != {case["case_id"] for case in get_catalog()["cases"]}:
        cli.error("--all requires a reference run containing all CCCscp cases")
    if any(row["status"] != "succeeded" for row in rows):
        cli.error("The source runs must have valid nominal and reference evidence")
    try:
        output.mkdir(parents=True)
    except FileExistsError:
        cli.error(f"--output must be a new directory: {output}")
    except OSError as exc:
        cli.error(str(exc))
    os.environ.pop("ESMINI_CONFIG_FILE", None)
    _, library = installed_library()
    results = []
    for row in rows:
        cell = row["official_address"]["cell"]
        source = project / "jobs" / row["job_id"]
        item = run(library, source, output / cell, row, settings,
                   enabled=not args.baseline, delay=4.0 if args.late_target_control else 0.0,
                   mode=args.sensor_mode, lighting=args.lighting, remove_obstructions=args.remove_obstructions)
        results.append(item)
        print(f"{cell}: {item.get('ivex_color', 'engineering control')}, "
              f"impact_kmh={item.get('impact_kmh')}, triggered_s={item['trigger_s']}", flush=True)
    counts = dict(Counter(item["ivex_color"] for item in results if "ivex_color" in item))
    doc = {"_copyright": COPYRIGHT, "controller": asdict(settings), "braking_enabled": not args.baseline,
           "reference_testbench_id": assessment["testbench_id"], "versions": assessment["versions"],
           "late_target_control": args.late_target_control, "sensor_mode": args.sensor_mode,
           "colors": counts, "results": results}
    write_json(output / "results.json", doc)
    if args.template:
        export_workbook(args.template, output / "Euro-NCAP-2026-CA-CCCscp-AEB.xlsx", results, settings)
    print(dumps_json({"controller": asdict(settings), "colors": counts}), end="")


if __name__ == "__main__":
    main()
