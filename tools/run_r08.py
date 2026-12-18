# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Run and compare the six-family matrix against the reference measurements."""

import argparse
import json
from math import isclose
import os
from pathlib import Path
import subprocess
import sys

from openpyxl import load_workbook


ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "tests" / "acceptance" / "fixtures" / "r08-reference.json"
FAMILIES = ("frontal.CCCscp", "frontal.CCRs", "frontal.CPNA", "frontal.CPNCO", "frontal.CCFtap", "lane.RoadEdge")
COPYRIGHT = "Copyright (c) 2026 Xiao Pan. All rights reserved."


def read_json(path: Path) -> dict:
    return json.loads(path.read_bytes())


def command(cwd: Path, module: str, *args: Path | str) -> str:
    env = {**os.environ, "PYTHONPATH": str(ROOT / "examples" / "esmini")}
    env.pop("PYTHONHOME", None)
    process = subprocess.run([sys.executable, "-m", module, *map(str, args)], cwd=cwd, env=env,
                             stdout=subprocess.PIPE, text=True, timeout=1800, check=True)
    return process.stdout.strip()


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def compare_kpis(actual: dict, expected: dict, case_id: str) -> None:
    require(actual.keys() == expected.keys(), f"{case_id}: KPI keys differ")
    for name, measurement in expected.items():
        fields = actual[name]
        require(fields.keys() == measurement.keys(), f"{case_id}: {name} field names differ")
        for field, value in measurement.items():
            observed = fields[field]
            if type(value) in (float, int):
                match = type(observed) in (float, int) and isclose(observed, value, abs_tol=1e-8, rel_tol=1e-10)
            else:
                match = type(observed) is type(value) and observed == value
            require(match, f"{case_id}: {name}.{field} was {observed!r}, expected {value!r}")


def compare(project: Path, predictions: Path, engineering: Path, reference: dict) -> dict:
    assessment = read_json(project / "assessment.json")
    rows = assessment["matrix"]
    expected_cases = reference["cases"]
    ids = {row["case_id"] for row in rows}
    require(len(rows) == len(ids) == len(expected_cases) and ids == expected_cases.keys(), "Case inventory differs")
    require(assessment["counts"] == reference["counts"], "Regression counts differ")
    for key, value in reference["versions"].items():
        require(assessment["versions"].get(key) == value, f"Frozen {key} differs")
    files = read_json(project / "checksums.json")["sha256"]
    require(len(files) == reference["evidence_files"], "Evidence inventory size differs")

    workbook = load_workbook(predictions)
    report = load_workbook(engineering, read_only=True)
    try:
        table = report["逐格证据"].values
        next(table)  # Ownership notice.
        headers = next(table)
        reported = {cells[0]: dict(zip(headers, cells, strict=True)) for cells in table}
        require(reported.keys() == ids, "Engineering workbook case inventory differs")
        for row in rows:
            case_id = row["case_id"]
            expected = expected_cases[case_id]
            address = row["official_address"]
            require(row["status"] == "succeeded", f"{case_id}: technical failure")
            require(address == expected["address"], f"{case_id}: workbook address differs")
            result = row["result"]
            require(result.get("protocol_gap") == expected["protocol_gap"], f"{case_id}: protocol gap differs")
            require(result["prediction_color"] == expected["prediction"], f"{case_id}: prediction color differs")
            compare_kpis(result["kpis"], expected["kpis"], case_id)
            cell = workbook[address["sheet"]][address["cell"]]
            require(cell.value == expected["prediction"], f"{case_id}: Excel value differs")
            require([cell.fill.patternType, dict(cell.fill.fgColor)] == expected["fill"],
                    f"{case_id}: Excel fill differs")
            sheet_row = reported[case_id]
            require(all(sheet_row[key] == address[key] for key in ("workbook", "sheet", "cell"))
                    and sheet_row["prediction_color"] == expected["prediction"],
                    f"{case_id}: engineering workbook row differs")
            folder = project / "jobs" / row["job_id"]
            for purpose, manifest_path, key in (
                ("nominal", folder / "nominal" / "manifest.json", "nominal_assets"),
                ("closed_loop", folder / "manifest.json", "closed_assets"),
            ):
                manifest = read_json(manifest_path)
                require(manifest["purpose"] == purpose and manifest["asset_sha256"] == expected[key],
                        f"{case_id}: {purpose} assets differ")
    finally:
        workbook.close()
        report.close()
    return assessment


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New directory for all checks and local evidence")
    parser.add_argument("--historical-project", type=Path, action="append", default=[],
                        help="Also verify and replay an existing sealed project. Repeat to check multiple projects.")
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    reference = read_json(REFERENCE)
    require(reference.get("schema_version") == 1, "Unsupported regression reference version")
    scheduler = "encap_runner.scheduler"
    selection = [arg for family in FAMILIES for arg in ("--family", family)]
    project = Path(command(output, scheduler, "run", "--output-root", output / "runs", *selection))
    print(command(output, scheduler, "verify", project), flush=True)
    replay = command(output, scheduler, "replay", project)
    require(replay.startswith(f"Replayed {reference['counts']['valid']} cases: "), "Incomplete OSI replay")
    command(output, "euroncap_rating_2026.cli", "crash_avoidance", "generate-template")
    engineering = output / "Assessment.xlsx"
    predictions = output / "Prediction.xlsx"
    command(output, scheduler, "export", project / "assessment.json", "--output", engineering)
    command(output, scheduler, "export", project / "assessment.json", "--output", predictions,
            "--template", output / "ca_template.xlsx")
    assessment = compare(project, predictions, engineering, reference)
    for saved in args.historical_project:
        print(command(output, scheduler, "verify", saved.resolve()))
        result = command(output, scheduler, "replay", saved.resolve())
        require(result.startswith("Replayed ") and not result.startswith("Replayed 0 cases"),
                "No historical cases were replayed")
        print(result.partition(":")[0])

    summary = {
        "_copyright": COPYRIGHT, "schema_version": 1, "families": list(FAMILIES),
        "nominal_simulations": len(assessment["matrix"]), "closed_loop_simulations": len(assessment["matrix"]),
        "recomputed_cases": assessment["counts"]["valid"], "counts": assessment["counts"],
        "verified_evidence_files": reference["evidence_files"], "versions": assessment["versions"],
    }
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"Matched {len(assessment['matrix'])} cases to the reference measurements and Excel cells")


if __name__ == "__main__":
    main()
