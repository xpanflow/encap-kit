# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Deterministic reference braking for esmini's stationary-target test."""

from dataclasses import dataclass
from math import isfinite

from encap_kit.metrics.osi import Box, longitudinal_measurement


MODEL = "ccrs-reference-aeb-1"


@dataclass(frozen=True)
class AebSettings:
    reaction_s: float = 0.55
    max_decel_mps2: float = 5.0
    jerk_mps3: float = 15.0
    trigger_ttc_s: float = 1.5
    enabled: bool = True

    def __post_init__(self) -> None:
        if type(self.enabled) is not bool:
            raise ValueError("AEB enabled must be boolean")
        for name in ("reaction_s", "max_decel_mps2", "jerk_mps3", "trigger_ttc_s"):
            value = getattr(self, name)
            strictly_positive = name != "reaction_s"
            if (type(value) not in (int, float) or not isfinite(value) or value < 0
                    or (strictly_positive and value == 0)):
                raise ValueError(f"AEB {name} must be finite and {'positive' if strictly_positive else 'nonnegative'}")


class ReferenceAeb:
    """Observe the released VUT's motion and latch a bounded braking request."""

    def __init__(self, settings: AebSettings, step_s: float) -> None:
        self.settings = settings
        self.step_s = step_s
        self.trigger_s = None
        self.first_on_path_s = None
        self.command_s = None
        self.response_s = None
        self.stopped_s = None
        self.last_speed = None
        self.deceleration = 0.0

    def update(self, time_s: float, ego: Box, target: Box, *, active: bool) -> dict:
        observation = longitudinal_measurement(ego, target)
        speed = ego.speed
        ttc = observation.ttc_s
        if ttc is not None and self.first_on_path_s is None:
            self.first_on_path_s = time_s
        if active and self.settings.enabled and self.trigger_s is None and ttc is not None:
            if 0.0 < ttc <= self.settings.trigger_ttc_s:
                self.trigger_s = time_s
        if self.command_s is not None:
            if self.response_s is None and self.last_speed - speed > 1e-6:
                self.response_s = time_s
            if self.stopped_s is None and speed <= 1e-4:
                self.stopped_s = time_s
        command = None
        if (active and self.trigger_s is not None and speed > 0
                and time_s + 1e-6 >= self.trigger_s + self.settings.reaction_s):
            if self.command_s is None:
                self.command_s = time_s
            self.deceleration = min(self.settings.max_decel_mps2,
                                    self.deceleration + self.settings.jerk_mps3 * self.step_s)
            command = max(0.0, speed - self.deceleration * self.step_s)
        self.last_speed = speed
        return {
            "time_s": time_s, "gap_m": observation.gap_m, "ttc_s": ttc, "ttc_quality": observation.ttc_quality,
            "vut_speed_mps": speed, "gvt_speed_mps": target.speed, "command_speed_mps": command,
            "command_decel_mps2": self.deceleration if command is not None else None,
        }

    def events(self) -> dict:
        return {
            "first_on_path_s": self.first_on_path_s, "trigger_s": self.trigger_s,
            "first_brake_command_s": self.command_s, "observed_deceleration_s": self.response_s,
            "stopped_s": self.stopped_s,
        }
