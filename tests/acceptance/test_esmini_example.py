# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Exercise the esmini example with an installed Kit on Linux x86_64."""

from decimal import Decimal
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from encap_kit import get_catalog
from openpyxl import load_workbook


ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = Path(os.environ.get("ENCAP_EXAMPLE_DIR", ROOT / "examples/esmini")).resolve()
I71 = "frontal.CCCscp.53edd7ceccde4e20"


def run_command(work: Path, module: str, *args: Path | str) -> subprocess.CompletedProcess:
    environment = {**os.environ, "PYTHONPATH": str(EXAMPLE)}
    return subprocess.run([sys.executable, "-m", f"encap_runner.{module}", *map(str, args)],
                          cwd=work, env=environment, capture_output=True, text=True, timeout=180)


def example_command(work: Path, module: str, *args: Path | str) -> str:
    result = run_command(work, module, *args)
    if result.returncode:
        raise AssertionError(f"{module} exited with {result.returncode}\n{result.stdout}\n{result.stderr}")
    return result.stdout.strip()


def reseal(project: Path) -> None:
    sys.path.insert(0, str(EXAMPLE))
    try:
        from encap_runner.evidence import build_checksums
    finally:
        sys.path.pop(0)
    (project / "checksums.json").write_text(json.dumps(build_checksums(project)), encoding="utf-8")


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


class EsminiExample(unittest.TestCase):
    def test_reference_and_external_aeb(self):
        with TemporaryDirectory() as output:
            work = Path(output)
            project = Path(example_command(work, "scheduler", "run", "--case-id", I71,
                                           "--output-root", work / "reference"))
            self.assertIn("Verified SHA-256", example_command(work, "scheduler", "verify", project))
            self.assertIn("Replayed 1 cases", example_command(work, "scheduler", "replay", project))
            assessment = project / "assessment.json"
            row, = read_json(assessment)["matrix"]
            self.assertEqual(row["status"], "succeeded")
            self.assertEqual(row["result"]["last_frame"], 1600)
            self.assertAlmostEqual(row["result"]["kpis"]["v_impact"]["value"], 20.0, places=4)
            self.assertEqual(row["result"]["prediction_color"], "Red")
            self.assertAlmostEqual(read_json(project / row["result"]["evidence"]["nominal"])["scp_time_error_s"],
                                   0.005, places=5)
            report = work / "Assessment.xlsx"
            example_command(work, "scheduler", "export", assessment, "--output", report)
            book = load_workbook(report, read_only=True)
            try:
                self.assertTrue(any(I71 in cells for sheet in book for cells in sheet.values))
            finally:
                book.close()

            for delay, expected, color in (("0.55", 0.0, "Green"), ("1.15", 16.15, "Red")):
                demo = work / f"aeb-{delay}"
                example_command(work, "aeb_demo", "--reference-run", project, "--output", demo,
                                "--case", "I71", "--reaction-s", delay)
                example_command(work, "aeb_demo", "--replay-run", demo / "I71")
                observed, = read_json(demo / "results.json")["results"]
                self.assertAlmostEqual(observed["impact_kmh"], expected, delta=0.01)
                self.assertEqual(observed["ivex_color"], color)

    def test_invalid_cli_combinations(self):
        with TemporaryDirectory() as output:
            work = Path(output)
            for option in (("--reaction-s", "0.55"), ("--sensor-mode", "truth"), ("--case", "I71"),
                           ("--baseline",), ("--late-target-control",), ("--remove-obstructions",),
                           ("--all",), ("--lighting", "day"), ("--output", str(work / "unused"))):
                with self.subTest(option=option):
                    result = run_command(work, "aeb_demo", "--replay-run", work, *option)
                    self.assertEqual(result.returncode, 2)
                    self.assertIn(f"--replay-run cannot be combined with {option[0]}", result.stderr)
            result = run_command(work, "aeb_demo", "--reference-run", work, "--output", work / "live",
                                 "--baseline", "--template", work / "template.xlsx")
            self.assertEqual(result.returncode, 2)
            self.assertIn("Unbraked baseline runs cannot be exported", result.stderr)
            result = run_command(work, "scheduler", "run", "--case-id", "I71", "--output-root", work)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Unknown case ID 'I71'", result.stderr)

    def test_matrix_replay_requires_inner_nominal_checksum(self):
        with TemporaryDirectory() as output:
            work = Path(output)
            project = Path(example_command(work, "scheduler", "run", "--case-id", I71,
                                           "--output-root", work / "reference"))
            existing = work / "existing"
            existing.mkdir()
            failed = run_command(work, "aeb_demo", "--reference-run", project, "--output", existing)
            self.assertEqual(failed.returncode, 2)
            self.assertIn("--output must be a new directory", failed.stderr)
            self.assertNotIn("Traceback", failed.stderr)
            manifest_path = project / "jobs/job-001/manifest.json"
            manifest = read_json(manifest_path)
            del manifest["nominal_result_sha256"]
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            reseal(project)
            failed = run_command(work, "scheduler", "replay", project)
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn("nominal result SHA-256 mismatch", failed.stderr)

    def test_replays_representatives_of_all_families(self):
        cells = {
            "frontal.CCCscp": {"I71"}, "frontal.CCRs": {"G5", "G8"}, "frontal.CPNA": {"I74"},
            "frontal.CPNCO": {"H110"}, "frontal.CCFtap": {"E64"}, "lane.RoadEdge": {"D5"},
        }
        cases = [case["case_id"] for case in get_catalog(family_ids=cells)["cases"]
                 if case["official_address"]["cell"] in cells[case["family_id"]]]
        self.assertEqual(len(cases), 7)
        with TemporaryDirectory() as output:
            work = Path(output)
            selection = [arg for case_id in cases for arg in ("--case-id", case_id)]
            project = Path(example_command(work, "scheduler", "run", "--output-root", work / "run", *selection))
            replay = example_command(work, "scheduler", "replay", project)
            self.assertIn("Replayed 7 cases", replay)
            self.assertTrue(all(case_id in replay for case_id in cases))

    def test_resume_reuses_a_completed_capture(self):
        sys.path.insert(0, str(EXAMPLE))
        try:
            from encap_runner import scheduler
        finally:
            sys.path.pop(0)
        second = next(case["case_id"] for case in get_catalog()["cases"]
                      if case["official_address"]["cell"] == "I72")
        with TemporaryDirectory() as output:
            work = Path(output)
            with patch.object(scheduler, "_persist_stop", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                scheduler.run(work / "run", [I71, second])
            project, = (work / "run").iterdir()
            stream = project / "jobs/job-001/groundtruth.osi"
            original = scheduler.digest(stream)
            example_command(work, "scheduler", "resume", project)
            self.assertEqual(scheduler.digest(stream), original)
            self.assertIn("Replayed 2 cases", example_command(work, "scheduler", "replay", project))

    def test_truncated_osi_does_not_stop_next_case(self):
        sys.path.insert(0, str(EXAMPLE))
        try:
            from encap_runner import scheduler
        finally:
            sys.path.pop(0)
        capture = scheduler._play_closed
        second = next(case["case_id"] for case in get_catalog()["cases"]
                      if case["official_address"]["cell"] == "I72")

        def truncate_first(library, directory, manifest, timeout, lock_fd):
            result = capture(library, directory, manifest, timeout, lock_fd)
            if manifest["case_id"] == I71:
                with (directory / "groundtruth.osi").open("r+b") as stream:
                    stream.seek(-1, os.SEEK_END)
                    stream.truncate()
            return result

        with TemporaryDirectory() as output, patch.object(scheduler, "_play_closed", truncate_first):
            project = scheduler.run(Path(output), [I71, second])
            rows = {row["case_id"]: row for row in read_json(project / "assessment.json")["matrix"]}
            self.assertEqual(rows[I71]["status"], "failed")
            self.assertIsNone(rows[I71]["result"]["prediction_color"])
            self.assertIn("truncated", json.dumps(rows[I71]["result"]["error"]).lower())
            self.assertEqual(rows[second]["status"], "succeeded")


class SpeedExperiment(unittest.TestCase):
    def test_selects_matrix_and_engineering_inputs(self):
        sys.path.insert(0, str(EXAMPLE))
        try:
            from encap_runner.speed_experiment import CCRS, CROSSING, run, select_speed
        finally:
            sys.path.pop(0)
        self.assertEqual(select_speed(CCRS, 10).source["official_address"]["cell"], "G3")
        self.assertEqual(select_speed(CCRS, 50).source["official_address"]["cell"], "G7")
        self.assertEqual(select_speed(CROSSING, 20).source["official_address"]["cell"], "I71")
        self.assertFalse(select_speed(CROSSING, 50).matrix_point)
        self.assertEqual(select_speed(CCRS, Decimal("32.5")).tenths, 325)
        for family, speed in ((CCRS, 9.9), (CCRS, 50.1), (CROSSING, 19.9), (CROSSING, 50.1),
                              (CCRS, 32.55), (CCRS, True), (CCRS, float("inf")), (CCRS, float("nan")),
                              (CCRS, Decimal("32.50000000000000000000000000001"))):
            with self.subTest(family=family, speed=speed), self.assertRaisesRegex(ValueError, "0.1 km/h"):
                select_speed(family, speed)
        with TemporaryDirectory() as output:
            target = Path(output) / "invalid"
            for value in (0.56, -0.05, 1.55, float("nan")):
                with self.subTest(reaction=value), self.assertRaisesRegex(ValueError, "0.05-second steps"):
                    run(target, CCRS, 32.5, value)
            self.assertFalse(target.exists())

    def test_matrix_and_custom_speed_experiments(self):
        with TemporaryDirectory() as output:
            work = Path(output)
            for family, speed, reaction, expected in (
                ("CCRs", "30", "0.55", "G5"),
                ("CCRs", "32.5", "0.55", None),
                ("CCCscp", "20", "0.55", "I71"),
                ("CCCscp", "30", "0.55", "I72"),
                ("CCCscp", "32.5", "1.15", None),
            ):
                with self.subTest(family=family, speed=speed):
                    output = work / f"{family}-{speed}"
                    result = Path(example_command(work, "speed_experiment", "run", "--family", family,
                                                  "--speed-kmh", speed, "--reaction-s", reaction, "--output", output))
                    replayed = json.loads(example_command(work, "speed_experiment", "replay", output))
                    moved = output.rename(output.with_name(output.name + "-moved"))
                    result = moved / result.relative_to(output)
                    self.assertEqual(json.loads(example_command(work, "speed_experiment", "replay", moved)), replayed)
                    if expected in {"I71", "I72"}:
                        self.assertEqual(replayed["official_address"]["cell"], expected)
                        self.assertEqual(replayed["approach"], "nearside")
                        self.assertIn("reference_impact_kmh", replayed)
                        if expected == "I71":
                            self.assertTrue(replayed["avoided"])
                        continue
                    row, = read_json(result / "assessment.json")["matrix"]
                    self.assertEqual(row["parameters"]["ego_speed_kmh"], float(speed))
                    self.assertEqual(row["status"], "succeeded")
                    if expected:
                        self.assertEqual(row["official_address"]["cell"], expected)
                        self.assertEqual(replayed["replayed"], [row["case_id"]])
                        self.assertEqual(row["result"]["prediction_color"], "Brown")
                    else:
                        self.assertIsNone(row["official_address"])
                        self.assertIsNone(row["result"]["prediction_color"])
                        self.assertTrue(row["case_id"].endswith(".engineering-325"))
                        self.assertEqual(replayed["result"]["kpis"], row["result"]["kpis"])
                        self.assertFalse((result / "Assessment.xlsx").exists())

    def test_engineering_replay_checks_inner_provenance_after_resealing(self):
        with TemporaryDirectory() as output:
            work = Path(output)
            project = work / "engineering"
            example_command(work, "speed_experiment", "run", "--family", "CCRs", "--speed-kmh", "32.5",
                            "--output", project)
            directory = project / "jobs/job-001"
            path = directory / "manifest.json"
            original = path.read_bytes()
            for field, value, message in (
                ("versions", {}, "manifest field differs: versions"),
                ("asset_sha256", {}, "engineering asset fingerprints differ"),
                ("stream_sha256", "0" * 64, "groundtruth.osi SHA-256 mismatch"),
                ("control_sha256", "0" * 64, "control trace SHA-256 mismatch"),
                ("nominal_result_sha256", "0" * 64, "results.json SHA-256 mismatch"),
                ("roles", {"VUT": 1, "GVT": 0}, "OSI roles differ"),
            ):
                with self.subTest(field=field):
                    manifest = json.loads(original)
                    manifest[field] = value
                    path.write_text(json.dumps(manifest), encoding="utf-8")
                    reseal(project)
                    result = run_command(work, "speed_experiment", "replay", project)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(message, result.stderr)
            path.write_bytes(original)
            scenario = directory / "scenario.xosc"
            scenario.write_bytes(scenario.read_bytes() + b"\n")
            reseal(project)
            result = run_command(work, "speed_experiment", "replay", project)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("engineering asset differs from the installed Kit: scenario.xosc", result.stderr)


if __name__ == "__main__":
    unittest.main()
