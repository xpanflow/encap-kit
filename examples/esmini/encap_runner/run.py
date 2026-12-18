# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Run and check a native esmini scenario and its road file."""

import os
from pathlib import Path
import re
import subprocess
import xml.etree.ElementTree as ET

from .checks import CcrsProfile, CrossingProfile, PedestrianProfile, check_trace


def expected_road(scenario: Path) -> Path | None:
    root = ET.parse(scenario).getroot()
    reference = root.find("RoadNetwork/LogicFile")
    if reference is None or not reference.get("filepath"):
        raise ValueError(f"{scenario} is missing RoadNetwork/LogicFile/@filepath")
    filename = reference.attrib["filepath"]
    for param in root.findall("ParameterDeclarations/ParameterDeclaration"):
        if filename == "$" + param.get("name", ""):
            filename = param.get("value", "")
            break
    if "$" in filename:
        # esmini evaluates expressions. Check the path it actually loaded in its log.
        return None
    road = (scenario.parent / filename).resolve()
    if not road.is_file():
        raise ValueError(f"Referenced OpenDRIVE file is missing: {road}")
    return road


def check_log(log: Path, expected: Path | None) -> Path:
    road = None
    complete = False
    with log.open(encoding="utf-8", errors="replace") as lines:
        for line in lines:
            if re.match(r"^\[[^\]]*\] \[(error|critical)\]", line):
                raise ValueError(line.strip())
            if " [info] Loaded OpenDRIVE: " in line:
                road = (log.parent / line.split(" [info] Loaded OpenDRIVE: ", 1)[1].strip()).resolve()
            if re.search(r"\[info\] storyBoard runningState -> (end|stop)Transition -> completeState$", line):
                complete = True
    if road is None or not road.is_file():
        raise ValueError("esmini did not load an OpenDRIVE file")
    if expected is not None and road != expected:
        raise ValueError(f"esmini loaded {road}, expected {expected}")
    if not complete:
        raise ValueError("The storyboard did not run to completion")
    return road


def run_scenario(executable: Path, scenario: Path, output: Path, *,
                 nominal: bool, view: bool, timeout: int,
                 profile: CrossingProfile | CcrsProfile | PedestrianProfile | None = None,
                 seed: int = 1, pass_fds: tuple[int, ...] = ()) -> dict:
    """Run in a fresh output directory; all engine paths passed on the CLI are absolute."""
    scenario = scenario.resolve()
    road = expected_road(scenario)
    log = output / "esmini.log"
    trace = output / "trace.csv"
    options = ["--window", "60", "60", "1000", "700", "--camera_mode", "top"] if view else ["--headless"]
    if isinstance(profile, PedestrianProfile):
        options.extend(("--traj_filter", str(profile.geometry["esmini_trajectory_filter"])))
    command = [executable, "--osc", scenario, "--seed", str(seed), "--fixed_timestep", "0.01",
               "--csv_logger", trace, "--logfile_path", log, *options]
    environment = os.environ.copy()
    environment.pop("ESMINI_CONFIG_FILE", None)
    with (output / "console.log").open("w") as console:
        process = subprocess.run(command, cwd=output, env=environment, timeout=timeout,
                                 stdout=console, stderr=subprocess.STDOUT, pass_fds=pass_fds)
    if process.returncode:
        raise ValueError(f"esmini exited with status {process.returncode}. See {output / 'console.log'}")
    loaded = check_log(log, road)
    return {"scenario": str(scenario), "road": str(loaded), **check_trace(trace, nominal=nominal, profile=profile)}
