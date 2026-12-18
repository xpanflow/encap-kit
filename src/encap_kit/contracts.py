# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Versioned JSON contracts shared by the kit and its callers."""

from dataclasses import dataclass, field
import json
from typing import Literal, Mapping, NotRequired, TypedDict


COPYRIGHT = "Copyright (c) 2026 Xiao Pan. All rights reserved."
SCHEMA_VERSION = 1
Prediction = Literal["Green", "Yellow", "Orange", "Brown", "Red"]
MEASURED_COLORS = frozenset(("Green", "Yellow", "Orange", "Brown", "Red"))
JobStatus = Literal["pending", "running", "succeeded", "failed"]
Parameters = dict[str, str | int | float | bool | None]


class WorkbookAddress(TypedDict):
    workbook: str
    sheet: str
    cell: str


class CaseSpec(TypedDict):
    case_id: str
    family_id: str
    test_case_id: str
    distribution_id: str
    parameters: Parameters
    units: dict[str, str]
    official_address: WorkbookAddress
    source_section: str
    range: str
    allowed_entry: NotRequired[list[str]]


class InputVersions(TypedDict):
    protocol: str
    matrix_sha256: str
    assets: str
    kpi_algorithm: str


class Versions(InputVersions):
    kit: str
    rating_distribution: str
    rating_version: str


class Catalog(TypedDict):
    versions: InputVersions
    cases: list[CaseSpec]


class Measurement(TypedDict):
    value: float | bool | None
    unit: str
    quality: NotRequired[str]


@dataclass(frozen=True)
class LongitudinalMeasurement:
    gap_m: float
    closing_speed_mps: float
    ttc_s: float | None
    ttc_quality: str


class CcrsRating(TypedDict):
    measured_color: Prediction
    protocol_color: Prediction
    declared_color: Prediction | None
    applied_color: Prediction | None
    verification_result: str | None
    source: str
    rule_difference: NotRequired[str]


class FcwObservation(TypedDict):
    source: str
    mode: str
    status: Literal["observed_alert", "observed_no_alert"]
    first_alert_s: float | None
    ttc_s: float | None
    ttc_quality: str


class PedestrianObservation(TypedDict):
    source: str
    status: str
    first_geometric_visibility_s: float | None
    first_detection_s: float | None
    first_observation_s: float | None
    trigger_s: float | None
    first_brake_command_s: float | None
    first_brake_response_s: float | None
    first_stopped_s: float | None
    visibility_counts: dict[str, int]
    quality_issues: dict[str, int]


@dataclass(frozen=True)
class JobMeasurements:
    """Measurements at termination, with any color supplied by the scoring layer."""

    avoidance: bool | None = None
    v_impact_kmh: float | None = None
    t_impact_s: float | None = None
    prediction_color: Prediction | None = None
    evidence: Mapping[str, str] = field(default_factory=dict)
    last_frame: int | None = None
    contact_frames: tuple[int, int] | None = None
    vrel_impact_kmh: float | None = None
    longitudinal: LongitudinalMeasurement | None = None
    fcw: FcwObservation | None = None
    pedestrian_observation: PedestrianObservation | None = None
    engineering: Mapping[str, object] | None = None
    protocol_gap: str | None = None
    native_kpis: Mapping[str, Measurement] | None = None


class JobError(TypedDict):
    code: str
    message: str
    missing_kpis: list[str]


class JobResult(TypedDict):
    end_reason: str
    kpis: dict[str, Measurement]
    prediction_color: Prediction | None
    evidence: dict[str, str]
    last_frame: int | None
    error: JobError | None
    contact_frames: NotRequired[list[int]]
    rating: NotRequired[CcrsRating]
    fcw: NotRequired[FcwObservation]
    pedestrian_observation: NotRequired[PedestrianObservation]
    engineering: NotRequired[dict[str, object]]
    protocol_gap: NotRequired[str]


class MatrixRow(CaseSpec):
    job_id: str | None
    status: JobStatus
    result: JobResult | None


class Job(MatrixRow):
    """A claimed job and the versions frozen by its owning testbench."""

    versions: Versions


class VersionedDocument(TypedDict):
    _copyright: str
    schema_version: int


class Testbench(VersionedDocument):
    testbench_id: str
    seed: int
    versions: Versions
    revision: int
    matrix: list[MatrixRow]
    ccrs_aeb: NotRequired[dict[str, float | bool]]
    ccrs_fcw_alerts_ns: NotRequired[list[int]]
    road_control: NotRequired[dict[str, str | float | bool]]


class AssessmentCounts(TypedDict):
    selected: int
    terminal: int
    valid: int
    failed: int
    green: int
    red: int
    predictions: NotRequired[int]
    protocol_gaps: NotRequired[int]
    yellow: NotRequired[int]
    orange: NotRequired[int]
    brown: NotRequired[int]
    coverage: float


class Assessment(Testbench):
    counts: AssessmentCounts


class RunManifest(VersionedDocument):
    testbench_id: str
    job_id: str
    case_id: str
    parameters: Parameters
    roles: dict[str, int | None]
    controller: dict[str, object]
    asset_sha256: dict[str, str]
    nominal_evidence: str | None
    versions: Versions
    end_reason: str | None
    last_frame: int | None


class Checksums(VersionedDocument):
    sha256: dict[str, str]


def dumps_json(document: Mapping[str, object]) -> str:
    """Encode a Kit document without JavaScript-only NaN or Infinity values."""
    return json.dumps(dict(document), allow_nan=False, ensure_ascii=False, indent=2) + "\n"


def _reject_constant(value: str) -> None:
    raise ValueError(f"Non-finite JSON value {value}")


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key {key!r}")
        result[key] = value
    return result


def loads_json(text: str) -> dict[str, object]:
    """Decode an object and reject ambiguous keys and non-finite numbers."""
    result = json.loads(text, parse_constant=_reject_constant, object_pairs_hook=_unique_object)
    if not isinstance(result, dict):
        raise ValueError("Expected a JSON object")
    # An exponent such as 1e999 can decode to infinity without parse_constant.
    dumps_json(result)
    return result
