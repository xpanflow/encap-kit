# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Test distribution verification using small source and wheel archives."""

from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

from tools import check_distribution


class DistributionChecks(unittest.TestCase):
    def test_matching_and_modified_resources(self):
        resource = "assets/map.xodr"
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / resource).parent.mkdir()
            (root / resource).write_bytes(b"<OpenDRIVE/>")
            (root / "LICENSE").write_text("License")
            (root / "MANIFEST.in").write_text(f"include {resource}\n")
            (root / "pyproject.toml").write_text(
                '[project]\nname = "encap-kit"\nversion = "0.1.0"\nlicense = "MIT"\n'
                'license-files = ["LICENSE"]\nrequires-python = ">=3.12"\ndependencies = ["openpyxl==3.1.5"]\n'
            )
            source = root / "source.tar.gz"
            wheel = root / "package.whl"
            with tarfile.open(source, "w:gz") as archive:
                for name in (resource, "LICENSE"):
                    archive.add(root / name, arcname=f"encap_kit-0.1.0/{name}")

            def write_wheel(asset_bytes: bytes) -> None:
                with zipfile.ZipFile(wheel, "w") as archive:
                    archive.writestr(f"encap_kit/resources/{resource}", asset_bytes)
                    archive.writestr("encap_kit-0.1.0.dist-info/licenses/LICENSE", "License")
                    archive.writestr(
                        "encap_kit-0.1.0.dist-info/METADATA",
                        "Name: encap-kit\nVersion: 0.1.0\nLicense-Expression: MIT\nRequires-Python: >=3.12\n"
                        "Requires-Dist: openpyxl==3.1.5\n",
                    )

            with patch.object(check_distribution, "ROOT", root):
                write_wheel(b"<OpenDRIVE/>")
                self.assertEqual(check_distribution.check_archives(source, wheel), 1)
                write_wheel(b"<changed/>")
                with self.assertRaisesRegex(ValueError, "assets/map.xodr differs from its source"):
                    check_distribution.check_archives(source, wheel)
