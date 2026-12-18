# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Portable E64 turn capability example for the locked native runner."""

from dataclasses import asdict
from hashlib import sha256
from itertools import pairwise
import json
from math import pi
import xml.etree.ElementTree as ET

from .crossing import GRID, MAP, MAP_NAME, SCENARIO
from .longitudinal import EXTERNAL_CONTROLLER
from .pedestrian import follow_timed_path
from .turn_matrix import CCFTAP, TURN_MATRIX_VERSION, checkpoint
from ..contracts import COPYRIGHT, dumps_json
from .common import activate_controller, esmini_metadata, init_actor, installed_versions, read_resource, time_trigger
from ..metrics.swept_contact import CONTACT_VERSION
from ..metrics.turning import TURN_PATH_VERSION, TurnPath, curve_entry, rear_axle_samples, rotate


E64 = "frontal.CCFtap.b5189952353851aa"
TURN_DURATION_S = 15.0
FRONT_AXLE_M = 2.5
VUT_CENTER_M = 1.25
VUT_FRONT_M = 3.5
GVT_FRONT_M = 3.0
PATH_SPACING_M = 0.05
GVT_CHECK_X_M = 27.90
VUT_CHECK_X_M = -10.84


def _interpolate_at(rows, crossing_value: float, column: int):
    for previous, current in pairwise(rows):
        a, b = previous[column], current[column]
        if a == b or not min(a, b) <= crossing_value <= max(a, b):
            continue
        ratio = (crossing_value - a) / (b - a)
        return tuple(x + ratio * (y - x) for x, y in zip(previous, current, strict=True))
    raise ValueError(f"E64 nominal path does not cross {crossing_value:g} on column {column}")


def _plan(ego_speed: float, target_speed: float, *, speed_kmh: int = 10, expected: dict | None = None):
    path = TurnPath.farside(speed_kmh)
    start = -16.0 if expected is None else -max(16.0, 5.76 * ego_speed)
    end = 25.0 if expected is None else (TURN_DURATION_S + 1) * ego_speed
    tracked = rear_axle_samples(path, FRONT_AXLE_M, start, path.length_m + end, spacing_m=PATH_SPACING_M)
    noses = []
    for sample in tracked:
        x, y = rotate((VUT_FRONT_M, 0), sample.body_heading_rad)
        noses.append((sample.rear_arc_m, x + sample.rear_m[0], y + sample.rear_m[1] - 1.75))
    crossing_s, crossing_x, _ = _interpolate_at(noses, 1.75, 2)
    # With both actors at set speed the two X distances traveled from the
    # reference checkpoint must add up to the checkpoint gap.
    gvt_x = GVT_CHECK_X_M if expected is None else expected["gvt_front_x_m"]
    vut_x = VUT_CHECK_X_M if expected is None else expected["vut_front_x_m"]
    if gvt_x is None:
        # Place the geometric turn around TST x=0 and synchronize front centres
        # directly at the conflict. No checkpoint is inferred for this speed.
        x_offset, stable_t = -crossing_x, None
        initial_front = crossing_x + x_offset + target_speed * crossing_s / ego_speed
    else:
        possible = [(s, x, (crossing_s - s) * target_speed / ego_speed + crossing_x - x)
                    for s, x, _ in noses]
        check_s, checkpoint_local_x, _ = _interpolate_at(possible, gvt_x - vut_x, 2)
        x_offset = vut_x - checkpoint_local_x
        stable_t = check_s / ego_speed
        initial_front = gvt_x + target_speed * stable_t
    indicator = curve_entry([(s / ego_speed, y) for s, _, y in noses])["time_s"] - 1
    target_rear_x = initial_front + GVT_FRONT_M
    trace = {
        "_copyright": COPYRIGHT, "path_version": TURN_PATH_VERSION, "parameters": asdict(path.profile),
        "front_path_world_origin_m": [x_offset, -1.75], "front_path_world_heading_rad": 0.0,
        "connection_points_local": [asdict(point) for point in path.connections],
        "max_front_sample_spacing_m": PATH_SPACING_M, "numerical_chord_budget_m": .001,
        "xosc_tracking_reference": "rear_axle", "body_heading_model": "integrated_no_lateral_slip_at_rear_axle",
        "samples": [asdict(sample) for sample in tracked],
    }
    return trace, target_rear_x, indicator, stable_t, crossing_s / ego_speed


def _indicator(storyboard: ET.Element, time_s: float) -> None:
    story = ET.SubElement(storyboard, "Story", name="TurnSignal")
    act = ET.SubElement(story, "Act", name="SignalBeforeEnteringCurve")
    group = ET.SubElement(act, "ManeuverGroup", maximumExecutionCount="1", name="TurnSignalGroup")
    actors = ET.SubElement(group, "Actors", selectTriggeringEntities="false")
    ET.SubElement(actors, "EntityRef", entityRef="VUT")
    maneuver = ET.SubElement(group, "Maneuver", name="SignalFarside")
    event = ET.SubElement(maneuver, "Event", name="ApplyLeftIndicator", priority="parallel", maximumExecutionCount="1")
    private = ET.SubElement(ET.SubElement(event, "Action", name="LeftIndicator"), "PrivateAction")
    light = ET.SubElement(ET.SubElement(private, "AppearanceAction"), "LightStateAction")
    ET.SubElement(ET.SubElement(light, "LightType"), "VehicleLight", vehicleLightType="indicatorLeft")
    ET.SubElement(light, "LightState", mode="flashing", luminousIntensity="600")
    time_trigger(event, "StartTrigger", "IndicatorScheduled", time_s)
    time_trigger(act, "StartTrigger", "EnableIndicatorStory", 0)


def materialize_e64(*, closed_loop: bool) -> dict[str, bytes]:
    """Compile the R04 E64 proof against its original matrix address."""
    from .catalog import get_catalog

    matrix = read_resource(GRID)
    row = next(r for r in map(json.loads, matrix.splitlines()) if r["case_id"] == E64)
    if row["parameters"] != {"ego_speed_kmh": 10, "target_speed_kmh": 30} or row["workbook_cell"] != "E64":
        raise ValueError("The frozen E64 source row changed")
    versions = installed_versions(get_catalog(family_ids=[CCFTAP])["versions"])
    return _bundle(row, matrix, closed_loop=closed_loop, versions=versions)


def materialize_turn(case: dict, matrix: bytes, *, purpose: str, seed: int, job_id: str, testbench_id: str,
                     versions: dict) -> dict[str, bytes]:
    row = {**case, "workbook_sheet": case["official_address"]["sheet"],
           "workbook_cell": case["official_address"]["cell"]}
    return _bundle(row, matrix, closed_loop=purpose == "closed_loop", versions=versions, native={
        "run_id": f"{testbench_id}/{job_id}/{purpose}", "job_id": job_id, "testbench_id": testbench_id,
        "seed": seed, "step_s": .01, "approach": "farside", "end_reason": None,
        "nominal_evidence": None, "last_frame": None,
        "roles": {"VUT": None, "GVT": None}, "matrix_algorithm": TURN_MATRIX_VERSION, "range": case["range"],
    })


def _bundle(row: dict, matrix: bytes, *, closed_loop: bool, versions: dict, native: dict | None = None) -> dict[str, bytes]:
    case_id = row["case_id"]
    ego, target = (row["parameters"][key] / 3.6 for key in ("ego_speed_kmh", "target_speed_kmh"))
    speed = row["parameters"]["ego_speed_kmh"]
    expected = None if native is None else checkpoint(speed, row["parameters"]["target_speed_kmh"])
    path, target_initial, light_time, check_time, crossing_time = _plan(
        ego, target, speed_kmh=speed, expected=expected,
    )
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
    root = ET.fromstring(read_resource(SCENARIO), parser=parser)
    root.find("FileHeader").set("description", f"{case_id} front-axle turn capability")
    root.find("ParameterDeclarations").clear()
    root.find("./RoadNetwork/LogicFile").set("filepath", MAP_NAME)
    board = root.find("./Storyboard")
    board.clear()
    actions = ET.SubElement(ET.SubElement(board, "Init"), "Actions")
    x_offset, y_offset = path["front_path_world_origin_m"]
    points = [(sample["rear_arc_m"] / ego, x + x_offset, y + y_offset, sample["body_heading_rad"])
              for sample in path["samples"] for x, y in (sample["rear_m"],)]
    initialize = init_actor(actions, "VUT", points[0][1:], ego)
    follow_timed_path(initialize, "RearAxleConvertedFromFrontAxle", points)
    path_clock = initialize.find(".//FollowTrajectoryAction/TimeReference")
    path_clock.clear()
    ET.SubElement(path_clock, "None")
    gvt = init_actor(actions, "GVT", (target_initial, 1.75, pi), target)
    horizon = TURN_DURATION_S + 1
    follow_timed_path(gvt, "FrozenWestboundTargetTiming",
                      [(0, target_initial, 1.75, pi), (horizon, target_initial - target * horizon, 1.75, pi)])
    _indicator(board, light_time)
    time_trigger(board, "StopTrigger", "EndTurnCollection", TURN_DURATION_S)
    if closed_loop:
        activate_controller(root, "ExternalController", EXTERNAL_CONTROLLER)
    ET.indent(root, space="  ")
    files = {
        "scenario.xosc": ET.tostring(root, encoding="utf-8", xml_declaration=True),
        MAP_NAME: read_resource(MAP),
        "turn-path.json": dumps_json(path).encode(),
    }
    manifest = {
        "_copyright": COPYRIGHT, "schema_version": 1, "case_id": case_id, "family_id": CCFTAP,
        "purpose": "closed_loop" if closed_loop else "nominal", "qualification": "engineering_capability",
        "source_section": row["source_section"], "source_matrix_sha256": sha256(matrix).hexdigest(),
        "official_address": {"workbook": "ca_template.xlsx", "sheet": row["workbook_sheet"], "cell": row["workbook_cell"]},
        "parameters": row["parameters"], "seed": 1, "duration_s": TURN_DURATION_S,
        "osi_version": "3.5.0", "esmini": esmini_metadata(), "versions": versions,
        "role_entities": {"VUT": "VUT", "GVT": "GVT"}, "tst": {"world_origin_m": [0, 0], "world_heading_rad": 0},
        "path_version": TURN_PATH_VERSION, "contact_version": CONTACT_VERSION,
        "vut_reference": {"osi_center_from_rear_m": VUT_CENTER_M, "wheelbase_m": FRONT_AXLE_M,
                          "front_overhang_m": VUT_FRONT_M - FRONT_AXLE_M, "front_edge_from_rear_m": VUT_FRONT_M},
        "checkpoint": {"gvt_front_x_m": GVT_CHECK_X_M, "vut_front_x_m": VUT_CHECK_X_M,
                       "protocol_tolerance_m": 1.0, "tolerance_status": "provisional",
                       "planned_time_s": check_time, "planned_front_center_crossing_s": crossing_time},
        "indicator": {"side": "left", "scheduled_s": light_time, "controller": "XOSC LightStateAction",
                      "nominal_lead_s": 1, "lead_tolerance_s": .5},
        "controller": {"type": "ExternalController" if closed_loop else "default",
                       "longitudinal": closed_loop, "lateral": False, "policy": "bounded_brake_probe",
                       "probe_not_before_s": crossing_time - 2.0, "brake_deceleration_mps2": 3.0},
        "asset_sha256": {name: sha256(data).hexdigest() for name, data in files.items()},
    }
    if native is not None:
        manifest.update(native)
        manifest["checkpoint"].update(expected)
        manifest["controller"].update(
            probe_not_before_s=max(check_time or 0, crossing_time - 1.65),
            brake_deceleration_mps2=6.0,
        )
    files["manifest.json"] = dumps_json(manifest).encode()
    return files
