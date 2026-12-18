# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Reference longitudinal braking probe for turn-path handover."""


class BrakeProbe:
    """Verify that the native path follows VUT speed after longitudinal handover."""

    def __init__(self, manifest: dict) -> None:
        self.enabled = manifest["controller"]["longitudinal"]
        self.start_s = manifest["controller"]["probe_not_before_s"]
        self.deceleration = manifest["controller"]["brake_deceleration_mps2"]
        self.trigger_s = None

    def command(self, time_s: float, ego_speed: float, gap_x: float, target_vx: float,
                step_s: float, *, active: bool) -> float | None:
        if not active or not self.enabled or time_s + 1e-6 < self.start_s:
            return None
        if self.trigger_s is None:
            if not 0 < gap_x < 40 or target_vx >= 0:
                return None
            self.trigger_s = time_s
        return max(0.0, ego_speed - self.deceleration * step_s)
