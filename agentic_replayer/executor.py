from __future__ import annotations

import time
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from .agent_locator import (
    AgentLocator,
    DisabledAgentLocator,
    build_agent_context,
    validate_agent_decision,
)
from .errors import AgentPermissionError
from .ledger import EvidenceLedger
from .locator import DeterministicLocator, LocationResult
from .observer import ActionApplyError, SyntheticUI, UiNode
from .precondition import missing_preconditions
from .trace_schema import TraceEvent


@dataclass
class ExecutionOutcome:
    execution_status: str
    events: list[dict[str, Any]]
    unresolved_events: list[dict[str, Any]]
    precondition_missing_events: list[dict[str, Any]]
    agent_interventions: list[dict[str, Any]]
    skipped_events: list[dict[str, Any]]
    errors: list[dict[str, Any]]
    input_action_count: int
    actual_action_count: int
    unauthorized_extra_actions: int


class OfflineExecutor:
    """Fail-closed single-event state machine over a synthetic UI."""

    def __init__(
        self,
        ui: SyntheticUI,
        ledger: EvidenceLedger,
        agent_policy: str,
        agent_locator: AgentLocator | None = None,
    ):
        self.ui = ui
        self.ledger = ledger
        self.agent_policy = agent_policy
        self.agent_locator = agent_locator or DisabledAgentLocator()
        self.locator = DeterministicLocator()

    def execute(self, events: tuple[TraceEvent, ...]) -> ExecutionOutcome:
        records: list[dict[str, Any]] = []
        stopped_status: str | None = None
        stopped_event: str | None = None

        for index, event in enumerate(events, 1):
            if stopped_status is not None:
                records.append(self._skipped(event, f"STOPPED_AFTER_{stopped_status}", stopped_event))
                continue
            if not event.is_action:
                records.append(self._skipped(event, "PBT_BOUNDARY_ONLY", None))
                continue

            record, failure_status = self._execute_action(index, event)
            records.append(record)
            if failure_status is not None:
                stopped_status = failure_status
                stopped_event = event.event_id

        status = stopped_status or "COMPLETED"
        unresolved = [
            {"event_id": item["event_id"], "reason": item["unresolved_reason"]}
            for item in records if item["status"] == "EXECUTION_UNRESOLVED"
        ]
        missing = [
            {"event_id": item["event_id"], "reason": item["unresolved_reason"]}
            for item in records if item["status"] == "PRECONDITION_MISSING"
        ]
        interventions = [
            {"event_id": item["event_id"], **deepcopy(item["agent"])}
            for item in records if item.get("agent", {}).get("used")
        ]
        skipped = [
            {"event_id": item["event_id"], "reason": item["skip_reason"], "after_event_id": item["after_event_id"]}
            for item in records if item["status"] == "SKIPPED"
        ]
        errors = [
            {"event_id": item["event_id"], "reason": item["unresolved_reason"]}
            for item in records if item["status"] == "INFRA_ERROR"
        ]
        input_ids = [event.event_id for event in events if event.is_action]
        actual_ids = self.ui.action_event_ids
        unauthorized = self._audit_actions(input_ids, actual_ids)
        if unauthorized and status != "INFRA_ERROR":
            status = "INFRA_ERROR"
            errors.append({"code": "ACTION_AUDIT_VIOLATION", "unauthorized_actions": unauthorized})
        return ExecutionOutcome(
            execution_status=status,
            events=records,
            unresolved_events=unresolved,
            precondition_missing_events=missing,
            agent_interventions=interventions,
            skipped_events=skipped,
            errors=errors,
            input_action_count=len(input_ids),
            actual_action_count=len(actual_ids),
            unauthorized_extra_actions=len(unauthorized),
        )

    def _execute_action(self, index: int, event: TraceEvent) -> tuple[dict[str, Any], str | None]:
        started = time.perf_counter()
        pre = self.ui.observe()
        pre_path = self.ledger.write_event_observation(index, "pre", pre)
        location = self.locator.locate(event, pre.nodes)
        selected = location.selected
        failure_status: str | None = None
        failure_reason: dict[str, Any] | None = None
        agent_record: dict[str, Any] = {"used": False}

        record: dict[str, Any] = {
            "event_id": event.event_id,
            "input_event": event.to_dict(),
            "pre_xml": pre_path,
            "post_xml": None,
            "screenshot": None,
            "activity_before": pre.activity,
            "activity_after": None,
            "locator": location.to_dict(),
            "agent": agent_record,
            "actual_action": None,
            "status": None,
            "unresolved_reason": None,
            "skip_reason": None,
            "after_event_id": None,
        }

        if selected is None and self.agent_policy == "locator-only-max-1":
            candidates = self.locator.agent_candidates(location, pre.nodes)
            context = build_agent_context(event, candidates)
            agent_record = {
                "used": True,
                "attempts": 1,
                "input": context,
                "raw_output": None,
                "decision": None,
                "error": None,
                "evidence_path": None,
            }
            record["agent"] = agent_record
            try:
                raw_output = self.agent_locator.locate(deepcopy(context))
                agent_record["raw_output"] = deepcopy(raw_output)
                decision = validate_agent_decision(raw_output, event, {node.candidate_id for node in candidates})
                agent_record["decision"] = decision
                if decision["decision"] == "unique":
                    selected = next(node for node in candidates if node.candidate_id == decision["target_candidate_id"])
                    record["locator"] = {
                        "status": "unique",
                        "strategy": "agent-locator-max-1",
                        "candidate_ids": [node.candidate_id for node in candidates],
                        "selected_candidate_id": selected.candidate_id,
                        "evidence": list(location.evidence) + list(decision["evidence"]),
                    }
                else:
                    failure_status = "EXECUTION_UNRESOLVED"
                    failure_reason = {"code": "AGENT_UNRESOLVED", "message": decision["unresolved_reason"]}
            except AgentPermissionError as exc:
                failure_status = "EXECUTION_UNRESOLVED"
                failure_reason = {"code": exc.code, "message": str(exc)}
                agent_record["error"] = failure_reason
            except Exception as exc:  # An adapter failure is infrastructure, never an action result.
                failure_status = "INFRA_ERROR"
                failure_reason = {"code": "AGENT_LOCATOR_ERROR", "message": str(exc)}
                agent_record["error"] = failure_reason
            finally:
                if agent_record.get("used"):
                    agent_record["evidence_path"] = self.ledger.record_agent(index, agent_record)

        if selected is None and failure_status is None:
            failure_status = "EXECUTION_UNRESOLVED"
            failure_reason = {
                "code": "LOCATOR_NOT_UNIQUE" if location.status == "ambiguous" else "LOCATOR_NOT_FOUND",
                "location": location.to_dict(),
            }

        if failure_status is None and selected is not None:
            missing = missing_preconditions(self.ui, event)
            if missing is not None:
                failure_status = "PRECONDITION_MISSING"
                failure_reason = missing

        if failure_status is None and selected is not None:
            try:
                self.ui.apply(event, selected)
            except ActionApplyError as exc:
                failure_status = "EXECUTION_UNRESOLVED"
                failure_reason = {"code": exc.code, "message": str(exc)}
            else:
                record["actual_action"] = {
                    "event_id": event.event_id,
                    "action": event.action,
                    "payload": deepcopy(event.payload),
                    "target_candidate_id": selected.candidate_id,
                }

        post = self.ui.observe()
        record["post_xml"] = self.ledger.write_event_observation(index, "post", post)
        record["activity_after"] = post.activity
        record["status"] = failure_status or "EXECUTED"
        record["unresolved_reason"] = failure_reason
        record["duration_ms"] = round((time.perf_counter() - started) * 1000, 3)
        self.ledger.append_event(record)
        return record, failure_status

    def _skipped(self, event: TraceEvent, reason: str, after_event_id: str | None) -> dict[str, Any]:
        record = {
            "event_id": event.event_id,
            "input_event": event.to_dict(),
            "pre_xml": None,
            "post_xml": None,
            "screenshot": None,
            "activity_before": None,
            "activity_after": None,
            "locator": None,
            "agent": {"used": False},
            "actual_action": None,
            "status": "SKIPPED",
            "unresolved_reason": None,
            "skip_reason": reason,
            "after_event_id": after_event_id,
            "duration_ms": 0.0,
        }
        self.ledger.append_event(record)
        return record

    @staticmethod
    def _audit_actions(input_ids: list[str], actual_ids: list[str]) -> list[dict[str, Any]]:
        remaining = list(input_ids)
        unauthorized: list[dict[str, Any]] = []
        for index, event_id in enumerate(actual_ids):
            if event_id in remaining:
                remaining.remove(event_id)
            else:
                unauthorized.append({"actual_action_index": index, "event_id": event_id})
        return unauthorized
