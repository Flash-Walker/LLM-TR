# -*- coding: utf-8 -*-
"""LT-WO-12 platform-level ``replay-result-1`` assembly and invariant checks.

This is the D8 extension requested by contracts/README.md section 4.3:

* P0's ``validated_target_reproduced`` rejected
  ``execution_status=COMPLETED + oracle_status=PRECONDITION_MISSING``;
  this assembler accepts it (``target_reproduced=null``, and
  ``violation_details`` may carry the missing-precondition observed/expected
  evidence).
* ``oracle_status=PRECONDITION_MISSING`` is only valid with
  ``execution_status=COMPLETED``; non-COMPLETED executions always require
  ``oracle_status=NOT_EVALUABLE`` and ``target_reproduced=null``.
* ``TARGET_VIOLATION`` requires COMPLETED + target_reproduced=true + non-empty
  violation_details; ``NOT_REPRODUCED`` requires COMPLETED + false + empty
  violation_details; ``NOT_EVALUABLE`` requires target null + empty
  violation_details.
* COMPLETED requires empty unresolved_events.
* Evidence paths, versions, hashes, event outcomes and violation records are
  validated structurally and (when run_dir is supplied) against the files on
  disk with SHA-256 recomputation.

This module intentionally does not import agentic_replayer/oracle.py or any
historical VC/Replayer code.  It does not call ``validated_target_reproduced``.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

ASSEMBLER_VERSION = "lt-wo-12-oracle-result-assembler-1"
ORACLE_VERSION = "independent-wiki-rename-oracle-1"
RESULT_SCHEMA_VERSION = "replay-result-1"

EXECUTION_STATUSES = (
    "COMPLETED",
    "INVALID_TRACE",
    "PRECONDITION_MISSING",
    "EXECUTION_UNRESOLVED",
    "INFRA_ERROR",
    "DEVICE_MISMATCH",
)
ORACLE_STATUSES = ("TARGET_VIOLATION", "NOT_REPRODUCED", "PRECONDITION_MISSING", "NOT_EVALUABLE")

RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
RELATIVE_PATH_RE = re.compile(r"^(?!/)(?!.*[\r\n])(?!.*\.\.)(?!.*:)(?!.*\\).+$")

TOP_LEVEL_REQUIRED = (
    "schema_version",
    "run_id",
    "execution_status",
    "oracle_status",
    "target_reproduced",
    "violation_details",
    "extra_violations",
    "unresolved_events",
    "skipped_events",
    "evidence",
    "versions",
    "hashes",
)
TOP_LEVEL_OPTIONAL = (
    "precondition_missing_events",
    "agent_interventions",
    "errors",
    "input_event_count",
    "input_action_count",
    "actual_action_count",
    "unauthorized_extra_actions",
)
TOP_LEVEL_ALLOWED = set(TOP_LEVEL_REQUIRED) | set(TOP_LEVEL_OPTIONAL)

EVIDENCE_REQUIRED = ("run_dir", "manifest", "events", "oracle_result", "replay_log")
EVIDENCE_OPTIONAL = ("candidate_trace", "request", "device_profile", "reset_xml", "xml_dir", "screenshots_dir", "files")
EVIDENCE_ALLOWED = set(EVIDENCE_REQUIRED) | set(EVIDENCE_OPTIONAL)

VERSIONS_REQUIRED = ("replayer_version", "oracle_version")
VERSIONS_OPTIONAL = (
    "platform_version", "adapter_version", "oracle_policy", "reset_policy",
    "agent_policy", "agent_model", "agent_prompt_version",
)
VERSIONS_ALLOWED = set(VERSIONS_REQUIRED) | set(VERSIONS_OPTIONAL)

HASHES_REQUIRED = ("candidate_trace_sha256", "device_profile_hash")
HASHES_OPTIONAL = (
    "source_trace_sha256", "normalized_trace_sha256", "request_sha256",
    "manifest_sha256", "app_apk_sha256", "reset_preset_sha256", "vc_sha256",
)
HASHES_ALLOWED = set(HASHES_REQUIRED) | set(HASHES_OPTIONAL)

VIOLATION_REQUIRED = ("observed", "expected", "step", "context", "evidence_path")
VIOLATION_OPTIONAL = ("code", "event_id", "pbt_id")
VIOLATION_ALLOWED = set(VIOLATION_REQUIRED) | set(VIOLATION_OPTIONAL)

EVIDENCE_FILE_REQUIRED = ("path", "sha256")
EVIDENCE_FILE_OPTIONAL = ("kind", "bytes")
EVIDENCE_FILE_ALLOWED = set(EVIDENCE_FILE_REQUIRED) | set(EVIDENCE_FILE_OPTIONAL)


class OracleResultInvariantError(ValueError):
    """Raised when a replay-result-1 violates a contract invariant."""


# ---------------------------------------------------------------------------
# Structural helpers
# ---------------------------------------------------------------------------
def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _validate_relative_path(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise OracleResultInvariantError("%s must be a non-empty relative path" % label)
    if not RELATIVE_PATH_RE.fullmatch(value):
        raise OracleResultInvariantError("%s is not a safe POSIX relative path: %r" % (label, value))
    if value.startswith("/") or "\\" in value or ":" in value or "\r" in value or "\n" in value:
        raise OracleResultInvariantError("%s is not POSIX-relative: %r" % (label, value))
    if any(part in ("", ".", "..") for part in value.split("/")):
        raise OracleResultInvariantError("%s contains an empty/./.. segment: %r" % (label, value))
    return value


def _check_allowed_keys(mapping: Mapping[str, Any], allowed: set, required: Sequence[str], label: str) -> None:
    if not isinstance(mapping, Mapping):
        raise OracleResultInvariantError("%s must be an object" % label)
    unknown = sorted(set(mapping.keys()) - allowed)
    if unknown:
        raise OracleResultInvariantError("%s has unknown field(s): %s" % (label, ", ".join(map(str, unknown))))
    missing = [key for key in required if key not in mapping]
    if missing:
        raise OracleResultInvariantError("%s missing required field(s): %s" % (label, ", ".join(missing)))


def _validate_sha(value: Any, label: str) -> str:
    if not isinstance(value, str) or not SHA256_RE.fullmatch(value):
        raise OracleResultInvariantError("%s must be a lowercase 64-hex SHA-256" % label)
    return value


def _validate_violation(entry: Any, label: str, run_dir: Optional[Path], verify_evidence: bool) -> None:
    if not isinstance(entry, Mapping):
        raise OracleResultInvariantError("%s must be an object" % label)
    _check_allowed_keys(entry, VIOLATION_ALLOWED, VIOLATION_REQUIRED, label)
    if not _is_int(entry["step"]) or entry["step"] < 1:
        raise OracleResultInvariantError("%s.step must be an integer >= 1" % label)
    if not isinstance(entry["context"], str) or not entry["context"]:
        raise OracleResultInvariantError("%s.context must be a non-empty string" % label)
    rel = _validate_relative_path(entry["evidence_path"], label + ".evidence_path")
    if "code" in entry and (not isinstance(entry["code"], str) or not entry["code"]):
        raise OracleResultInvariantError("%s.code must be a non-empty string" % label)
    if "event_id" in entry and (not isinstance(entry["event_id"], str) or not entry["event_id"]):
        raise OracleResultInvariantError("%s.event_id must be a non-empty string" % label)
    if "pbt_id" in entry:
        pbt = entry["pbt_id"]
        if pbt is not None and (not isinstance(pbt, str) or not pbt):
            raise OracleResultInvariantError("%s.pbt_id must be null or a non-empty string" % label)
    if run_dir is not None and verify_evidence:
        run_dir = Path(run_dir).resolve()
        target = (run_dir / rel).resolve()
        try:
            target.relative_to(run_dir)
        except ValueError as exc:
            raise OracleResultInvariantError("%s.evidence_path escapes run_dir: %r" % (label, rel)) from exc
        if not target.is_file():
            raise OracleResultInvariantError("%s.evidence_path does not exist: %s" % (label, rel))


def _validate_event_outcome(entry: Any, label: str) -> None:
    if not isinstance(entry, Mapping):
        raise OracleResultInvariantError("%s must be an object" % label)
    _check_allowed_keys(entry, {"event_id", "reason"}, ("event_id", "reason"), label)
    if not isinstance(entry["event_id"], str) or not entry["event_id"]:
        raise OracleResultInvariantError("%s.event_id must be a non-empty string" % label)
    reason = entry["reason"]
    if isinstance(reason, str):
        if not reason:
            raise OracleResultInvariantError("%s.reason string must be non-empty" % label)
    elif not isinstance(reason, Mapping):
        raise OracleResultInvariantError("%s.reason must be a non-empty string or object" % label)


def _validate_skipped(entry: Any, label: str) -> None:
    if not isinstance(entry, Mapping):
        raise OracleResultInvariantError("%s must be an object" % label)
    _check_allowed_keys(entry, {"event_id", "reason", "after_event_id"}, ("event_id", "reason"), label)
    if not isinstance(entry["event_id"], str) or not entry["event_id"]:
        raise OracleResultInvariantError("%s.event_id must be a non-empty string" % label)
    if not isinstance(entry["reason"], str) or not entry["reason"]:
        raise OracleResultInvariantError("%s.reason must be a non-empty string" % label)
    if "after_event_id" in entry:
        value = entry["after_event_id"]
        if value is not None and (not isinstance(value, str) or not value):
            raise OracleResultInvariantError("%s.after_event_id must be null or a non-empty string" % label)


def _validate_evidence(evidence: Any, run_dir: Optional[Path], verify_evidence: bool) -> None:
    if not isinstance(evidence, Mapping):
        raise OracleResultInvariantError("evidence must be an object")
    _check_allowed_keys(evidence, EVIDENCE_ALLOWED, EVIDENCE_REQUIRED, "evidence")
    if not isinstance(evidence["run_dir"], str) or not evidence["run_dir"]:
        raise OracleResultInvariantError("evidence.run_dir must be a non-empty string")
    file_keys = ("manifest", "events", "oracle_result", "replay_log", "candidate_trace", "request", "device_profile")
    dir_keys = ("xml_dir", "screenshots_dir")
    for key in file_keys:
        if key not in evidence:
            continue
        rel = _validate_relative_path(evidence[key], "evidence.%s" % key)
        if run_dir is not None and verify_evidence:
            target = (Path(run_dir).resolve() / rel).resolve()
            try:
                target.relative_to(Path(run_dir).resolve())
            except ValueError as exc:
                raise OracleResultInvariantError("evidence.%s escapes run_dir: %r" % (key, rel)) from exc
            if not target.is_file():
                raise OracleResultInvariantError("evidence.%s file does not exist: %s" % (key, rel))
    for key in dir_keys:
        if key not in evidence:
            continue
        rel = _validate_relative_path(evidence[key], "evidence.%s" % key)
        if run_dir is not None and verify_evidence:
            target = (Path(run_dir).resolve() / rel).resolve()
            try:
                target.relative_to(Path(run_dir).resolve())
            except ValueError as exc:
                raise OracleResultInvariantError("evidence.%s escapes run_dir: %r" % (key, rel)) from exc
            if not target.is_dir():
                raise OracleResultInvariantError("evidence.%s directory does not exist: %s" % (key, rel))
    if "reset_xml" in evidence and evidence["reset_xml"] is not None:
        rel = _validate_relative_path(evidence["reset_xml"], "evidence.reset_xml")
        if run_dir is not None and verify_evidence:
            target = (Path(run_dir).resolve() / rel).resolve()
            try:
                target.relative_to(Path(run_dir).resolve())
            except ValueError as exc:
                raise OracleResultInvariantError("evidence.reset_xml escapes run_dir: %r" % rel) from exc
            if not target.is_file():
                raise OracleResultInvariantError("evidence.reset_xml file does not exist: %s" % rel)
    if "files" in evidence:
        files = evidence["files"]
        if not isinstance(files, list):
            raise OracleResultInvariantError("evidence.files must be a list")
        seen = set()
        for index, item in enumerate(files):
            label = "evidence.files[%d]" % index
            if not isinstance(item, Mapping):
                raise OracleResultInvariantError("%s must be an object" % label)
            _check_allowed_keys(item, EVIDENCE_FILE_ALLOWED, EVIDENCE_FILE_REQUIRED, label)
            rel = _validate_relative_path(item["path"], label + ".path")
            if rel in seen:
                raise OracleResultInvariantError("duplicate evidence.files path: %s" % rel)
            seen.add(rel)
            _validate_sha(item["sha256"], label + ".sha256")
            if "kind" in item and (not isinstance(item["kind"], str) or not item["kind"]):
                raise OracleResultInvariantError("%s.kind must be a non-empty string" % label)
            if "bytes" in item and (not _is_int(item["bytes"]) or item["bytes"] < 0):
                raise OracleResultInvariantError("%s.bytes must be a non-negative int" % label)
            if run_dir is not None and verify_evidence:
                target = (Path(run_dir).resolve() / rel).resolve()
                try:
                    target.relative_to(Path(run_dir).resolve())
                except ValueError as exc:
                    raise OracleResultInvariantError("%s.path escapes run_dir: %r" % (label, rel)) from exc
                if not target.is_file():
                    raise OracleResultInvariantError("%s file does not exist: %s" % (label, rel))
                actual_sha = _sha256_file(target)
                if actual_sha != item["sha256"]:
                    raise OracleResultInvariantError("%s sha256 mismatch: declared=%s actual=%s" % (label, item["sha256"], actual_sha))
                if "bytes" in item and item["bytes"] != target.stat().st_size:
                    raise OracleResultInvariantError("%s bytes mismatch" % label)


def _validate_versions(versions: Any) -> None:
    if not isinstance(versions, Mapping):
        raise OracleResultInvariantError("versions must be an object")
    _check_allowed_keys(versions, VERSIONS_ALLOWED, VERSIONS_REQUIRED, "versions")
    nullable = ("agent_model", "agent_prompt_version")
    for key, value in versions.items():
        if key in nullable:
            if value is not None and (not isinstance(value, str) or not value):
                raise OracleResultInvariantError("versions.%s must be null or a non-empty string" % key)
        elif not isinstance(value, str) or not value:
            raise OracleResultInvariantError("versions.%s must be a non-empty string" % key)


def _validate_hashes(hashes: Any) -> None:
    if not isinstance(hashes, Mapping):
        raise OracleResultInvariantError("hashes must be an object")
    _check_allowed_keys(hashes, HASHES_ALLOWED, HASHES_REQUIRED, "hashes")
    for key, value in hashes.items():
        _validate_sha(value, "hashes.%s" % key)


def _validate_errors(errors: Any) -> None:
    if errors is None:
        return
    if not isinstance(errors, list):
        raise OracleResultInvariantError("errors must be a list")
    for index, entry in enumerate(errors):
        label = "errors[%d]" % index
        if not isinstance(entry, Mapping):
            raise OracleResultInvariantError("%s must be an object" % label)
        has_code = isinstance(entry.get("code"), str) and bool(entry.get("code"))
        has_event_reason = bool(entry.get("event_id")) and "reason" in entry
        if not (has_code or has_event_reason):
            raise OracleResultInvariantError("%s must have code or event_id+reason" % label)


def _validate_agent_interventions(entries: Any) -> None:
    if entries is None:
        return
    if not isinstance(entries, list):
        raise OracleResultInvariantError("agent_interventions must be a list")
    for index, entry in enumerate(entries):
        label = "agent_interventions[%d]" % index
        if not isinstance(entry, Mapping):
            raise OracleResultInvariantError("%s must be an object" % label)
        allowed = {"event_id", "used", "attempts", "input", "raw_output", "decision", "error", "evidence_path"}
        _check_allowed_keys(entry, allowed, ("event_id", "used"), label)
        if not isinstance(entry["used"], bool):
            raise OracleResultInvariantError("%s.used must be bool" % label)
        if "evidence_path" in entry and entry["evidence_path"] is not None:
            _validate_relative_path(entry["evidence_path"], label + ".evidence_path")


def validate_invariants(
    result: Mapping[str, Any],
    *,
    run_dir: Optional[Path] = None,
    verify_evidence: bool = True,
) -> Dict[str, Any]:
    """Validate replay-result-1 structure + D8 semantic invariants.

    Returns a report dictionary; raises ``OracleResultInvariantError`` on the
    first violation.  This is stricter than JSON Schema for cross-field rules
    and supports ``COMPLETED + oracle_status=PRECONDITION_MISSING``.
    """
    if not isinstance(result, Mapping):
        raise OracleResultInvariantError("result must be an object")
    _check_allowed_keys(result, TOP_LEVEL_ALLOWED, TOP_LEVEL_REQUIRED, "result")
    if result["schema_version"] != RESULT_SCHEMA_VERSION:
        raise OracleResultInvariantError("schema_version must be %r" % RESULT_SCHEMA_VERSION)
    if not isinstance(result["run_id"], str) or not RUN_ID_RE.fullmatch(result["run_id"]):
        raise OracleResultInvariantError("run_id is invalid: %r" % (result["run_id"],))
    execution_status = result["execution_status"]
    oracle_status = result["oracle_status"]
    if execution_status not in EXECUTION_STATUSES:
        raise OracleResultInvariantError("invalid execution_status: %r" % (execution_status,))
    if oracle_status not in ORACLE_STATUSES:
        raise OracleResultInvariantError("invalid oracle_status: %r" % (oracle_status,))
    target = result["target_reproduced"]
    if target is not None and not isinstance(target, bool):
        raise OracleResultInvariantError("target_reproduced must be bool or null")

    for list_key in ("violation_details", "extra_violations", "unresolved_events", "skipped_events"):
        if not isinstance(result[list_key], list):
            raise OracleResultInvariantError("%s must be a list" % list_key)
    for index, entry in enumerate(result["violation_details"]):
        _validate_violation(entry, "violation_details[%d]" % index, run_dir, verify_evidence)
    for index, entry in enumerate(result["extra_violations"]):
        _validate_violation(entry, "extra_violations[%d]" % index, run_dir, verify_evidence)
    for index, entry in enumerate(result["unresolved_events"]):
        _validate_event_outcome(entry, "unresolved_events[%d]" % index)
    for index, entry in enumerate(result["skipped_events"]):
        _validate_skipped(entry, "skipped_events[%d]" % index)
    if "precondition_missing_events" in result:
        entries = result["precondition_missing_events"]
        if not isinstance(entries, list):
            raise OracleResultInvariantError("precondition_missing_events must be a list")
        for index, entry in enumerate(entries):
            _validate_event_outcome(entry, "precondition_missing_events[%d]" % index)

    # Event bookkeeping: unresolved and skipped must be disjoint; no duplicate ids.
    unresolved_ids = [entry["event_id"] for entry in result["unresolved_events"]]
    skipped_ids = [entry["event_id"] for entry in result["skipped_events"]]
    if len(unresolved_ids) != len(set(unresolved_ids)):
        raise OracleResultInvariantError("duplicate event_id in unresolved_events")
    if len(skipped_ids) != len(set(skipped_ids)):
        raise OracleResultInvariantError("duplicate event_id in skipped_events")
    overlap = set(unresolved_ids) & set(skipped_ids)
    if overlap:
        raise OracleResultInvariantError("event_id present in both unresolved_events and skipped_events: %s" % sorted(overlap))
    if result["execution_status"] == "COMPLETED" and result["unresolved_events"]:
        raise OracleResultInvariantError("COMPLETED result must have empty unresolved_events")

    # Optional counters / audit fields.
    for key in ("input_event_count", "input_action_count", "actual_action_count", "unauthorized_extra_actions"):
        if key in result and (not _is_int(result[key]) or result[key] < 0):
            raise OracleResultInvariantError("%s must be a non-negative integer" % key)
    if result.get("unauthorized_extra_actions") not in (None, 0):
        if result["execution_status"] == "COMPLETED":
            raise OracleResultInvariantError("COMPLETED result must have unauthorized_extra_actions=0")
    _validate_errors(result.get("errors"))
    _validate_agent_interventions(result.get("agent_interventions"))
    _validate_evidence(result["evidence"], run_dir, verify_evidence)
    _validate_versions(result["versions"])
    _validate_hashes(result["hashes"])

    # ---- D8 semantic invariants (contracts/README.md section 4.1) -------- #
    if execution_status != "COMPLETED":
        if oracle_status != "NOT_EVALUABLE":
            raise OracleResultInvariantError(
                "non-COMPLETED execution_status=%s requires oracle_status=NOT_EVALUABLE (got %s)"
                % (execution_status, oracle_status)
            )
        if target is not None:
            raise OracleResultInvariantError("non-COMPLETED execution requires target_reproduced=null")
    if oracle_status == "TARGET_VIOLATION":
        if execution_status != "COMPLETED":
            raise OracleResultInvariantError("TARGET_VIOLATION requires execution_status=COMPLETED")
        if target is not True:
            raise OracleResultInvariantError("TARGET_VIOLATION requires target_reproduced=true")
        if not result["violation_details"]:
            raise OracleResultInvariantError("TARGET_VIOLATION requires non-empty violation_details")
    elif oracle_status == "NOT_REPRODUCED":
        if execution_status != "COMPLETED":
            raise OracleResultInvariantError("NOT_REPRODUCED requires execution_status=COMPLETED")
        if target is not False:
            raise OracleResultInvariantError("NOT_REPRODUCED requires target_reproduced=false")
        if result["violation_details"]:
            raise OracleResultInvariantError("NOT_REPRODUCED requires empty violation_details")
    elif oracle_status == "PRECONDITION_MISSING":
        # D8 extension: this is the canonical COMPLETED + PRECONDITION_MISSING
        # combination that P0's validated_target_reproduced wrongly rejected.
        if execution_status != "COMPLETED":
            raise OracleResultInvariantError(
                "oracle_status=PRECONDITION_MISSING requires execution_status=COMPLETED; "
                "use execution_status=PRECONDITION_MISSING + oracle_status=NOT_EVALUABLE for a stopped execution"
            )
        if target is not None:
            raise OracleResultInvariantError("PRECONDITION_MISSING requires target_reproduced=null")
        # violation_details may hold missing-precondition observed/expected evidence.
    elif oracle_status == "NOT_EVALUABLE":
        if target is not None:
            raise OracleResultInvariantError("NOT_EVALUABLE requires target_reproduced=null")
        if result["violation_details"]:
            raise OracleResultInvariantError("NOT_EVALUABLE requires empty violation_details")

    # Bidirectional target_reproduced <-> oracle_status mapping.
    if target is True and oracle_status != "TARGET_VIOLATION":
        raise OracleResultInvariantError("target_reproduced=true requires oracle_status=TARGET_VIOLATION")
    if target is False and oracle_status != "NOT_REPRODUCED":
        raise OracleResultInvariantError("target_reproduced=false requires oracle_status=NOT_REPRODUCED")
    if target is None and oracle_status not in ("PRECONDITION_MISSING", "NOT_EVALUABLE"):
        raise OracleResultInvariantError("target_reproduced=null requires oracle_status in PRECONDITION_MISSING/NOT_EVALUABLE")
    if oracle_status == "TARGET_VIOLATION" and target is not True:
        raise OracleResultInvariantError("TARGET_VIOLATION requires target_reproduced=true")
    if oracle_status == "NOT_REPRODUCED" and target is not False:
        raise OracleResultInvariantError("NOT_REPRODUCED requires target_reproduced=false")

    # D8 explicitly permits COMPLETED + PRECONDITION_MISSING; confirm the
    # display conclusion can be derived deterministically.
    return {
        "valid": True,
        "execution_status": execution_status,
        "oracle_status": oracle_status,
        "target_reproduced": target,
        "display_conclusion": derive_display_conclusion(result),
        "d8_completed_precondition_missing": bool(
            execution_status == "COMPLETED" and oracle_status == "PRECONDITION_MISSING"
        ),
        "evidence_verified_on_disk": bool(run_dir is not None and verify_evidence),
    }


def derive_display_conclusion(result: Mapping[str, Any]) -> str:
    """Deterministic five-state display derivation from contracts section 4.2."""
    execution_status = result.get("execution_status")
    oracle_status = result.get("oracle_status")
    if execution_status == "COMPLETED":
        if oracle_status == "TARGET_VIOLATION":
            return "TARGET_VIOLATION"
        if oracle_status == "NOT_REPRODUCED":
            return "NOT_REPRODUCED"
        if oracle_status == "PRECONDITION_MISSING":
            return "PRECONDITION_MISSING"
        if oracle_status == "NOT_EVALUABLE":
            return "NOT_EVALUABLE"
    elif execution_status == "PRECONDITION_MISSING":
        return "PRECONDITION_MISSING"
    elif execution_status == "EXECUTION_UNRESOLVED":
        return "EXECUTION_UNRESOLVED"
    elif execution_status in ("INFRA_ERROR", "DEVICE_MISMATCH"):
        return "INFRA_ERROR"
    elif execution_status == "INVALID_TRACE":
        return "INVALID_TRACE"
    raise OracleResultInvariantError("cannot derive display conclusion for execution=%r oracle=%r" % (execution_status, oracle_status))


# ---------------------------------------------------------------------------
# Assembly
# ---------------------------------------------------------------------------
def assemble_replay_result_1(
    *,
    run_id: str,
    execution_status: str,
    oracle_status: str,
    target_reproduced: Optional[bool],
    violation_details: Sequence[Mapping[str, Any]],
    extra_violations: Sequence[Mapping[str, Any]],
    unresolved_events: Sequence[Mapping[str, Any]],
    skipped_events: Sequence[Mapping[str, Any]],
    evidence: Mapping[str, Any],
    versions: Mapping[str, Any],
    hashes: Mapping[str, Any],
    precondition_missing_events: Optional[Sequence[Mapping[str, Any]]] = None,
    agent_interventions: Optional[Sequence[Mapping[str, Any]]] = None,
    errors: Optional[Sequence[Mapping[str, Any]]] = None,
    input_event_count: Optional[int] = None,
    input_action_count: Optional[int] = None,
    actual_action_count: Optional[int] = None,
    unauthorized_extra_actions: Optional[int] = None,
    run_dir: Optional[Path] = None,
    verify_evidence: bool = True,
) -> Dict[str, Any]:
    """Build and validate one replay-result-1, supporting D8 invariants."""
    result: Dict[str, Any] = {
        "schema_version": RESULT_SCHEMA_VERSION,
        "run_id": run_id,
        "execution_status": execution_status,
        "oracle_status": oracle_status,
        "target_reproduced": target_reproduced,
        "violation_details": [dict(item) for item in violation_details],
        "extra_violations": [dict(item) for item in extra_violations],
        "unresolved_events": [dict(item) for item in unresolved_events],
        "skipped_events": [dict(item) for item in skipped_events],
        "evidence": dict(evidence),
        "versions": dict(versions),
        "hashes": dict(hashes),
    }
    if precondition_missing_events:
        result["precondition_missing_events"] = [dict(item) for item in precondition_missing_events]
    if agent_interventions:
        result["agent_interventions"] = [dict(item) for item in agent_interventions]
    if errors:
        result["errors"] = [dict(item) for item in errors]
    if input_event_count is not None:
        result["input_event_count"] = int(input_event_count)
    if input_action_count is not None:
        result["input_action_count"] = int(input_action_count)
    if actual_action_count is not None:
        result["actual_action_count"] = int(actual_action_count)
    if unauthorized_extra_actions is not None:
        result["unauthorized_extra_actions"] = int(unauthorized_extra_actions)
    validate_invariants(result, run_dir=run_dir, verify_evidence=verify_evidence)
    return result


def result_from_oracle(
    *,
    run_id: str,
    execution_status: str,
    oracle_evaluation: Mapping[str, Any],
    evidence: Mapping[str, Any],
    versions: Mapping[str, Any],
    hashes: Mapping[str, Any],
    unresolved_events: Sequence[Mapping[str, Any]] = (),
    skipped_events: Sequence[Mapping[str, Any]] = (),
    errors: Optional[Sequence[Mapping[str, Any]]] = None,
    precondition_missing_events: Optional[Sequence[Mapping[str, Any]]] = None,
    extra_violations: Sequence[Mapping[str, Any]] = (),
    agent_interventions: Optional[Sequence[Mapping[str, Any]]] = None,
    input_event_count: Optional[int] = None,
    input_action_count: Optional[int] = None,
    actual_action_count: Optional[int] = None,
    unauthorized_extra_actions: Optional[int] = None,
    run_dir: Optional[Path] = None,
    verify_evidence: bool = True,
) -> Dict[str, Any]:
    """Map an independent Oracle raw result into replay-result-1.

    For non-COMPLETED execution the Oracle fields are forced to NOT_EVALUABLE /
    null / [] per contract.  For COMPLETED execution the raw Oracle status is
    preserved, including COMPLETED + PRECONDITION_MISSING (target null,
    missing-precondition violation_details allowed).
    """
    if not isinstance(oracle_evaluation, Mapping):
        raise OracleResultInvariantError("oracle_evaluation must be an object")
    raw_status = oracle_evaluation.get("oracle_status")
    if raw_status not in ORACLE_STATUSES:
        raise OracleResultInvariantError("oracle_evaluation.oracle_status invalid: %r" % (raw_status,))
    raw_target = oracle_evaluation.get("target_reproduced")
    raw_violations = [dict(item) for item in (oracle_evaluation.get("violation_details") or [])]
    raw_preconditions = [dict(item) for item in (oracle_evaluation.get("precondition_missing_events") or [])]
    raw_unresolved = [dict(item) for item in (oracle_evaluation.get("unresolved_events") or [])]

    if execution_status != "COMPLETED":
        oracle_status = "NOT_EVALUABLE"
        target_reproduced = None
        violations: List[Dict[str, Any]] = []
        preconditions: List[Dict[str, Any]] = list(precondition_missing_events or [])
        unresolved = [dict(item) for item in (unresolved_events or raw_unresolved)]
    else:
        oracle_status = raw_status
        target_reproduced = raw_target
        violations = raw_violations
        preconditions = list(precondition_missing_events) if precondition_missing_events is not None else raw_preconditions
        unresolved = [dict(item) for item in unresolved_events]
    result = assemble_replay_result_1(
        run_id=run_id,
        execution_status=execution_status,
        oracle_status=oracle_status,
        target_reproduced=target_reproduced,
        violation_details=violations,
        extra_violations=extra_violations,
        unresolved_events=unresolved,
        skipped_events=skipped_events,
        evidence=evidence,
        versions=versions,
        hashes=hashes,
        precondition_missing_events=preconditions,
        agent_interventions=agent_interventions,
        errors=errors,
        input_event_count=input_event_count,
        input_action_count=input_action_count,
        actual_action_count=actual_action_count,
        unauthorized_extra_actions=unauthorized_extra_actions,
        run_dir=run_dir,
        verify_evidence=verify_evidence,
    )
    return result
