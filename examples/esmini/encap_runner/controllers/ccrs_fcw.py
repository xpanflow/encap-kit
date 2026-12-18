# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""A clocked FCW sidecar and CA 102 timing for the simulation brake robot."""

from hashlib import sha256
from math import isfinite
from pathlib import Path

from encap_kit.contracts import COPYRIGHT, FcwObservation, dumps_json, loads_json


MODEL = "ccrs-fcw-brake-robot-1"
EVENT_FILE = "fcw-events.json"
CONTROL_FILE = "fcw-control.jsonl"
SOURCE = "engineering_scripted_audible_fcw_v1"
MODE = "FCW+brake_robot"
NANO = 1_000_000_000
DEFAULT_ALERTS_NS = (2 * NANO,)
PROFILE = {
    "id": "ca102-kinematic-default-v1",
    "source": "CA 102 §1.3.3 and Frontal v1.2 §4.3.3",
    "actuator": "kinematic speed proxy with zero longitudinal acceleration while coasting",
    "accelerator_release_offset_ns": NANO,
    "brake_start_offset_ns": 1_200_000_000,
    "ramp_ns": 200_000_000,
    "deceleration_mps2": 4.0,
    "calibration": "simulated default without a vehicle-specific pedal or force characterization",
}


class FcwSignalError(ValueError):
    """An absent, incomplete or incorrectly bound warning signal."""


def is_fcw(case: dict) -> bool:
    return case.get("family_id") == "frontal.CCRs" and case["parameters"].get("nominal_test_function") == "FCW"


def alert_nanoseconds(timestamps: list[float]) -> tuple[int, ...]:
    ticks = [value * NANO for value in timestamps]
    if any(not isfinite(value) or value < 0 for value in ticks):
        raise ValueError("FCW alert times must be finite, nonnegative seconds")
    return tuple(round(value) for value in ticks)


def _check_alerts(timestamps, end_ns: int) -> tuple[int, ...]:
    if not isinstance(timestamps, (list, tuple)) or any(
        type(t) is not int or not 0 <= t <= end_ns for t in timestamps
    ):
        raise FcwSignalError("FCW alert times must be integer nanoseconds within the run")
    if any(earlier >= later for earlier, later in zip(timestamps, timestamps[1:])):
        raise FcwSignalError("FCW alerts must use strictly increasing timestamps")
    return tuple(timestamps)


def sidecar(manifest: dict, timestamps) -> bytes:
    end_ns = round(manifest["duration_s"] * NANO)
    return dumps_json({
        "_copyright": COPYRIGHT,
        "schema": "encap.fcw-signal.v1",
        "testbench_id": manifest["testbench_id"],
        "job_id": manifest["job_id"],
        "case_id": manifest["case_id"],
        "role": "VUT",
        "entity": manifest["role_entities"]["VUT"],
        "clock": "simulation_elapsed_ns",
        "signal": "audible_fcw",
        "source": SOURCE,
        "mode": MODE,
        "status": "complete",
        "start_ns": 0,
        "end_ns": end_ns,
        "audible_alerts_ns": list(_check_alerts(timestamps, end_ns)),
    }).encode()


def read_alerts(directory: Path, manifest: dict) -> tuple[int, ...]:
    """Read only the independent channel and require coverage of the full result window."""
    try:
        raw = (directory / EVENT_FILE).read_bytes()
        signal = loads_json(raw.decode())
    except (OSError, ValueError) as exc:
        raise FcwSignalError(f"Missing or invalid FCW channel {EVENT_FILE}: {exc}") from exc
    expected = loads_json(sidecar(manifest, ()).decode())
    for field in ("schema", "testbench_id", "job_id", "case_id", "role", "entity", "clock", "signal", "source", "mode"):
        if signal.get(field) != expected[field]:
            raise FcwSignalError(f"FCW channel has incorrect {field}")
    if (signal.get("status") != "complete" or type(signal.get("start_ns")) is not int
            or type(signal.get("end_ns")) is not int
            or signal["start_ns"] != 0 or signal["end_ns"] != expected["end_ns"]):
        raise FcwSignalError("FCW channel does not record the full simulation window")
    alerts = _check_alerts(signal.get("audible_alerts_ns"), expected["end_ns"])
    if sha256(raw).hexdigest() != manifest.get("fcw_event_sha256"):
        raise FcwSignalError("FCW sidecar SHA-256 differs from the frozen input")
    return alerts


def observation(alerts: tuple[int, ...]) -> FcwObservation:
    return FcwObservation(
        source=SOURCE, mode=MODE, status="observed_alert" if alerts else "observed_no_alert",
        first_alert_s=alerts[0] / NANO if alerts else None, ttc_s=None,
        ttc_quality="unavailable" if alerts else "no_alert",
    )


class BrakeRobot:
    """Use the first audible event to schedule coasting and ramped deceleration."""

    def __init__(self, alerts: tuple[int, ...], step_s: float) -> None:
        self.alerts = alerts
        self.step_ns = round(step_s * NANO)
        self.release_ns = alerts[0] + PROFILE["accelerator_release_offset_ns"] if alerts else None
        self.brake_ns = alerts[0] + PROFILE["brake_start_offset_ns"] if alerts else None
        self.release_sample = None
        self.brake_sample = None
        self.response_sample = None
        self.previous_speed = None

    def update(self, time_ns: int, speed: float, *, active: bool) -> dict:
        command = deceleration = None
        if self.brake_sample is not None and self.response_sample is None and speed < self.previous_speed - 1e-6:
            self.response_sample = time_ns
        if active and self.release_ns is not None and time_ns >= self.release_ns and self.release_sample is None:
            self.release_sample = time_ns
        if active and self.brake_ns is not None and time_ns >= self.brake_ns and speed > 0:
            if self.brake_sample is None:
                self.brake_sample = time_ns
            ramp = (time_ns - self.brake_sample + self.step_ns) / PROFILE["ramp_ns"]
            deceleration = PROFILE["deceleration_mps2"] * min(1.0, ramp)
            command = max(0.0, speed - deceleration * self.step_ns / NANO)
        self.previous_speed = speed
        return {
            "time_s": time_ns / NANO,
            "vut_speed_mps": speed,
            "accelerator_released": self.release_sample is not None,
            "command_speed_mps": command,
            "command_decel_mps2": deceleration,
        }

    def events(self) -> dict:
        def seconds(value):
            return value / NANO if value is not None else None

        return {
            "first_alert_s": seconds(self.alerts[0] if self.alerts else None),
            "accelerator_release_command_s": seconds(self.release_sample),
            "first_brake_command_s": seconds(self.brake_sample),
            "observed_deceleration_s": seconds(self.response_sample),
        }
