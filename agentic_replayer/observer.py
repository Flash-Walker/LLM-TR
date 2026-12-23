from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any
from xml.etree import ElementTree as ET

from .errors import ReplayError, TraceValidationError
from .trace_schema import TraceEvent


class ActionApplyError(ReplayError):
    code = "ACTION_NOT_APPLICABLE"


@dataclass
class UiNode:
    candidate_id: str
    resource_id: str | None
    content_desc: str | None
    text: str | None
    class_name: str | None
    bounds: str | None
    clickable: bool = False
    editable: bool = False
    visible: bool = True
    enabled: bool = True
    effects: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, raw: Any) -> "UiNode":
        if not isinstance(raw, dict):
            raise TraceValidationError("synthetic UI node must be an object")
        expected = {
            "candidate_id", "resource_id", "content_desc", "text", "class_name", "bounds",
            "clickable", "editable", "visible", "enabled", "effects",
        }
        if set(raw) != expected:
            raise TraceValidationError(f"synthetic UI node fields mismatch: {sorted(raw)}")
        if not isinstance(raw["candidate_id"], str) or not raw["candidate_id"]:
            raise TraceValidationError("synthetic node candidate_id must be non-empty")
        for name in ("resource_id", "content_desc", "text", "class_name", "bounds"):
            if raw[name] is not None and not isinstance(raw[name], str):
                raise TraceValidationError(f"synthetic node {name} must be null or string")
        for name in ("clickable", "editable", "visible", "enabled"):
            if not isinstance(raw[name], bool):
                raise TraceValidationError(f"synthetic node {name} must be boolean")
        if not isinstance(raw["effects"], dict):
            raise TraceValidationError("synthetic node effects must be an object")
        return cls(**deepcopy(raw))

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "resource_id": self.resource_id,
            "content_desc": self.content_desc,
            "text": self.text,
            "class_name": self.class_name,
            "bounds": self.bounds,
            "clickable": self.clickable,
            "editable": self.editable,
            "visible": self.visible,
            "enabled": self.enabled,
            "effects": deepcopy(self.effects),
        }


@dataclass(frozen=True)
class Observation:
    activity: str
    nodes: tuple[UiNode, ...]
    objects_present: tuple[str, ...]
    observation_index: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "activity": self.activity,
            "nodes": [node.to_dict() for node in self.nodes],
            "objects_present": list(self.objects_present),
            "observation_index": self.observation_index,
        }


class SyntheticUI:
    """A deterministic fixture, never a device or network adapter."""

    def __init__(self, fixture: dict[str, Any]):
        if not isinstance(fixture, dict) or fixture.get("schema_version") != "ar-synthetic-ui-1":
            raise TraceValidationError("fixture schema_version must be ar-synthetic-ui-1")
        if set(fixture) != {"schema_version", "initial_activity", "nodes", "objects_present", "preconditions"}:
            raise TraceValidationError("synthetic fixture fields mismatch")
        if not isinstance(fixture["initial_activity"], str) or not fixture["initial_activity"]:
            raise TraceValidationError("fixture initial_activity must be non-empty")
        if not isinstance(fixture["nodes"], list) or not fixture["nodes"]:
            raise TraceValidationError("fixture must contain nodes")
        self.activity = fixture["initial_activity"]
        self.nodes = [UiNode.from_dict(node) for node in fixture["nodes"]]
        ids = [node.candidate_id for node in self.nodes]
        if len(ids) != len(set(ids)):
            raise TraceValidationError("synthetic candidate_id values must be unique")
        objects_present = fixture["objects_present"]
        if not isinstance(objects_present, list) or not all(isinstance(item, str) and item for item in objects_present):
            raise TraceValidationError("fixture objects_present must be a list of non-empty strings")
        self.objects_present = set(objects_present)
        if not isinstance(fixture["preconditions"], dict):
            raise TraceValidationError("fixture preconditions must be an object")
        self.preconditions = deepcopy(fixture["preconditions"])
        self._observation_index = 0
        self.action_event_ids: list[str] = []

    def observe(self) -> Observation:
        self._observation_index += 1
        return Observation(
            activity=self.activity,
            nodes=tuple(deepcopy(self.nodes)),
            objects_present=tuple(sorted(self.objects_present)),
            observation_index=self._observation_index,
        )

    def requirements_for(self, event_id: str) -> dict[str, Any]:
        requirements = self.preconditions.get(event_id, {})
        if not isinstance(requirements, dict) or set(requirements) - {"objects_present"}:
            raise TraceValidationError(f"invalid synthetic preconditions for {event_id}")
        required = requirements.get("objects_present", [])
        if not isinstance(required, list) or not all(isinstance(item, str) and item for item in required):
            raise TraceValidationError(f"invalid objects_present precondition for {event_id}")
        return deepcopy(requirements)

    def apply(self, event: TraceEvent, target: UiNode) -> None:
        node = next((item for item in self.nodes if item.candidate_id == target.candidate_id), None)
        if node is None or not node.visible or not node.enabled:
            raise ActionApplyError("target is no longer visible and enabled", code="TARGET_NOT_EXECUTABLE")
        if event.action == "click":
            if not node.clickable:
                raise ActionApplyError("target is not clickable", code="TARGET_NOT_CLICKABLE")
            self._apply_effects(node.effects)
        elif event.action == "setText":
            if not node.editable:
                raise ActionApplyError("target is not editable", code="TARGET_NOT_EDITABLE")
            node.text = event.payload["text"]
            if node.text != event.payload["text"]:
                raise ActionApplyError("setText effect could not be confirmed", code="EFFECT_UNCONFIRMED")
        else:
            raise ActionApplyError(f"unsupported action {event.action!r}", code="UNSUPPORTED_ACTION")
        self.action_event_ids.append(event.event_id)

    def _apply_effects(self, effects: dict[str, Any]) -> None:
        if set(effects) - {"add_objects", "remove_objects", "set_activity"}:
            raise ActionApplyError("fixture contains unsupported effects", code="INVALID_FIXTURE_EFFECT")
        for name in ("add_objects", "remove_objects"):
            value = effects.get(name, [])
            if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
                raise ActionApplyError(f"fixture {name} must be a string list", code="INVALID_FIXTURE_EFFECT")
        self.objects_present.update(effects.get("add_objects", []))
        self.objects_present.difference_update(effects.get("remove_objects", []))
        activity = effects.get("set_activity")
        if activity is not None:
            if not isinstance(activity, str) or not activity:
                raise ActionApplyError("fixture set_activity must be non-empty", code="INVALID_FIXTURE_EFFECT")
            self.activity = activity


def observation_xml_bytes(observation: Observation) -> bytes:
    root = ET.Element(
        "synthetic-ui",
        {
            "activity": observation.activity,
            "observation-index": str(observation.observation_index),
        },
    )
    objects = ET.SubElement(root, "objects")
    for name in observation.objects_present:
        ET.SubElement(objects, "object", {"name": name})
    nodes = ET.SubElement(root, "nodes")
    for node in observation.nodes:
        attributes = {
            key.replace("_", "-"): "" if value is None else str(value).lower() if isinstance(value, bool) else str(value)
            for key, value in node.to_dict().items()
            if key != "effects"
        }
        ET.SubElement(nodes, "node", attributes)
    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)
