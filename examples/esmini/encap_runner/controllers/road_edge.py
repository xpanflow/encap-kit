# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Road Edge reference steering and simulated haptic warning."""

from math import asin, cos, pi

from encap_kit.scenarios.road_settings import RoadSettings


HAPTIC_SOURCE = "reference_simulated_steering_wheel_vibration"
HAPTIC_THRESHOLD_NM = 1.0
HAPTIC_DURATION_S = .4


class RoadReference:
    """Apply a released controller using only lateral clearance, heading and speed."""

    def __init__(self, settings: RoadSettings, inner_normal: int, step_s: float) -> None:
        self.settings = settings
        self.inner_normal = inner_normal
        self.step_s = step_s
        self.warning_request_s = None
        self.warning_output_s = None
        self.elk_request_s = None
        self.steer_rad = 0.0

    def update(self, now: float, dtle: float, heading: float, speed_mps: float, *, released: bool) -> dict:
        cfg = self.settings
        if released and cfg.mode != "off":
            if self.warning_request_s is None and dtle <= cfg.warning_dtle_m:
                self.warning_request_s = now
            if (self.warning_request_s is not None and self.warning_output_s is None and
                    now + 1e-8 >= self.warning_request_s + cfg.warning_latency_s):
                self.warning_output_s = now
            if cfg.mode == "elk" and self.elk_request_s is None and dtle <= cfg.elk_dtle_m:
                self.elk_request_s = now
            if self.elk_request_s is not None and now + 1e-8 >= self.elk_request_s + cfg.elk_latency_s:
                if speed_mps <= .16:
                    raise ValueError("Road Edge steering requires a valid longitudinal speed observation")
                inward = self.inner_normal * asin(.16 / speed_mps)
                target = max(-cfg.max_steer_rad, min(cfg.max_steer_rad, .65 * (inward - heading)))
                ramp = cfg.steer_rate_rad_s * self.step_s
                self.steer_rad += max(-ramp, min(ramp, target - self.steer_rad))
        phase = now - self.warning_output_s if self.warning_output_s is not None else -1.0
        # Sample the simulated steering-wheel actuator independently of the request flag.
        torque = 2 * cos(2 * pi * 20 * phase) if 0 <= phase < HAPTIC_DURATION_S - 1e-8 else 0.0
        return {"warning_requested_s": self.warning_request_s, "elk_requested_s": self.elk_request_s,
                "haptic_steering_wheel_torque_nm": torque, "steering_request_rad": self.steer_rad if released else None}
