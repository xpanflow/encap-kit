# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Bind the shared I71 template without changing its route or timing formulas."""

import posixpath
from typing import Mapping
import xml.etree.ElementTree as ET


I71 = "frontal.CCCscp.53edd7ceccde4e20"
FAMILY = "frontal.CCCscp"
GRID = "data/2026/EuroNCAP-2026-case-grid.jsonl"
SCENARIO = "assets/2026/openscenario/crossing.xosc"
MAP = "assets/2026/opendrive/euroncap_proving_ground.xodr"
MAP_NAME = posixpath.basename(MAP)
SPEED_BINDINGS = (("EgoSpeedKmh", "ego_speed_kmh"), ("TargetSpeedKmh", "target_speed_kmh"))


def bind_crossing(source: bytes, parameters: Mapping[str, object], map_name: str) -> ET.Element:
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
    root = ET.fromstring(source, parser=parser)
    for name, field in SPEED_BINDINGS:
        declaration = root.find(f"./ParameterDeclarations/ParameterDeclaration[@name='{name}']")
        if declaration is None:
            raise ValueError(f"{I71}: missing {name} in {SCENARIO}")
        declaration.set("value", str(parameters[field]))
    road = root.find("./RoadNetwork/LogicFile")
    reference = posixpath.relpath(MAP, posixpath.dirname(SCENARIO))
    if road is None or road.get("filepath") != reference:
        raise ValueError(f"{I71}: {SCENARIO} must reference {MAP} via {reference}")
    road.set("filepath", map_name)
    return root
