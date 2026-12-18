# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Compile the two Frontal CCCscp approaches and Standard obstructions."""

from copy import deepcopy
from hashlib import sha256
import xml.etree.ElementTree as ET

from .crossing import I71


LAYOUT_VERSION = "cccscp-layout-1"
_APPROACHES = ("nearside", "farside")
# Frontal v1.2 figure 3-9 gives longitudinal distances measured to the target lane center.
# Appendix B constrains the large and small vehicle extents.
_PARKED = (
    ("ObstructionLarge", 4.5, 1.85, 1.65, "#303030"),
    ("ObstructionSmall", 4.25, 1.8, 1.4, "#283144"),
    ("ObstructionPassenger", 4.4, 1.8, 1.5, "#343434"),
)


def select_approach(case_id: str, seed: int) -> str:
    if case_id == I71:
        return "nearside"
    return _APPROACHES[sha256(f"{seed}:{case_id}".encode()).digest()[0] % 2]


def _southbound(root: ET.Element) -> None:
    declarations = root.find("ParameterDeclarations")
    target_travel = "($ConflictTimeS - $TargetStartTimeS - $TargetRampTimeS / 2) * $TargetSpeedKmh / 3.6"
    equations = (
        ("EgoStartS", "${297.35 - $ConflictTimeS * $EgoSpeedKmh / 3.6}",
         "${293.85 - $ConflictTimeS * $EgoSpeedKmh / 3.6}"),
        # The north arm measures s northward from y=6. The target drives in reverse s.
        ("TargetStartS", f"${{296.25 - {target_travel}}}", f"${{294 - (299.75 - {target_travel})}}"),
    )
    for name, nearside, farside in equations:
        parameter = declarations.find(f"ParameterDeclaration[@name='{name}']")
        if parameter is None or "".join(parameter.get("value", "").split()) != "".join(nearside.split()):
            raise ValueError(f"CCCscp farside requires the supported {name} equation")
        parameter.set("value", farside)
    actions = root.find("./Storyboard/Init/Actions")
    ego_init = actions.find("Private[@entityRef='VUT']")
    ego_init[0].text = " West arm to east arm. The VUT front center meets the west GVT flank at x=-2.65 m. "
    approach = actions.find("Private[@entityRef='GVT']")
    for lane in approach.findall(".//LanePosition"):
        if lane.get("roadId") == "3":
            lane.attrib.update(roadId="4", laneId="1")
        else:
            lane.attrib.update(roadId="3", laneId="1", s="94.0")
    for child in list(approach):
        if child.tag is ET.Comment:
            approach.remove(child)
    approach.insert(0, ET.Comment(" North arm to south arm, with GVT crossing at the same VUT front center. "))


def add_parked_vehicle(root: ET.Element, name: str, x: float, y: float,
                       length: float, width: float, height: float, color: str) -> None:
    """Use the existing vehicle template and teleport an inactive obstacle into place."""
    entities = root.find("Entities")
    init = root.find("./Storyboard/Init/Actions")
    entity = ET.SubElement(entities, "ScenarioObject", name=name)
    vehicle = deepcopy(entities.find("ScenarioObject[@name='VUT']/Vehicle"))
    vehicle.set("name", name)
    box = vehicle.find("BoundingBox")
    box.find("Center").attrib.update(x="0", y="0", z=str(height / 2))
    box.find("Dimensions").attrib.update(length=str(length), width=str(width), height=str(height))
    ET.SubElement(vehicle.find("Properties"), "Property", name="color", value=color)
    if name == "ObstructionSmall":
        ET.SubElement(vehicle.find("Properties"), "Property", name="bonnet_length_m", value="1.25")
        ET.SubElement(vehicle.find("Properties"), "Property", name="bonnet_leading_edge_height_m", value="0.75")
    entity.append(vehicle)
    # No dynamic action is assigned. The engine leaves these vehicles stopped at their world poses.
    action = ET.SubElement(ET.SubElement(init, "Private", entityRef=name), "PrivateAction")
    position = ET.SubElement(ET.SubElement(action, "TeleportAction"), "Position")
    ET.SubElement(position, "WorldPosition", x=str(x), y=str(y), z="0", h="0", p="0", r="0")


def configure_layout(root: ET.Element, *, approach: str, obstructed: bool) -> dict[str, str]:
    """Apply the selected geometry and return additional entity bindings."""
    far = approach == "farside"
    if far:
        _southbound(root)
    if not obstructed:
        return {}
    last_x = -1.75 - 21 if far else 1.75 - 24
    roles = {}
    for name, length, width, height, color in _PARKED:
        y = -1.75 + (5.5 + width / 2 if far else -2.0 - width / 2)
        x = last_x - length / 2
        last_x -= length + 1
        add_parked_vehicle(root, name, x, y, length, width, height, color)
        roles[name] = name
    return roles
