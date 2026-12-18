# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Render the source-row joint distributions and their test definition workbook."""

import xml.etree.ElementTree as ET

from .crossing import FAMILY, MAP, MAP_NAME, SCENARIO, bind_crossing
from .layouts import configure_layout
from .longitudinal import CCRS, LONGITUDINAL, STRAIGHT_MAP, STRAIGHT_NAME, bind_ccrs
from ..contracts import COPYRIGHT, Catalog, CaseSpec, dumps_json
from ..report import _append, _workbook_bytes
from .catalog import materialize
from .common import read_resource
from ..metrics.road_edge import ROAD_EDGE


_RANGES = ("standard", "extended")


def _joint_parameters(case: CaseSpec) -> dict[str, tuple[str, str]]:
    address, parameters = case["official_address"], case["parameters"]
    values = {
        "EgoSpeedKmh": ("double", str(parameters["ego_speed_kmh"])),
        "TargetSpeedKmh": ("double", str(parameters["target_speed_kmh"])),
        "CaseId": ("string", case["case_id"]),
        "Range": ("string", case["range"]),
        "ImpactLocationPct": ("double", str(parameters.get("constraint_impact_location_pct",
                                                         parameters.get("impact_location_pct")))),
        "OfficialWorkbook": ("string", address["workbook"]),
        "OfficialSheet": ("string", address["sheet"]),
        "OfficialCell": ("string", address["cell"]),
    }
    if case["family_id"] == CCRS:
        values["NominalFunction"] = ("string", str(parameters["nominal_test_function"]))
    return values


def _xml(root: ET.Element) -> bytes:
    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _definition_groups(catalog: Catalog) -> dict[str, list[CaseSpec]]:
    groups: dict[str, list[CaseSpec]] = {}
    for test_range in _RANGES:
        for case in catalog["cases"]:
            if case["range"] == test_range:
                groups.setdefault(case["test_case_id"], []).append(case)
    return groups


def render_distributions(catalog: Catalog) -> dict[str, bytes]:
    """Render original joint tuples, with runnable distributions for available templates."""
    payload = {}
    for title, cases in _definition_groups(catalog).items():
        first = cases[0]
        if first["family_id"] not in (FAMILY, CCRS):
            # These geometries depend on the complete joint tuple. Export each
            # deterministically materialized nominal bundle with its own map.
            locations = {}
            for case in cases:
                directory = f"cases/{case['case_id']}"
                locations[case["case_id"]] = f"{directory}/scenario.xosc"
                frozen = materialize({**case, "job_id": "job-001"}, testbench_id="exported-definitions")
                payload.update({f"{directory}/{name}": data for name, data in frozen.items()})
            payload[first["distribution_id"] + ".json"] = dumps_json({
                "_copyright": COPYRIGHT, "family_id": first["family_id"], "distribution_id": first["distribution_id"],
                "cases": cases, "nominal_scenarios": locations,
            }).encode()
            continue
        if first["family_id"] == CCRS:
            payload[first["distribution_id"] + ".json"] = dumps_json({
                "_copyright": COPYRIGHT, "family_id": CCRS, "distribution_id": first["distribution_id"],
                "cases": cases,
            }).encode()
            if STRAIGHT_NAME not in payload:
                payload[STRAIGHT_NAME] = read_resource(STRAIGHT_MAP)
            template = bind_ccrs(read_resource(LONGITUDINAL), first["parameters"])
        else:
            if MAP_NAME not in payload:
                payload[MAP_NAME] = read_resource(MAP)
            template = bind_crossing(read_resource(SCENARIO), first["parameters"], MAP_NAME)
            configure_layout(template, approach="nearside", obstructed=first["range"] == "standard")
        template.find("FileHeader").set("description", f"{title} nominal distribution template")
        parameters = template.find("ParameterDeclarations")
        defaults = _joint_parameters(first)
        for name, (kind, value) in defaults.items():
            if parameters.find(f"ParameterDeclaration[@name='{name}']") is None:
                ET.SubElement(parameters, "ParameterDeclaration", name=name, parameterType=kind, value=value)
        asset = title + ".xosc"
        payload[asset] = _xml(template)
        document = ET.Element("OpenSCENARIO")
        document.append(ET.Comment(f" {COPYRIGHT} "))
        ET.SubElement(document, "FileHeader", revMajor="1", revMinor="3", date="2026-11-27T00:00:00",
                      description=first["distribution_id"], author="Xiao Pan")
        distribution = ET.SubElement(document, "ParameterValueDistribution")
        ET.SubElement(distribution, "ScenarioFile", filepath=asset)
        deterministic = ET.SubElement(distribution, "Deterministic")
        multi = ET.SubElement(deterministic, "DeterministicMultiParameterDistribution")
        sets = ET.SubElement(multi, "ValueSetDistribution")
        for case in cases:
            group = ET.SubElement(sets, "ParameterValueSet")
            for parameter, (_, value) in _joint_parameters(case).items():
                ET.SubElement(group, "ParameterAssignment", parameterRef=parameter, value=value)
        payload[first["distribution_id"] + ".xosc"] = _xml(document)
    return payload


def render_test_cases(catalog: Catalog) -> bytes:
    """Render one workbook row per test definition and one per original joint tuple."""
    from openpyxl import Workbook

    workbook = Workbook()
    tests = workbook.active
    tests.title = "用例"
    parameters = workbook.create_sheet("参数集")
    _append(tests, (COPYRIGHT,))
    _append(tests, ("test_case_id", "distribution_id", "scenario", "parameters", "required_kpis", "rule"))
    _append(parameters, (COPYRIGHT,))
    has_road = any(case["family_id"] == ROAD_EDGE for case in catalog["cases"])
    parameter_columns = ("case_id", "test_case_id", "range", "VUT (km/h)", "GVT (km/h)", "impact (%)",
                         "workbook", "sheet", "cell", "source_line")
    _append(parameters, parameter_columns + (("LAV (m/s)",) if has_road else ()))
    for title, cases in _definition_groups(catalog).items():
        case = cases[0]
        scenario = title + ".xosc"
        if case["family_id"] == FAMILY:
            kpis = "avoidance (boolean), v_impact (km/h)"
        elif case["family_id"] == CCRS:
            kpis = "avoidance (boolean), vrel_impact (km/h)"
        else:
            scenario = case["distribution_id"] + ".json"
            kpis = ", ".join(f"{name} ({unit})" for name, unit in case["required_kpis"].items())
        _append(tests, (title, case["distribution_id"], scenario, len(cases),
                        kpis, "euroncap-rating-2026==5.4.10"))
    for case in catalog["cases"]:
        config, address = case["parameters"], case["official_address"]
        values = (case["case_id"], case["test_case_id"], case["range"], config["ego_speed_kmh"],
                  config.get("target_speed_kmh"), config.get("constraint_impact_location_pct", config.get("impact_location_pct")),
                  address["workbook"], address["sheet"], address["cell"], case["source_line"])
        _append(parameters, values + ((config.get("lateral_speed_mps"),) if has_road else ()))
    return _workbook_bytes(workbook)
