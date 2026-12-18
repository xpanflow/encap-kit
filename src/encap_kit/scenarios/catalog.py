# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Read-only scenario catalogs and deterministic, caller-owned scenario bundles."""

from collections.abc import Iterable
from hashlib import sha256
import json
from pathlib import PurePosixPath
from typing import Literal, NotRequired
import xml.etree.ElementTree as ET

from ..contracts import (
    COPYRIGHT, SCHEMA_VERSION, Catalog, CaseSpec, Job, MatrixRow, RunManifest, Versions, WorkbookAddress, dumps_json,
)
from ..metrics.osi import CCRS_KPI_VERSION, KPI_VERSION, MIXED_KPI_VERSION
from ..metrics.road_edge import (
    LATERAL_SPEEDS, ROAD_EDGE, ROAD_KPI_VERSION, ROAD_MAP, ROAD_SHEET, ROAD_TEMPLATE, SPEEDS,
)
from ..rating import RATING_DISTRIBUTION, RATING_VERSION
from .common import ESMINI_LOCK, activate_controller, esmini_metadata, installed_versions, read_resource
from .crossing import FAMILY, GRID, I71, MAP, MAP_NAME, SCENARIO, bind_crossing
from .layouts import LAYOUT_VERSION, configure_layout, select_approach
from .longitudinal import CCRS, EXTERNAL_CONTROLLER, LONGITUDINAL, STRAIGHT_MAP, bind_ccrs, ccrs_geometry
from .pedestrian import (
    CPNCO, CPNCO_LAYOUT_VERSION, PED_DURATION_S, PEDESTRIAN_FAMILIES, PEDESTRIAN_KPI_VERSION, PEDESTRIAN_SCENARIO,
    bind_pedestrian, pedestrian_controller,
)
from .turn_matrix import CCFTAP, TURN_MATRIX_VERSION


_TEMPLATES = "data/2026/EuroNCAP-2026-Scenario-Templates.yaml"
_REQUIREMENTS = "data/2026/EuroNCAP-2026-Generation-Requirements.yaml"
_V1_REQUIREMENTS_SHA256 = "ef1784bf23c1b0077303440fb1651bce574ad19b26ca07e0909c4707318a0af9"
_RELOCATED_REQUIREMENTS_SHA256 = "ebea0dc9a8ce3ab0014085857d732fbf9e59197c7a3752d17004163dcbee5e63"
_RULE = {"distribution": RATING_DISTRIBUTION, "version": RATING_VERSION}
_CONTROLLER_NAME = "ALKS_R157SM_Controller"
_REFERENCE_DRIVER = {
    "esminiController": _CONTROLLER_NAME,
    "mode": "override",
    "model": "ReferenceDriver",
    "logLevel": 1,
    "cruise": False,
    "cutInPerceptionDelayMode": "Dist",
    "fullStop": False,
    "alwaysTrigOnScenario": False,
    "pedestrianRiskEvaluationTime": 0.4,
    "aebTTC": 1.4,
    "lateralTrigDistance": 0.0,
    "overlapTolerance": 0.1,
    "driverDeceleration": 7.59294,
    "aebDeceleration": 8.3385,
    "aebAvailable": True,
}
_REQUIRED_KPIS = {"avoidance": "bool", "v_impact": "km/h"}
_ROLES = {"VUT": "VUT", "GVT": "GVT"}
_FAMILIES = (FAMILY, CCRS, *sorted(PEDESTRIAN_FAMILIES), CCFTAP, ROAD_EDGE)
Purpose = Literal["nominal", "closed_loop"]


class ScenarioCase(CaseSpec):
    template: str
    map: str
    shared_behavior: str
    required_kpis: dict[str, str]
    rating_rule: dict[str, str]
    source_record: str
    source_line: int


class ScenarioManifest(RunManifest):
    purpose: Purpose
    seed: int
    official_address: WorkbookAddress
    approach: str
    role_entities: dict[str, str]
    esmini: dict[str, str | int]
    osi_version: str
    duration_s: float
    nominal_sync_error_s: NotRequired[float]
    nominal_ccrs_contact_s: NotRequired[float]
    nominal_pedestrian_error_m: NotRequired[float]
    family_id: NotRequired[str]
    geometry: NotRequired[dict[str, object]]


def _case_specs(matrix: bytes, families: set[str]) -> list[ScenarioCase]:
    addresses = set()
    case_ids = set()
    cases = []
    for line, row in enumerate(map(json.loads, matrix.splitlines()), 1):
        family = row["family_id"]
        if family not in families:
            continue
        address = ("ca_template.xlsx", row["workbook_sheet"], row["workbook_cell"])
        case_id = row["case_id"]
        if case_id in case_ids:
            raise ValueError(f"{GRID}:{line}: duplicate case ID {case_id}")
        if address in addresses:
            raise ValueError(f"{GRID}:{line}: duplicate official address {address}")
        case_ids.add(case_id)
        addresses.add(address)
        if row["range"] not in ("standard", "extended"):
            raise ValueError(f"{GRID}:{line}: invalid test range for {case_id}")
        workbook, sheet, cell = address
        function = "ELK" if family == ROAD_EDGE else row["nominal_function"]
        parameters = row["parameters"]
        test_case_id = f"{family.split('.')[-1]}_{function}_{row['range'].title()}"
        units = {"ego_speed_kmh": "km/h", "target_speed_kmh": "km/h"}
        if family == FAMILY:
            if function != "AEB" or row["source_section"] != "3.1.3.1" or row["constraint_impact_location_pct"] != 50:
                raise ValueError(f"{GRID}:{line}: invalid CCCscp AEB case {case_id}")
            parameters = {**parameters, "constraint_impact_location_pct": 50}
            units["constraint_impact_location_pct"] = "%"
            template, road = SCENARIO, MAP
            behavior, kpis = "crossing.xosc/car_motorcycle/frontal.CCCscp", _REQUIRED_KPIS.copy()
        elif family == CCRS:
            if (function not in ("AEB", "FCW") or parameters["nominal_test_function"] != function
                    or row["source_section"] != "3.1.1.1" or parameters["target_speed_kmh"] != 0):
                raise ValueError(f"{GRID}:{line}: invalid CCRs case {case_id}")
            units["impact_location_pct"] = "%"
            template, road = LONGITUDINAL, STRAIGHT_MAP
            behavior, kpis = "longitudinal.xosc/standing_vehicle/frontal.CCRs", {"avoidance": "bool", "vrel_impact": "km/h"}
        elif family == CCFTAP:
            ego, target = parameters["ego_speed_kmh"], parameters["target_speed_kmh"]
            columns = {30: "E", 45: "F", 60: "H", 80: "J"}
            rows = {10: 64, 15: 65, 20: 66, 25: 67}
            if (function != "AEB" or row["source_section"] != "3.1.2.1" or
                    row["constraint_impact_location_pct"] != 50 or ego not in rows or target not in columns or
                    sheet != "FC - Car & PTW pred." or cell != f"{columns[target]}{rows[ego]}" or
                    set(row["allowed_entry"]) != {"N/A", "Green", "Red"}):
                raise ValueError(f"{GRID}:{line}: invalid CCFtap case {case_id}")
            parameters = {**parameters, "constraint_impact_location_pct": 50}
            units["constraint_impact_location_pct"] = "%"
            template, road = SCENARIO, MAP
            behavior = "crossing.xosc/car_to_car/frontal.CCFtap"
            kpis = {**_REQUIRED_KPIS, "entered_target_path": "bool"}
        elif family == ROAD_EDGE:
            ego, lateral = parameters["ego_speed_kmh"], parameters["lateral_speed_mps"]
            if ego not in SPEEDS or lateral not in LATERAL_SPEEDS:
                raise ValueError(f"{GRID}:{line}: invalid Road Edge speeds for {case_id}")
            expected_cell = f"{'BCDEFG'[LATERAL_SPEEDS.index(lateral)]}{3 + SPEEDS.index(ego)}"
            allowed = {"N/A", "Green", "Red"}
            if row["range"] == "extended":
                allowed.add("Orange")
            if (row["variant"] != "ELK RE" or row["source_section"] != "3.1.3" or sheet != ROAD_SHEET or
                    cell != expected_cell or set(row["allowed_entry"]) != allowed):
                raise ValueError(f"{GRID}:{line}: invalid Road Edge address or range {case_id}")
            units = {"ego_speed_kmh": "km/h", "lateral_speed_mps": "m/s"}
            template, road = ROAD_TEMPLATE, ROAD_MAP
            behavior = "longitudinal.xosc/single_vehicle/lane.RoadEdge"
            kpis = {"min_dtle": "m", "dtle_t_end": "m", "lav": "m/s"}
        else:
            if (function != "AEB" or row["source_section"] != "3.2.3.1"
                    or parameters["target_speed_kmh"] != 5 or parameters["lighting"] not in ("day", "night")):
                raise ValueError(f"{GRID}:{line}: invalid pedestrian crossing case {case_id}")
            units.update(impact_location_pct="%", lighting="label")
            template, road = PEDESTRIAN_SCENARIO, STRAIGHT_MAP
            behavior = f"pedestrian.xosc/car_to_pedestrian/{family}"
            kpis = {"avoidance": "bool", "vrel_impact": "km/h", "t_impact": "s"}
        cases.append(ScenarioCase(
            case_id=case_id,
            family_id=family,
            test_case_id=test_case_id,
            distribution_id=f"{test_case_id}.joint",
            parameters=parameters,
            units=units,
            official_address=WorkbookAddress(workbook=workbook, sheet=sheet, cell=cell),
            source_section=row["source_section"],
            range=row["range"],
            template=template,
            map=road,
            shared_behavior=behavior,
            required_kpis=kpis,
            rating_rule=_RULE.copy(),
            source_record=GRID,
            source_line=line,
        ))
        if family != FAMILY:
            cases[-1]["allowed_entry"] = row["allowed_entry"]
    if FAMILY in families and I71 not in case_ids:
        raise ValueError(f"{GRID}: missing case {I71}")
    for family in sorted(families - {case["family_id"] for case in cases}):
        raise ValueError(f"{GRID}: missing family {family}")
    return cases


def _catalog(matrix: bytes, cases: list[ScenarioCase]) -> Catalog:
    # Include immutable inputs and the closed-loop configuration in the assets identity.
    assets = {
        path: sha256(read_resource(path)).hexdigest()
        for path in (SCENARIO, MAP, _TEMPLATES, _REQUIREMENTS, ESMINI_LOCK)
    }
    # This exact revision only relocates sources.math and sources.auditor.
    if assets[_REQUIREMENTS] == _RELOCATED_REQUIREMENTS_SHA256:
        assets[_REQUIREMENTS] = _V1_REQUIREMENTS_SHA256
    identity = {"inputs": assets, "reference_driver": _REFERENCE_DRIVER, "layout_version": LAYOUT_VERSION}
    selected_families = {case["family_id"] for case in cases}
    algorithm = KPI_VERSION
    if CCRS in selected_families:
        identity["ccrs"] = {
            "inputs": {path: sha256(read_resource(path)).hexdigest() for path in (LONGITUDINAL, STRAIGHT_MAP)},
            "controller": EXTERNAL_CONTROLLER,
        }
        algorithm = MIXED_KPI_VERSION if FAMILY in selected_families else CCRS_KPI_VERSION
    if selected_families & PEDESTRIAN_FAMILIES:
        identity["pedestrian"] = {
            "inputs": {path: sha256(read_resource(path)).hexdigest() for path in (PEDESTRIAN_SCENARIO, STRAIGHT_MAP)},
            "controller": pedestrian_controller(),
            "kpi": PEDESTRIAN_KPI_VERSION,
        }
        base = algorithm if selected_families & {FAMILY, CCRS} else ""
        algorithm = "+".join(part for part in (base, PEDESTRIAN_KPI_VERSION) if part)
    if CPNCO in selected_families:
        identity["cpnco_layout"] = CPNCO_LAYOUT_VERSION
    if CCFTAP in selected_families:
        identity["ccftap"] = TURN_MATRIX_VERSION
        base = algorithm if selected_families - {CCFTAP, ROAD_EDGE} else ""
        algorithm = "+".join(filter(None, (base, TURN_MATRIX_VERSION)))
    if ROAD_EDGE in selected_families:
        identity["road_edge"] = {"map": sha256(read_resource(ROAD_MAP)).hexdigest(),
                                 "template": sha256(read_resource(ROAD_TEMPLATE)).hexdigest(), "kpi": ROAD_KPI_VERSION}
        base = algorithm if selected_families - {ROAD_EDGE} else ""
        algorithm = "+".join(filter(None, (base, ROAD_KPI_VERSION)))
    return Catalog(
        versions={
            "protocol": ("Frontal v1.2 + Lane v1.2" if selected_families - {ROAD_EDGE} else "Lane v1.2")
            if ROAD_EDGE in selected_families else "Frontal v1.2",
            "matrix_sha256": sha256(matrix).hexdigest(),
            "assets": sha256(dumps_json(identity).encode()).hexdigest(),
            "kpi_algorithm": algorithm,
        },
        cases=cases,
    )


def get_catalog(*, family_ids: Iterable[str] | None = None) -> Catalog:
    """Select families in original matrix order. With no selection, return CCCscp."""
    families = {FAMILY} if family_ids is None else set(family_ids)
    if not families:
        raise ValueError(f"Select at least one supported family: {', '.join(_FAMILIES)}")
    if unknown := families - set(_FAMILIES):
        raise ValueError(f"Unknown scenario family: {', '.join(sorted(unknown))}")
    matrix = read_resource(GRID)
    return _catalog(matrix, _case_specs(matrix, families))


def get_case(*, case_id: str | None = None, official_address: WorkbookAddress | None = None) -> CaseSpec:
    """Look up a supported case by one of its two unique keys."""
    if (case_id is None) == (official_address is None):
        raise ValueError("Specify exactly one case ID or official workbook address")
    for case in get_catalog(family_ids=_FAMILIES)["cases"]:
        if case["case_id"] == case_id or case["official_address"] == official_address:
            return case
    if case_id is not None:
        raise ValueError(f"Unknown case ID {case_id!r}")
    raise ValueError(f"Unknown official workbook address {official_address!r}")


def materialize(
    job: MatrixRow | Job, *, purpose: Purpose = "nominal", testbench_id: str = "standalone", seed: int = 1,
    versions: Versions | None = None,
) -> dict[str, bytes]:
    """Return portable scenario bytes using the versions of a claimed job or saved testbench."""
    case_id = job["case_id"]
    if purpose not in ("nominal", "closed_loop"):
        raise ValueError(f"{case_id}: unknown scenario purpose {purpose!r}")
    job_id = job.get("job_id")
    if (not isinstance(job_id, str) or not job_id.strip()
            or not isinstance(testbench_id, str) or not testbench_id.strip() or type(seed) is not int):
        raise ValueError(f"{case_id}: a job ID, testbench ID and integer seed are required")

    matrix = read_resource(GRID)
    cases = _case_specs(matrix, set(_FAMILIES))
    case = next((entry for entry in cases if entry["case_id"] == case_id), None)
    if case is None:
        raise ValueError(f"Unknown case ID {case_id!r}")
    if any(job.get(key) != case[key] for key in (
        "family_id", "test_case_id", "distribution_id", "parameters", "official_address", "range", "source_section"
    )):
        raise ValueError(f"{case_id}: job does not match the installed case definition")
    local = installed_versions(_catalog(matrix, [case])["versions"])
    frozen = versions if versions is not None else job.get("versions")
    if frozen is not None and (
        not isinstance(frozen, dict) or set(frozen) != set(local)
        or any(not isinstance(value, str) or not value for value in frozen.values())
        or any(frozen[key] != local[key] for key in ("kit", "matrix_sha256", "rating_distribution", "rating_version"))
        or local["kpi_algorithm"] not in frozen["kpi_algorithm"].split("+")
    ):
        raise ValueError(f"{case_id}: versions do not match the installed case")
    versions = dict(frozen) if frozen is not None else local
    source, road = read_resource(case["template"]), read_resource(case["map"])
    map_name = PurePosixPath(case["map"]).name
    family = case["family_id"]
    role_entities = _ROLES.copy()
    if family == CCFTAP:
        from .turning import materialize_turn

        return materialize_turn(case, matrix, purpose=purpose, seed=seed, job_id=job_id,
                                testbench_id=testbench_id, versions=versions)
    if family == ROAD_EDGE:
        from .road_edge import materialize_road

        return materialize_road(case, purpose=purpose, seed=seed, job_id=job_id,
                                testbench_id=testbench_id, versions=versions)
    if family == CCRS:
        root = bind_ccrs(source, case["parameters"])
        approach = "same_direction"
        duration = float(root.find("ParameterDeclarations/ParameterDeclaration[@name='DurationS']").attrib["value"])
        active_controller = "ExternalController"
        settings = EXTERNAL_CONTROLLER
        ET.indent(root, space="  ")
    elif family in PEDESTRIAN_FAMILIES:
        root, geometry, role_entities = bind_pedestrian(source, case["parameters"], map_name, family)
        approach = "nearside"
        duration = PED_DURATION_S
        active_controller, settings = "ExternalController", EXTERNAL_CONTROLLER
        ET.indent(root, space="  ")
    else:
        root = bind_crossing(source, case["parameters"], map_name)
        approach = select_approach(case_id, seed)
        obstructed = case["range"] == "standard"
        role_entities.update(configure_layout(root, approach=approach, obstructed=obstructed))
        duration = 16.0
        active_controller = _CONTROLLER_NAME
        settings = _REFERENCE_DRIVER
        if obstructed or approach == "farside":
            ET.indent(root, space="  ")
    if case_id != I71:
        root.find("FileHeader").set("description", f"{case_id} {case['family_id'].split('.')[-1]} {case['range']} {approach}")
    controller: dict[str, str | bool | int | float] = {
        "entity": "VUT", "type": "default", "longitudinal": False, "lateral": False, "aebAvailable": False,
    }
    if purpose == "closed_loop":
        activate_controller(root, active_controller, settings)
        controller.update(type=active_controller, longitudinal=True, **settings)
    payload = {
        "scenario.xosc": ET.tostring(root, encoding="utf-8", xml_declaration=True),
        map_name: road,
    }
    manifest = ScenarioManifest(
        _copyright=COPYRIGHT,
        schema_version=SCHEMA_VERSION,
        testbench_id=testbench_id,
        job_id=job_id,
        case_id=case_id,
        purpose=purpose,
        seed=seed,
        official_address=case["official_address"],
        approach=approach,
        parameters=case["parameters"],
        roles=dict.fromkeys(role_entities),
        role_entities=role_entities,
        controller=controller,
        asset_sha256={key: sha256(data).hexdigest() for key, data in payload.items()},
        nominal_evidence=None,
        versions=versions,
        esmini=esmini_metadata(),
        osi_version="3.5.0",
        duration_s=duration,
        end_reason=None,
        last_frame=None,
    )
    if family == CCRS:
        manifest.update(family_id=CCRS, geometry=ccrs_geometry(root))
    elif family in PEDESTRIAN_FAMILIES:
        manifest.update(family_id=family, geometry=geometry)
        if purpose == "closed_loop":
            manifest["controller"].update(pedestrian_controller())
    payload["manifest.json"] = dumps_json(manifest).encode()
    return payload
