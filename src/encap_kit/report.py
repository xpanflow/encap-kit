# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Generate the engineering assessment workbook from a finalized JSON document."""

from io import BytesIO
from pathlib import Path

from .scenarios.longitudinal import CCRS
from .scenarios.pedestrian import PEDESTRIAN_FAMILIES
from .scenarios.turn_matrix import CCFTAP, CHECKPOINT_GAP, is_checkpoint_gap
from .metrics.road_edge import ROAD_EDGE, ROAD_SHEET
from .contracts import COPYRIGHT, MEASURED_COLORS, Assessment


def _workbook_bytes(workbook) -> bytes:
    with BytesIO() as stream:
        workbook.save(stream)
        return stream.getvalue()


def _append(sheet, values: tuple) -> None:
    sheet.append(values)
    for cell in sheet[sheet.max_row]:
        if isinstance(cell.value, str):
            cell.data_type = "s"


def _official_rgb(color: str) -> str:
    from euroncap_rating_2026.common import PREDICTION_COLOR_MAP, PredictionColor

    return "".join(f"{round(component * 255):02X}"
                   for component in PREDICTION_COLOR_MAP[PredictionColor(color.lower())])


def render_excel(assessment: Assessment) -> bytes:
    """Render official coordinates, result evidence and coverage with no simulator dependency."""
    from openpyxl import Workbook
    from openpyxl.styles import PatternFill
    from openpyxl.utils.cell import coordinate_to_tuple

    workbook = Workbook()
    families = {row["family_id"] for row in assessment["matrix"]}
    has_pedestrian = bool(families & PEDESTRIAN_FAMILIES)
    has_relative = CCRS in families or has_pedestrian
    has_crossing = bool(families - {CCRS, CCFTAP, ROAD_EDGE} - PEDESTRIAN_FAMILIES)
    has_road = ROAD_EDGE in families
    crossing = workbook.active
    matrices = {}
    crossing.title = "评估矩阵"
    if has_crossing:
        crossing["A1"] = COPYRIGHT
        crossing["A2"] = "CCCscp AEB · FC - Car & PTW pred."
        crossing["A3"] = "VUT / GVT (km/h)"
        crossing["C70"] = "VUT / GVT"
        crossing.freeze_panes = "D71"
    if CCRS in families:
        ccrs = workbook.create_sheet("CCRs 评估矩阵") if has_crossing else workbook.active
        matrices[CCRS] = ccrs
        if has_pedestrian and not has_crossing:
            ccrs.title = "CCRs 评估矩阵"
        ccrs["A1"] = COPYRIGHT
        ccrs["A2"] = "CCRs · FC - Car & PTW pred."
        ccrs["C2"] = "Impact location (%)"
        ccrs.freeze_panes = "D3"
    if has_pedestrian:
        pedestrian = workbook.create_sheet() if families - PEDESTRIAN_FAMILIES else workbook.active
        matrices.update(dict.fromkeys(PEDESTRIAN_FAMILIES, pedestrian))
        pedestrian.title = "行人横穿评估"
        pedestrian["A1"] = COPYRIGHT
        names = " / ".join(family.rsplit(".", 1)[-1] for family in sorted(families & PEDESTRIAN_FAMILIES))
        pedestrian["A2"] = f"{names} · FC - Ped & Cyc pred."
        pedestrian["C2"] = "VUT (km/h)"
        pedestrian["D2"] = "Lighting"
    if CCFTAP in families:
        turn = workbook.create_sheet() if has_crossing or CCRS in families or has_pedestrian else workbook.active
        matrices[CCFTAP] = turn
        turn.title = "CCFtap 远侧转弯"
        turn["A1"] = COPYRIGHT
        turn["A2"] = "CCFtap · FC - Car & PTW pred."
        turn["C63"] = "VUT / GVT (km/h)"
    if has_road:
        road = workbook.create_sheet() if families - {ROAD_EDGE} else workbook.active
        matrices[ROAD_EDGE] = road
        road.title = "Road Edge 路缘"
        road["A1"] = COPYRIGHT
        road["A2"] = "VUT (km/h) / LAV (m/s)"
        road.freeze_panes = "B3"
    evidence = workbook.create_sheet("逐格证据")
    _append(evidence, (COPYRIGHT,))
    evidence_header = (
        "case_id", "job_id", "workbook", "sheet", "cell", "status", "VUT (km/h)", "GVT (km/h)",
        "avoidance (boolean)", "v_impact (km/h)", "t_impact (s)", "prediction_color",
        "error_code", "error_message", "last_frame", "contact_frames", "evidence",
    )
    if has_relative:
        evidence_header += ("vrel_impact (km/h)", "longitudinal_gap (m)", "ttc (s)", "ttc_quality",
                            "protocol_color", "declared_color", "applied_color", "rule_difference")
    has_fcw = any(row["family_id"] == CCRS and row["parameters"].get("nominal_test_function") == "FCW"
                  for row in assessment["matrix"])
    if has_fcw:
        evidence_header += ("FCW mode", "FCW source", "FCW status", "first audible event (s)", "TTC at event (s)",
                            "event TTC quality")
    if has_pedestrian:
        evidence_header += ("Lighting", "Sensor source", "Sensor status", "First geometric visibility (s)",
                            "First detection (s)", "First observation (s)", "First brake command (s)",
                            "First brake response (s)", "First stopped (s)")
    if CCFTAP in families:
        evidence_header += ("Protocol gap", "Entered target path", "Nominal checkpoint error (m)")
    if has_road:
        evidence_header += ("LAV (m/s)", "Minimum DTLE (m)", "Endpoint DTLE (m)", "Road Edge mode",
                            "Haptic event status", "TLDW (s)", "TELK (s)", "Test end (s)",
                            "LDW 0.7 m/s evidence", f"IVEX {ROAD_SHEET} endpoint color")
    _append(evidence, evidence_header)
    for row in assessment["matrix"]:
        address = row["official_address"]
        tab_row, tab_col = coordinate_to_tuple(address["cell"])
        parameters, result = row["parameters"], row["result"]
        if result is None:
            raise ValueError(f"{row['case_id']}: missing terminal result")
        longitudinal = row["family_id"] == CCRS
        pedestrian_case = row["family_id"] in PEDESTRIAN_FAMILIES
        turn_case = row["family_id"] == CCFTAP
        road_case = row["family_id"] == ROAD_EDGE
        matrix = matrices.get(row["family_id"], crossing)
        matrix.cell(row=tab_row, column=1 if road_case else 3, value=parameters["ego_speed_kmh"])
        if road_case:
            matrix.cell(row=2, column=tab_col, value=parameters["lateral_speed_mps"])
        elif longitudinal:
            matrix.cell(row=2, column=tab_col, value=parameters["impact_location_pct"])
        elif pedestrian_case:
            matrix.cell(row=tab_row, column=4, value=parameters["lighting"])
            matrix.cell(row=2, column=tab_col, value=parameters["impact_location_pct"])
        elif turn_case:
            matrix.cell(row=63, column=tab_col, value=parameters["target_speed_kmh"])
        else:
            matrix.cell(row=70, column=tab_col, value=parameters["target_speed_kmh"])
        cell = matrix[address["cell"]]
        cell.value = result["prediction_color"]
        error = result["error"] or {}
        if error or cell.value:
            if (longitudinal or pedestrian_case or turn_case or road_case) and not error:
                fill = _official_rgb(cell.value)
            else:
                fill = "FFC7CE" if error or cell.value == "Red" else "C6EFCE"
            cell.fill = PatternFill("solid", fgColor=fill)
        kpis = result["kpis"]
        values = (
            row["case_id"], row["job_id"], address["workbook"], address["sheet"], address["cell"],
            row["status"], parameters["ego_speed_kmh"], parameters.get("target_speed_kmh"),
            *(kpis.get(key, {}).get("value") for key in ("avoidance", "v_impact", "t_impact")),
            result["prediction_color"], error.get("code"), error.get("message"), result["last_frame"],
            "/".join(map(str, result.get("contact_frames", ()))) or None,
            "\n".join(f"{kind}: {path}" for kind, path in result["evidence"].items()),
        )
        if has_relative:
            rating = result.get("rating", {})
            values += (
                *(kpis.get(key, {}).get("value") for key in ("vrel_impact", "longitudinal_gap", "ttc")),
                kpis.get("ttc", {}).get("quality"),
                *(rating.get(key) for key in ("protocol_color", "declared_color", "applied_color", "rule_difference")),
            )
        if has_fcw:
            warning = result.get("fcw", {})
            values += tuple(warning.get(key) for key in ("mode", "source", "status", "first_alert_s",
                                                        "ttc_s", "ttc_quality"))
        if has_pedestrian:
            sight = result.get("pedestrian_observation", {})
            values += (parameters.get("lighting"),) + tuple(sight.get(key) for key in (
                "source", "status", "first_geometric_visibility_s", "first_detection_s", "first_observation_s",
                "first_brake_command_s", "first_brake_response_s", "first_stopped_s",
            ))
        if CCFTAP in families:
            observation = result.get("engineering", {})
            values += (result.get("protocol_gap"), observation.get("entered_target_path"),
                       observation.get("nominal_checkpoint_error_m"))
        if has_road:
            observation = result.get("engineering", {})
            values += (*(kpis.get(key, {}).get("value") for key in ("lav", "min_dtle", "dtle_t_end")),
                       observation.get("mode"), observation.get("ldw", {}).get("status"),
                       kpis.get("t_ldw", {}).get("value"), kpis.get("t_elk", {}).get("value"),
                       observation.get("test_end_s"), observation.get("ldw_0_7_coverage", {}).get("status"),
                       observation.get("rating", {}).get("ivex_measured_color"))
        _append(evidence, values)
    summary = workbook.create_sheet("汇总")
    _append(summary, (COPYRIGHT,))
    _append(summary, ("testbench_id", assessment["testbench_id"]))
    for key, value in assessment["counts"].items():
        _append(summary, (key, value))
    evidence.freeze_panes = "A3"
    return _workbook_bytes(workbook)


def render_ca_predictions(assessment: Assessment, template: Path) -> bytes:
    """Fill a pristine IVEX prediction template at the assessment's case addresses."""
    from euroncap_rating_2026.common import CliCommand, check_protocol, check_version
    from openpyxl import load_workbook
    from openpyxl.comments import Comment
    from openpyxl.styles import PatternFill

    from .scenarios.catalog import get_case

    check_version(str(template), CliCommand.GENERATE_TEMPLATE)
    check_protocol(str(template))
    workbook = load_workbook(template)
    seen = set()
    for row in assessment["matrix"]:
        address = row["official_address"]
        result = row["result"]
        case = get_case(case_id=row["case_id"])
        coordinate = address["sheet"], address["cell"]
        if address != case["official_address"] or address["workbook"] != "ca_template.xlsx":
            raise ValueError(f"{row['case_id']}: unexpected original workbook address {address}")
        if coordinate in seen:
            raise ValueError(f"{row['case_id']}: duplicate original workbook address {coordinate}")
        seen.add(coordinate)
        sheet = workbook[address["sheet"]]
        cell = sheet[address["cell"]]
        rules = [rule for rule in sheet.data_validations.dataValidation
                 if cell.coordinate in rule.sqref and rule.type == "list"]
        if cell.value is not None or len(rules) != 1 or not rules[0].formula1.startswith('"'):
            raise ValueError(f"{row['case_id']}: expected an empty prediction input at {coordinate}")
        allowed = set(rules[0].formula1.strip('"').split(","))
        if allowed != set(case.get("allowed_entry", ("N/A", "Green", "Red"))):
            raise ValueError(f"{row['case_id']}: template prediction list differs at {coordinate}")
        if result is None or row["status"] not in ("failed", "succeeded"):
            raise ValueError(f"{row['case_id']}: missing terminal result")
        if row["status"] == "failed":
            if result["prediction_color"] is not None:
                raise ValueError(f"{row['case_id']}: technical failure must preserve a blank at {coordinate}")
            continue
        color = result["prediction_color"]
        if is_checkpoint_gap(case):
            if color is not None or result.get("protocol_gap") != CHECKPOINT_GAP or result["error"]:
                raise ValueError(f"{row['case_id']}: a CCFtap checkpoint gap must preserve the blank at {coordinate}")
            continue
        if result["error"] or color not in allowed or color not in MEASURED_COLORS:
            raise ValueError(f"{row['case_id']}: invalid prediction {color!r} at {coordinate}")
        cell.value = color
        cell.fill = PatternFill("solid", fgColor="FF" + _official_rgb(color))
        road_case = case["family_id"] == ROAD_EDGE
        if road_case:
            measurement = "min_dtle"
        else:
            measurement = "vrel_impact" if case["family_id"] == CCRS or case["family_id"] in PEDESTRIAN_FAMILIES else "v_impact"
        metric = result["kpis"][measurement]
        notes = [row["case_id"], f"{measurement} = {metric['value']:.3f} {metric['unit']}"]
        if road_case:
            compare = result["engineering"]["rating"]
            notes += [f"Lane v1.2 full-window engineering prediction: {color}",
                      f"IVEX 5.4.10 dtle_t_end = {compare['ivex_value_m']:.3f} m / {compare['ivex_measured_color']}"]
        else:
            notes.append(f"IVEX 5.4.10 measured color: {color}")
        if warning := result.get("fcw"):
            notes.append(f"{warning['mode']} / {warning['source']} / {warning['status']}")
        if sight := result.get("pedestrian_observation"):
            notes.append(f"{case['parameters']['lighting']} / {sight['source']} / {sight['status']}")
        cell.comment = Comment("\n".join([*notes, COPYRIGHT]), "ENCAP Kit simulation")
    return _workbook_bytes(workbook)
