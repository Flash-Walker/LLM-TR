# -*- coding: utf-8 -*-
"""Pure/offline-testable gates for the formal device replay entry.

Contains:
* clean-reset + IME pre-replay gate evaluation;
* minimal NOT_EVALUABLE Oracle raw record for pre-replay fail-closed outcomes;
* post-replay Oracle selection: independent Oracle on actual replay_after XML,
  action-target mismatch -> EXECUTION_UNRESOLVED audit override, and
  candidate-aware precondition-event normalization (e.g. a negative candidate
  that omits the contract's confirm click never becomes a target violation).

Legacy Replayer ``bug_reproduced``/``verdict_kind`` are never inputs here.
"""
from __future__ import annotations

import copy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

import independent_oracle as oracle
from ime_environment import DESIRED_IME, ime_ready

PRE_REPLAY_GATE_SCHEMA = "llm-tr-lt12c-pre-replay-gate-1"


class OracleSelectionError(RuntimeError):
    pass


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def evaluate_pre_replay_gate(
    *,
    binding_report: Optional[Mapping[str, Any]],
    ime_state: Optional[Mapping[str, Any]],
    ime_mode: str = "gboard-show-ime",
    desired_ime: str = DESIRED_IME,
    contract: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Combine actual reset-after clean-reset binding + IME readiness.

    Fail-closed: both gates must pass before the Replayer is started.  When
    ``ime_mode == "none"`` no IME readiness is asserted (explicit opt-out) and
    the gate records that fact; the default mode always requires effective
    settings readback + default/current IME to be LatinIME.
    """
    binding = binding_report if isinstance(binding_report, Mapping) else {}
    binding_valid = bool(binding.get("valid"))
    binding_failures = list(binding.get("failure_codes") or []) if binding else ["BINDING_REPORT_MISSING"]
    if ime_mode == "none":
        ime_ok: Optional[bool] = None
        ime_failures: List[str] = []
        ime_note = "IME sanitation disabled (--ime-mode none); IME readiness is not asserted before replay."
    else:
        ime_ok, ime_failures = ime_ready(ime_state or {}, desired_ime)
        ime_note = "IME readiness requires settings show_ime_with_hard_keyboard=1, default/current IME=LatinIME, and LatinIME enabled; mSettingsObserver integer is audit-only."
    failures: List[str] = []
    if not binding_valid:
        failures.append("CLEAN_RESET_BINDING_FAILED")
    if ime_ok is False:
        failures.append("IME_ENVIRONMENT_NOT_READY")
    gate_passed = bool(binding_valid and (ime_ok is not False))
    target_action = (contract or {}).get("target_action") if isinstance(contract, Mapping) else None
    observation = (contract or {}).get("observation") if isinstance(contract, Mapping) else None
    gate: Dict[str, Any] = {
        "schema": PRE_REPLAY_GATE_SCHEMA,
        "checked_at": _utc_now(),
        "stage": "before_replayer_launch",
        "clean_reset_binding_valid": binding_valid,
        "clean_reset_rows": binding.get("observed_titles"),
        "clean_reset_target_row": binding.get("target_row"),
        "clean_reset_failure_codes": binding_failures,
        "ime_mode": ime_mode,
        "desired_ime": desired_ime if ime_mode != "none" else None,
        "ime_ready_after_reset": ime_ok,
        "ime_failures_after_reset": ime_failures,
        "ime_after_reset": {
            "show_ime_with_hard_keyboard": (ime_state or {}).get("show_ime_with_hard_keyboard"),
            "default_input_method": (ime_state or {}).get("default_input_method"),
            "cur_ime": ((ime_state or {}).get("dumpsys") or {}).get("cur_ime"),
            "show_ime_observer": ((ime_state or {}).get("dumpsys") or {}).get("show_ime_observer"),
        },
        "ime_note": ime_note,
        "ok_click_target": {
            "point": list(target_action.get("point") or []) if isinstance(target_action, Mapping) else None,
            "expected_resource_id": ((target_action or {}).get("intended_target") or {}).get("resource_id") if isinstance(target_action, Mapping) else None,
            "expected_text": ((target_action or {}).get("intended_target") or {}).get("text") if isinstance(target_action, Mapping) else None,
            "event_id": target_action.get("event_id") if isinstance(target_action, Mapping) else None,
        },
        "ok_bounds_precheck": {
            "available": False,
            "reason": (
                "The rename dialog/OK button only exists after the candidate long-press + menu click "
                "inside the frozen Replayer. Pre-replay read-only checks cannot observe OK bounds without "
                "adding non-candidate UI actions (forbidden); no extra click is performed. Gate conditions "
                "are actual reset-after clean-reset binding + IME readiness; if replay_after later shows "
                "dialog-open/action-target mismatch, the run is fail-closed (EXECUTION_UNRESOLVED or "
                "COMPLETED+PRECONDITION_MISSING) and never blindly retried."
            ),
        },
        "observation_event_id": observation.get("event_id") if isinstance(observation, Mapping) else None,
        "gate_passed": gate_passed,
        "failures": failures,
        "no_extra_ui_actions_before_replayer": True,
    }
    return gate


def build_pre_replay_oracle(
    contract: Optional[Mapping[str, Any]],
    *,
    execution_status: str,
    reason: str,
    stage: Optional[str] = None,
) -> Dict[str, Any]:
    """Minimal NOT_EVALUABLE raw Oracle record for pre-replay fail-closed runs."""
    contract_identity = None
    trace_id = None
    if isinstance(contract, Mapping):
        trace_id = contract.get("trace_id")
        try:
            contract_identity = oracle.contract_identity(contract)
        except Exception:
            contract_identity = None
    return {
        "schema": oracle.ORACLE_SCHEMA,
        "oracle_version": oracle.ORACLE_VERSION,
        "evaluated_at": _utc_now(),
        "trace_id": trace_id,
        "contract": contract_identity,
        "evaluation_mode": "lt12c_pre_replay_fail_closed",
        "execution_status_context": execution_status,
        "oracle_status": "NOT_EVALUABLE",
        "target_reproduced": None,
        "violation_details": [],
        "precondition_missing_events": [],
        "unresolved_events": [],
        "evidence": {},
        "notes": [
            reason,
            "Replay did not complete; no target assertion is made (NOT_EVALUABLE, target_reproduced=null, violation_details=[]).",
            ("Stopped at stage: %s" % stage) if stage else "",
        ],
    }


def _override_target_event(
    events: Sequence[Mapping[str, Any]],
    unresolved_event: Mapping[str, Any],
    contract: Mapping[str, Any],
) -> List[Dict[str, Any]]:
    target_event_id = contract["target_action"]["event_id"]
    out: List[Dict[str, Any]] = []
    for event in events:
        record = dict(event)
        if record.get("event_id") == target_event_id:
            record["legacy_replayer_status"] = record.get("status")
            record["legacy_replayer_exec_status"] = record.get("replayer_exec_status")
            record["status"] = "UNRESOLVED"
            record["confirmation"] = "audit_override"
            record["confirmed_from"] = list(record.get("confirmed_from") or []) + ["replay:action_target_mismatch"]
            record["unresolved_reason"] = unresolved_event.get("reason")
            record["skip_reason"] = None
            record["reached"] = True
            record["audit_override"] = True
            record["notes"] = list(record.get("notes") or []) + [
                "device replay: expected confirm target at recorded click point, but observed hit object is not the confirm target; dialog remains open; action target unresolved."
            ]
        out.append(record)
    return out


def _normalize_preconditions(
    raw_oracle: Mapping[str, Any],
    candidate_events: Sequence[Mapping[str, Any]],
    contract: Mapping[str, Any],
) -> Optional[List[Dict[str, Any]]]:
    raw_preconditions = [dict(item) for item in raw_oracle.get("precondition_missing_events") or []]
    if not raw_preconditions:
        return None
    candidate_ids = [str(item.get("event_id")) for item in candidate_events if item.get("event_id")]
    candidate_id_set = set(candidate_ids)
    target_event_id = contract["target_action"]["event_id"]
    observation_event_id = (contract.get("observation") or {}).get("event_id")
    fallback = observation_event_id if observation_event_id in candidate_id_set else (candidate_ids[-1] if candidate_ids else target_event_id)
    for item in raw_preconditions:
        if item.get("event_id") == target_event_id and target_event_id not in candidate_id_set:
            item["event_id"] = fallback
            reason = dict(item.get("reason") or {}) if isinstance(item.get("reason"), Mapping) else {"message": str(item.get("reason") or "")}
            reason["candidate_missing_target_action"] = True
            reason["original_event_id"] = target_event_id
            reason["candidate_note"] = (
                "candidate does not contain the contract target action; precondition event remapped to candidate event %r"
                % fallback
            )
            item["reason"] = reason
    return raw_preconditions


def resolve_oracle_selection(
    *,
    replayer_outcome: Mapping[str, Any],
    candidate_events: Sequence[Mapping[str, Any]],
    contract: Mapping[str, Any],
    run_dir: Path,
    replay_after_xml: str = "xml/replay_after.xml",
    replay_after_png: Optional[str] = "screenshots/replay_after.png",
) -> Dict[str, Any]:
    """Select execution status + independent Oracle raw result for a replay.

    * non-COMPLETED Replayer outcome -> Oracle NOT_EVALUABLE;
    * COMPLETED + dialog open + target action present & executed + observed
      click target mismatch -> EXECUTION_UNRESOLVED / NOT_EVALUABLE with the
      target action overridden to UNRESOLVED (audit evidence; never a target
      violation);
    * otherwise the independent Oracle classification on ``replay_after.xml`` is
      preserved (COMPLETED + TARGET_VIOLATION / NOT_REPRODUCED /
      PRECONDITION_MISSING);
    * legacy Replayer outputs are never consulted.
    """
    run_dir = Path(run_dir).resolve()
    xml_rel = str(replay_after_xml)
    xml_path = run_dir / xml_rel
    if not xml_path.is_file():
        raise OracleSelectionError("replay_after XML missing: %s" % xml_path)
    screenshot_rel = None
    if replay_after_png and (run_dir / replay_after_png).is_file():
        screenshot_rel = str(replay_after_png)
    execution_status = str(replayer_outcome.get("execution_status") or "INFRA_ERROR")
    events = [dict(item) for item in replayer_outcome.get("events") or []]
    skipped = [dict(item) for item in replayer_outcome.get("skipped_events") or []]
    unresolved = [dict(item) for item in replayer_outcome.get("unresolved_events") or []]
    errors = [dict(item) for item in replayer_outcome.get("errors") or []]
    input_events = int(replayer_outcome.get("input_event_count", len(candidate_events)))
    input_actions = int(replayer_outcome.get("input_action_count", sum(1 for e in candidate_events if e.get("boundary") == "action")))
    actual_actions = replayer_outcome.get("actual_action_count")

    if contract.get("oracle_kind") == "markor_file_type_suffix":
        import markor_oracle

        target_action_id = contract["target_action"]["event_id"]
        candidate_ids = {str(e.get("event_id")) for e in candidate_events if e.get("event_id")}
        target_action_present = target_action_id in candidate_ids
        raw = markor_oracle.evaluate_markor(
            xml_path,
            contract,
            xml_rel,
            run_dir=run_dir,
            screenshot_path=screenshot_rel,
            execution_status=execution_status,
            unresolved_events=unresolved,
            execution_context_note="Replayer outcome: %s" % execution_status,
        )
        outcome = {
            "execution_status": execution_status,
            "events": events,
            "skipped_events": skipped,
            "unresolved_events": unresolved if execution_status != "COMPLETED" else [],
            "errors": errors,
            "input_event_count": input_events,
            "input_action_count": input_actions,
            "actual_action_count": actual_actions,
        }
        return {
            "execution_status": execution_status,
            "outcome": outcome,
            "raw_oracle": raw,
            "precondition_missing_events": raw.get("precondition_missing_events") or None,
            "mode": "completed_oracle" if execution_status == "COMPLETED" else "execution_not_completed",
            "notes": ["Markor #2199 independent Oracle dispatched by oracle_kind=markor_file_type_suffix."],
            "target_action_present": target_action_present,
            "target_action_id": target_action_id,
        }

    if execution_status != "COMPLETED":
        raw = oracle.evaluate_wiki_rename(
            xml_path,
            contract,
            xml_rel,
            run_dir=run_dir,
            screenshot_path=screenshot_rel,
            execution_status=execution_status,
            unresolved_events=unresolved,
            execution_context_note="Replayer outcome: %s" % execution_status,
        )
        outcome = {
            "execution_status": execution_status,
            "events": events,
            "skipped_events": skipped,
            "unresolved_events": unresolved,
            "errors": errors,
            "input_event_count": input_events,
            "input_action_count": input_actions,
            "actual_action_count": actual_actions,
        }
        return {
            "execution_status": execution_status,
            "outcome": outcome,
            "raw_oracle": raw,
            "precondition_missing_events": None,
            "mode": "execution_not_completed",
            "notes": ["Replayer outcome is %s; independent Oracle returns NOT_EVALUABLE." % execution_status],
            "target_action_present": any(e.get("event_id") == contract["target_action"]["event_id"] for e in candidate_events),
            "target_action_id": contract["target_action"]["event_id"],
        }

    raw_completed = oracle.evaluate_wiki_rename(
        xml_path,
        contract,
        xml_rel,
        run_dir=run_dir,
        screenshot_path=screenshot_rel,
        execution_status="COMPLETED",
    )
    binding = raw_completed.get("target_binding") or {}
    action_mismatch = bool(binding.get("dialog_open") and binding.get("action_target_mismatch"))
    target_action_id = contract["target_action"]["event_id"]
    candidate_ids = {str(e.get("event_id")) for e in candidate_events if e.get("event_id")}
    target_action_present = target_action_id in candidate_ids
    target_action_executed = any(e.get("event_id") == target_action_id and e.get("status") == "EXECUTED" for e in events)
    notes: List[str] = []

    # LT-WO-13 negative-control policy, tightened by LT-WO-15E: normalization to
    # COMPLETED + PRECONDITION_MISSING is allowed ONLY when ALL of the following
    # hold simultaneously:
    #   * candidate omits the contract's target confirm action
    #     (target_action_present is False);
    #   * raw independent Oracle oracle_status is exactly PRECONDITION_MISSING;
    #   * binding.dialog_open is True; and
    #   * binding.status == "RENAME_DIALOG_OPEN".
    # Any other binding (e.g. dialog_open=False, ACTION_TARGET_MISMATCH or any
    # non-RENAME status) must NOT be normalized to TARGET_ACTION_NOT_IN_CANDIDATE
    # and must NOT suppress/erase the raw Oracle findings.  When normalization
    # does apply, the original finding summaries (not just the count) are kept in
    # candidate_policy for audit; no target violation is claimed or implied.
    dialog_open = binding.get("dialog_open") is True
    binding_status = binding.get("status")
    rename_dialog_open = dialog_open and binding_status == "RENAME_DIALOG_OPEN"
    if (not target_action_present) and raw_completed.get("oracle_status") == "PRECONDITION_MISSING" and rename_dialog_open:
        observation_event_id = (contract.get("observation") or {}).get("event_id")
        precondition_event_id = observation_event_id if observation_event_id in candidate_ids else (sorted(candidate_ids)[-1] if candidate_ids else target_action_id)
        target_action_step = contract["target_action"].get("step")
        original_findings = list(raw_completed.get("violation_details") or [])
        suppressed_summaries = []
        for finding in original_findings:
            if isinstance(finding, Mapping):
                summary = {}
                for key in ("code", "step", "event_id", "pbt_id", "observed", "expected", "evidence_path", "context", "message", "kind"):
                    if key in finding:
                        summary[key] = finding[key]
                suppressed_summaries.append(summary)
            else:
                suppressed_summaries.append({"finding": finding})
        raw = copy.deepcopy(raw_completed)
        raw["oracle_status"] = "PRECONDITION_MISSING"
        raw["target_reproduced"] = None
        raw["violation_details"] = []
        raw["target_action_present_in_candidate"] = False
        raw["evaluation_mode"] = "candidate_missing_target_action_precondition_missing"
        raw["candidate_policy"] = {
            "target_action_present_in_candidate": False,
            "missing_target_action_event_id": target_action_id,
            "missing_target_action_step": target_action_step,
            "dialog_open": True,
            "binding_status": binding_status,
            "binding_codes": list(binding.get("codes") or []),
            "original_oracle_status": raw_completed.get("oracle_status"),
            "original_finding_count_suppressed": len(original_findings),
            "suppressed_original_findings": suppressed_summaries,
            "original_finding_summaries": suppressed_summaries,
            "violation_details_suppressed": True,
            "reason": "candidate omits the contract target confirm action; binding is dialog_open=true + RENAME_DIALOG_OPEN, so this is a missing precondition, not a Saved-page violation",
        }
        precondition_event = {
            "event_id": precondition_event_id,
            "reason": {
                "code": "TARGET_ACTION_NOT_IN_CANDIDATE",
                "target_action_present_in_candidate": False,
                "missing_target_action_event_id": target_action_id,
                "missing_target_action_step": target_action_step,
                "dialog_open": bool(binding.get("dialog_open")),
                "binding_status": binding.get("status"),
                "binding_codes": list(binding.get("codes") or []),
                "message": "Candidate omits the contract target confirm action; the rename dialog remains open. Fail-closed COMPLETED + PRECONDITION_MISSING with empty violation_details; no target violation is claimed.",
                "evidence_path": xml_rel,
            },
        }
        raw["precondition_missing_events"] = [precondition_event]
        raw["notes"] = list(raw.get("notes") or []) + [
            "Candidate target_action_present_in_candidate=false; Oracle dialog-open precondition findings were not promoted to violation_details (empty); missing precondition recorded in precondition_missing_events.",
        ]
        notes.append("Candidate omits the contract target action; dialog-open Oracle result normalized to COMPLETED+PRECONDITION_MISSING with empty violation_details and an explicit missing-target-action precondition event.")
        outcome = {
            "execution_status": "COMPLETED",
            "events": events,
            "skipped_events": skipped,
            "unresolved_events": [],
            "errors": errors,
            "input_event_count": input_events,
            "input_action_count": input_actions,
            "actual_action_count": actual_actions,
        }
        return {
            "execution_status": "COMPLETED",
            "outcome": outcome,
            "raw_oracle": raw,
            "precondition_missing_events": [precondition_event],
            "mode": "candidate_missing_target_action_fail_closed",
            "notes": notes,
            "target_action_present": False,
            "target_action_id": target_action_id,
        }

    if (not target_action_present) and raw_completed.get("oracle_status") == "PRECONDITION_MISSING":
        fallback_note = (
            "Candidate omits the contract target action and Oracle reports PRECONDITION_MISSING, but target_binding is not "
            "dialog_open=true + status='RENAME_DIALOG_OPEN' (dialog_open=%r, status=%r); LT-WO-13 normalization NOT applied; "
            "raw Oracle findings and precondition events are preserved; no missing-target-action reason is synthesized."
            % (binding.get("dialog_open"), binding_status)
        )
        notes.append(fallback_note)
        existing_raw_notes = raw_completed.get("notes")
        if not isinstance(existing_raw_notes, list):
            existing_raw_notes = []
        raw_completed["notes"] = list(existing_raw_notes) + [fallback_note]

    if action_mismatch and target_action_present and target_action_executed:
        raw_audit, unresolved_event = oracle.evaluate_lt10_audit_post_state(
            xml_path,
            contract,
            xml_rel,
            run_dir=run_dir,
            screenshot_path=screenshot_rel,
        )
        if unresolved_event is None:
            raise OracleSelectionError("action target mismatch observed but audit produced no unresolved event")
        audit_events = _override_target_event(events, unresolved_event, contract)
        outcome = {
            "execution_status": "EXECUTION_UNRESOLVED",
            "events": audit_events,
            "skipped_events": skipped,
            "unresolved_events": [dict(unresolved_event)],
            "errors": [],
            "input_event_count": input_events,
            "input_action_count": input_actions,
            "actual_action_count": None,
        }
        notes.append("Target action present & executed, dialog open, observed click hit is not the confirm target: EXECUTION_UNRESOLVED/NOT_EVALUABLE (audit override).")
        return {
            "execution_status": "EXECUTION_UNRESOLVED",
            "outcome": outcome,
            "raw_oracle": raw_audit,
            "precondition_missing_events": None,
            "mode": "action_target_mismatch",
            "notes": notes,
            "target_action_present": target_action_present,
            "target_action_id": target_action_id,
        }

    if action_mismatch and not target_action_present:
        notes.append("Candidate omits the contract target action; dialog remains open. Keeping independent Oracle COMPLETED+PRECONDITION_MISSING (no EXECUTION_UNRESOLVED for an action that was never in the candidate) and remapping missing-precondition event ids to candidate events.")
    elif action_mismatch and target_action_present and not target_action_executed:
        notes.append("Candidate contains the target action but it was not executed (Replayer outcome COMPLETED); using independent Oracle state classification fail-closed.")
    preconditions = _normalize_preconditions(raw_completed, candidate_events, contract)
    outcome = {
        "execution_status": "COMPLETED",
        "events": events,
        "skipped_events": skipped,
        "unresolved_events": [],
        "errors": errors,
        "input_event_count": input_events,
        "input_action_count": input_actions,
        "actual_action_count": actual_actions,
    }
    return {
        "execution_status": "COMPLETED",
        "outcome": outcome,
        "raw_oracle": raw_completed,
        "precondition_missing_events": preconditions,
        "mode": "completed_oracle",
        "notes": notes,
        "target_action_present": target_action_present,
        "target_action_id": target_action_id,
    }
