# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Run or replay one Lane Annex A.1 nominal Road Edge scene outside the source tree."""

import argparse
from contextlib import chdir
import json
import os
from pathlib import Path

from encap_kit import get_case, get_catalog, materialize
from encap_kit.contracts import COPYRIGHT
from encap_kit.metrics.road_edge import ROAD_EDGE
from encap_kit.scenarios.common import installed_versions
from encap_kit.scenarios.road_edge import materialize_road

from .evidence import digest
from .osi_worker import bind_roles, capture, osiparser
from .scheduler import _play_closed, installed_library, read_json, write_bytes, write_json


def capture_nominal(directory: Path, manifest: dict, library: Path, marker: str) -> None:
    """Record native samples and time-aligned path-robot ownership, with no assist actuation."""
    decode = osiparser(library)
    roles = None
    with (directory / "signals.jsonl").open("x", encoding="utf-8") as sidecar:
        def observe(seq, raw, object_ids):
            nonlocal roles
            gt = decode(raw)
            if seq == 0:
                roles = bind_roles(gt, manifest["role_entities"], object_ids)
            now = gt.timestamp.seconds + gt.timestamp.nanos / 1e9
            entry = {"frame": seq, "time_s": now, "path_owner": "nominal_XOSC_trajectory",
                     "assist_mode": "off", "lateral_handover": False}
            if seq == 0:
                entry["_copyright"] = COPYRIGHT
            sidecar.write(json.dumps(entry, allow_nan=False) + "\n")

        with chdir(directory):
            capture(library, directory / "scenario.xosc", manifest["seed"], manifest["duration_s"], on_frame=observe)
        sidecar.flush()
        os.fsync(sidecar.fileno())
    result = read_json(directory / "worker-result.json")
    names = ("groundtruth.osi", "signals.jsonl", "esmini.log")
    write_json(directory / marker, {
        **manifest, "roles": roles, "engine_object_ids": result["roles"], "last_frame": result["last_frame"],
        "end_time_s": result["end_time_s"], "end_reason": "completed",
        "capture_sha256": {name: digest(directory / name) for name in names},
    })


def frozen(case_id: str, *, side: str, seed: int) -> dict[str, bytes]:
    case = get_case(case_id=case_id)
    if case["family_id"] != ROAD_EDGE:
        raise ValueError("Road Edge native demo requires a Road Edge case")
    job = {**case, "job_id": "job-001", "result": None, "status": "running"}
    if side == "right":
        return materialize(job, purpose="nominal", seed=seed, testbench_id=f"road-edge-nominal-{case_id}")
    return materialize_road(job, purpose="nominal", seed=seed, job_id=job["job_id"], testbench_id=f"road-edge-mirror-{case_id}",
                            versions=installed_versions(get_catalog(family_ids=[ROAD_EDGE])["versions"]), passenger_side=side)


def run_case(directory: Path, case_id: str, library: Path, *, side: str = "right", seed: int = 1) -> dict:
    from .asset_native import RESULT, seal

    directory.mkdir(parents=True, exist_ok=False)
    inputs = frozen(case_id, side=side, seed=seed)
    for name, data in inputs.items():
        write_bytes(directory / name, data)
    manifest = read_json(directory / "manifest.json")
    captured = _play_closed(library, directory, manifest, 60, None)
    sealed = seal(directory, manifest, captured, library)
    write_json(directory / "manifest.json", sealed)
    return read_json(directory / RESULT)


def replay_case(directory: Path, library: Path) -> dict:
    from .asset_native import _check_seal, replay

    manifest = read_json(directory / "manifest.json")
    inputs = frozen(manifest["case_id"], side=manifest["geometry"]["passenger_side"], seed=manifest["seed"])
    _check_seal(directory, manifest, json.loads(inputs["manifest.json"]), allow_legacy_versions=True)
    return replay(directory, manifest, library)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    operation = parser.add_mutually_exclusive_group(required=True)
    operation.add_argument("--output", type=Path)
    operation.add_argument("--replay", type=Path)
    parser.add_argument("--case-id")
    parser.add_argument("--passenger-side", choices=("right", "left"), default="right")
    args = parser.parse_args()
    _, library = installed_library()
    result = replay_case(args.replay.resolve(), library) if args.replay else run_case(
        args.output.resolve(), args.case_id, library, side=args.passenger_side)
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
