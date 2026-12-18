# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Compile the near-side pedestrian reference point and timed target motion."""

from dataclasses import asdict, dataclass
from math import ceil, pi
import xml.etree.ElementTree as ET

from .longitudinal import EXTERNAL_CONTROLLER
from .layouts import add_parked_vehicle
from ..metrics.visibility import FRONT_EXAMPLE


CPNA = "frontal.CPNA"
CPNCO = "frontal.CPNCO"
PEDESTRIAN_FAMILIES = frozenset((CPNA, CPNCO))
CPNCO_LAYOUT_VERSION = "cpnco-appendix-b-boxes-1"
PEDESTRIAN_SCENARIO = "assets/2026/openscenario/pedestrian.xosc"
PEDESTRIAN_MODEL = "gated-pedestrian-aeb-1"
PEDESTRIAN_KPI_VERSION = "pedestrian-osi-1"
PEDESTRIAN_TRACE = "visibility-control.jsonl"
PEDESTRIAN_NOMINAL_TOLERANCE_M = 0.015
PED_DURATION_S = 10.0
PED_CONFLICT_S = 6.0
PED_REFERENCE_SETTINGS = {"reaction_s": 0.55, "max_decel_mps2": 5.0, "jerk_mps3": 15.0, "horizon_s": 1.8}


@dataclass(frozen=True)
class PedestrianShape:
    name: str
    version: str
    center_from_carrier_m: tuple[float, float, float]
    h_from_carrier_m: tuple[float, float, float]
    dimensions_m: tuple[float, float, float]

    @property
    def h_from_osi_center_m(self) -> tuple[float, float, float]:
        return tuple(h - b for h, b in zip(self.h_from_carrier_m, self.center_from_carrier_m, strict=True))


ADULT = PedestrianShape("EPTa", "adult-engineering-box-1", (0.04, 0, 0.85), (0.14, 0, 1.0), (0.45, 0.5, 1.7))
CHILD = PedestrianShape("EPTc", "child-engineering-box-1", (0.035, 0, 0.575), (0.14, 0, 0.64), (0.36, 0.40, 1.15))


def _position(parent: ET.Element, x: float, y: float, h: float) -> None:
    ET.SubElement(ET.SubElement(parent, "Position"), "WorldPosition",
                  x=str(x), y=str(y), z="0", h=str(h), p="0", r="0")


def follow_timed_path(init: ET.Element, name: str, samples) -> None:
    """Attach an absolute-time, position-following world trajectory to an entity."""
    routing = ET.SubElement(ET.SubElement(init, "PrivateAction"), "RoutingAction")
    follow = ET.SubElement(routing, "FollowTrajectoryAction")
    trajectory = ET.SubElement(ET.SubElement(follow, "TrajectoryRef"), "Trajectory", name=name, closed="false")
    polyline = ET.SubElement(ET.SubElement(trajectory, "Shape"), "Polyline")
    for time_s, x, y, heading in samples:
        vertex = ET.SubElement(polyline, "Vertex", time=str(time_s))
        _position(vertex, x, y, heading)
    ET.SubElement(ET.SubElement(follow, "TimeReference"), "Timing", domainAbsoluteRelative="absolute", scale="1", offset="0")
    ET.SubElement(follow, "TrajectoryFollowingMode", followingMode="position")


def pedestrian_controller() -> dict:
    return {
        **EXTERNAL_CONTROLLER,
        "reference_model": PEDESTRIAN_MODEL,
        "sensor": asdict(FRONT_EXAMPLE),
        "settings": PED_REFERENCE_SETTINGS.copy(),
        "detection_delay_s": 0.0,
        "braking_enabled": True,
    }


def _child_obstructions(root: ET.Element, vut_center_y: float, vut_width: float, path_x: float) -> dict:
    """Register Fig. 3-24 placement against the pedestrian path and both vehicle sides."""
    small = (4.25, 1.8, 1.4)
    large = (4.5, 1.85, 1.65)
    y = vut_center_y - vut_width / 2 - 1.0 - large[1] / 2
    front_x = path_x - 1.0
    parked = {}
    for name, (length, width, height), color in (
        ("ObstructionSmall", small, "#283144"), ("ObstructionLarge", large, "#303030"),
    ):
        x = front_x - length / 2
        add_parked_vehicle(root, name, x, y, length, width, height, color)
        parked[name] = {"center_m": (x, y, height / 2), "dimensions_m": (length, width, height),
                        "yaw_rad": 0.0, "color": color, "shape": "engineering_opaque_box"}
        front_x -= length + 1.0
    return parked


def bind_pedestrian(source: bytes, parameters: dict, map_name: str, family: str) -> tuple[ET.Element, dict, dict[str, str]]:
    # The near-side figures measure the initial H point from the VUT centerline.
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
    root = ET.fromstring(source, parser=parser)
    child = family == CPNCO
    shape = CHILD if child else ADULT
    width, center_y, x_conflict = 1.8, -1.75, 0.0
    y_start = center_y - 4.0
    y_impact = center_y + width * (parameters["impact_location_pct"] / 100 - 0.5)
    target_speed = parameters["target_speed_kmh"] / 3.6
    ego_speed = parameters["ego_speed_kmh"] / 3.6
    ramp_distance = 1.0
    ramp_time = 2 * ramp_distance / target_speed
    t_cruise = PED_CONFLICT_S - (y_impact - y_start - ramp_distance) / target_speed
    t_start = t_cruise - ramp_time
    if t_start <= 0:
        raise ValueError("Pedestrian acceleration does not fit the nominal synchronization window")
    carrier_y = y_start - shape.h_from_carrier_m[0]
    values = {"EgoSpeedMps": ego_speed, "EgoStartS": 220 - 3.5 - PED_CONFLICT_S * ego_speed,
              "TargetStartY": carrier_y, "Lighting": parameters["lighting"]}
    for p in root.findall("./ParameterDeclarations/ParameterDeclaration"):
        p.set("value", str(values[p.attrib["name"]]))
    root.find("./RoadNetwork/LogicFile").set("filepath", map_name)
    roles = {"VUT": "VUT", "EPT": "EPT"}
    if child:
        entity = root.find("./Entities/ScenarioObject[@name='EPT']/Pedestrian")
        entity.attrib.update(name="EPTc-engineering", model="pedestrian_child", mass="28")
        bounds = entity.find("BoundingBox")
        bounds.find("Center").attrib.update(zip(("x", "y", "z"), map(str, shape.center_from_carrier_m), strict=True))
        bounds.find("Dimensions").attrib.update(zip(("length", "width", "height"), map(str, shape.dimensions_m), strict=True))
        parked = _child_obstructions(root, center_y, width, x_conflict)
        roles.update({name: name for name in parked})
    target = root.find("./Storyboard/Init/Actions/Private[@entityRef='EPT']")
    heading = pi / 2
    samples = [(0.0, x_conflict, carrier_y, heading)]
    segments = ceil(ramp_time / 0.02)
    for i in range(segments + 1):
        fraction = i / segments
        samples.append((t_start + fraction * ramp_time, x_conflict,
                        carrier_y + ramp_distance * fraction**2, heading))
    finish = PED_DURATION_S + 0.5
    samples.append((finish, x_conflict, carrier_y + ramp_distance + (finish - t_cruise) * target_speed, heading))
    follow_timed_path(target, "FrozenPedestrianHPointMotion", samples)
    geometry = {
        "source": f"Frontal v1.2 §3.2.3.1 Fig. {'3-24 and Appendix B' if child else '3-22'}; CA 004 v1.8",
        "engineering_target": asdict(shape),
        "carrier": {"reference": "ground_tracking_point", "separate_collision_body": False},
        "h_from_osi_center_m": shape.h_from_osi_center_m,
        "xosc_target_position": "carrier_ground_reference",
        "vut_length_m": 4.5, "vut_width_m": width, "vut_center_y_m": center_y, "vut_lane_id": -1, "road_id": 101,
        "h_path_x_m": x_conflict, "h_start_y_m": y_start, "h_impact_y_m": y_impact,
        "nominal_reference_s": PED_CONFLICT_S, "target_motion_start_s": t_start,
        "target_steady_speed_s": t_cruise, "target_ramp_distance_m": ramp_distance,
        "linearization_max_spacing_s": ramp_time / segments,
        "esmini_trajectory_filter": 0,
        "target_timing": "absolute_frozen", "impact_ordinates": "near edge to far edge",
        "lighting": {"condition": parameters["lighting"], "headlamps_required":
                     "low_beam" if parameters["lighting"] == "night" else "daytime_protocol",
                     "facility_requirement": "CA 101" if parameters["lighting"] == "night" else "Frontal daylight",
                     "engine_effect": "metadata_only", "reference_sensor_illumination_effect": "none"},
    }
    if child:
        geometry.update(occluders=parked, obstruction_layout=CPNCO_LAYOUT_VERSION,
                        figure_impact_location_pct=50, h_start_to_impact_m=y_impact - y_start,
                        target_representativeness="engineering_example")
    return root, geometry, roles
