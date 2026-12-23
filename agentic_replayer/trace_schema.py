from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from .errors import RequestValidationError, TraceValidationError

EVENT_SCHEMA = "ar-event-1"
REQUEST_SCHEMA = "ar-request-1"
BOUNDARIES = {"action", "pbt_start", "pbt_pass", "pbt_fail"}

EVENT_FIELDS = {
    "schema_version",
    "event_id",
    "source_line_1based",
    "source_idx_0based",
    "monkey_steps_count",
    "pbt_id",
    "boundary",
    "action",
    "payload",
    "locator_hints",
    "evidence_refs",
}
LOCATOR_FIELDS = {"resource_id", "content_desc", "text", "class_name", "bounds"}
EVIDENCE_FIELDS = {"pre_xml", "post_xml", "screenshot"}
REQUEST_FIELDS = {
    "schema_version",
    "run_id",
    "candidate_trace_path",
    "candidate_trace_sha256",
    "source_lineage",
    "app",
    "reset_policy",
    "agent_policy",
    "oracle_policy",
    "replayer_version",
    "device_profile",
}


def _exact_fields(value: Any, expected: set[str], where: str, error_type: type[Exception]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise error_type(f"{where} must be an object")
    missing = sorted(expected - value.keys())
    extra = sorted(value.keys() - expected)
    if missing or extra:
        raise error_type(f"{where} fields mismatch; missing={missing}, extra={extra}")
    return value


def _text(value: Any, where: str, *, allow_none: bool = False) -> str | None:
    if value is None and allow_none:
        return None
    if not isinstance(value, str) or not value:
        raise TraceValidationError(f"{where} must be a non-empty string")
    return value


def _integer(value: Any, where: str, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise TraceValidationError(f"{where} must be an integer >= {minimum}")
    return value


@dataclass(frozen=True)
class TraceEvent:
    event_id: str
    source_line_1based: int
    source_idx_0based: int
    monkey_steps_count: int
    pbt_id: str | None
    boundary: str
    action: str | None
    payload: dict[str, Any]
    locator_hints: dict[str, Any]
    evidence_refs: dict[str, Any]

    @classmethod
    def from_dict(cls, raw: Any) -> "TraceEvent":
        data = _exact_fields(raw, EVENT_FIELDS, "TraceEvent", TraceValidationError)
        if data["schema_version"] != EVENT_SCHEMA:
            raise TraceValidationError("TraceEvent.schema_version must be ar-event-1")
        event_id = _text(data["event_id"], "event_id")
        source_line = _integer(data["source_line_1based"], "source_line_1based", 1)
        source_idx = _integer(data["source_idx_0based"], "source_idx_0based", 0)
        monkey_steps = _integer(data["monkey_steps_count"], "monkey_steps_count", 0)
        pbt_id = data["pbt_id"]
        if pbt_id is not None and (not isinstance(pbt_id, str) or not pbt_id):
            raise TraceValidationError("pbt_id must be null or a non-empty string")
        boundary = data["boundary"]
        if boundary not in BOUNDARIES:
            raise TraceValidationError(f"unsupported boundary: {boundary!r}")
        action = data["action"]
        payload = data["payload"]
        if not isinstance(payload, dict):
            raise TraceValidationError("payload must be an object")
        if boundary == "action":
            action = _text(action, "action")
        elif action is not None or payload:
            raise TraceValidationError("PBT boundary markers must have action=null and payload={}")

        hints = _exact_fields(data["locator_hints"], LOCATOR_FIELDS, "locator_hints", TraceValidationError)
        for name in LOCATOR_FIELDS:
            value = hints[name]
            if value is not None and not isinstance(value, str):
                raise TraceValidationError(f"locator_hints.{name} must be null or a string")
        refs = _exact_fields(data["evidence_refs"], EVIDENCE_FIELDS, "evidence_refs", TraceValidationError)
        for name in EVIDENCE_FIELDS:
            value = refs[name]
            if value is not None and not isinstance(value, str):
                raise TraceValidationError(f"evidence_refs.{name} must be null or a string")

        return cls(
            event_id=event_id,
            source_line_1based=source_line,
            source_idx_0based=source_idx,
            monkey_steps_count=monkey_steps,
            pbt_id=pbt_id,
            boundary=boundary,
            action=action,
            payload=deepcopy(payload),
            locator_hints=deepcopy(hints),
            evidence_refs=deepcopy(refs),
        )

    @property
    def is_action(self) -> bool:
        return self.boundary == "action"

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": EVENT_SCHEMA,
            "event_id": self.event_id,
            "source_line_1based": self.source_line_1based,
            "source_idx_0based": self.source_idx_0based,
            "monkey_steps_count": self.monkey_steps_count,
            "pbt_id": self.pbt_id,
            "boundary": self.boundary,
            "action": self.action,
            "payload": deepcopy(self.payload),
            "locator_hints": deepcopy(self.locator_hints),
            "evidence_refs": deepcopy(self.evidence_refs),
        }


@dataclass(frozen=True)
class ReplayRequest:
    run_id: str
    candidate_trace_path: str
    candidate_trace_sha256: str
    source_lineage: dict[str, Any]
    app: dict[str, Any]
    reset_policy: str
    agent_policy: str
    oracle_policy: str
    replayer_version: str
    device_profile: str

    @classmethod
    def from_dict(cls, raw: Any) -> "ReplayRequest":
        data = _exact_fields(raw, REQUEST_FIELDS, "ReplayRequest", RequestValidationError)
        if data["schema_version"] != REQUEST_SCHEMA:
            raise RequestValidationError("ReplayRequest.schema_version must be ar-request-1")
        for name in (
            "run_id",
            "candidate_trace_path",
            "candidate_trace_sha256",
            "reset_policy",
            "agent_policy",
            "oracle_policy",
            "replayer_version",
            "device_profile",
        ):
            value = data[name]
            if not isinstance(value, str) or not value:
                raise RequestValidationError(f"{name} must be a non-empty string")
        digest = data["candidate_trace_sha256"]
        if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise RequestValidationError("candidate_trace_sha256 must be lowercase sha256 hex")
        if not isinstance(data["source_lineage"], dict):
            raise RequestValidationError("source_lineage must be an object")
        app = data["app"]
        if not isinstance(app, dict) or set(app) != {"package", "version_code"}:
            raise RequestValidationError("app must contain only package and version_code")
        if not isinstance(app["package"], str) or not app["package"]:
            raise RequestValidationError("app.package must be a non-empty string")
        if not isinstance(app["version_code"], str) or not app["version_code"]:
            raise RequestValidationError("app.version_code must be a non-empty string")
        if data["agent_policy"] not in {"disabled", "locator-only-max-1"}:
            raise RequestValidationError("agent_policy must be disabled or locator-only-max-1")
        return cls(
            run_id=data["run_id"],
            candidate_trace_path=data["candidate_trace_path"],
            candidate_trace_sha256=digest,
            source_lineage=deepcopy(data["source_lineage"]),
            app=deepcopy(app),
            reset_policy=data["reset_policy"],
            agent_policy=data["agent_policy"],
            oracle_policy=data["oracle_policy"],
            replayer_version=data["replayer_version"],
            device_profile=data["device_profile"],
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": REQUEST_SCHEMA,
            "run_id": self.run_id,
            "candidate_trace_path": self.candidate_trace_path,
            "candidate_trace_sha256": self.candidate_trace_sha256,
            "source_lineage": deepcopy(self.source_lineage),
            "app": deepcopy(self.app),
            "reset_policy": self.reset_policy,
            "agent_policy": self.agent_policy,
            "oracle_policy": self.oracle_policy,
            "replayer_version": self.replayer_version,
            "device_profile": self.device_profile,
        }
