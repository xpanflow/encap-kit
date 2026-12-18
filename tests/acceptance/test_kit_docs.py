# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Run documented wheel examples and check the published protocol cross-reference."""

import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import encap_kit
from encap_kit import get_catalog


ROOT = Path(__file__).resolve().parents[2]


class DocumentationExamples(unittest.TestCase):
    def test_readme_catalogue_commands(self):
        for name in ("README.md", "README.zh-CN.md"):
            with self.subTest(readme=name):
                lines = (ROOT / name).read_text(encoding="utf-8").splitlines()
                command, = (shlex.split(line) for line in lines if line.startswith("python -c "))
                output = subprocess.check_output([sys.executable, *command[1:]], text=True)
                self.assertEqual(output.strip(), "33")

    def test_user_guide_generates_two_bundles(self):
        guide = (ROOT / "docs/user-guide.md").read_text(encoding="utf-8")
        code, = re.findall(r"```python\n(.*?)```", guide, re.S)
        with TemporaryDirectory() as output:
            subprocess.run([sys.executable, "-I", "-c", code], cwd=output, check=True)
            for purpose in ("nominal", "closed_loop"):
                directory = Path(output) / "i71" / purpose
                manifest = json.loads((directory / "manifest.json").read_bytes())
                self.assertEqual(manifest["purpose"], purpose)
                self.assertEqual(manifest["official_address"]["cell"], "I71")
                self.assertTrue(all((directory / name).is_file() for name in manifest["asset_sha256"]))

    def test_root_api_and_reference_rows(self):
        api = (ROOT / "docs/api.md").read_text(encoding="utf-8")
        references = (ROOT / "docs/specs/EuroNCAP-2026-Scenario-Traceability-Requirements.md").read_text(encoding="utf-8")
        documented = set(re.findall(r"^\| `([a-zA-Z_]+)(?:`|\()", api, re.M)) | {"loads_json"}
        self.assertEqual(documented, set(encap_kit.__all__))
        families = ("frontal.CCCscp", "frontal.CCRs", "frontal.CPNA", "frontal.CPNCO", "frontal.CCFtap", "lane.RoadEdge")
        expected_cells = {
            "frontal.CCCscp": "I71", "frontal.CCRs": "G5", "frontal.CPNA": "I74", "frontal.CPNCO": "H110",
            "frontal.CCFtap": "E64", "lane.RoadEdge": "D5",
        }
        cases = get_catalog(family_ids=families)["cases"]
        self.assertEqual(len(cases), 237)
        for case in cases:
            address = case["official_address"]
            if address["cell"] != expected_cells[case["family_id"]]:
                continue
            row, = (line for line in references.splitlines() if f"`{case['case_id']}`" in line)
            self.assertIn(f"{address['sheet']} / {address['cell']}", row)
            self.assertIn(case["source_section"], row)


if __name__ == "__main__":
    unittest.main()
