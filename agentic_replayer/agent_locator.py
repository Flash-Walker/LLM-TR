from __future__ import annotations

from copy import deepcopy
from typing import Any, Protocol

from .errors import AgentPermissionError
from .observer import UiNode
from .trace_schema import TraceEvent

AGENT_CONTEXT_SCHEMA = "ar-agent-context-1"
DECISION_FIELDS = {
    "event_id",
    "decision",
    "target_candidate_id",
    "evidence",
    "alternatives_count",
    "confidence",
    "unresolved_reason",
}


class AgentLocator(Protocol):
    def locate(self, context: dict[str, Any]) -> dict[str, Any]:
        """Return one current-page candidate or an unresolved decision."""


class DisabledAgentLocator:
    def locate(self, context: dict[str, Any]) -> dict[str, Any]:
        raise AgentPermissionError("Agent locator is disabled", code="AGENT_DISABLED")


def build_agent_context(event: TraceEvent, candidates: tuple[UiNode, ...]) -> dict[str, Any]:
    """Expose only the current event and current-page candidates."""
    return {
        "schema_version": AGENT_CONTEXT_SCHEMA,
        "event": {
            "event_id": event.event_id,
            "action": event.action,
            "payload": deepcopy(event.payload),
            "locator_hints": deepcopy(event.locator_hints),
        },
        "candidates": [node.to_dict() for node in candidates],
        "permissions": {
            "selection_only": True,
            "max_targets": 1,
            "extra_actions": False,
            "payload_changes": False,
        },
    }


def validate_agent_decision(
    raw: Any,
    event: TraceEvent,
    allowed_candidate_ids: set[str],
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise AgentPermissionError("Agent output must be an object", code="AGENT_OUTPUT_INVALID")
    extra = sorted(set(raw) - DECISION_FIELDS)
    missing = sorted(DECISION_FIELDS - set(raw))
    if extra:
        raise AgentPermissionError(
            f"Agent output contains forbidden fields: {extra}",
            code="AGENT_OUTPUT_FORBIDDEN_FIELD",
        )
    if missing:
        raise AgentPermissionError(f"Agent output missing fields: {missing}", code="AGENT_OUTPUT_INVALID")
    if raw["event_id"] != event.event_id:
        raise AgentPermissionError("Agent output event_id does not match current event", code="AGENT_EVENT_MISMATCH")
    decision = raw["decision"]
    if decision not in {"unique", "unresolved"}:
        raise AgentPermissionError("Agent decision must be unique or unresolved", code="AGENT_DECISION_INVALID")
    if not isinstance(raw["evidence"], list) or not all(isinstance(item, str) for item in raw["evidence"]):
        raise AgentPermissionError("Agent evidence must be a string list", code="AGENT_OUTPUT_INVALID")
    alternatives = raw["alternatives_count"]
    if isinstance(alternatives, bool) or not isinstance(alternatives, int) or alternatives < 0:
        raise AgentPermissionError("alternatives_count must be a non-negative integer", code="AGENT_OUTPUT_INVALID")
    confidence = raw["confidence"]
    if confidence is not None and (isinstance(confidence, bool) or not isinstance(confidence, (int, float))):
        raise AgentPermissionError("confidence must be null or numeric", code="AGENT_OUTPUT_INVALID")

    target = raw["target_candidate_id"]
    reason = raw["unresolved_reason"]
    if decision == "unique":
        if not isinstance(target, str) or not target:
            raise AgentPermissionError(
                "A unique decision requires exactly one target_candidate_id",
                code="AGENT_TARGET_NOT_UNIQUE",
            )
        if target not in allowed_candidate_ids:
            raise AgentPermissionError("Agent selected a non-candidate target", code="AGENT_TARGET_NOT_CANDIDATE")
        if not raw["evidence"]:
            raise AgentPermissionError(
                "A unique decision requires uniqueness evidence; confidence is insufficient",
                code="AGENT_UNIQUENESS_EVIDENCE_MISSING",
            )
        if reason is not None:
            raise AgentPermissionError("A unique decision must have unresolved_reason=null", code="AGENT_OUTPUT_INVALID")
    else:
        if target is not None:
            raise AgentPermissionError("An unresolved decision cannot select a target", code="AGENT_OUTPUT_INVALID")
        if not isinstance(reason, str) or not reason:
            raise AgentPermissionError("An unresolved decision requires a reason", code="AGENT_OUTPUT_INVALID")

    return {
        "event_id": event.event_id,
        "decision": decision,
        "target_candidate_id": target,
        "evidence": list(raw["evidence"]),
        "alternatives_count": alternatives,
        "confidence": confidence,
        "unresolved_reason": reason,
    }
