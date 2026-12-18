# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Shared installed resources and OpenSCENARIO construction helpers."""

from importlib.metadata import version
from importlib.resources import files
import json
from pathlib import Path, PurePosixPath
import tomllib
import xml.etree.ElementTree as ET

from ..contracts import InputVersions, Versions


ESMINI_LOCK = "third_party/esmini.lock.json"


def _source_root() -> Path | None:
    src = Path(__file__).resolve().parents[2]
    root = src.parent
    if src.name == "src" and (root / "MANIFEST.in").is_file() and (root / "pyproject.toml").is_file():
        return root
    return None


def read_resource(path: str) -> bytes:
    relative = PurePosixPath(path)
    if relative.is_absolute() or not relative.parts or ".." in relative.parts:
        raise ValueError(f"Invalid scenario resource path {path!r}")
    try:
        return files("encap_kit").joinpath("resources", *relative.parts).read_bytes()
    except FileNotFoundError as exc:
        # In a source checkout, editable installs resolve this module under src/.
        root = _source_root()
        if root is not None:
            manifest = (root / "MANIFEST.in").read_text(encoding="utf-8").splitlines()
            if f"include {relative.as_posix()}" in manifest:
                return root.joinpath(*relative.parts).read_bytes()
        raise FileNotFoundError(f"missing installed scenario resource {path}") from exc


def installed_versions(inputs: InputVersions) -> Versions:
    from ..rating import RATING_DISTRIBUTION, RATING_VERSION

    root = _source_root()
    if root is None:
        kit = version("encap-kit")
    else:
        with (root / "pyproject.toml").open("rb") as project:
            kit = tomllib.load(project)["project"]["version"]
    return Versions(**inputs, kit=kit, rating_distribution=RATING_DISTRIBUTION, rating_version=RATING_VERSION)


def esmini_metadata() -> dict[str, str | int]:
    lock = json.loads(read_resource(ESMINI_LOCK))
    return {key: lock[key] for key in ("version", "build", "sha256", "executable_sha256", "library_sha256")}


def activate_controller(root: ET.Element, name: str, settings: dict) -> None:
    vut = root.find("./Entities/ScenarioObject[@name='VUT']")
    init = root.find("./Storyboard/Init/Actions/Private[@entityRef='VUT']")
    if vut is None or init is None:
        raise ValueError("Missing VUT entity or initialization actions")
    object_controller = ET.SubElement(vut, "ObjectController", name=name)
    controller = ET.SubElement(object_controller, "Controller", name=name)
    properties = ET.SubElement(controller, "Properties")
    for key, value in settings.items():
        encoded = str(value).lower() if isinstance(value, bool) else str(value)
        ET.SubElement(properties, "Property", name=key, value=encoded)
    action = ET.SubElement(ET.SubElement(init, "PrivateAction"), "ControllerAction")
    ET.SubElement(action, "ActivateControllerAction", objectControllerRef=name,
                  longitudinal="true", lateral="false")
    ET.indent(root, space="  ")


def init_actor(init: ET.Element, name: str, position: tuple, speed_mps: float) -> ET.Element:
    private = ET.SubElement(init, "Private", entityRef=name)
    x, y, yaw = position
    pose = ET.SubElement(ET.SubElement(private, "PrivateAction"), "TeleportAction")
    ET.SubElement(ET.SubElement(pose, "Position"), "WorldPosition",
                  x=str(x), y=str(y), z="0", h=str(yaw), p="0", r="0")
    acceleration = ET.SubElement(ET.SubElement(private, "PrivateAction"), "LongitudinalAction")
    speed = ET.SubElement(acceleration, "SpeedAction")
    ET.SubElement(speed, "SpeedActionDynamics", dynamicsShape="step", dynamicsDimension="time", value="0")
    ET.SubElement(ET.SubElement(speed, "SpeedActionTarget"), "AbsoluteTargetSpeed", value=str(speed_mps))
    return private


def time_trigger(parent: ET.Element, tag: str, name: str, time_s: float) -> None:
    group = ET.SubElement(ET.SubElement(parent, tag), "ConditionGroup")
    condition = ET.SubElement(group, "Condition", name=name, delay="0", conditionEdge="none")
    ET.SubElement(ET.SubElement(condition, "ByValueCondition"), "SimulationTimeCondition",
                  value=str(time_s), rule="greaterOrEqual")
