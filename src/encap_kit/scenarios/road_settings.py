# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Road Edge controller configuration shared by scenario generation and Runner."""

from dataclasses import dataclass
from math import isfinite


ROAD_CONTROL_VERSION = "road-edge-ldw-elk-1"


@dataclass(frozen=True)
class RoadSettings:
    mode: str = "elk"
    warning_dtle_m: float = .46
    warning_latency_s: float = .15
    elk_dtle_m: float = .29
    elk_latency_s: float = .47
    steer_rate_rad_s: float = .055
    max_steer_rad: float = .028
    characterize_ldw: bool = False

    def __post_init__(self) -> None:
        if self.mode not in ("off", "ldw", "elk") or type(self.characterize_ldw) is not bool:
            raise ValueError("Road Edge mode must be off, ldw or elk")
        for key, low, high in (
            ("warning_dtle_m", -1, 2), ("elk_dtle_m", -1, 2),
            ("warning_latency_s", 0, 3), ("elk_latency_s", 0, 3),
            ("steer_rate_rad_s", .001, .5), ("max_steer_rad", .001, .25),
        ):
            value = getattr(self, key)
            if type(value) not in (int, float) or not isfinite(value) or not low <= value <= high:
                raise ValueError(f"Road Edge {key} must be within [{low}, {high}]")
