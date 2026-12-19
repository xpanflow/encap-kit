# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Accept the I71 catalog and portable packages through an installed wheel."""

from copy import deepcopy
from hashlib import sha256
from importlib.metadata import distribution
from importlib.resources import files
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

import encap_kit
from encap_kit import get_case, get_catalog, init_testbench, materialize, next_job
from encap_kit.kpi import measurements
from encap_kit.metrics import osi
from encap_kit.road_control import RoadSettings
from encap_kit.scenarios import catalog, common, road_settings
from encap_kit.scenarios import materialize as public_materialize


I71 = "frontal.CCCscp.53edd7ceccde4e20"
I71_TESTBENCH = "i71-portability"
ADDRESS = {"workbook": "ca_template.xlsx", "sheet": "FC - Car & PTW pred.", "cell": "I71"}
COPYRIGHT = "Copyright (c) 2026 Xiao Pan. All rights reserved."
ROOT = Path(__file__).resolve().parents[2]


def i71_job():
    state = init_testbench(get_catalog(), testbench_id=I71_TESTBENCH, seed=1, case_ids=[I71])
    return next_job(state)[1]


def save_bundles(workspace: Path) -> Path:
    """Write both bundles in a staging directory and relocate the pair."""
    staging = workspace / "unmoved"
    for purpose in ("nominal", "closed_loop"):
        path = staging / purpose
        path.mkdir(parents=True)
        for name, data in materialize(i71_job(), purpose=purpose, testbench_id=I71_TESTBENCH).items():
            (path / name).write_bytes(data)
    return Path(shutil.move(staging, workspace / "relocated"))


class TestScenarios(unittest.TestCase):
    def test_live_catalog_from_wheel(self):
        installed = distribution("encap-kit").locate_file("encap_kit/__init__.py").resolve()
        self.assertEqual(Path(encap_kit.__file__).resolve(), installed)
        self.assertFalse(installed.is_relative_to(ROOT))
        self.assertFalse(Path.cwd().is_relative_to(ROOT))
        catalog = get_catalog()
        self.assertEqual(len(catalog["cases"]), 33)
        case = next(case for case in catalog["cases"] if case["case_id"] == I71)
        self.assertEqual(case, get_case(case_id=I71))
        self.assertEqual(case, get_case(official_address=ADDRESS))
        self.assertEqual(case["test_case_id"], "CCCscp_AEB_Extended")
        self.assertEqual(case["distribution_id"], "CCCscp_AEB_Extended.joint")
        self.assertEqual(case["source_section"], "3.1.3.1")
        self.assertEqual(case["range"], "extended")
        self.assertEqual(case["parameters"], {
            "ego_speed_kmh": 20, "target_speed_kmh": 70, "constraint_impact_location_pct": 50,
            "nominal_test_function": "AEB",
        })
        self.assertEqual(case["required_kpis"], {"avoidance": "bool", "v_impact": "km/h"})
        self.assertEqual(case["rating_rule"], {"distribution": "euroncap-rating-2026", "version": "5.4.10"})
        matrix = (ROOT / case["source_record"]).read_bytes()
        self.assertEqual(catalog["versions"]["matrix_sha256"], sha256(matrix).hexdigest())
        self.assertEqual(json.loads(matrix.splitlines()[case["source_line"] - 1])["case_id"], I71)
        case["parameters"]["ego_speed_kmh"] = -1
        self.assertEqual(get_case(case_id=I71)["parameters"]["ego_speed_kmh"], 20)

    def test_deterministic_bundles_after_relocation(self):
        job = i71_job()
        with TemporaryDirectory() as workspace:
            relocated = save_bundles(Path(workspace))
            payloads = {}
            for purpose in ("nominal", "closed_loop"):
                path = relocated / purpose
                payload = {file.name: file.read_bytes() for file in path.iterdir()}
                self.assertEqual(payload, materialize(deepcopy(job), purpose=purpose, testbench_id=I71_TESTBENCH))
                payloads[purpose] = payload
                manifest = json.loads(payload["manifest.json"])
                self.assertEqual(manifest["official_address"], ADDRESS)
                self.assertEqual(manifest["purpose"], purpose)
                self.assertEqual(manifest["parameters"], job["parameters"])
                self.assertEqual(manifest["roles"], {"VUT": None, "GVT": None})
                self.assertEqual(manifest["role_entities"], {"VUT": "VUT", "GVT": "GVT"})
                self.assertEqual(manifest["approach"], "nearside")
                self.assertEqual(manifest["seed"], 1)
                self.assertEqual(manifest["osi_version"], "3.5.0")
                self.assertEqual(manifest["esmini"]["version"], "v3.11.0")
                self.assertEqual(manifest["esmini"]["build"], 6481)
                self.assertEqual(manifest["_copyright"], COPYRIGHT)
                self.assertEqual(set(payload) - {"manifest.json"}, set(manifest["asset_sha256"]))
                for name, digest in manifest["asset_sha256"].items():
                    self.assertEqual(digest, sha256(payload[name]).hexdigest())
                for filename in manifest["asset_sha256"]:
                    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
                    xml = ET.parse(path / filename, parser=parser).getroot()
                    self.assertIs(xml[0].tag, ET.Comment)
                    self.assertEqual(xml[0].text.strip(), COPYRIGHT)
                root = ET.parse(path / "scenario.xosc").getroot()
                road = root.find("./RoadNetwork/LogicFile").get("filepath")
                self.assertEqual(Path(road).name, road)
                self.assertEqual((path / road).read_bytes(), (ROOT / get_case(case_id=I71)["map"]).read_bytes())
                parameters = {
                    node.get("name"): node.get("value")
                    for node in root.findall("./ParameterDeclarations/ParameterDeclaration")
                }
                self.assertEqual([parameters["EgoSpeedKmh"], parameters["TargetSpeedKmh"]], ["20", "70"])
                self.assertEqual(parameters["TargetRampTimeS"], "${min(6, $TargetSpeedKmh / 3.6 / 2)}")
                self.assertEqual(
                    [entity.get("name") for entity in root.findall("./Entities/ScenarioObject")], ["VUT", "GVT"],
                )
                activation = root.find(".//Private[@entityRef='VUT']//ActivateControllerAction")
                driver = root.find("./Entities/ScenarioObject[@name='VUT']/ObjectController/Controller")
                self.assertIsNone(root.find("./Entities/ScenarioObject[@name='GVT']/ObjectController"))
                if purpose == "nominal":
                    self.assertFalse(manifest["controller"]["aebAvailable"])
                    self.assertIsNone(activation)
                    self.assertIsNone(driver)
                else:
                    self.assertEqual(activation.attrib, {
                        "objectControllerRef": "ALKS_R157SM_Controller", "longitudinal": "true", "lateral": "false",
                    })
                    self.assertEqual(driver.get("name"), "ALKS_R157SM_Controller")
                    properties = {item.get("name"): item.get("value") for item in driver.findall("./Properties/Property")}
                    self.assertEqual(properties["model"], "ReferenceDriver")
                    self.assertEqual(properties["aebAvailable"], "true")
                    self.assertEqual(properties["cruise"], "false")
                    for key, value in properties.items():
                        expected = manifest["controller"][key]
                        self.assertEqual(value, str(expected).lower() if isinstance(expected, bool) else str(expected))
            self.assertNotEqual(payloads["nominal"]["scenario.xosc"], payloads["closed_loop"]["scenario.xosc"])
            self.assertEqual(payloads["nominal"]["euroncap_proving_ground.xodr"],
                             payloads["closed_loop"]["euroncap_proving_ground.xodr"])

    def test_unknown_case_and_modified_job(self):
        with self.assertRaisesRegex(ValueError, "Unknown case ID.*unknown"):
            get_case(case_id="unknown")
        with self.assertRaisesRegex(ValueError, "Unknown official workbook address"):
            get_case(official_address={**ADDRESS, "cell": "Z99"})
        job = i71_job()
        with self.assertRaisesRegex(ValueError, "Unknown case ID.*unknown"):
            materialize({**job, "case_id": "unknown"})
        job["parameters"]["ego_speed_kmh"] = 30
        with self.assertRaisesRegex(ValueError, "does not match the installed case definition"):
            materialize(job)

    def test_duplicate_official_address(self):
        resource = catalog.read_resource
        matrix = resource(catalog.GRID)
        row = next(row for row in map(json.loads, matrix.splitlines()) if row["case_id"] == I71)
        row["case_id"] = "different-id"
        corrupted = matrix + json.dumps(row).encode() + b"\n"
        with patch.object(catalog, "read_resource", side_effect=lambda path: corrupted if path == catalog.GRID else resource(path)):
            with self.assertRaisesRegex(ValueError, "duplicate official address.*I71"):
                get_catalog()

    def test_existing_imports_use_the_domain_implementations(self):
        self.assertIs(public_materialize, catalog.materialize)
        self.assertIs(materialize, catalog.materialize)
        self.assertIs(measurements, osi.measurements)
        self.assertIs(RoadSettings, road_settings.RoadSettings)

    def test_requirements_path_relocation_preserves_the_v1_assets_identity(self):
        resource = catalog.read_resource
        path = catalog._REQUIREMENTS
        relocated = resource(path)
        original = relocated
        for field in (
            b"  math: docs/specs/EuroNCAP-2026-Mathematical-Spec.md",
            b"  auditor: docs/specs/EuroNCAP-2026-Scenario-Traceability-Requirements.md",
        ):
            self.assertEqual(original.count(field), 1)
            original = original.replace(field, field.replace(b"docs/specs/", b"docs/"))
        self.assertEqual(sha256(original).hexdigest(),
                         "ef1784bf23c1b0077303440fb1651bce574ad19b26ca07e0909c4707318a0af9")
        original_identity = "40081c05c08a14ee6523616f4a3a92aa84f0b90bcd15c01ae058715aac5eac75"
        self.assertEqual(get_catalog()["versions"]["assets"], original_identity)

        quantity = b"nominal_conflict_time_s: 12"
        self.assertEqual(relocated.count(quantity), 1)
        changed = relocated.replace(quantity, b"nominal_conflict_time_s: 13")
        with patch.object(catalog, "read_resource", side_effect=lambda name: changed if name == path else resource(name)):
            self.assertNotEqual(get_catalog()["versions"]["assets"], original_identity)

    def test_missing_wheel_resource(self):
        job = i71_job()
        with TemporaryDirectory() as workspace:
            source = files("encap_kit").joinpath("resources")
            shutil.copytree(source, Path(workspace) / "resources")
            (Path(workspace) / "resources" / get_case(case_id=I71)["map"]).unlink()
            with patch.object(common, "files", return_value=Path(workspace)):
                with self.assertRaisesRegex(FileNotFoundError, "missing installed scenario resource.*xodr"):
                    materialize(job)


    def test_claimed_job_materializes_with_joint_testbench_versions(self):
        from encap_kit import JobMeasurements, begin_kpi, stop_job

        representatives = {
            "frontal.CCCscp": "I71", "frontal.CCRs": "G5", "frontal.CPNA": "I74",
            "frontal.CPNCO": "H110", "frontal.CCFtap": "E64", "lane.RoadEdge": "D5",
        }
        joint = get_catalog(family_ids=representatives)
        case_ids = [case["case_id"] for case in joint["cases"]
                    if case["official_address"]["cell"] == representatives[case["family_id"]]]
        self.assertEqual(len(case_ids), 6)
        state = init_testbench(joint, testbench_id="joint", seed=1, case_ids=case_ids)
        for _ in case_ids:
            state, job = next_job(state)
            with self.subTest(family=job["family_id"]):
                for purpose in ("nominal", "closed_loop"):
                    bundle = materialize(job, purpose=purpose, testbench_id="joint")
                    manifest = json.loads(bundle["manifest.json"])
                    self.assertEqual(manifest["versions"], state["versions"])
                    self.assertEqual(manifest["esmini"], common.esmini_metadata())
                    self.assertIsNone(manifest["last_frame"])
                    self.assertIsNone(manifest["nominal_evidence"])
                family = job["family_id"]
                metrics = JobMeasurements()
                if family not in {"frontal.CCFtap", "lane.RoadEdge"}:
                    target = "EPT" if family in {"frontal.CPNA", "frontal.CPNCO"} else "GVT"
                    manifest.update(roles={"VUT": 0, target: 1}, nominal_evidence="nominal/results.json",
                                    nominal_sync_error_s=0.005, nominal_ccrs_contact_s=6.0,
                                    nominal_pedestrian_error_m=0.01)
                    metrics = begin_kpi(manifest)
                state = stop_job(state, job["job_id"], metrics, "interrupted").state
                self.assertNotIn("versions", next(row for row in state["matrix"] if row["case_id"] == job["case_id"]))

    def test_standalone_native_manifests_and_missing_job_id(self):
        from encap_kit.scenarios.turning import materialize_e64

        with self.assertRaisesRegex(ValueError, "a job ID"):
            materialize(get_case(case_id=I71))
        job = i71_job()
        with self.assertRaisesRegex(ValueError, "versions do not match the installed case"):
            materialize(job, versions={**job["versions"], "kit": "unknown"})
        for family in ("frontal.CCFtap", "lane.RoadEdge"):
            one = get_catalog(family_ids=[family])
            case = one["cases"][0]
            job = {**case, "job_id": "job-001", "status": "running", "result": None}
            manifest = json.loads(materialize(job)["manifest.json"])
            self.assertEqual(manifest["versions"], common.installed_versions(one["versions"]))
            self.assertEqual(manifest["esmini"], common.esmini_metadata())
        probe = json.loads(materialize_e64(closed_loop=False)["manifest.json"])
        self.assertEqual(probe["versions"], common.installed_versions(get_catalog(family_ids=["frontal.CCFtap"])["versions"]))
        self.assertEqual(probe["esmini"], common.esmini_metadata())


if __name__ == "__main__":
    unittest.main()
