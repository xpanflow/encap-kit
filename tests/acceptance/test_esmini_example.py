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


def example_command(work: Path, module: str, *args: Path | str) -> str:
    environment = {**os.environ, "PYTHONPATH": str(EXAMPLE)}
    result = subprocess.run([sys.executable, "-m", f"encap_runner.{module}", *map(str, args)],
                            cwd=work, env=environment, capture_output=True, text=True, timeout=180)
    if result.returncode:
        raise AssertionError(f"{module} exited with {result.returncode}\n{result.stdout}\n{result.stderr}")
    return result.stdout.strip()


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
                ("CCCscp", "32.5", "1.15", None),
            ):
                with self.subTest(family=family, speed=speed):
                    result = Path(example_command(work, "speed_experiment", "run", "--family", family,
                                                  "--speed-kmh", speed, "--reaction-s", reaction,
                                                  "--output", work / f"{family}-{speed}"))
                    replayed = json.loads(example_command(work, "speed_experiment", "replay", result))
                    if expected == "I71":
                        self.assertEqual(replayed["official_address"]["cell"], expected)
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


if __name__ == "__main__":
    unittest.main()
