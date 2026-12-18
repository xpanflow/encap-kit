# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Lane v1.2 Annex A.1 path and signed passenger-side front tire geometry."""

from dataclasses import dataclass
from math import asin, ceil, cos, isfinite, sin
import xml.etree.ElementTree as ET

from .turning import rotate


ROAD_EDGE = "lane.RoadEdge"
ROAD_KPI_VERSION = "road-edge-geometry-1"
ROAD_MAP = "assets/2026/opendrive/road_edge.xodr"
ROAD_TEMPLATE = "assets/2026/openscenario/longitudinal.xosc"
ROAD_SHEET = "LDC - Single Veh pred."
LATERAL_SPEEDS = (.2, .3, .4, .5, .6, .7)
SPEEDS = (50, 60, 70, 80, 90, 100)
ANNEX_SOURCE = "Lane v1.2 Appendix A.1, printed p. 40, Unintentional"
STRAIGHT_S = 2.0
LIMIT_M = -.10

_D1 = {
    50: (.062, .140, .249, .389, .560, .763),
    60: (.043, .097, .173, .270, .389, .529),
    70: (.063, .143, .254, .397, .571, .778),
    80: (.049, .109, .194, .304, .437, .595),
    90: (.038, .086, .154, .240, .346, .470),
    100: (.062, .140, .249, .389, .560, .762),
}
_D2 = (.700, .900, .800, .750, .600, .525)


def _outward(side: str) -> int:
    if side not in ("left", "right"):
        raise ValueError("Road Edge passenger side must be left or right")
    return -1 if side == "right" else 1


@dataclass(frozen=True)
class Edge:
    physical_y_m: float
    line_inner_y_m: float
    lane_center_y_m: float
    lane_inner_width_m: float
    inner_normal_y: int
    x_start_m: float
    x_end_m: float
    exterior_surface: str

    def dtle(self, point: tuple[float, float]) -> float:
        x, y = point
        if not self.x_start_m <= x <= self.x_end_m or not isfinite(y):
            raise ValueError("Passenger-side wheel is outside the measured Road Edge extent")
        return self.inner_normal_y * (y - self.physical_y_m)


def read_edge(map_xml: bytes, side: str) -> Edge:
    """Recover the paved shoulder/grass boundary independently of scenario parameters."""
    road = ET.fromstring(map_xml).find("road")
    if road is None:
        raise ValueError("Road Edge map has no road geometry")
    outward = _outward(side)
    geometry = road.findall("planView/geometry")
    sections = road.findall("lanes/laneSection")
    if (len(geometry) != 1 or len(sections) != 1 or geometry[0].find("line") is None or
            float(geometry[0].get("hdg")) != 0):
        raise ValueError("Road Edge map must contain a single aligned straight road")
    ref = geometry[0].attrib
    limit = float(ref["y"])
    group = sections[0].find(side)
    try:
        drive, shoulder, exterior = [group.find(f"lane[@id='{outward * n}']") for n in (1, 2, 3)]
        asphalt = [lane.find("material").get("surface") for lane in (drive, shoulder)]
        surface = exterior.find("material").get("surface")
        widths = [lane.findall("width") for lane in (drive, shoulder, exterior)]
        if any(len(nodes) != 1 or any(float(nodes[0].get(k)) != 0 for k in ("sOffset", "b", "c", "d"))
               for nodes in widths):
            raise ValueError("Road Edge map lane widths must be constant")
        drive_m, shoulder_m, exterior_m = (float(nodes[0].get("a")) for nodes in widths)
        mark = drive.find("roadMark")
        outer_mark_m = float(mark.get("width"))
        middle_mark_m = float(sections[0].find("center/lane/roadMark").get("width"))
    except (AttributeError, TypeError) as exc:
        raise ValueError("Road Edge map is missing the marked lane, paved shoulder or exterior geometry") from exc
    if (asphalt != ["asphalt", "asphalt"] or surface not in ("grass", "gravel") or
            mark.get("type") != "solid" or min(drive_m, shoulder_m, exterior_m) <= 0):
        raise ValueError("Road Edge map surface or lane marking does not match the declared layout")
    width = drive_m - (middle_mark_m + outer_mark_m) / 2
    gap = shoulder_m + outer_mark_m / 2
    if not (3.5 <= width <= 3.7 and .20 <= gap <= .30 and .1 <= outer_mark_m <= .25):
        raise ValueError("Road Edge map marking dimensions are outside Lane §2.1.1")
    x = float(ref["x"])
    return Edge(limit + outward * (drive_m + shoulder_m), limit + outward * (drive_m - outer_mark_m / 2),
                limit + outward * drive_m / 2, width, -outward, x, x + float(ref["length"]), surface)


@dataclass(frozen=True)
class WheelGeometry:
    """Per-vehicle engineering approximation, in metres relative to the XOSC origin."""

    osi_center_x_m: float
    front_axle_x_m: float
    front_track_m: float
    tire_width_m: float
    body_width_m: float

    def __post_init__(self) -> None:
        values = (self.osi_center_x_m, self.front_axle_x_m, self.front_track_m, self.tire_width_m, self.body_width_m)
        if (not all(map(isfinite, values)) or min(values[1:]) <= 0 or
                self.front_track_m + self.tire_width_m > self.body_width_m):
            raise ValueError("Road Edge tire geometry dimensions are invalid")

    def outer_point(self, center: tuple[float, float], yaw: float, side: str, steer: float = 0) -> tuple[float, float]:
        sign = _outward(side)
        axle = rotate((self.front_axle_x_m - self.osi_center_x_m, sign * self.front_track_m / 2), yaw)
        tire = rotate((0.0, sign * self.tire_width_m / 2), yaw + steer)
        return tuple(a + b + c for a, b, c in zip(center, axle, tire, strict=True))


@dataclass(frozen=True)
class Departure:
    speed_mps: float
    lateral_speed_mps: float
    radius_m: float
    d1_table_m: float
    d2_m: float
    initial_y_m: float
    initial_x_m: float
    angle_rad: float
    release_s: float
    duration_s: float
    side: str

    @property
    def d1_arc_m(self) -> float:
        return self.radius_m * (1 - cos(self.angle_rad))

    def pose(self, time_s: float) -> tuple[float, float, float]:
        sign = _outward(self.side)
        u, radius = self.speed_mps, self.radius_m
        if time_s < STRAIGHT_S:
            return self.initial_x_m + u * time_s, self.initial_y_m, 0.0
        elapsed = time_s - STRAIGHT_S
        eta = min(self.angle_rad, u * elapsed / radius)
        steady_s = max(0.0, time_s - self.release_s)
        x = self.initial_x_m + STRAIGHT_S * u + radius * sin(eta) + steady_s * u * cos(self.angle_rad)
        y = self.initial_y_m + sign * (radius * (1 - cos(eta)) + steady_s * self.lateral_speed_mps)
        return x, y, sign * eta


def departure(speed_kmh: int, lateral_speed_mps: float, wheel: WheelGeometry, edge: Edge, side: str) -> Departure:
    column = LATERAL_SPEEDS.index(lateral_speed_mps)
    d1, d2 = _D1[speed_kmh][column], _D2[column]
    radius = 600 if speed_kmh < 70 else 1200 if speed_kmh < 100 else 2400
    speed = speed_kmh / 3.6
    angle = asin(lateral_speed_mps / speed)
    release = STRAIGHT_S + radius * angle / speed
    duration = ceil((release + d2 / lateral_speed_mps + 4.0) * 100) / 100
    initial = edge.physical_y_m - _outward(side) * (wheel.body_width_m / 2 + d1 + d2)
    if abs(radius * (1 - cos(angle)) - d1) > .001:
        raise ValueError("Annex A.1 table and steady lateral speed disagree")
    return Departure(speed, lateral_speed_mps, radius, d1, d2, initial, -speed * release,
                     angle, release, duration, side)
