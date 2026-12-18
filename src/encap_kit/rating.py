# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Translate validated impact measurements through the pinned IVEX rules."""

from importlib.metadata import version
from math import isfinite, nextafter
from typing import cast

from .scenarios.longitudinal import CCRS
from .scenarios.pedestrian import PEDESTRIAN_FAMILIES
from .scenarios.turn_matrix import CCFTAP
from .metrics.road_edge import LIMIT_M, ROAD_EDGE, ROAD_SHEET
from .contracts import MEASURED_COLORS, CaseSpec, CcrsRating, Prediction


RATING_DISTRIBUTION = "euroncap-rating-2026"
RATING_VERSION = "5.4.10"


def rate_pedestrian(case: CaseSpec, speed_kmh: float, *, valid: bool) -> CcrsRating:
    """Apply the locked relative-impact bands and preserve protocol boundary provenance."""
    if case["family_id"] not in PEDESTRIAN_FAMILIES:
        raise ValueError(f"IVEX pedestrian adapter cannot rate {case['family_id']}")
    if not valid or type(speed_kmh) not in (int, float) or not isfinite(speed_kmh) or speed_kmh < 0:
        raise ValueError("IVEX requires a valid pedestrian run and finite nonnegative relative impact speed")
    if version(RATING_DISTRIBUTION) != RATING_VERSION:
        raise ValueError(f"Expected {RATING_DISTRIBUTION}=={RATING_VERSION}")

    from euroncap_rating_2026.crash_avoidance.matrix_processing import ComputedTestPoint, TestPoint, TestRange
    from openpyxl.utils.cell import coordinate_to_tuple

    address, params = case["official_address"], case["parameters"]
    if (address["workbook"], address["sheet"]) != ("ca_template.xlsx", "FC - Ped & Cyc pred."):
        raise ValueError(f"{case['case_id']}: unexpected pedestrian workbook address {address}")
    row, column = coordinate_to_tuple(address["cell"])
    point = TestPoint(
        row=row - 1, col=column - 1,
        test_range={"standard": TestRange.STANDARD, "extended": TestRange.EXTENDED}[case["range"]],
        attributes={"VUT speed": f"{params['ego_speed_kmh']} km/h", "EPT speed": f"{params['target_speed_kmh']} km/h",
                    "Impact Location": f"{params['impact_location_pct']}%", "Function": "AEB"},
    )
    name = f"{case['family_id'].split('.')[-1]} {params['lighting']}"
    color = ComputedTestPoint(point, test_name=name, value=speed_kmh).measured_color
    allowed = MEASURED_COLORS.intersection(case.get("allowed_entry", ()))
    if color is None or color.value.title() not in allowed:
        raise ValueError(f"{case['case_id']}: IVEX color {color!r} is not allowed in {address['cell']}")
    measured = cast(Prediction, color.value.title())
    result = CcrsRating(
        measured_color=measured, protocol_color=measured, declared_color=None, applied_color=None, verification_result=None,
        source=f"Frontal v1.2 §5.2 Fig. 5-1; {RATING_DISTRIBUTION}=={RATING_VERSION}",
    )
    if speed_kmh in (10, 20, 30):
        below = ComputedTestPoint(point, test_name=name, value=nextafter(speed_kmh, 0)).measured_color
        if below != color:
            result["protocol_color"] = cast(Prediction, below.value.title())
            result["rule_difference"] = "Protocol band includes its upper endpoint; IVEX places equality in the next band."
    return result


def rate_cccscp(case: CaseSpec, speed_kmh: float, *, valid: bool) -> Prediction:
    """Return the measured color for an eligible run and a nonnegative VUT speed."""
    if not valid or type(speed_kmh) not in (int, float) or not isfinite(speed_kmh) or speed_kmh < 0:
        raise ValueError("IVEX requires a valid CCCscp run and a finite nonnegative impact speed")
    if case["family_id"] != "frontal.CCCscp":
        raise ValueError(f"IVEX CCCscp adapter cannot rate {case['family_id']}")
    return _rate_avoidance(case, speed_kmh, "CCCscp")


def rate_ccftap(case: CaseSpec, *, avoided: bool, entered_target_path: bool) -> Prediction:
    """Pass the protocol's turning avoidance flag to the binary IVEX band."""
    if case["family_id"] != CCFTAP or type(avoided) is not bool or type(entered_target_path) is not bool:
        raise ValueError("CCFtap rating requires observed avoidance and target-path entry")
    return _rate_avoidance(case, float(not avoided or entered_target_path), "CCFtap")


def _rate_avoidance(case: CaseSpec, value: float, test_name: str) -> Prediction:
    if version(RATING_DISTRIBUTION) != RATING_VERSION:
        raise ValueError(f"Expected {RATING_DISTRIBUTION}=={RATING_VERSION}")

    from euroncap_rating_2026.common import PredictionColor
    from euroncap_rating_2026.crash_avoidance.matrix_processing import ComputedTestPoint, TestPoint, TestRange
    from openpyxl.utils.cell import coordinate_to_tuple

    row, column = coordinate_to_tuple(case["official_address"]["cell"])
    parameters = case["parameters"]
    point = TestPoint(
        row=row - 1, col=column - 1,
        test_range={"standard": TestRange.STANDARD, "extended": TestRange.EXTENDED}[case["range"]],
        attributes={
            "VUT speed": f"{parameters['ego_speed_kmh']} km/h",
            "Target speed": f"{parameters['target_speed_kmh']} km/h",
            "Type of system": "AEB",
        },
    )
    measured = ComputedTestPoint(point, test_name=test_name, value=value).measured_color
    if measured == PredictionColor.GREEN:
        return "Green"
    if measured == PredictionColor.RED:
        return "Red"
    raise ValueError(f"IVEX returned no supported {test_name} measured color: {measured!r}")


def rate_road_edge(case: CaseSpec, minimum_m: float, endpoint_m: float, *, ldw_half: bool) -> dict:
    """Report Lane's full-window engineering decision and the unmodified IVEX end band."""
    address = case["official_address"]
    if (case["family_id"] != ROAD_EDGE or (address["workbook"], address["sheet"]) != ("ca_template.xlsx", ROAD_SHEET)
            or not all(type(x) in (int, float) and isfinite(x) for x in (minimum_m, endpoint_m))
            or minimum_m > endpoint_m):
        raise ValueError("Road Edge requires a valid full-window minimum and endpoint at an original Road Edge address")
    if version(RATING_DISTRIBUTION) != RATING_VERSION:
        raise ValueError(f"Expected {RATING_DISTRIBUTION}=={RATING_VERSION}")

    from euroncap_rating_2026.crash_avoidance.data_model import get_score_parameter_for_test
    from euroncap_rating_2026.crash_avoidance.matrix_processing import ComputedTestPoint, TestPoint, TestRange
    from openpyxl.utils.cell import coordinate_to_tuple

    name = "ELK RE"
    key = get_score_parameter_for_test(name)
    if key != "dtle_t_end":
        raise ValueError(f"Unexpected Road Edge scoring parameter {key!r}")
    row, col = coordinate_to_tuple(address["cell"])
    params = case["parameters"]
    point = TestPoint(row=row - 1, col=col - 1, test_range=TestRange(case["range"].title()),
                      attributes={"VUT speed": f"{params['ego_speed_kmh']} km/h",
                                  "VUT lateral speed": f"{params['lateral_speed_mps']} m/s"})
    measured = ComputedTestPoint(point, test_name=name, value=endpoint_m).measured_color
    upstream = measured.value.title() if measured is not None else None
    if upstream not in MEASURED_COLORS:
        raise ValueError(f"{case['case_id']}: IVEX returned no supported Road Edge measured color: {measured!r}")
    color = "Green" if minimum_m >= LIMIT_M else "Orange" if case["range"] == "extended" and ldw_half else "Red"
    return {
        "prediction_color": color, "protocol_source": "Lane v1.2 §§4.3.2, 5.2.2.1–2",
        "protocol_input": "min_dtle", "protocol_limit_m": LIMIT_M,
        "ivex_input": key, "ivex_value_m": endpoint_m, "ivex_measured_color": upstream,
        "ivex_version": RATING_VERSION, "difference": color != upstream,
    }


def rate_ccrs(case: CaseSpec, speed_kmh: float, *, valid: bool, declared_color: Prediction | None = None) -> CcrsRating:
    """Return the measured band and any separately applied declaration for CCRs."""
    if case["family_id"] != CCRS:
        raise ValueError(f"IVEX CCRs adapter cannot rate {case['family_id']}")
    if not valid or type(speed_kmh) not in (int, float) or not isfinite(speed_kmh) or speed_kmh < 0:
        raise ValueError("IVEX requires a valid CCRs run and a finite nonnegative relative impact speed")
    if version(RATING_DISTRIBUTION) != RATING_VERSION:
        raise ValueError(f"Expected {RATING_DISTRIBUTION}=={RATING_VERSION}")
    address = case["official_address"]
    if (address["workbook"], address["sheet"]) != ("ca_template.xlsx", "FC - Car & PTW pred."):
        raise ValueError(f"{case['case_id']}: unexpected CCRs workbook address {address}")
    allowed = MEASURED_COLORS.intersection(case.get("allowed_entry", ()))
    if declared_color is not None and declared_color not in allowed:
        raise ValueError(f"{case['case_id']}: invalid declared color {declared_color!r}")

    from euroncap_rating_2026.common import PredictionColor
    from euroncap_rating_2026.crash_avoidance.matrix_processing import ComputedTestPoint, TestPoint, TestRange
    from openpyxl.utils.cell import coordinate_to_tuple

    row, column = coordinate_to_tuple(address["cell"])
    parameters = case["parameters"]
    function = parameters["nominal_test_function"]
    point = TestPoint(
        row=row - 1, col=column - 1,
        test_range={"standard": TestRange.STANDARD, "extended": TestRange.EXTENDED}[case["range"]],
        color=PredictionColor(declared_color.lower()) if declared_color else None,
        attributes={
            "VUT speed": f"{parameters['ego_speed_kmh']} km/h",
            "Target speed": f"{parameters['target_speed_kmh']} km/h",
            "Impact Location": f"{parameters['impact_location_pct']}%",
            "Function": function,
        },
    )

    def band(color: PredictionColor | None) -> Prediction:
        if color is None or color.value.title() not in allowed:
            raise ValueError(f"{case['case_id']}: IVEX color {color!r} is not allowed in {address['cell']}")
        return cast(Prediction, color.value.title())

    computed = ComputedTestPoint(point, test_name="CCRs", value=speed_kmh)
    measured = band(computed.measured_color)
    result = CcrsRating(
        measured_color=measured, protocol_color=measured, declared_color=declared_color,
        applied_color=band(computed.computed_color) if declared_color else None,
        verification_result=computed.prediction_result.value if declared_color else None,
        source=f"Frontal v1.2 §5.2 Fig. 5-1; {RATING_DISTRIBUTION}=={RATING_VERSION}",
    )
    if speed_kmh in (10, 20, 30):
        below = ComputedTestPoint(point, test_name="CCRs", value=nextafter(speed_kmh, 0)).measured_color
        if below != computed.measured_color:
            result["protocol_color"] = band(below)
            result["rule_difference"] = "Protocol band includes its upper endpoint; IVEX places equality in the next band."
    return result
