# -*- coding: utf-8 -*-
"""LT-WO-10 Replayer_Mode1 subprocess wrapper and replay-result-1 helpers.

Design
------
* ``Replayer_Mode1.py`` (v8.1, SHA-256 eb226d00...) has no argparse and is not
  modified.  This module is a Python runner: it imports the frozen Replayer
  module, constructs ``Mode1Replayer(...)`` with explicit keyword arguments and
  calls ``run()``.  It is intended to be invoked as a child process by
  ``device_replay.py`` so the orchestrator can capture complete stdout/stderr,
  exit code, wall-clock times and the Python version.
* The legacy Replayer result JSON is written by the Replayer itself and kept
  byte-for-byte under ``raw/``.  It is NOT an Oracle verdict.  The independent
  Oracle is not implemented until LT-12/D8; every ``replay-result-1`` produced
  here therefore has ``oracle_status=NOT_EVALUABLE``,
  ``target_reproduced=null`` and ``violation_details=[]``.  Legacy
  ``bug_reproduced`` is preserved only in the raw old result.
* Pure helpers (argument construction, legacy result parsing, status mapping,
  evidence path validation, result assembly) are importable without a device
  and are covered by offline unit tests.

No device, ADB, model or network action happens at import time.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import inspect
import json
import os
import re
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

sys.dont_write_bytecode = True

REPO_ROOT = Path(__file__).resolve().parents[2]
DEVICE_DIR = Path(__file__).resolve().parent
if str(DEVICE_DIR) not in sys.path:
    sys.path.insert(0, str(DEVICE_DIR))

from device_common import ADB_PATH, APP_PACKAGE, TARGET_SERIAL, now_iso  # noqa: E402

# ---------------------------------------------------------------------------
# Frozen Replayer / VC pairs for LT-WO-10
# ---------------------------------------------------------------------------
KNOWN_REPLAYERS: Dict[str, Dict[str, Any]] = {
    "8.1": {
        "label": "Replayer_Mode1 v8.1",
        "replayer_path": Path(r"D:\KEA\v1.0.3\Kea2\Reducer_kea\version_8.1\Replayer_Mode1.py"),
        "replayer_sha256": "124b44082545d717081158f1871b9cf0001e33394913ca4a3ab92fbea40a375f",
        "vc_path": Path(r"D:\KEA\v1.0.3\Kea2\Reducer_kea\version_8.1\violation_checks.py"),
        "vc_sha256": "c03da2cc69158913d18469a97d7cf9cf25b5800d682d1e4aa93b7603c4323be4",
    },
    "9.0": {
        "label": "Replayer_Mode1 v9.0",
        "replayer_path": Path(r"D:\KEA\v1.0.3\Kea2\Reducer_kea\version_9.0\Replayer_Mode1.py"),
        "replayer_sha256": "56dd66b23d51e6fc93d6e00d5287455228d47db6d516ce500bd6f94723a5e36b",
        "vc_path": Path(r"D:\KEA\v1.0.3\Kea2\Reducer_kea\version_9.0\violation_checks.py"),
        "vc_sha256": "51530fc37a7f11ca48d8eb709bab9812bf8ebbde0b5587941ff6843e3a6d66f6",
    },
}

PLATFORM_VERSION = "llm-tr-platform-0.3.0"
ADAPTER_VERSION = "lt-wo-10-device-replayer-adapter-1"
ORACLE_VERSION = "independent-oracle-not-implemented"

EXECUTION_STATUSES = (
    "COMPLETED",
    "INVALID_TRACE",
    "PRECONDITION_MISSING",
    "EXECUTION_UNRESOLVED",
    "INFRA_ERROR",
    "DEVICE_MISMATCH",
)
ORACLE_STATUSES = ("TARGET_VIOLATION", "NOT_REPRODUCED", "PRECONDITION_MISSING", "NOT_EVALUABLE")

LEGACY_REQUIRED = (
    "bug_reproduced",
    "protocol",
    "total_events",
    "ok",
    "fail",
    "scriptinfo_fail",
    "original_fails",
    "reproduced_fails",
    "missing_fails",
    "extra_violations",
    "checked_fails",
    "stuck",
    "stuck_detail",
    "c_unresolved",
    "c_unresolved_count",
    "verdict_kind",
    "exempted_events",
    "skipped",
    "skip_accounting",
    "unknown_action_count",
    "unknown_actions",
    "violation_details",
)

REQUIRED_EVIDENCE_FILES = ("manifest", "events", "oracle_result", "replay_log")
RELATIVE_PATH_RE = re.compile(r"^(?!/)(?!.*[\r\n])(?!.*\.\.)(?!.*:)(?!.*\\).+$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


class ReplayerAdapterError(RuntimeError):
    """Raised for wrapper/validation failures (never for a normal STUCK result)."""


# ---------------------------------------------------------------------------
# Small utilities
# ---------------------------------------------------------------------------
def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_json(path: Path, value: Any) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(_safe_json(value), ensure_ascii=False, indent=2, sort_keys=False) + "\n"
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(text)
    temporary.replace(path)
    return path


def write_text(path: Path, text: str) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(text or "")
    return path


def _safe_json(value: Any) -> Any:
    """Best-effort JSON-safe conversion for Replayer internal objects."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Mapping):
        return {str(key): _safe_json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_safe_json(item) for item in value]
    if isinstance(value, Path):
        return str(value)
    try:
        json.dumps(value)
        return value
    except Exception:
        return str(value)


def _utc_now_iso() -> str:
    return datetime.utcnow().isoformat(timespec="milliseconds") + "Z"


def _parse_json_arg(raw: Optional[str], default: Any) -> Any:
    if raw is None or raw == "":
        return default
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ReplayerAdapterError("invalid JSON argument %r: %s" % (raw, exc)) from exc


# ---------------------------------------------------------------------------
# Frozen file-pair verification
# ---------------------------------------------------------------------------
def verify_replayer_pair(
    replayer_path: Path,
    vc_path: Path,
    version: Optional[str] = None,
) -> Dict[str, Any]:
    """Verify the Replayer/VC pair and forbid mixed v8.1/v9.0 components."""
    replayer_path = Path(replayer_path)
    vc_path = Path(vc_path)
    if not replayer_path.is_file():
        raise ReplayerAdapterError("Replayer file not found: %s" % replayer_path)
    if not vc_path.is_file():
        raise ReplayerAdapterError("VC file not found: %s" % vc_path)
    replayer_sha = sha256_file(replayer_path)
    vc_sha = sha256_file(vc_path)
    info: Dict[str, Any] = {
        "replayer_path": str(replayer_path),
        "replayer_sha256": replayer_sha,
        "replayer_bytes": replayer_path.stat().st_size,
        "vc_path": str(vc_path),
        "vc_sha256": vc_sha,
        "vc_bytes": vc_path.stat().st_size,
        "version": version or "custom",
        "known_pair": False,
    }
    if version is not None:
        if version not in KNOWN_REPLAYERS:
            raise ReplayerAdapterError("unknown Replayer version: %r" % version)
        known = KNOWN_REPLAYERS[version]
        if replayer_sha != known["replayer_sha256"]:
            raise ReplayerAdapterError(
                "Replayer_Mode1 %s SHA-256 mismatch: actual=%s expected=%s"
                % (version, replayer_sha, known["replayer_sha256"])
            )
        if vc_sha != known["vc_sha256"]:
            raise ReplayerAdapterError(
                "VC SHA-256 mismatch for Replayer version %s: actual=%s expected=%s "
                "(mixing v8.1/v9.0 Replayer and VC is forbidden)"
                % (version, vc_sha, known["vc_sha256"])
            )
        info["known_pair"] = True
        info["label"] = known["label"]
    return info


# ---------------------------------------------------------------------------
# Mode1Replayer kwargs construction
# ---------------------------------------------------------------------------
def build_replayer_kwargs(
    *,
    replayer_version: str,
    log_path: Path,
    result_path: Path,
    device_serial: str,
    vc_path: Path,
    xml_dir: Path,
    package_name: str,
    allow_empty_vc: bool = False,
    exempt_pairs: Sequence[Sequence[int]] = (),
    pos_click_steps: Sequence[int] = (),
    baseline_skip_steps: Optional[Sequence[int]] = None,
    strict_identity: bool = False,
) -> Dict[str, Any]:
    """Build explicit keyword arguments for ``Mode1Replayer(...)``.

    The v8.1 constructor takes ``log_path, result_path, device_serial, vc_path,
    allow_empty_vc, xml_dir, package_name, exempt_pairs, pos_click_steps,
    baseline_skip_steps``.  v9.0 adds ``strict_identity``.  All values used by
    LT-WO-10 are passed explicitly; nothing is left to the Replayer defaults.
    """
    if allow_empty_vc:
        raise ReplayerAdapterError("allow_empty_vc=True is forbidden for LT-WO-10 (VC must load)")
    if device_serial != TARGET_SERIAL:
        raise ReplayerAdapterError(
            "refusing device_serial %r: LT-WO-10 allows only %r" % (device_serial, TARGET_SERIAL)
        )
    if not package_name:
        raise ReplayerAdapterError("package_name must be explicit")
    if replayer_version not in KNOWN_REPLAYERS:
        raise ReplayerAdapterError("unknown Replayer version: %r" % replayer_version)

    kwargs: Dict[str, Any] = {
        "log_path": str(log_path),
        "result_path": str(result_path),
        "device_serial": device_serial,
        "vc_path": str(vc_path),
        "allow_empty_vc": False,
        "xml_dir": str(xml_dir),
        "package_name": package_name,
        "exempt_pairs": [list(pair) for pair in exempt_pairs],
        "pos_click_steps": [int(step) for step in pos_click_steps],
        "baseline_skip_steps": (
            None if baseline_skip_steps is None else [int(step) for step in baseline_skip_steps]
        ),
    }
    if replayer_version == "9.0":
        kwargs["strict_identity"] = bool(strict_identity)
    return kwargs


def load_replayer_module(replayer_path: Path):
    """Import a frozen Replayer_Mode1.py by path without modifying its folder.

    The version directory is prepended to ``sys.path`` so the Replayer's
    sibling imports (replay_kernel, anr_guard, reducer_config) resolve to the
    same version.  Bytecode writing is disabled.
    """
    replayer_path = Path(replayer_path).resolve()
    sys.dont_write_bytecode = True
    version_dir = str(replayer_path.parent)
    if version_dir not in sys.path:
        sys.path.insert(0, version_dir)
    module_name = "_llmtr_replayer_mode1_%s" % replayer_path.parent.name.replace(".", "_")
    spec = importlib.util.spec_from_file_location(module_name, str(replayer_path))
    if spec is None or spec.loader is None:
        raise ReplayerAdapterError("cannot create import spec for %s" % replayer_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# Legacy result parsing / summary
# ---------------------------------------------------------------------------
def parse_old_result(source: Any) -> Dict[str, Any]:
    """Load and validate a legacy Replayer result (old schema kept verbatim)."""
    if isinstance(source, Mapping):
        raw = dict(source)
        path = None
    else:
        path = Path(source)
        if not path.is_file():
            raise ReplayerAdapterError("legacy Replayer result not found: %s" % path)
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ReplayerAdapterError("cannot read legacy Replayer result %s: %s" % (path, exc)) from exc
    if not isinstance(raw, dict):
        raise ReplayerAdapterError("legacy Replayer result must be a JSON object")
    missing = [key for key in LEGACY_REQUIRED if key not in raw]
    if missing:
        raise ReplayerAdapterError("legacy Replayer result missing field(s): %s" % ", ".join(missing))
    for key in ("bug_reproduced", "stuck"):
        if not isinstance(raw[key], bool):
            raise ReplayerAdapterError("legacy result field %s must be bool" % key)
    for key in ("total_events", "ok", "fail", "scriptinfo_fail", "c_unresolved_count", "unknown_action_count"):
        if not isinstance(raw[key], int) or isinstance(raw[key], bool):
            raise ReplayerAdapterError("legacy result field %s must be int" % key)
    for key in (
        "original_fails", "reproduced_fails", "missing_fails", "extra_violations",
        "checked_fails", "c_unresolved", "exempted_events", "skipped",
        "unknown_actions", "violation_details",
    ):
        if not isinstance(raw[key], list):
            raise ReplayerAdapterError("legacy result field %s must be list" % key)
    if not isinstance(raw["skip_accounting"], dict):
        raise ReplayerAdapterError("legacy result field skip_accounting must be object")
    return raw


def legacy_result_summary(raw: Mapping[str, Any]) -> Dict[str, Any]:
    """Summary of the old result for manifest/README (not an Oracle verdict)."""
    return {
        "note": (
            "Legacy Replayer_Mode1 result kept unchanged under raw/; bug_reproduced "
            "is a replayer-level legacy boolean and is NOT copied to replay-result-1 "
            "oracle_status/target_reproduced."
        ),
        "bug_reproduced": raw.get("bug_reproduced"),
        "protocol": raw.get("protocol"),
        "total_events": raw.get("total_events"),
        "ok": raw.get("ok"),
        "fail": raw.get("fail"),
        "stuck": raw.get("stuck"),
        "stuck_detail": raw.get("stuck_detail"),
        "c_unresolved_count": raw.get("c_unresolved_count"),
        "skipped_count": len(raw.get("skipped") or []),
        "unknown_action_count": raw.get("unknown_action_count"),
        "original_fails": raw.get("original_fails"),
        "reproduced_fails": raw.get("reproduced_fails"),
        "missing_fails": raw.get("missing_fails"),
        "extra_violations": raw.get("extra_violations"),
        "violation_details_count": len(raw.get("violation_details") or []),
    }


# ---------------------------------------------------------------------------
# Event ledger / execution status mapping
# ---------------------------------------------------------------------------
def _normal_type(raw_type: str) -> str:
    return {
        "Monkey": "monkey",
        "Script": "script",
        "ScriptInfo": "script_info",
    }.get(raw_type, raw_type)


def _exec_entry_matches(candidate: Mapping[str, Any], entry: Any) -> bool:
    if not isinstance(entry, Mapping):
        return False
    if entry.get("type") != candidate.get("replayer_type"):
        return False
    if entry.get("step") != candidate.get("monkey_steps_count"):
        return False
    if candidate.get("replayer_type") == "script":
        return entry.get("method") == candidate.get("action")
    if candidate.get("replayer_type") == "monkey":
        return entry.get("method", entry.get("action")) == candidate.get("action")
    return True


def _internal_event_matches(candidate: Mapping[str, Any], event: Any) -> bool:
    if not isinstance(event, Mapping):
        return False
    if event.get("type") != candidate.get("replayer_type"):
        return False
    if event.get("step_count") != candidate.get("monkey_steps_count"):
        return False
    if candidate.get("replayer_type") == "script":
        return event.get("method") == candidate.get("action")
    if candidate.get("replayer_type") == "monkey":
        return event.get("action") == candidate.get("action")
    return True


def _index_by(records: Iterable[Mapping[str, Any]], *keys: str) -> Dict[int, Mapping[str, Any]]:
    result: Dict[int, Mapping[str, Any]] = {}
    for record in records or []:
        if not isinstance(record, Mapping):
            continue
        for key in keys:
            value = record.get(key)
            if isinstance(value, int) and not isinstance(value, bool):
                result.setdefault(value, record)
                break
    return result


def _stuck_index(old_result: Optional[Mapping[str, Any]], internal: Optional[Mapping[str, Any]]) -> Optional[int]:
    for source in (old_result or {}, internal or {}):
        text = source.get("stuck_detail")
        if isinstance(text, str):
            match = re.search(r"Event\s+(\d+)", text)
            if match:
                return int(match.group(1))
    return None


def _parse_int_list(value: Any) -> List[int]:
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        return []
    parsed: List[int] = []
    for item in value:
        if isinstance(item, bool):
            continue
        try:
            parsed.append(int(item))
        except (TypeError, ValueError):
            continue
    return parsed


def derive_execution_status(
    candidate_events: Sequence[Mapping[str, Any]],
    internal: Optional[Mapping[str, Any]],
    old_result: Optional[Mapping[str, Any]],
) -> str:
    """Map Replayer internals + old result to replay-result-1 execution_status.

    Rules (fail-closed):
    * runner/internal exception or missing old result -> INFRA_ERROR;
    * Replayer parsed a different event count / missing parse -> INVALID_TRACE;
    * STUCK / C-class unresolved / unresolved action / skipped action /
      unknown action / unprocessed action -> EXECUTION_UNRESOLVED;
    * COMPLETED only when every action event was actually executed (exec_log
      OK, matching event/method/step), no stop condition, and no unresolved or
      non-boundary skip was recorded.
    Boundary ScriptInfo events are not actions and are reported separately as
    PBT_BOUNDARY_ONLY skipped events; they do not block COMPLETED.
    """
    if internal is None or not isinstance(internal, Mapping):
        return "INFRA_ERROR"
    if internal.get("exception"):
        return "INFRA_ERROR"
    internal_events = internal.get("events")
    if internal.get("parse_ok") is False or not isinstance(internal_events, list):
        return "INVALID_TRACE"
    if len(internal_events) != len(candidate_events):
        return "INVALID_TRACE"
    if old_result is None:
        return "INFRA_ERROR"
    if old_result.get("stuck") or old_result.get("c_unresolved") or old_result.get("c_unresolved_count"):
        return "EXECUTION_UNRESOLVED"
    if old_result.get("unknown_action_count", 0) > 0 or old_result.get("unknown_actions"):
        return "EXECUTION_UNRESOLVED"
    if old_result.get("skipped"):
        return "EXECUTION_UNRESOLVED"
    exec_log = internal.get("exec_log")
    if not isinstance(exec_log, list):
        return "INFRA_ERROR"

    action_count = 0
    for index, candidate in enumerate(candidate_events):
        if candidate.get("boundary") != "action":
            continue
        action_count += 1
        if index >= len(exec_log):
            return "EXECUTION_UNRESOLVED"
        entry = exec_log[index]
        if not _exec_entry_matches(candidate, entry):
            return "EXECUTION_UNRESOLVED"
        if not _internal_event_matches(candidate, internal_events[index]):
            return "EXECUTION_UNRESOLVED"
        if entry.get("status") != "OK":
            return "EXECUTION_UNRESOLVED"
    if action_count == 0:
        # No actions is not a successful replay for this trace lineage.
        return "INVALID_TRACE"
    if len(exec_log) < len(candidate_events):
        # Replayer stopped before processing the full candidate without an
        # explicit STUCK/C-class marker; never claim COMPLETED.
        return "EXECUTION_UNRESOLVED"
    return "COMPLETED"


def evaluate_replayer_outcome(
    candidate_events: Sequence[Mapping[str, Any]],
    internal: Optional[Mapping[str, Any]],
    old_result: Optional[Mapping[str, Any]],
) -> Dict[str, Any]:
    """Build events ledger, unresolved/skipped lists and execution status.

    ``events.jsonl`` records only what can be confirmed from the Replayer's
    in-memory parsed events/exec_log and the legacy result.  Per-event live XML
    and screenshots are not emitted by v8.1; those fields are explicitly
    ``null`` rather than fabricated.  Every non-executed action is placed in
    ``unresolved_events`` or ``skipped_events``; PBT boundary ScriptInfo events
    are listed as ``PBT_BOUNDARY_ONLY``.
    """
    candidate_events = list(candidate_events or [])
    execution_status = derive_execution_status(candidate_events, internal, old_result)
    internal_events = list((internal or {}).get("events") or []) if isinstance(internal, Mapping) else []
    exec_log = list((internal or {}).get("exec_log") or []) if isinstance(internal, Mapping) else []
    skipped_map = _index_by((old_result or {}).get("skipped") or [], "idx")
    c_unresolved_map = _index_by((old_result or {}).get("c_unresolved") or [], "event_idx", "idx")
    stuck_idx = _stuck_index(old_result, internal)
    stopped = bool(
        execution_status != "COMPLETED"
        and (
            (old_result or {}).get("stuck")
            or (old_result or {}).get("c_unresolved")
            or (old_result or {}).get("skipped")
            or (old_result or {}).get("unknown_action_count", 0)
        )
    )
    # A processed event is one that has a corresponding exec_log entry.
    last_processed_idx = len(exec_log) - 1 if exec_log else -1
    last_processed_event_id = (
        candidate_events[last_processed_idx].get("event_id")
        if 0 <= last_processed_idx < len(candidate_events)
        else None
    )

    records: List[Dict[str, Any]] = []
    for index, candidate in enumerate(candidate_events):
        replayer_type = candidate.get("replayer_type") or _normal_type(candidate.get("event_type", ""))
        boundary = candidate.get("boundary")
        is_action = boundary == "action"
        base: Dict[str, Any] = {
            "schema_version": "llm-tr-replay-event-ledger-1",
            "event_id": candidate.get("event_id"),
            "candidate_index": index,
            "source_line_1based": candidate.get("source_line_1based"),
            "event_type": candidate.get("event_type"),
            "replayer_type": replayer_type,
            "boundary": boundary,
            "action": candidate.get("action"),
            "pbt_id": candidate.get("pbt_id"),
            "monkey_steps_count": candidate.get("monkey_steps_count"),
            "raw_line_sha256": candidate.get("raw_line_sha256"),
            "record_evidence_refs": candidate.get("record_evidence_refs") or {},
            "status": "UNKNOWN",
            "replayer_exec_status": None,
            "reached": False,
            "confirmation": "unconfirmed",
            "confirmed_from": [],
            "skip_reason": None,
            "unresolved_reason": None,
            "after_event_id": None,
            "actual_action": None,
            "locator": None,
            "live_evidence": None,
            "notes": [],
        }
        internal_event = internal_events[index] if index < len(internal_events) else None
        internal_match = _internal_event_matches(candidate, internal_event) if internal_event is not None else False
        if internal_event is not None and not internal_match:
            base["notes"].append("replayer.events entry does not match candidate type/action/step at this index; not used as confirmation")

        if not is_action:
            # ScriptInfo start/fail and other boundary-only events are never actions.
            base["status"] = "SKIPPED"
            base["skip_reason"] = "PBT_BOUNDARY_ONLY"
            base["confirmation"] = "confirmed_boundary"
            base["confirmed_from"] = ["candidate_boundary"]
            if internal_match:
                base["confirmed_from"].append("replayer.events")
            if index < len(exec_log) and _exec_entry_matches(candidate, exec_log[index]):
                entry = exec_log[index]
                base["reached"] = True
                base["replayer_exec_status"] = entry.get("status")
                base["confirmed_from"].append("replayer.exec_log")
                base["confirmation"] = "confirmed"
            else:
                base["notes"].append("boundary event not reached as an exec_log entry; not an action and never executed")
            records.append(base)
            continue

        # ---- action event -------------------------------------------------- #
        entry = exec_log[index] if index < len(exec_log) else None
        if entry is not None:
            if not _exec_entry_matches(candidate, entry):
                base["status"] = "UNKNOWN"
                base["reason_code"] = "EXEC_LOG_MISMATCH"
                base["notes"].append("exec_log entry at this index does not match candidate action/step")
                records.append(base)
                continue
            base["reached"] = True
            base["replayer_exec_status"] = entry.get("status")
            base["confirmed_from"] = ["replayer.events", "replayer.exec_log"]
            if not internal_match:
                base["status"] = "UNKNOWN"
                base["confirmation"] = "unconfirmed"
                base["notes"].append("exec_log exists but parsed event mismatch; status not trusted")
            elif entry.get("status") == "OK":
                base["status"] = "EXECUTED"
                base["confirmation"] = "confirmed"
                base["actual_action"] = {"event_id": candidate.get("event_id"), "action": candidate.get("action")}
            elif entry.get("status") == "SKIP":
                base["status"] = "SKIPPED"
                base["confirmation"] = "confirmed"
                skip_record = skipped_map.get(index)
                if skip_record is not None:
                    base["skip_record"] = _safe_json(skip_record)
                    base["skip_reason"] = str(skip_record.get("reason") or "REPLAYER_SKIPPED")
                    base["confirmed_from"].append("legacy_result.skipped")
                else:
                    base["skip_reason"] = "REPLAYER_SKIPPED"
                base["notes"].append("Replayer reported an audited skip; reason preserved")
            elif entry.get("status") == "FAIL":
                base["status"] = "UNRESOLVED"
                base["confirmation"] = "confirmed"
                unresolved = c_unresolved_map.get(index)
                if unresolved is not None:
                    base["unresolved_record"] = _safe_json(unresolved)
                    base["unresolved_reason"] = {
                        "code": "C_CLASS_UNRESOLVED",
                        "message": str(unresolved.get("reason") or "candidate present but unbindable"),
                        "replayer_record": _safe_json(unresolved),
                    }
                    base["confirmed_from"].append("legacy_result.c_unresolved")
                elif stuck_idx == index or (old_result or {}).get("stuck"):
                    base["unresolved_reason"] = {
                        "code": "STUCK",
                        "message": str((old_result or {}).get("stuck_detail") or "Replayer reported STUCK"),
                        "event_idx": index,
                        "source": "legacy_result.stuck_detail",
                    }
                    base["confirmed_from"].append("legacy_result.stuck")
                else:
                    base["unresolved_reason"] = {
                        "code": "ACTION_FAILED",
                        "message": "Replayer recorded FAIL for this action (no STUCK detail available)",
                    }
                if base["unresolved_reason"] is not None:
                    base["confirmed_from"].append("legacy_result")
                base["notes"].append("action execution ended FAIL; mapped to unresolved (fail-closed)")
            else:
                base["status"] = "UNKNOWN"
                base["confirmation"] = "unconfirmed"
                base["notes"].append("unrecognised exec_log status: %r" % (entry.get("status"),))
            records.append(base)
            continue

        # No exec_log entry for this action: it was not processed.
        if stopped and index > last_processed_idx:
            base["status"] = "NOT_EXECUTED"
            base["confirmation"] = "inferred_from_stop"
            base["confirmed_from"] = ["replayer.exec_log_prefix", "execution_status"]
            base["skip_reason"] = "STOPPED_AFTER_%s" % execution_status
            base["after_event_id"] = last_processed_event_id
            base["notes"].append(
                "no exec_log entry after the stopped event; not executed (inferred from stop condition)"
            )
        else:
            base["status"] = "UNKNOWN"
            base["confirmation"] = "unconfirmed"
            base["reason_code"] = "MISSING_FROM_EXEC_LOG"
            base["notes"].append("no exec_log entry and no recognised stop condition")
        records.append(base)

    events: List[Dict[str, Any]] = []
    skipped_events: List[Dict[str, Any]] = []
    unresolved_events: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []

    if execution_status == "INVALID_TRACE":
        errors.append({
            "code": "INVALID_TRACE",
            "message": (
                "Replayer did not parse the candidate trace as expected "
                "(parsed=%s candidate=%s)"
                % (
                    len(internal_events),
                    len(candidate_events),
                )
            ),
        })
    elif execution_status == "INFRA_ERROR":
        errors.append({
            "code": "INFRA_ERROR",
            "message": str((internal or {}).get("exception") or "Replayer runner/internal data unavailable"),
        })

    for record in records:
        event_id = record.get("event_id")
        if record["status"] == "UNRESOLVED":
            reason = record.get("unresolved_reason")
            if reason is None:
                reason = {"code": "UNRESOLVED", "message": "Replayer reported action unresolved"}
            # Remove helper field used above; keep a clean record.
            record.pop("unresolved_reason", None)
            record["unresolved_reason"] = reason
            unresolved_events.append({"event_id": event_id, "reason": reason})
            if reason.get("code") == "STUCK":
                errors.append({
                    "code": "STUCK",
                    "message": reason.get("message", "Replayer reported STUCK"),
                    "event_id": event_id,
                })
        elif record["status"] == "SKIPPED":
            reason = record.get("skip_reason") or "SKIPPED"
            skipped_events.append({
                "event_id": event_id,
                "reason": reason,
                "after_event_id": None,
            })
        elif record["status"] == "NOT_EXECUTED":
            reason = record.get("skip_reason") or "STOPPED_AFTER_%s" % execution_status
            skipped_events.append({
                "event_id": event_id,
                "reason": reason,
                "after_event_id": record.get("after_event_id"),
            })
        elif record["status"] == "UNKNOWN":
            reason = {
                "code": record.get("reason_code") or "EVENT_STATUS_UNKNOWN",
                "message": "; ".join(record.get("notes") or []) or "event outcome could not be confirmed",
            }
            unresolved_events.append({"event_id": event_id, "reason": reason})
        events.append(record)

    # Never let a COMPLETED result carry unresolved/unknown action outcomes.
    if execution_status == "COMPLETED" and unresolved_events:
        execution_status = "EXECUTION_UNRESOLVED"

    return {
        "execution_status": execution_status,
        "events": events,
        "skipped_events": skipped_events,
        "unresolved_events": unresolved_events,
        "errors": errors,
        "input_event_count": len(candidate_events),
        "input_action_count": sum(1 for item in candidate_events if item.get("boundary") == "action"),
        "actual_action_count": sum(1 for item in events if item.get("status") == "EXECUTED"),
    }


# ---------------------------------------------------------------------------
# Evidence path helpers / replay-result-1 assembly
# ---------------------------------------------------------------------------
def _validate_relative_path(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise ReplayerAdapterError("%s must be a non-empty relative path" % label)
    if not RELATIVE_PATH_RE.fullmatch(value):
        raise ReplayerAdapterError("%s is not a safe relative path: %r" % (label, value))
    if value.startswith("/") or "\\" in value or ":" in value or "\r" in value or "\n" in value:
        raise ReplayerAdapterError("%s is not POSIX-relative: %r" % (label, value))
    if any(part in ("", ".", "..") for part in value.split("/")):
        raise ReplayerAdapterError("%s contains an empty/./.. segment: %r" % (label, value))
    return value


def validate_evidence_paths(result: Mapping[str, Any], run_dir: Path) -> Dict[str, Any]:
    """Validate all evidence paths in a replay-result-1 against ``run_dir``.

    - every relative path is safe POSIX relative and resolves inside run_dir;
    - required evidence files exist;
    - optional file/dir paths exist when present;
    - each ``evidence.files[]`` entry exists and its SHA-256 (and optional
      bytes) matches the file on disk.
    Raises ReplayerAdapterError on any violation.
    """
    run_dir = Path(run_dir).resolve()
    evidence = result.get("evidence") if isinstance(result, Mapping) else None
    if not isinstance(evidence, Mapping):
        raise ReplayerAdapterError("evidence block missing")
    checked: List[str] = []
    for key in REQUIRED_EVIDENCE_FILES:
        if key not in evidence:
            raise ReplayerAdapterError("evidence.%s is required" % key)
    file_keys = ("manifest", "events", "oracle_result", "replay_log", "candidate_trace", "request", "device_profile")
    dir_keys = ("xml_dir", "screenshots_dir")
    optional_file_keys = ("reset_xml",)
    for key in file_keys:
        if key not in evidence:
            continue
        rel = _validate_relative_path(evidence[key], "evidence.%s" % key)
        path = (run_dir / rel).resolve()
        try:
            path.relative_to(run_dir)
        except ValueError as exc:
            raise ReplayerAdapterError("evidence.%s escapes run_dir: %r" % (key, rel)) from exc
        if not path.is_file():
            raise ReplayerAdapterError("evidence.%s file does not exist: %s" % (key, rel))
        checked.append(rel)
    for key in dir_keys:
        if key not in evidence:
            continue
        rel = _validate_relative_path(evidence[key], "evidence.%s" % key)
        path = (run_dir / rel).resolve()
        try:
            path.relative_to(run_dir)
        except ValueError as exc:
            raise ReplayerAdapterError("evidence.%s escapes run_dir: %r" % (key, rel)) from exc
        if not path.is_dir():
            raise ReplayerAdapterError("evidence.%s directory does not exist: %s" % (key, rel))
        checked.append(rel)
    for key in optional_file_keys:
        if key not in evidence or evidence[key] is None:
            continue
        rel = _validate_relative_path(evidence[key], "evidence.%s" % key)
        path = (run_dir / rel).resolve()
        try:
            path.relative_to(run_dir)
        except ValueError as exc:
            raise ReplayerAdapterError("evidence.%s escapes run_dir: %r" % (key, rel)) from exc
        if not path.is_file():
            raise ReplayerAdapterError("evidence.%s file does not exist: %s" % (key, rel))
        checked.append(rel)
    files = evidence.get("files") or []
    if not isinstance(files, list):
        raise ReplayerAdapterError("evidence.files must be a list")
    seen = set()
    for index, entry in enumerate(files):
        if not isinstance(entry, Mapping):
            raise ReplayerAdapterError("evidence.files[%d] must be an object" % index)
        rel = _validate_relative_path(entry.get("path"), "evidence.files[%d].path" % index)
        if rel in seen:
            raise ReplayerAdapterError("duplicate evidence.files path: %s" % rel)
        seen.add(rel)
        path = (run_dir / rel).resolve()
        try:
            path.relative_to(run_dir)
        except ValueError as exc:
            raise ReplayerAdapterError("evidence.files path escapes run_dir: %r" % rel) from exc
        if not path.is_file():
            raise ReplayerAdapterError("evidence.files file does not exist: %s" % rel)
        actual_sha = sha256_file(path)
        declared_sha = entry.get("sha256")
        if not isinstance(declared_sha, str) or not SHA256_RE.fullmatch(declared_sha):
            raise ReplayerAdapterError("evidence.files[%d].sha256 is not a lowercase SHA-256" % index)
        if actual_sha != declared_sha:
            raise ReplayerAdapterError(
                "evidence.files hash mismatch for %s (declared=%s actual=%s)"
                % (rel, declared_sha, actual_sha)
            )
        if "bytes" in entry and entry["bytes"] != path.stat().st_size:
            raise ReplayerAdapterError("evidence.files bytes mismatch for %s" % rel)
        checked.append(rel)
    return {"valid": True, "run_dir": str(run_dir), "checked_paths": checked}


def build_evidence_block(
    run_dir: Path,
    *,
    manifest: str = "manifest.json",
    events: str = "events.jsonl",
    oracle_result: str = "oracle_result.json",
    replay_log: str = "replayer_stdout.log",
    candidate_trace: Optional[str] = None,
    request: Optional[str] = None,
    device_profile: Optional[str] = None,
    reset_xml: Optional[str] = None,
    xml_dir: Optional[str] = None,
    screenshots_dir: Optional[str] = None,
    files: Optional[Sequence[Tuple[str, str]]] = None,
) -> Dict[str, Any]:
    """Assemble an evidence block, computing SHA-256 for key files."""
    run_dir = Path(run_dir).resolve()
    try:
        run_dir_label = run_dir.relative_to(REPO_ROOT.resolve()).as_posix()
    except ValueError:
        run_dir_label = str(run_dir)
    evidence: Dict[str, Any] = {
        "run_dir": run_dir_label,
        "manifest": manifest,
        "events": events,
        "oracle_result": oracle_result,
        "replay_log": replay_log,
    }
    for key, value in (
        ("candidate_trace", candidate_trace),
        ("request", request),
        ("device_profile", device_profile),
        ("reset_xml", reset_xml),
        ("xml_dir", xml_dir),
        ("screenshots_dir", screenshots_dir),
    ):
        if value is not None:
            evidence[key] = value
    file_entries: List[Dict[str, Any]] = []
    for rel, kind in files or []:
        rel = _validate_relative_path(rel, "evidence file")
        path = run_dir / rel
        if not path.is_file():
            raise ReplayerAdapterError("key evidence file does not exist: %s" % rel)
        file_entries.append({
            "path": rel,
            "sha256": sha256_file(path),
            "bytes": path.stat().st_size,
            "kind": kind,
        })
    if file_entries:
        evidence["files"] = file_entries
    return evidence


def build_replay_result_1(
    *,
    run_id: str,
    execution_status: str,
    evidence: Mapping[str, Any],
    versions: Mapping[str, Any],
    hashes: Mapping[str, Any],
    unresolved_events: Sequence[Mapping[str, Any]] = (),
    skipped_events: Sequence[Mapping[str, Any]] = (),
    errors: Optional[Sequence[Mapping[str, Any]]] = None,
    precondition_missing_events: Optional[Sequence[Mapping[str, Any]]] = None,
    agent_interventions: Optional[Sequence[Mapping[str, Any]]] = None,
    input_event_count: Optional[int] = None,
    input_action_count: Optional[int] = None,
    actual_action_count: Optional[int] = None,
    unauthorized_extra_actions: Optional[int] = None,
) -> Dict[str, Any]:
    """Build a replay-result-1 with Oracle fields fixed to NOT_EVALUABLE.

    LT-WO-10 does not have an independent Oracle.  This constructor therefore
    does not accept oracle_status / target_reproduced / violation_details from
    callers: they are always ``NOT_EVALUABLE`` / ``None`` / ``[]``.  Legacy
    ``bug_reproduced`` cannot leak into the new result.
    """
    if execution_status not in EXECUTION_STATUSES:
        raise ReplayerAdapterError("invalid execution_status: %r" % execution_status)
    if not isinstance(run_id, str) or not RUN_ID_RE.fullmatch(run_id):
        raise ReplayerAdapterError("invalid run_id: %r" % run_id)
    if not isinstance(evidence, Mapping):
        raise ReplayerAdapterError("evidence must be an object")
    for key in REQUIRED_EVIDENCE_FILES:
        if key not in evidence:
            raise ReplayerAdapterError("evidence.%s is required" % key)
    if not isinstance(versions, Mapping) or not versions.get("replayer_version") or not versions.get("oracle_version"):
        raise ReplayerAdapterError("versions.replayer_version and versions.oracle_version are required")
    if not isinstance(hashes, Mapping):
        raise ReplayerAdapterError("hashes must be an object")
    for key in ("candidate_trace_sha256", "device_profile_hash"):
        value = hashes.get(key)
        if not isinstance(value, str) or not SHA256_RE.fullmatch(value):
            raise ReplayerAdapterError("hashes.%s must be a lowercase SHA-256" % key)
    unresolved_list = [dict(item) for item in unresolved_events]
    skipped_list = [dict(item) for item in skipped_events]
    for item in unresolved_list:
        if not item.get("event_id") or "reason" not in item:
            raise ReplayerAdapterError("unresolved_events entries require event_id/reason")
    for item in skipped_list:
        if not item.get("event_id") or not item.get("reason"):
            raise ReplayerAdapterError("skipped_events entries require event_id/reason")
        if "after_event_id" in item and item["after_event_id"] is not None and not item["after_event_id"]:
            raise ReplayerAdapterError("skipped_events.after_event_id must be null or non-empty")
    if execution_status == "COMPLETED" and unresolved_list:
        raise ReplayerAdapterError("COMPLETED result must not contain unresolved_events")

    result: Dict[str, Any] = {
        "schema_version": "replay-result-1",
        "run_id": run_id,
        "execution_status": execution_status,
        "oracle_status": "NOT_EVALUABLE",
        "target_reproduced": None,
        "violation_details": [],
        "extra_violations": [],
        "unresolved_events": unresolved_list,
        "skipped_events": skipped_list,
        "evidence": dict(evidence),
        "versions": dict(versions),
        "hashes": dict(hashes),
    }
    if errors:
        result["errors"] = [dict(item) for item in errors]
    if precondition_missing_events:
        result["precondition_missing_events"] = [dict(item) for item in precondition_missing_events]
    if agent_interventions:
        result["agent_interventions"] = [dict(item) for item in agent_interventions]
    if input_event_count is not None:
        result["input_event_count"] = int(input_event_count)
    if input_action_count is not None:
        result["input_action_count"] = int(input_action_count)
    if actual_action_count is not None:
        result["actual_action_count"] = int(actual_action_count)
    if unauthorized_extra_actions is not None:
        result["unauthorized_extra_actions"] = int(unauthorized_extra_actions)
    return result


# ---------------------------------------------------------------------------
# Subprocess runner entry point
# ---------------------------------------------------------------------------
def _build_runner_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "LT-WO-10 Replayer_Mode1 Python runner. Loads a frozen Replayer_Mode1.py, "
            "constructs Mode1Replayer(...) explicitly and calls run(); never invokes "
            "the historical script through an unsupported CLI."
        )
    )
    parser.add_argument("--version", required=True, choices=sorted(KNOWN_REPLAYERS))
    parser.add_argument("--replayer-path", default=None)
    parser.add_argument("--vc-path", default=None)
    parser.add_argument("--log-path", required=True, help="candidate trace JSONL")
    parser.add_argument("--result-path", required=True, help="legacy Replayer result JSON")
    parser.add_argument("--device-serial", default=TARGET_SERIAL)
    parser.add_argument("--xml-dir", required=True, help="record-time XML directory")
    parser.add_argument("--package-name", default=APP_PACKAGE)
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--mismatch-log", default=None)
    parser.add_argument("--runner-meta-out", default=None)
    parser.add_argument("--internal-out", default=None)
    parser.add_argument("--exempt-pairs-json", default="[]")
    parser.add_argument("--pos-click-steps-json", default="[]")
    parser.add_argument("--baseline-skip-steps-json", default="null")
    parser.add_argument("--strict-identity", action="store_true")
    return parser


def run_runner(argv: Optional[Sequence[str]] = None) -> int:
    args = _build_runner_parser().parse_args(argv)
    version = args.version
    known = KNOWN_REPLAYERS[version]
    replayer_path = Path(args.replayer_path) if args.replayer_path else known["replayer_path"]
    vc_path = Path(args.vc_path) if args.vc_path else known["vc_path"]
    run_dir = Path(args.run_dir).resolve()
    result_path = Path(args.result_path).resolve()
    log_path = Path(args.log_path).resolve()
    xml_dir = Path(args.xml_dir).resolve()
    mismatch_log = Path(args.mismatch_log).resolve() if args.mismatch_log else (run_dir / "raw" / "replay_mismatch.jsonl")
    runner_meta_path = Path(args.runner_meta_out).resolve() if args.runner_meta_out else (run_dir / "replayer_runner.json")
    internal_path = Path(args.internal_out).resolve() if args.internal_out else (run_dir / "raw" / "replayer_internal.json")
    started_at = now_iso()
    started_monotonic = time.monotonic()
    python_info = {
        "executable": sys.executable,
        "version": sys.version,
        "version_info": list(sys.version_info),
        "dont_write_bytecode": bool(sys.dont_write_bytecode),
    }
    env_before = {
        "PYTHONDONTWRITEBYTECODE": os.environ.get("PYTHONDONTWRITEBYTECODE"),
        "PYTHONIOENCODING": os.environ.get("PYTHONIOENCODING"),
        "KEA_REPLAY_MISMATCH_LOG": os.environ.get("KEA_REPLAY_MISMATCH_LOG"),
        "KEA_ADB_PATH": os.environ.get("KEA_ADB_PATH"),
        "KEA_DEVICE_SERIAL": os.environ.get("KEA_DEVICE_SERIAL"),
        "KEA_TARGET_APP": os.environ.get("KEA_TARGET_APP"),
        "KEA_R3_ENABLE": os.environ.get("KEA_R3_ENABLE"),
        "KEA_STATE_PROBE": os.environ.get("KEA_STATE_PROBE"),
        "KEA_STRICT_IDENTITY": os.environ.get("KEA_STRICT_IDENTITY"),
    }

    meta: Dict[str, Any] = {
        "schema": "llm-tr-replayer-runner-1",
        "task": "LT-WO-10",
        "version": version,
        "replayer_label": known["label"],
        "started_at": started_at,
        "finished_at": None,
        "duration_seconds": None,
        "python": python_info,
        "cwd": os.getcwd(),
        "argv": list(argv) if argv is not None else list(sys.argv[1:]),
        "kwargs": None,
        "replayer": None,
        "replayer_result_path": str(result_path),
        "replayer_result_sha256": None,
        "replayer_result_bytes": None,
        "runner_meta_path": str(runner_meta_path),
        "internal_path": str(internal_path),
        "mismatch_log_path": str(mismatch_log),
        "mismatch_log_sha256": None,
        "mismatch_log_bytes": None,
        "mismatch_log_exists": False,
        "environment_before": env_before,
        "environment_after": None,
        "error": None,
        "traceback": None,
        "returncode": None,
        "run_completed": False,
    }
    internal: Dict[str, Any] = {
        "schema": "llm-tr-replayer-internal-1",
        "version": version,
        "python": python_info,
        "events": None,
        "exec_log": None,
        "skipped": None,
        "c_unresolved": None,
        "exempted_events": None,
        "unknown_actions": None,
        "stuck": None,
        "stuck_detail": None,
        "violations": None,
        "failed_events": None,
        "locator_failures": None,
        "drift_skips": None,
        "reduction_skips": None,
        "vc_check_names": None,
        "event_count": None,
        "exec_count": None,
        "parse_ok": False,
        "exception": None,
        "exception_type": None,
        "returncode": None,
    }
    replayer = None
    exit_code = 1
    try:
        # Fail-closed checks before importing the Replayer.
        if args.device_serial != TARGET_SERIAL:
            raise ReplayerAdapterError("refusing device_serial %r (only %s)" % (args.device_serial, TARGET_SERIAL))
        if not args.package_name:
            raise ReplayerAdapterError("package_name must be explicit")
        if not log_path.is_file():
            raise ReplayerAdapterError("candidate trace not found: %s" % log_path)
        if not xml_dir.is_dir():
            raise ReplayerAdapterError("xml_dir not found: %s" % xml_dir)
        result_path.parent.mkdir(parents=True, exist_ok=True)
        mismatch_log.parent.mkdir(parents=True, exist_ok=True)
        runner_meta_path.parent.mkdir(parents=True, exist_ok=True)
        internal_path.parent.mkdir(parents=True, exist_ok=True)
        files_info = verify_replayer_pair(replayer_path, vc_path, version=version)
        meta["replayer"] = files_info

        exempt_pairs = _parse_json_arg(args.exempt_pairs_json, [])
        pos_click_steps = _parse_json_arg(args.pos_click_steps_json, [])
        baseline_skip_steps = _parse_json_arg(args.baseline_skip_steps_json, None)
        if not isinstance(exempt_pairs, list) or any(
            not isinstance(pair, (list, tuple)) or len(pair) != 2 for pair in exempt_pairs
        ):
            raise ReplayerAdapterError("exempt_pairs_json must be a list of [a, b] pairs")
        if not isinstance(pos_click_steps, list):
            raise ReplayerAdapterError("pos_click_steps_json must be a list")
        if baseline_skip_steps is not None and not isinstance(baseline_skip_steps, list):
            raise ReplayerAdapterError("baseline_skip_steps_json must be null or a list")
        kwargs = build_replayer_kwargs(
            replayer_version=version,
            log_path=log_path,
            result_path=result_path,
            device_serial=args.device_serial,
            vc_path=vc_path,
            xml_dir=xml_dir,
            package_name=args.package_name,
            allow_empty_vc=False,
            exempt_pairs=exempt_pairs,
            pos_click_steps=pos_click_steps,
            baseline_skip_steps=baseline_skip_steps,
            strict_identity=bool(args.strict_identity),
        )
        meta["kwargs"] = kwargs

        # Replayer's replay_kernel reads KEA_REPLAY_MISMATCH_LOG at import time.
        os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
        os.environ["PYTHONIOENCODING"] = "utf-8"
        os.environ["KEA_REPLAY_MISMATCH_LOG"] = str(mismatch_log)
        os.environ["KEA_ADB_PATH"] = str(ADB_PATH)
        os.environ["KEA_DEVICE_SERIAL"] = args.device_serial
        os.environ["KEA_TARGET_APP"] = args.package_name
        meta["environment_after"] = {
            "PYTHONDONTWRITEBYTECODE": os.environ.get("PYTHONDONTWRITEBYTECODE"),
            "PYTHONIOENCODING": os.environ.get("PYTHONIOENCODING"),
            "KEA_REPLAY_MISMATCH_LOG": os.environ.get("KEA_REPLAY_MISMATCH_LOG"),
            "KEA_ADB_PATH": os.environ.get("KEA_ADB_PATH"),
            "KEA_DEVICE_SERIAL": os.environ.get("KEA_DEVICE_SERIAL"),
            "KEA_TARGET_APP": os.environ.get("KEA_TARGET_APP"),
            "KEA_R3_ENABLE": os.environ.get("KEA_R3_ENABLE"),
            "KEA_STATE_PROBE": os.environ.get("KEA_STATE_PROBE"),
            "KEA_STRICT_IDENTITY": os.environ.get("KEA_STRICT_IDENTITY"),
        }

        module = load_replayer_module(replayer_path)
        replayer_cls = getattr(module, "Mode1Replayer", None)
        if replayer_cls is None:
            raise ReplayerAdapterError("Mode1Replayer class not found in %s" % replayer_path)
        signature = inspect.signature(replayer_cls.__init__)
        unsupported = [key for key in kwargs if key not in signature.parameters and key != "self"]
        if unsupported:
            raise ReplayerAdapterError(
                "Replayer %s does not accept explicit parameter(s): %s" % (version, ", ".join(unsupported))
            )
        print(
            "[LT-WO-10 runner] constructing Mode1Replayer version=%s; log=%s; result=%s; xml_dir=%s; serial=%s"
            % (version, log_path, result_path, xml_dir, args.device_serial),
            flush=True,
        )
        replayer = replayer_cls(**kwargs)
        internal["parse_ok"] = True
        returned = replayer.run()
        internal["returned_result"] = _safe_json(returned)
        if not result_path.is_file():
            raise ReplayerAdapterError("Replayer returned without writing legacy result: %s" % result_path)
        exit_code = 0
        meta["run_completed"] = True
    except BaseException as exc:  # noqa: BLE001 - must capture refusal, device errors and KeyboardInterrupt
        meta["error"] = "%s: %s" % (type(exc).__name__, exc)
        meta["traceback"] = traceback.format_exc()
        internal["exception"] = "%s: %s" % (type(exc).__name__, exc)
        internal["exception_type"] = type(exc).__name__
        print("[LT-WO-10 runner] ERROR: %s" % meta["error"], file=sys.stderr, flush=True)
        print(meta["traceback"], file=sys.stderr, flush=True)
        exit_code = 1
    finally:
        if replayer is not None:
            try:
                internal["events"] = _safe_json(getattr(replayer, "events", None))
                internal["exec_log"] = _safe_json(getattr(replayer, "exec_log", None))
                internal["skipped"] = _safe_json(getattr(replayer, "skipped", None))
                internal["c_unresolved"] = _safe_json(getattr(replayer, "c_unresolved", None))
                internal["exempted_events"] = _safe_json(getattr(replayer, "exempted_events", None))
                internal["unknown_actions"] = _safe_json(getattr(replayer, "unknown_actions", None))
                internal["stuck"] = bool(getattr(replayer, "stuck", False))
                internal["stuck_detail"] = getattr(replayer, "stuck_detail", None)
                internal["violations"] = _safe_json(getattr(replayer, "violations", None))
                internal["failed_events"] = _safe_json(getattr(replayer, "failed_events", None))
                internal["locator_failures"] = getattr(replayer, "locator_failures", None)
                internal["drift_skips"] = getattr(replayer, "drift_skips", None)
                internal["reduction_skips"] = getattr(replayer, "reduction_skips", None)
                vc = getattr(replayer, "vc", None)
                if vc is not None and isinstance(getattr(vc, "checks", None), Mapping):
                    internal["vc_check_names"] = sorted(str(name) for name in vc.checks)
                events_value = getattr(replayer, "events", None)
                exec_value = getattr(replayer, "exec_log", None)
                internal["event_count"] = len(events_value) if isinstance(events_value, list) else None
                internal["exec_count"] = len(exec_value) if isinstance(exec_value, list) else None
            except Exception as exc:  # best effort audit
                internal["snapshot_error"] = repr(exc)
        if not internal.get("exception") and not meta.get("error") and not internal.get("parse_ok"):
            internal["parse_ok"] = False
        try:
            if result_path.is_file():
                meta["replayer_result_sha256"] = sha256_file(result_path)
                meta["replayer_result_bytes"] = result_path.stat().st_size
            if mismatch_log.is_file():
                meta["mismatch_log_exists"] = True
                meta["mismatch_log_sha256"] = sha256_file(mismatch_log)
                meta["mismatch_log_bytes"] = mismatch_log.stat().st_size
            meta["finished_at"] = now_iso()
            meta["duration_seconds"] = round(time.monotonic() - started_monotonic, 3)
            meta["returncode"] = exit_code
            internal["returncode"] = exit_code
            write_json(internal_path, internal)
            write_json(runner_meta_path, meta)
        except Exception as exc:  # pragma: no cover - disk failure
            print("[LT-WO-10 runner] failed to write runner evidence: %r" % exc, file=sys.stderr, flush=True)
            exit_code = exit_code or 1
    return exit_code


if __name__ == "__main__":
    sys.exit(run_runner())





