# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Exercise the esmini example with an installed Kit on Linux x86_64."""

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


if __name__ == "__main__":
    unittest.main()
