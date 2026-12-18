# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Capture, seal and replay native asset-pack jobs in the shared scheduler."""

from collections.abc import Callable
import json
from math import isfinite
from pathlib import Path
import sys

from encap_kit.contracts import JobMeasurements, dumps_json
from encap_kit.rating import rate_ccftap
from encap_kit.scenarios.turn_matrix import CCFTAP, CHECKPOINT_GAP
from encap_kit.metrics.road_edge import ROAD_EDGE

from . import turn_demo
from .evidence import RunFailure, digest, matches_esmini_metadata
from .scheduler import read_json, write_bytes, write_json


CAPTURE_MARKER = "native-capture.json"
CONTROL = "signals.jsonl"
TRACE = "native-measurements.jsonl"
RESULT = "native-kpis.json"
CAPTURE_FILES = ("groundtruth.osi", CONTROL, "esmini.log")


def capture(directory: Path, manifest: dict, library: Path) -> None:
    if manifest["family_id"] == CCFTAP:
        turn_demo.capture(directory, manifest, library, marker=CAPTURE_MARKER)
    elif manifest["family_id"] == ROAD_EDGE:
        if manifest["purpose"] == "nominal":
            from .road_demo import capture_nominal

            capture_nominal(directory, manifest, library, CAPTURE_MARKER)
        else:
            from .road_elk import capture_closed

            capture_closed(directory, manifest, library, CAPTURE_MARKER)
    else:
        raise ValueError(f"Unknown native family {manifest['family_id']}")


def _evaluate(directory: Path, manifest: dict, library: Path) -> tuple[dict, dict[str, bytes]]:
    from google.protobuf.message import DecodeError

    try:
        if manifest["family_id"] == ROAD_EDGE:
            if manifest["purpose"] == "nominal":
                from .road_measure import evaluate_nominal

                return evaluate_nominal(directory, manifest, library)
            from .road_elk import evaluate_closed

            return evaluate_closed(directory, manifest, library)
        summary, payload = turn_demo.evaluate(directory, manifest, library)
    except (DecodeError, KeyError, OSError, ValueError) as exc:
        raise RunFailure("osi_failed", f"{manifest['case_id']}: native evidence: {exc}") from exc
    return summary, dict(zip((RESULT, TRACE), payload.values(), strict=True))


def _check_seal(directory: Path, manifest: dict, frozen: dict, *, allow_legacy_versions: bool = False) -> None:
    runtime_fields = {"roles", "end_reason", "esmini", "last_frame", "nominal_evidence"}
    if allow_legacy_versions:
        old_versions = {key: frozen["versions"][key] for key in ("protocol", "matrix_sha256", "assets", "kpi_algorithm")}
        if manifest.get("versions") == old_versions:
            runtime_fields.add("versions")
    if (not matches_esmini_metadata(manifest.get("esmini"), frozen["esmini"])
            or any(manifest.get(k) != v for k, v in frozen.items() if k not in runtime_fields)):
        raise ValueError(f"{frozen['case_id']}: native manifest differs from frozen inputs")
    if (manifest["end_reason"] != "completed" or manifest["step_s"] != .01 or
            manifest["last_frame"] != round(manifest["duration_s"] / manifest["step_s"]) or
            abs(manifest["end_time_s"] - manifest["duration_s"]) > 1e-6):
        raise ValueError("Native capture does not cover the declared window")
    for fingerprints, names in ((manifest["capture_sha256"], CAPTURE_FILES),
                                (frozen["asset_sha256"], frozen["asset_sha256"])):
        if set(fingerprints) != set(names):
            raise ValueError("Native capture file inventory differs")
        for name, sha in fingerprints.items():
            if digest(directory / name) != sha:
                raise ValueError(f"{frozen['case_id']}: native SHA-256 mismatch for {name}")


def seal(directory: Path, frozen: dict, capture_result: dict, library: Path) -> dict:
    _check_seal(directory, capture_result, frozen)
    _, payload = _evaluate(directory, capture_result, library)
    for name, blob in payload.items():
        write_bytes(directory / name, blob)
    return {**capture_result, "derived_sha256": {name: digest(directory / name) for name in payload}}


def replay(directory: Path, manifest: dict, library: Path) -> dict:
    summary, payload = _evaluate(directory, manifest, library)
    if (set(manifest["derived_sha256"]) != set(payload) or any(
        (directory / name).read_bytes() != blob or digest(directory / name) != manifest["derived_sha256"][name]
        for name, blob in payload.items()
    )):
        raise ValueError(f"{manifest['case_id']}: native derived evidence differs from replay")
    return summary


def _turn_nominal(manifest: dict, summary: dict) -> None:
    def near(actual, expected, tol):
        return actual is not None and isfinite(actual) and abs(actual - expected) <= tol

    source = manifest["parameters"]
    approach = summary["approach"]
    crossing = summary["front_midpoint_crossing"]
    cp = summary["checkpoint"]
    if not (
        near(approach["vut_y_m"], -1.75, .015) and near(approach["target_y_m"], 1.75, .015)
        and near(approach["vut_speed_kmh"], source["ego_speed_kmh"], .15 * 3.6)
        and near(approach["target_speed_kmh"], source["target_speed_kmh"], .15 * 3.6)
        and near(summary["indicator_lead_to_tsteer_s"], 1.0, .5)
        and summary["front_axle_max_lateral_error_m"] <= .05
        and crossing and near(crossing["vut_front_midpoint_x_minus_gvt_front_x_m"], 0, .10)
        and summary["target_path"]["entered"] and summary["contact"]["status"] == "contact"
    ):
        raise RunFailure("nominal_failed", f"{manifest['case_id']}: CCFtap nominal geometry, speed, timing or impact differs")
    if cp.get("within_provisional_tolerance") is not True and cp.get("status") != "protocol_gap":
        raise RunFailure("nominal_failed", f"{manifest['case_id']}: CCFtap nominal front checkpoint is out of tolerance")


def _nominal_summary(directory: Path, manifest: dict, library: Path) -> dict:
    summary = replay(directory, manifest, library)
    if manifest["family_id"] == CCFTAP:
        _turn_nominal(manifest, summary)
    return {**summary, "asset_sha256": manifest["asset_sha256"]}


def run_capture(directory: Path, nominal_frozen: dict, closed_frozen: dict, library: Path,
                play: Callable[[Path, dict], dict], paths: dict) -> dict:
    nominal_dir = directory / "nominal"
    nominal = seal(nominal_dir, nominal_frozen, play(nominal_dir, nominal_frozen), library)
    write_json(nominal_dir / "manifest.json", nominal)
    write_json(nominal_dir / "results.json", _nominal_summary(nominal_dir, nominal, library))
    manifest = seal(directory, closed_frozen, play(directory, closed_frozen), library)
    if manifest["family_id"] == ROAD_EDGE:
        from .road_elk import capability_inputs

        if inputs := capability_inputs(closed_frozen):
            proof = directory / "ldw-capability"
            proof.mkdir()
            for name, data in inputs.items():
                write_bytes(proof / name, data)
            setup = read_json(proof / "manifest.json")
            record = seal(proof, setup, play(proof, setup), library)
            write_json(proof / "manifest.json", record)
            manifest["ldw_capability_manifest_sha256"] = digest(proof / "manifest.json")
    manifest.update(nominal_evidence=paths["nominal"], nominal_result_sha256=digest(nominal_dir / "results.json"))
    write_json(directory / "manifest.json", manifest)
    return manifest


def validate_capture(directory: Path, manifest: dict, frozen: dict, nominal_frozen: dict, library: Path,
                     paths: dict) -> None:
    _check_seal(directory, manifest, frozen)
    nominal_dir = directory / "nominal"
    nominal = read_json(nominal_dir / "manifest.json")
    _check_seal(nominal_dir, nominal, nominal_frozen)
    nominal_path = nominal_dir / "results.json"
    if (manifest["nominal_evidence"] != paths["nominal"] or manifest["nominal_result_sha256"] != digest(nominal_path) or
            nominal_path.read_bytes() != dumps_json(_nominal_summary(nominal_dir, nominal, library)).encode()):
        raise ValueError(f"{manifest['case_id']}: nominal evidence differs from replay")


def measure(directory: Path, manifest: dict, library: Path) -> JobMeasurements:
    result = replay(directory, manifest, library)
    nominal = read_json(directory / "nominal" / "results.json")
    if manifest["family_id"] == ROAD_EDGE:
        from .road_elk import assess, capability_inputs

        proof_digest = manifest.get("ldw_capability_manifest_sha256")
        evidence = capability_inputs(manifest)
        if bool(evidence) != bool(proof_digest):
            raise RunFailure("osi_failed", f"{manifest['case_id']}: LDW capability capture missing or unexpected")
        characterized = None
        if evidence:
            proof = directory / "ldw-capability"
            if digest(proof / "manifest.json") != proof_digest:
                raise ValueError(f"{manifest['case_id']}: LDW capability manifest SHA-256 mismatch")
            snapshot = read_json(proof / "manifest.json")
            _check_seal(proof, snapshot, json.loads(evidence["manifest.json"]))
            characterized = replay(proof, snapshot, library)
        return assess(manifest, result, nominal, characterized=characterized)
    contact = result["contact"]
    if contact["status"] not in {"contact", "observed_no_contact"}:
        raise RunFailure("osi_failed", f"{manifest['case_id']}: {contact['reason']}")
    if (result["checkpoint"].get("status") != "protocol_gap" and
            result["checkpoint"].get("within_provisional_tolerance") is not True):
        raise RunFailure("osi_failed", f"{manifest['case_id']}: closed loop outside front checkpoint tolerance")
    # Only the VUT may react. The target pose and timing must agree frame by frame.
    nominal_path = directory / "nominal" / TRACE
    with nominal_path.open() as reference, (directory / TRACE).open() as closed:
        for a, b in zip(reference, closed, strict=True):
            original, current = json.loads(a), json.loads(b)
            if original["gvt_front_tst_m"] != current["gvt_front_tst_m"]:
                raise RunFailure("osi_failed", f"{manifest['case_id']}: target timing changed at frame {current['frame']}")
    avoided = contact["status"] == "observed_no_contact"
    entered = result["target_path"]["entered"]
    gap = result["checkpoint"].get("protocol_gap")
    if gap is not None and gap != CHECKPOINT_GAP:
        raise ValueError("Unknown CCFtap gap")
    return JobMeasurements(
        avoidance=avoided,
        v_impact_kmh=0.0 if avoided else contact["vut_contact_left_limit_speed_kmh"],
        t_impact_s=contact.get("first_contact_s"),
        contact_frames=tuple(contact["frames"]) if not avoided else None,
        prediction_color=None if gap else rate_ccftap(manifest, avoided=avoided, entered_target_path=entered),
        last_frame=manifest["last_frame"],
        protocol_gap=gap,
        engineering={
            "entered_target_path": entered,
            "first_entry_s": result["target_path"]["first_entry_s"],
            "minimum_target_path_margin_m": result["target_path"]["minimum_margin_m"],
            "nominal_checkpoint_error_m": nominal["checkpoint"].get("error_m"),
            "closed_checkpoint_error_m": result["checkpoint"].get("error_m"),
            "nominal_midpoint_alignment": nominal["front_midpoint_crossing"],
            "indicator_lead_to_tsteer_s": result["indicator_lead_to_tsteer_s"],
            "brake": result["brake_probe"],
        },
    )


if __name__ == "__main__":
    folder, dll = map(Path, sys.argv[1:])
    capture(folder, read_json(folder / "manifest.json"), dll)
