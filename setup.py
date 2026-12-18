# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Copy canonical scenario inputs into the wheel's read-only resources."""

from pathlib import Path

from setuptools import setup
from setuptools.command.build_py import build_py


INPUTS = tuple(
    line.removeprefix("include ")
    for line in Path(__file__).with_name("MANIFEST.in").read_text(encoding="utf-8").splitlines()
    if line.startswith("include ")
)


class BuildWithScenarioData(build_py):
    def run(self):
        super().run()
        for source in INPUTS:
            destination = Path(self.build_lib) / "encap_kit" / "resources" / source
            self.mkpath(str(destination.parent))
            self.copy_file(source, str(destination))


setup(cmdclass={"build_py": BuildWithScenarioData})
