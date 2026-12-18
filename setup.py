# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Copy canonical scenario inputs into the wheel's read-only resources."""

from pathlib import Path

from setuptools import setup
from setuptools.command.build_py import build_py


INPUTS = (
    "data/2026/EuroNCAP-2026-case-grid.jsonl",
    "data/2026/EuroNCAP-2026-Scenario-Templates.yaml",
    "data/2026/EuroNCAP-2026-Generation-Requirements.yaml",
    "assets/2026/openscenario/crossing.xosc",
    "assets/2026/openscenario/longitudinal.xosc",
    "assets/2026/openscenario/pedestrian.xosc",
    "assets/2026/opendrive/euroncap_proving_ground.xodr",
    "assets/2026/opendrive/straight.xodr",
    "assets/2026/opendrive/road_edge.xodr",
    "third_party/esmini.lock.json",
)


class BuildWithScenarioData(build_py):
    def run(self):
        super().run()
        for source in INPUTS:
            destination = Path(self.build_lib) / "encap_kit" / "resources" / source
            self.mkpath(str(destination.parent))
            self.copy_file(source, str(destination))


setup(cmdclass={"build_py": BuildWithScenarioData})
