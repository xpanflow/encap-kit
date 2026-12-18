# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Shared installed resources and OpenSCENARIO construction helpers."""

from importlib.resources import files
import xml.etree.ElementTree as ET

from .crossing import I71


ESMINI_LOCK = "third_party/esmini.lock.json"


def read_resource(path: str) -> bytes:
    try:
        return files("encap_kit").joinpath("resources", *path.split("/")).read_bytes()
    except FileNotFoundError as exc:
        raise FileNotFoundError(f"{I71}: missing installed scenario resource {path}") from exc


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
