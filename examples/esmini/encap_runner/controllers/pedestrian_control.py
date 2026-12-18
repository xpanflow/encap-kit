# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Adapt bound pedestrian GT to gated reference AEB and log every delivered state."""

from collections import Counter
from dataclasses import asdict
from math import isfinite

from encap_kit.scenarios.pedestrian import PEDESTRIAN_MODEL
from encap_kit.metrics.visibility import SensorConfig

from .crossing_control import AebController, Settings, _bases, _box, observe_bodies


class OccluderTracker:
    """Keep previously reported stationary poses and require moving blockers each tick."""

    def __init__(self) -> None:
        self.stationary = {}

    def boxes(self, gt, roles: dict, moving: dict) -> dict:
        blockers = {}
        for name, identity in roles.items():
            if name in ("VUT", "EPT"):
                continue
            stationary = [o for o in gt.stationary_object if o.HasField("id") and o.id.value == identity]
            current = moving[name]
            moving_matches = sum(o.HasField("id") and o.id.value == identity for o in gt.moving_object)
            if stationary:
                # An ambiguous or malformed explicit update must not revive a cached pose.
                self.stationary[name] = _box(stationary[0].base) if len(stationary) == 1 and not moving_matches else None
            if moving_matches:
                self.stationary.pop(name, None)
                blockers[name] = _box(current) if not stationary else None
            else:
                blockers[name] = self.stationary.get(name)
        return blockers


class PedestrianCapture:
    def __init__(self, manifest: dict, step_s: float) -> None:
        policy = manifest["controller"]
        delay, enabled = policy["detection_delay_s"], policy["braking_enabled"]
        if not isfinite(delay) or delay < 0 or type(enabled) is not bool:
            raise ValueError("Invalid pedestrian detector latency or braking declaration")
        self.step_s = step_s
        self.delay_s = delay
        self.sensor = SensorConfig(**policy["sensor"])
        self.controller = AebController(Settings(**policy["settings"]), enabled, step_s)
        self.visible_since = self.previous_speed = None
        self.first_times = dict.fromkeys((
            "first_geometric_visibility_s", "first_detection_s", "first_observation_s",
            "first_brake_response_s", "first_stopped_s",
        ))
        self.states = Counter()
        self.faults = Counter()
        self.occluders = OccluderTracker()

    def update(self, seq: int, gt, roles: dict, *, active: bool) -> dict:
        time_s = gt.timestamp.seconds + gt.timestamp.nanos * 1e-9
        if (not gt.HasField("timestamp") or not 0 <= gt.timestamp.nanos < 1_000_000_000
                or abs(time_s - seq * self.step_s) > 1e-6):
            raise ValueError(f"Pedestrian observation clock mismatch at frame {seq}")
        bodies = _bases(gt, roles)
        blockers = self.occluders.boxes(gt, roles, bodies)
        ego, _, sight, candidate, observation = observe_bodies(bodies["VUT"], bodies["EPT"], blockers,
                                                               self.sensor, "gated")
        detected = False
        if candidate:
            if self.visible_since is None:
                self.visible_since = time_s
            detected = time_s + 1e-6 >= self.visible_since + self.delay_s
        else:
            self.visible_since = None
        if not detected:
            observation = None
        speed = None if ego is None else ego.speed
        quality = sight.quality_issue
        if quality is None and ego is None:
            quality = "missing_ego_kinematics"
        self.states[sight.state] += 1
        if quality:
            self.faults[quality] += 1
        responded = (self.controller.first_command_s is not None and speed is not None
                     and self.previous_speed is not None and speed < self.previous_speed - 1e-6)
        ttc, command = self.controller.tick(time_s, ego, observation, active=active)
        for field, condition in (
            ("first_geometric_visibility_s", sight.visible_samples > 0),
            ("first_detection_s", detected), ("first_observation_s", observation is not None),
            ("first_brake_response_s", responded),
            ("first_stopped_s", self.first_times["first_brake_response_s"] is not None
             and speed is not None and speed < 1e-3),
        ):
            if condition and self.first_times[field] is None:
                self.first_times[field] = time_s
        self.previous_speed = speed
        return {"frame": seq, "time_s": time_s, **asdict(sight), "quality_issue": quality,
                "detection_candidate": candidate, "detected": detected,
                "observation": asdict(observation) if observation is not None else None,
                "ego_speed_mps": speed, "predicted_ttc_s": ttc, "trigger_s": self.controller.trigger_s,
                "command_speed_mps": command}

    def events(self) -> dict:
        status = "unavailable" if self.faults else "observed" if self.first_times["first_observation_s"] is not None else "no_detection"
        return {
            "source": PEDESTRIAN_MODEL, "status": status, **self.first_times,
            "trigger_s": self.controller.trigger_s, "first_brake_command_s": self.controller.first_command_s,
            "visibility_counts": dict(self.states), "quality_issues": dict(self.faults),
        }
