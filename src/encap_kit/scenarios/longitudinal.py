# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Bindings for the stationary-target branch of the straight scenario."""

import xml.etree.ElementTree as ET

from ..contracts import Parameters


CCRS = "frontal.CCRs"
LONGITUDINAL = "assets/2026/openscenario/longitudinal.xosc"
STRAIGHT_MAP = "assets/2026/opendrive/straight.xodr"
STRAIGHT_NAME = "straight.xodr"
EXTERNAL_CONTROLLER = {"esminiController": "ExternalController", "mode": "additive"}


def bind_ccrs(source: bytes, parameters: Parameters) -> ET.Element:
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
    root = ET.fromstring(source, parser=parser)
    for name, key in (("EgoSpeedKmh", "ego_speed_kmh"), ("TargetSpeedKmh", "target_speed_kmh"),
                      ("ImpactLocationPct", "impact_location_pct")):
        root.find(f"ParameterDeclarations/ParameterDeclaration[@name='{name}']").set("value", str(parameters[key]))
    root.find("RoadNetwork/LogicFile").set("filepath", STRAIGHT_NAME)
    return root


def ccrs_geometry(root: ET.Element) -> dict[str, object]:
    """Expose local reference points and box data alongside the actual XOSC."""
    geometry: dict[str, object] = {"zone": "straight", "road_id": 101, "lane_id": -1,
                                   "frame": "ISO 8855, +x travel, +y left",
                                   "reference_contact_x_m": 0.0, "nominal_contact_s": 6.0}
    for role, edge in (("VUT", 1), ("GVT", -1)):
        box = root.find(f"Entities/ScenarioObject[@name='{role}']/Vehicle/BoundingBox")
        center = [float(box.find("Center").attrib[axis]) for axis in ("x", "y", "z")]
        length, width, height = (float(box.find("Dimensions").attrib[key]) for key in ("length", "width", "height"))
        geometry[role] = {
            "origin": "rear axle", "center_m": center, "length_m": length, "width_m": width, "height_m": height,
            "reference_point": "front centre" if edge == 1 else "rear centre",
            "reference_point_m": [center[0] + edge * length / 2, center[1], center[2]],
        }
    return geometry
