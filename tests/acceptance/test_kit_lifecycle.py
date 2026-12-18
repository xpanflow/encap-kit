# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Acceptance tests for the installed wheel and caller-owned JSON state."""

from copy import deepcopy
import hashlib
import importlib.metadata
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import encap_kit
from encap_kit import (
    JobMeasurements,
    JobStopError,
    complete,
    dumps_json,
    init_testbench,
    load_testbench,
    loads_json,
    next_job,
    stop_job,
)


ROOT = Path(__file__).resolve().parents[2]
GRID = ROOT / "data/2026/EuroNCAP-2026-case-grid.jsonl"
FIXTURES = Path(__file__).with_name("fixtures") / "kit_lifecycle"
I71 = "frontal.CCCscp.53edd7ceccde4e20"
J71 = "frontal.CCCscp.2f5864cf27d877f7"


def fixture_catalog():
    data = GRID.read_bytes()
    cases = [
        {
            "case_id": row["case_id"],
            "family_id": row["family_id"],
            "test_case_id": "CCCscp_AEB_Extended",
            "distribution_id": "CCCscp_AEB_Extended",
            "parameters": {
                **row["parameters"],
                "constraint_impact_location_pct": row["constraint_impact_location_pct"],
            },
            "units": {"ego_speed_kmh": "km/h", "target_speed_kmh": "km/h",
                      "constraint_impact_location_pct": "%"},
            "official_address": {
                "workbook": "ca_template.xlsx", "sheet": row["workbook_sheet"], "cell": row["workbook_cell"],
            },
            "source_section": row["source_section"],
            "range": row["range"],
        }
        for row in map(json.loads, data.splitlines())
        if row["case_id"] in (I71, J71)
    ]
    return {
        "versions": {
            "protocol": "Frontal v1.2",
            "matrix_sha256": hashlib.sha256(data).hexdigest(),
            "assets": "synthetic-fixture-v1",
            "kpi_algorithm": "synthetic-fixture-v1",
        },
        "cases": cases,
    }


def init(bench_id="fixture-i71", cases=(I71,)):
    return init_testbench(fixture_catalog(), testbench_id=bench_id, seed=1, case_ids=cases)


def contact_fixture():
    return JobMeasurements(avoidance=False, v_impact_kmh=20, t_impact_s=12, prediction_color="Red")


class TestLifecycle(unittest.TestCase):
    def test_installed_wheel(self):
        distribution = importlib.metadata.distribution("encap-kit")
        installed_module = distribution.locate_file("encap_kit/__init__.py").resolve()
        self.assertEqual(Path(encap_kit.__file__).resolve(), installed_module)
        self.assertNotEqual(installed_module, ROOT / "src/encap_kit/__init__.py")

    def test_i71_resume_and_assessment(self):
        initial = init()
        running, job = next_job(initial)
        self.assertEqual(initial["matrix"][0]["status"], "pending")
        self.assertEqual(running["revision"], 1)
        self.assertEqual(job["official_address"], {
            "workbook": "ca_template.xlsx", "sheet": "FC - Car & PTW pred.", "cell": "I71",
        })
        self.assertEqual(job["parameters"]["ego_speed_kmh"], 20)
        self.assertEqual(job["parameters"]["target_speed_kmh"], 70)
        self.assertEqual(running, load_testbench((FIXTURES / "testbench-running.json").read_text()))
        with TemporaryDirectory() as workspace:
            snapshot = Path(workspace) / "testbench.json"
            snapshot.write_text(dumps_json(running))
            reopened, same_job = next_job(load_testbench(snapshot.read_text()))
            self.assertEqual((reopened, same_job), (running, job))
            ended = stop_job(reopened, job["job_id"], contact_fixture(), "completed")
            snapshot.write_text(dumps_json(ended.state))
            ended.raise_for_error()
            terminal = load_testbench(snapshot.read_text())
        self.assertEqual(terminal["revision"], 2)
        self.assertEqual(next_job(terminal), (terminal, None))
        repeated = stop_job(terminal, job["job_id"], contact_fixture(), "completed")
        self.assertEqual(repeated, ended)
        assessment = complete(terminal)
        self.assertEqual(assessment, complete(terminal))
        self.assertEqual(assessment["counts"], {
            "selected": 1, "terminal": 1, "valid": 1, "failed": 0, "coverage": 1.0, "green": 0, "red": 1,
        })
        self.assertEqual(assessment, loads_json((FIXTURES / "assessment-success.json").read_text()))

    def test_stop_failure_is_saved_and_next_case_runs(self):
        running, first = next_job(init("fixture-stop-failure", (I71, J71)))
        failed = stop_job(
            running, first["job_id"], JobMeasurements(), "simulation_failed", detail="fixture simulator exited 7",
        )
        with TemporaryDirectory() as workspace:
            snapshot = Path(workspace) / "testbench.json"
            snapshot.write_text(dumps_json(failed.state))
            with self.assertRaisesRegex(JobStopError, "fixture simulator exited 7") as error:
                failed.raise_for_error()
            self.assertEqual(error.exception.code, "simulation_failed")
            recovered = load_testbench(snapshot.read_text())
        self.assertIsNone(failed.job["result"]["prediction_color"])
        self.assertEqual(stop_job(recovered, first["job_id"], JobMeasurements(), "simulation_failed"), failed)
        with self.assertRaisesRegex(ValueError, J71):
            complete(recovered)
        next_state, second = next_job(recovered)
        done = stop_job(next_state, second["job_id"],
                        JobMeasurements(avoidance=True, v_impact_kmh=0, prediction_color="Green"), "completed")
        done.raise_for_error()
        self.assertEqual(next_job(done.state), (done.state, None))
        self.assertEqual(done.state["revision"], 4)
        assessment = complete(done.state)
        self.assertEqual(assessment["counts"], {
            "selected": 2, "terminal": 2, "valid": 1, "failed": 1, "coverage": 0.5, "green": 1, "red": 0,
        })
        self.assertEqual(assessment, loads_json((FIXTURES / "assessment-failed.json").read_text()))

    def test_interleaved_project_directories_have_independent_state(self):
        with TemporaryDirectory() as workspace:
            first = Path(workspace) / "alpha" / "testbench.json"
            second = Path(workspace) / "beta" / "testbench.json"
            for path in (first, second):
                path.parent.mkdir()
                state, _ = next_job(init(path.parent.name))
                path.write_text(dumps_json(state))
            first_state, second_state = (load_testbench(p.read_text()) for p in (first, second))
            _, first_job = next_job(first_state)
            done = stop_job(first_state, first_job["job_id"], contact_fixture(), "completed")
            first.write_text(dumps_json(done.state))
            self.assertEqual(load_testbench(second.read_text()), second_state)
            _, second_job = next_job(second_state)
            self.assertEqual(second_job["status"], "running")
            self.assertEqual(complete(load_testbench(first.read_text()))["testbench_id"], "alpha")

    def test_selection_and_snapshot_validation(self):
        for selected, message in [
            (("unknown",), "Unknown case"),
            ((I71, I71), "duplicate"),
            ((), "at least one case"),
        ]:
            with self.subTest(selected=selected), self.assertRaisesRegex(ValueError, message):
                init(cases=selected)
        catalog = fixture_catalog()
        duplicate = deepcopy(catalog["cases"][0]["official_address"])
        catalog["cases"][1]["official_address"] = duplicate
        with self.assertRaisesRegex(ValueError, "duplicate case ID or official address"):
            init_testbench(catalog, testbench_id="invalid", seed=1, case_ids=(I71, J71))
        state = init()
        with self.assertRaisesRegex(ValueError, I71):
            complete(state)
        state["schema_version"] = 2
        with self.assertRaisesRegex(ValueError, "Unsupported testbench schema_version 2"):
            load_testbench(dumps_json(state))
        with self.assertRaisesRegex(ValueError, "Unknown job ID"):
            stop_job(init(), "job-001", contact_fixture(), "completed")

    def test_missing_and_invalid_measurements_do_not_enter_prediction(self):
        state, job = next_job(init())
        for value, code in [
            (None, "missing_kpi"), (float("nan"), "invalid_kpi"),
            (float("inf"), "invalid_kpi"), (-1, "invalid_kpi"),
        ]:
            with self.subTest(value=value):
                result = stop_job(state, job["job_id"], JobMeasurements(False, value, 12, "Red"), "completed")
                with self.assertRaisesRegex(JobStopError, code):
                    result.raise_for_error()
                row = complete(load_testbench(dumps_json(result.state)))["matrix"][0]
                self.assertIsNone(row["result"]["prediction_color"])
                self.assertIsNone(row["result"]["kpis"]["v_impact"]["value"])


    def test_nonfinite_road_measurements_are_recorded(self):
        from encap_kit import get_catalog

        catalog = get_catalog(family_ids=["lane.RoadEdge"])
        case_id = catalog["cases"][0]["case_id"]
        state, job = next_job(init_testbench(catalog, testbench_id="road", seed=1, case_ids=[case_id]))
        for value in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(value=value):
                result = stop_job(state, job["job_id"], JobMeasurements(
                    prediction_color="Red",
                    native_kpis={
                        "min_dtle": {"value": value, "unit": "m"},
                        "dtle_t_end": {"value": -0.10, "unit": "m"},
                        "lav": {"value": -0.4, "unit": "m/s"},
                    },
                ), "completed")
                with self.assertRaisesRegex(JobStopError, "invalid_kpi"):
                    result.raise_for_error()
                row = complete(load_testbench(dumps_json(result.state)))["matrix"][0]
                self.assertEqual(row["status"], "failed")
                self.assertIsNone(row["result"]["prediction_color"])
                self.assertEqual(row["result"]["kpis"]["min_dtle"], {"value": None, "unit": "m"})
                self.assertEqual(row["result"]["kpis"]["lav"]["value"], -0.4)


if __name__ == "__main__":
    unittest.main()
