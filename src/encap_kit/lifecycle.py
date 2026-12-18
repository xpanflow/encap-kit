# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Evaluate one job at a time using only the caller's snapshots and measurements."""

from copy import deepcopy
from dataclasses import dataclass, replace
import math
from pathlib import PurePosixPath
import re
from typing import Mapping, Sequence, cast

from .scenarios.longitudinal import CCRS
from .contracts import (
    COPYRIGHT,
    SCHEMA_VERSION,
    Assessment,
    Catalog,
    Job,
    JobError,
    JobMeasurements,
    JobResult,
    MatrixRow,
    MEASURED_COLORS,
    Testbench,
    dumps_json,
    loads_json,
)

from .metrics.osi import KpiAccumulator, measurements
from .rating import rate_cccscp, rate_ccrs, rate_pedestrian
from .scenarios.common import installed_versions
from .scenarios.pedestrian import PEDESTRIAN_FAMILIES
from .scenarios.turn_matrix import CCFTAP, CHECKPOINT_GAP, is_checkpoint_gap
from .metrics.road_edge import ROAD_EDGE


_TERMINAL = {"succeeded", "failed"}
_FAILURE_MESSAGES = {
    "simulation_failed": "Simulation failed",
    "nominal_failed": "Nominal trajectory did not meet its acceptance conditions",
    "timeout": "Simulation timed out",
    "osi_failed": "OSI capture or decoding failed",
    "interrupted": "Run interrupted before completion",
    "fcw_signal_failed": "FCW signal is missing, incomplete or invalid",
}


def _allowed_colors(case: MatrixRow):
    if case["family_id"] in {CCRS, ROAD_EDGE} or case["family_id"] in PEDESTRIAN_FAMILIES:
        return MEASURED_COLORS.intersection(case.get("allowed_entry", ()))
    return {"Green", "Red"}


class JobStopError(ValueError):
    """A job terminated with a technical failure that is recorded in its row."""

    def __init__(self, job_id: str, error: JobError) -> None:
        super().__init__(f"{job_id}: {error['code']}: {error['message']}")
        self.code = error["code"]
        self.missing_kpis = tuple(error["missing_kpis"])


@dataclass(frozen=True)
class StopResult:
    state: Testbench
    job: MatrixRow

    def raise_for_error(self) -> None:
        """Raise the recorded error after the caller has persisted the state."""
        result = self.job["result"]
        if result and result["error"]:
            raise JobStopError(cast(str, self.job["job_id"]), result["error"])


def _check_case_identity(matrix: Sequence[MatrixRow]) -> None:
    case_ids = set()
    addresses = set()
    for row in matrix:
        case_id = row["case_id"]
        address = row["official_address"]
        workbook, sheet, cell = (address[key] for key in ("workbook", "sheet", "cell"))
        if not all(isinstance(value, str) and value.strip() for value in (case_id, workbook, sheet, cell)):
            raise ValueError("Each case needs a non-empty ID and workbook, sheet and cell")
        if not re.fullmatch(r"[A-Z]+[1-9][0-9]*", cell):
            raise ValueError(f"{case_id}: invalid official cell {cell!r}")
        if case_id in case_ids or (workbook, sheet, cell) in addresses:
            raise ValueError(f"{case_id}: duplicate case ID or official address at {sheet}!{cell}")
        case_ids.add(case_id)
        addresses.add((workbook, sheet, cell))


def _check_state(state: Testbench) -> None:
    schema_version = state.get("schema_version")
    if type(schema_version) is not int or schema_version != SCHEMA_VERSION:
        raise ValueError(f"Unsupported testbench schema_version {schema_version!r}")
    if type(state["revision"]) is not int or state["revision"] < 0:
        raise ValueError("Testbench revision must be a non-negative integer")
    if not isinstance(state["matrix"], list) or not state["matrix"]:
        raise ValueError("Testbench matrix must contain at least one case")
    testbench_id = state["testbench_id"]
    if type(state["seed"]) is not int or not isinstance(testbench_id, str) or not testbench_id.strip():
        raise ValueError("Testbench requires a non-empty ID and an integer seed")
    if not all(isinstance(state["versions"][key], str) and state["versions"][key]
               for key in ("protocol", "matrix_sha256", "assets", "kpi_algorithm",
                           "kit", "rating_distribution", "rating_version")):
        raise ValueError("Testbench versions must be recorded")
    _check_case_identity(state["matrix"])
    active_jobs = 0
    for index, row in enumerate(state["matrix"], start=1):
        status, job_id, result = row["status"], row["job_id"], row["result"]
        if status not in ("pending", "running", "succeeded", "failed"):
            raise ValueError(f"{row['case_id']}: unknown job status {status!r}")
        expected_id = None if status == "pending" else f"job-{index:03d}"
        if job_id != expected_id:
            raise ValueError(f"{row['case_id']}: unexpected job ID {job_id!r}")
        if status in _TERMINAL and not isinstance(result, dict):
            raise ValueError(f"{row['case_id']}: terminal job is missing a result")
        if status not in _TERMINAL and result is not None:
            raise ValueError(f"{row['case_id']}: result does not match status {status}")
        if result:
            color, error = result["prediction_color"], result["error"]
            if status == "succeeded" and (
                error is not None or
                (is_checkpoint_gap(row) and (color is not None or result.get("protocol_gap") != CHECKPOINT_GAP)) or
                (not is_checkpoint_gap(row) and (color not in _allowed_colors(row) or "protocol_gap" in result))
            ):
                raise ValueError(f"{row['case_id']}: invalid successful result")
            if status == "failed" and (color is not None or not error):
                raise ValueError(f"{row['case_id']}: invalid failure result")
        active_jobs += status == "running"
    if active_jobs > 1:
        raise ValueError("Testbench can contain only one running job")


def load_testbench(text: str) -> Testbench:
    """Load a JSON snapshot saved by the calling application."""
    state = cast(Testbench, loads_json(text))
    try:
        _check_state(state)
    except (KeyError, TypeError) as exc:
        raise ValueError(f"Invalid testbench structure: {exc}") from exc
    return state


def init_testbench(
    catalog: Catalog, *, testbench_id: str, seed: int, case_ids: Sequence[str]
) -> Testbench:
    """Freeze the catalog records in the requested execution order."""
    by_id = {case["case_id"]: case for case in catalog["cases"]}
    if len(by_id) != len(catalog["cases"]):
        raise ValueError("Catalog contains duplicate case IDs")
    matrix = []
    for case_id in case_ids:
        if case_id not in by_id:
            raise ValueError(f"Unknown case ID {case_id!r}")
        row = MatrixRow(**deepcopy(by_id[case_id]), job_id=None, status="pending", result=None)
        matrix.append(row)
    state = Testbench(
        _copyright=COPYRIGHT,
        schema_version=SCHEMA_VERSION,
        testbench_id=testbench_id,
        seed=seed,
        versions=installed_versions(catalog["versions"]),
        revision=0,
        matrix=matrix,
    )
    _check_state(state)
    dumps_json(state)
    return state


def next_job(state: Testbench) -> tuple[Testbench, Job | None]:
    """Return the current job, claim the next pending case, or end iteration."""
    _check_state(state)
    updated = deepcopy(state)
    for row in updated["matrix"]:
        if row["status"] == "running":
            return updated, Job(**(deepcopy(row) | {"versions": deepcopy(updated["versions"])}))
    for index, row in enumerate(updated["matrix"], start=1):
        if row["status"] == "pending":
            row["job_id"] = f"job-{index:03d}"
            row["status"] = "running"
            updated["revision"] += 1
            return updated, Job(**(deepcopy(row) | {"versions": deepcopy(updated["versions"])}))
    return updated, None


def _finite_nonnegative(value: float | None) -> bool:
    return type(value) in (int, float) and 0 <= value < math.inf


def _finite_measurement(value: object) -> bool:
    return type(value) in (int, float) and -math.inf < value < math.inf


def _job_result(
    acc: JobMeasurements, end_reason: str, detail: str | None, case: MatrixRow, *, score_cccscp: bool = False
) -> JobResult:
    ccrs = case["family_id"] == CCRS
    pedestrian = case["family_id"] in PEDESTRIAN_FAMILIES
    road = case["family_id"] == ROAD_EDGE
    relative = ccrs or pedestrian
    fcw = ccrs and case["parameters"].get("nominal_test_function") == "FCW"
    valid_speed = _finite_nonnegative(acc.v_impact_kmh)
    valid_time = _finite_nonnegative(acc.t_impact_s)
    valid_avoidance = type(acc.avoidance) is bool
    missing = [
        key for key, absent in (
            ("avoidance", acc.avoidance is None),
            ("v_impact", acc.v_impact_kmh is None),
            ("t_impact", acc.avoidance is False and acc.t_impact_s is None),
            ("vrel_impact", relative and acc.vrel_impact_kmh is None),
            ("fcw_signal", fcw and acc.fcw is None),
        ) if absent
    ]
    invalid = (
        (acc.v_impact_kmh is not None and not valid_speed)
        or (acc.t_impact_s is not None and not valid_time)
        or (acc.avoidance is not None and not valid_avoidance)
        or (acc.avoidance is True and (acc.v_impact_kmh not in (0, None) or acc.t_impact_s is not None))
        or (relative and acc.vrel_impact_kmh is not None and (
            not _finite_nonnegative(acc.vrel_impact_kmh) or (acc.avoidance is True and acc.vrel_impact_kmh != 0)
        ))
    )
    if road:
        native = acc.native_kpis or {}
        missing = [key for key in ("min_dtle", "dtle_t_end", "lav") if native.get(key, {}).get("value") is None]
        invalid = any(
            not _finite_measurement(metric["value"])
            for metric in native.values() if metric["value"] is not None
        )
    if fcw and acc.fcw is not None:
        alert, ttc = acc.fcw["first_alert_s"], acc.fcw["ttc_s"]
        observed = acc.fcw["status"] == "observed_alert" and _finite_nonnegative(alert)
        absent = acc.fcw["status"] == "observed_no_alert" and alert is None and ttc is None
        invalid = invalid or not (observed or absent) or (ttc is not None and not _finite_nonnegative(ttc))
    error = None
    prediction = acc.prediction_color
    rating = None
    if end_reason != "completed":
        error = JobError(code=end_reason, message=detail or _FAILURE_MESSAGES[end_reason], missing_kpis=missing)
    elif invalid:
        message = "Non-finite or invalid Road Edge measurements" if road else "Inconsistent or invalid impact measurements"
        error = JobError(code="invalid_kpi", message=message, missing_kpis=missing)
    elif missing:
        error = JobError(code="missing_kpi", message=f"Missing KPI: {', '.join(missing)}", missing_kpis=missing)
    elif relative or score_cccscp:
        try:
            if ccrs:
                rating = rate_ccrs(case, acc.vrel_impact_kmh, valid=True)
                prediction = rating["measured_color"]
            elif pedestrian:
                rating = rate_pedestrian(case, acc.vrel_impact_kmh, valid=True)
                prediction = rating["measured_color"]
            else:
                prediction = rate_cccscp(case, acc.v_impact_kmh, valid=True)
        except (ImportError, KeyError, ValueError) as exc:
            error = JobError(code="missing_prediction", message=str(exc), missing_kpis=[])
    elif is_checkpoint_gap(case):
        if acc.protocol_gap != CHECKPOINT_GAP or prediction is not None or not acc.engineering:
            error = JobError(code="invalid_kpi", message="Missing or invalid CCFtap checkpoint gap evidence",
                             missing_kpis=[])
    elif prediction not in _allowed_colors(case) or acc.protocol_gap is not None:
        allowed = ", ".join(sorted(_allowed_colors(case)))
        error = JobError(code="missing_prediction", message=f"Expected a measured color from: {allowed}", missing_kpis=[])

    for path in acc.evidence.values():
        if not isinstance(path, str):
            raise ValueError("Evidence paths must be strings")
        relative_path = PurePosixPath(path)
        if relative_path.is_absolute() or not relative_path.parts or ".." in relative_path.parts or "\\" in path:
            raise ValueError(f"Evidence must be a testbench-relative POSIX file path: {path!r}")
    if acc.last_frame is not None and (type(acc.last_frame) is not int or acc.last_frame < 0):
        raise ValueError("Last frame must be a non-negative integer")
    result = JobResult(
        end_reason=end_reason,
        kpis={
            "avoidance": {"value": acc.avoidance if valid_avoidance else None, "unit": "boolean"},
            "v_impact": {"value": acc.v_impact_kmh if valid_speed else None, "unit": "km/h"},
            "t_impact": {"value": acc.t_impact_s if valid_time else None, "unit": "s"},
        },
        prediction_color=prediction if error is None else None,
        evidence=dict(acc.evidence),
        last_frame=acc.last_frame,
        error=error,
    )

    if acc.contact_frames is not None:
        result["contact_frames"] = list(acc.contact_frames)
    if fcw and acc.fcw is not None and not invalid:
        result["fcw"] = acc.fcw
    if pedestrian and acc.pedestrian_observation is not None:
        result["pedestrian_observation"] = acc.pedestrian_observation
    if road:
        result["kpis"] = {
            name: {**metric, "value": metric["value"] if _finite_measurement(metric["value"]) else None}
            for name, metric in native.items()
        }
    if (road or case["family_id"] == CCFTAP) and acc.engineering is not None:
        result["engineering"] = dict(acc.engineering)
    if error is None and acc.protocol_gap is not None:
        result["protocol_gap"] = acc.protocol_gap
    if relative:
        result["kpis"]["vrel_impact"] = {
            "value": acc.vrel_impact_kmh if _finite_nonnegative(acc.vrel_impact_kmh) else None, "unit": "km/h",
        }
        if longitudinal := acc.longitudinal:
            result["kpis"].update(
                longitudinal_gap={"value": longitudinal.gap_m, "unit": "m"},
                closing_speed={"value": longitudinal.closing_speed_mps, "unit": "m/s"},
                ttc={"value": longitudinal.ttc_s, "unit": "s", "quality": longitudinal.ttc_quality},
            )
        if rating is not None:
            result["rating"] = rating
    return result


def stop_job(
    state: Testbench, job_id: str, acc: JobMeasurements | KpiAccumulator, end_reason: str, *,
    detail: str | None = None, evidence: Mapping[str, str] | None = None,
) -> StopResult:
    """Return a serializable terminal snapshot before exposing job errors."""
    _check_state(state)
    if not isinstance(job_id, str) or not job_id:
        raise ValueError("A job ID is required")
    updated = deepcopy(state)
    row = next((row for row in updated["matrix"] if row["job_id"] == job_id), None)
    if row is None:
        raise ValueError(f"Unknown job ID {job_id!r} for {state['testbench_id']}")
    if row["status"] == "running":
        if end_reason != "completed" and end_reason not in _FAILURE_MESSAGES:
            raise ValueError(f"Unknown end reason {end_reason!r}")
        if isinstance(acc, KpiAccumulator):
            if (acc.case_id, acc.job_id, acc.testbench_id, dict(acc.versions)) != (
                row["case_id"], job_id, state["testbench_id"], state["versions"]
            ):
                raise ValueError(f"{job_id}: KPI state does not match the frozen job and versions")
            if row["family_id"] != acc.family_id:
                raise ValueError(f"{job_id}: KPI family does not match the frozen case")
            observed, problem = measurements(acc, end_reason)
            if problem and end_reason == "completed":
                end_reason, detail = "osi_failed", problem
            if evidence is not None:
                observed = replace(observed, evidence={**observed.evidence, **evidence})
            row["result"] = _job_result(observed, end_reason, detail, row, score_cccscp=True)
        else:
            if evidence is not None:
                acc = replace(acc, evidence={**acc.evidence, **evidence})
            row["result"] = _job_result(acc, end_reason, detail, row)
        row["status"] = "succeeded" if row["result"]["error"] is None else "failed"
        updated["revision"] += 1
        dumps_json(updated)
    return StopResult(updated, deepcopy(row))


def complete(state: Testbench) -> Assessment:
    """Summarize a terminal matrix, including cases with technical failures."""
    _check_state(state)
    open_cases = [row["case_id"] for row in state["matrix"] if row["status"] not in _TERMINAL]
    if open_cases:
        raise ValueError(f"Testbench has unfinished cases: {', '.join(open_cases)}")
    selected = len(state["matrix"])
    colors = dict.fromkeys(MEASURED_COLORS, 0)
    gaps = 0
    for row in state["matrix"]:
        if row["status"] == "succeeded":
            result = cast(JobResult, row["result"])
            if result["prediction_color"] is None:
                gaps += 1
            else:
                colors[result["prediction_color"]] += 1
    predictions = sum(colors.values())
    valid = predictions + gaps
    extras = {}
    if any(row["family_id"] in {CCRS, ROAD_EDGE} or row["family_id"] in PEDESTRIAN_FAMILIES for row in state["matrix"]):
        extras = {name.lower(): colors[name] for name in ("Yellow", "Orange", "Brown")}
    if any(row["family_id"] == CCFTAP for row in state["matrix"]):
        extras.update(predictions=predictions, protocol_gaps=gaps)
    return Assessment(
        **deepcopy(state),
        counts={
            "selected": selected, "terminal": selected, "valid": valid, "failed": selected - valid,
            "coverage": valid / selected, "green": colors["Green"], "red": colors["Red"], **extras,
        },
    )
