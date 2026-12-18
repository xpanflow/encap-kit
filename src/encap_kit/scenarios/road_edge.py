# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Generate a portable, single-VUT Road Edge scenario from the Lane matrix."""

from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import PurePosixPath
import xml.etree.ElementTree as ET

from ..contracts import COPYRIGHT, SCHEMA_VERSION, dumps_json
from ..metrics.road_edge import (
    ANNEX_SOURCE, ROAD_KPI_VERSION, ROAD_MAP, ROAD_TEMPLATE, STRAIGHT_S, WheelGeometry, departure, read_edge,
)
from .common import ESMINI_LOCK, activate_controller, init_actor, read_resource, time_trigger
from .longitudinal import EXTERNAL_CONTROLLER
from .pedestrian import follow_timed_path
from .road_settings import ROAD_CONTROL_VERSION, RoadSettings


def _map_bytes(side: str) -> bytes:
    source = read_resource(ROAD_MAP)
    if side == "right":
        return source
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
    root = ET.fromstring(source, parser=parser)
    road = root.find("road")
    road.set("rule", "LHT")
    geometry = road.find("planView/geometry")
    geometry.set("y", str(-float(geometry.get("y"))))
    header = root.find("header")
    north, south = map(float, (header.get("north"), header.get("south")))
    header.set("north", str(-south))
    header.set("south", str(-north))
    section = road.find("lanes/laneSection")
    for member in section:
        if member.tag == "center":
            continue
        member.tag = {"left": "right", "right": "left"}[member.tag]
        for lane in member.findall("lane"):
            lane.set("id", str(-int(lane.get("id"))))
    section[:] = sorted(section, key=lambda element: ("left", "center", "right").index(element.tag))
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def materialize_road(case: dict, *, purpose: str, seed: int, job_id: str, testbench_id: str, versions: dict,
                     passenger_side: str = "right", settings: RoadSettings | None = None) -> dict[str, bytes]:
    closed = purpose == "closed_loop"
    map_name = PurePosixPath(ROAD_MAP).name
    road = _map_bytes(passenger_side)
    edge = read_edge(road, passenger_side)
    root = ET.fromstring(read_resource(ROAD_TEMPLATE), parser=ET.XMLParser(target=ET.TreeBuilder(insert_comments=True)))
    entities = root.find("Entities")
    entities.remove(entities.find("ScenarioObject[@name='GVT']"))
    vehicle = entities.find("ScenarioObject/Vehicle")
    box, axle = vehicle.find("BoundingBox"), vehicle.find("Axles/FrontAxle")
    wheel = WheelGeometry(float(box.find("Center").get("x")), float(axle.get("positionX")),
                          float(axle.get("trackWidth")), .225, float(box.find("Dimensions").get("width")))
    plan = departure(case["parameters"]["ego_speed_kmh"], case["parameters"]["lateral_speed_mps"], wheel, edge, passenger_side)
    step_s = .01
    root.find("FileHeader").set("description", f"{case['case_id']} Road Edge {passenger_side} {purpose}")
    root.find("ParameterDeclarations").clear()
    root.find("RoadNetwork/LogicFile").set("filepath", map_name)
    board = root.find("Storyboard")
    board.clear()
    actions = ET.SubElement(ET.SubElement(board, "Init"), "Actions")
    init = init_actor(actions, "VUT", plan.pose(0.0), plan.speed_mps)
    if not closed:
        samples = sorted({0.0, STRAIGHT_S, plan.release_s, plan.duration_s + 1,
                          *(i * step_s for i in range(round(plan.duration_s / step_s) + 1))})
        follow_timed_path(init, "LaneAnnexA1Departure", [(time_s, *plan.pose(time_s)) for time_s in samples])
    time_trigger(board, "StopTrigger", "EndRoadEdgeCollection", plan.duration_s)
    if closed:
        activate_controller(root, "ExternalController", EXTERNAL_CONTROLLER)
        init.find(".//ActivateControllerAction").set("lateral", "true")
    ET.indent(root, space="  ")
    files = {"scenario.xosc": ET.tostring(root, encoding="utf-8", xml_declaration=True), map_name: road}
    lock = json.loads(read_resource(ESMINI_LOCK))
    manifest = {
        "_copyright": COPYRIGHT, "schema_version": SCHEMA_VERSION,
        "testbench_id": testbench_id, "job_id": job_id, "case_id": case["case_id"], "family_id": case["family_id"],
        "run_id": f"{testbench_id}/{job_id}/{purpose}", "purpose": purpose, "qualification": "engineering_capability",
        "approach": f"passenger_{passenger_side}", "range": case["range"], "versions": versions,
        "seed": seed, "official_address": case["official_address"], "parameters": case["parameters"],
        "role_entities": {"VUT": "VUT"}, "roles": {"VUT": None}, "end_reason": None,
        "source_section": case["source_section"], "matrix_algorithm": ROAD_KPI_VERSION,
        "step_s": step_s, "duration_s": plan.duration_s, "osi_version": "3.5.0",
        "esmini": {key: lock[key] for key in ("version", "build", "executable_sha256", "library_sha256")},
        "geometry": {
            "map": map_name, "edge": asdict(edge), "passenger_side": passenger_side,
            "driver_side": "right" if passenger_side == "left" else "left",
            "wheel": {**asdict(wheel), "units": "m", "xosc_reference": "rear_axle",
                      "source": "XOSC bounding box and axle; 225 mm engineering example tire",
                      "model": "rigid_front_axle_center_plus_rotated_tire_half_width",
                      "limits": "Flat surface; excludes tire deformation, compliance, slip and contact patch shape"},
            "plan": asdict(plan), "annex": ANNEX_SOURCE, "d1_arc_m": plan.d1_arc_m,
            "t0_s": 0.0, "straight_s": STRAIGHT_S, "handover_s": plan.release_s,
            "tolerances": {"speed_kmh": 1.0, "lateral_position_m": .05, "steady_lav_mps": .05},
            "esmini_trajectory_filter": 0,
        },
        "controller": {"mode": "off", "longitudinal": False, "lateral": False,
                       "source": "Lane A.1 nominal trajectory robot", "path": "A.1"},
        "asset_sha256": {filename: sha256(data).hexdigest() for filename, data in files.items()},
    }
    if closed:
        config = settings or RoadSettings()
        manifest["controller"].update(type="ExternalController", model=ROAD_CONTROL_VERSION, mode=config.mode,
                                      settings=asdict(config), longitudinal=True, lateral=True,
                                      source="reference geometry observation and esmini SimpleVehicle")
    files["manifest.json"] = dumps_json(manifest).encode()
    return files
