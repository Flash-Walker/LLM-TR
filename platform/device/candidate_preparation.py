# -*- coding: utf-8 -*-
"""Generic candidate preparation for the formal device replay entry.

A candidate is derived dynamically from ``--candidate-keep`` and the events of
the uploaded package.  Validation rules (replacing LT-WO-10's hardcoded 6-event
hash / lines 33-38 / MonkeyStepsCount==18 checks):

* keep list is a non-empty list of unique event ids;
* every event exists in the uploaded package and its raw source line is present
  in uploaded ``steps.log`` (metadata maps, when present, resolve ids to lines;
  otherwise/synthetic ids use the trailing ``-line-NNNNNN`` suffix only when the
  line is not already owned by a different package event);
* keep order is source order (strictly increasing source line; fail-closed);
* no duplicate event ids / source lines;
* raw source lines are non-empty, valid UTF-8 JSON, supported event types, with
  consistent boundary/action derivation; raw lines are copied byte-for-byte in
  source order.

No fixed event count, action count, source line range, frozen trace hash or
``MonkeyStepsCount`` value is required.  The actual candidate bytes/hash, line
count, action count and per-event metadata are recorded in request/manifest.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple


class CandidatePreparationError(RuntimeError):
    def __init__(self, message: str, code: str = "CANDIDATE_INVALID") -> None:
        super().__init__(message)
        self.code = code


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _event_id_line_number(event_id: str) -> Optional[int]:
    match = re.search(r"-line-(\d+)$", str(event_id or ""))
    if not match:
        return None
    return int(match.group(1))


def _derive_boundary_from_raw(raw: Mapping[str, Any]) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    event_type = raw.get("Type")
    if event_type == "ScriptInfo":
        try:
            info = json.loads(raw.get("Info") or "{}")
        except Exception:
            info = {}
        state = info.get("state")
        boundary = {"start": "pbt_start", "pass": "pbt_pass", "fail": "pbt_fail"}.get(state)
        return boundary, None, info.get("propName")
    if event_type == "Script":
        try:
            info = json.loads(raw.get("Info") or "{}")
        except Exception:
            info = {}
        return "action", info.get("method"), None
    if event_type == "Monkey":
        try:
            info = json.loads(raw.get("Info") or "{}")
        except Exception:
            info = {}
        return "action", info.get("act"), None
    return None, None, None


def _read_jsonl_map(path: Path, *, key_fields: Sequence[str]) -> Tuple[Dict[str, Dict[str, Any]], Dict[int, Dict[str, Any]], Optional[str]]:
    if not path.is_file():
        return {}, {}, None
    raw = path.read_bytes()
    by_id: Dict[str, Dict[str, Any]] = {}
    by_line: Dict[int, Dict[str, Any]] = {}
    for index, line in enumerate(raw.decode("utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except Exception as exc:
            raise CandidatePreparationError("uploaded metadata %s line %d is not valid JSON: %s" % (path.name, index, exc), "CANDIDATE_METADATA_INVALID") from exc
        if not isinstance(record, dict):
            raise CandidatePreparationError("uploaded metadata %s line %d is not an object" % (path.name, index), "CANDIDATE_METADATA_INVALID")
        event_id = record.get("event_id")
        if isinstance(event_id, str) and event_id:
            by_id[event_id] = record
        line_no = record.get("source_line_1based")
        if isinstance(line_no, int) and not isinstance(line_no, bool):
            by_line[line_no] = record
    return by_id, by_line, _sha256_bytes(raw)


def build_candidate_trace(
    *,
    uploaded_package_dir: Path,
    candidate_keep_path: Path,
    out_path: Path,
) -> Dict[str, Any]:
    """Build ``candidate.jsonl`` dynamically from uploaded package events."""
    uploaded_package_dir = Path(uploaded_package_dir).resolve()
    candidate_keep_path = Path(candidate_keep_path).resolve()
    out_path = Path(out_path).resolve()
    steps_path = uploaded_package_dir / "steps.log"
    if not steps_path.is_file():
        raise CandidatePreparationError("uploaded steps.log not found: %s" % steps_path, "STEPS_LOG_MISSING")
    if not candidate_keep_path.is_file():
        raise CandidatePreparationError("candidate_keep.json not found: %s" % candidate_keep_path, "CANDIDATE_KEEP_MISSING")
    try:
        keep_bytes = candidate_keep_path.read_bytes()
        keep_sha = _sha256_bytes(keep_bytes)
        keep_doc = json.loads(keep_bytes.decode("utf-8"))
    except Exception as exc:
        raise CandidatePreparationError("candidate_keep.json is not valid UTF-8 JSON: %s" % exc, "CANDIDATE_KEEP_INVALID") from exc
    if not isinstance(keep_doc, dict):
        raise CandidatePreparationError("candidate_keep.json must be a JSON object", "CANDIDATE_KEEP_INVALID")
    keep_ids = keep_doc.get("keep")
    if not isinstance(keep_ids, list) or not keep_ids or not all(isinstance(item, str) and item.strip() for item in keep_ids):
        raise CandidatePreparationError("candidate_keep.keep must be a non-empty string list", "CANDIDATE_KEEP_EMPTY")
    if len(set(keep_ids)) != len(keep_ids):
        raise CandidatePreparationError("candidate_keep.keep contains duplicate event ids", "CANDIDATE_DUPLICATE_EVENT")
    adapter = keep_doc.get("adapter") if isinstance(keep_doc.get("adapter"), dict) else {}
    mock_candidate = bool(keep_doc.get("mock_run") is True or adapter.get("mock") is True)

    steps_bytes = steps_path.read_bytes()
    steps_sha = _sha256_bytes(steps_bytes)
    raw_lines = steps_bytes.splitlines(keepends=True)
    if not raw_lines:
        raise CandidatePreparationError("uploaded steps.log is empty", "STEPS_LOG_EMPTY")

    organized = uploaded_package_dir.parent / "organized"
    normalized_path = organized / "normalized.jsonl"
    source_map_path = organized / "source_map.jsonl"
    norm_by_id, norm_by_line, normalized_sha = _read_jsonl_map(normalized_path, key_fields=("event_id",))
    map_by_id, map_by_line, source_map_sha = _read_jsonl_map(source_map_path, key_fields=("event_id",))
    metadata_present = bool(norm_by_id or norm_by_line or map_by_id or map_by_line)
    line_to_metadata_ids: Dict[int, List[str]] = {}
    for line_no, record in norm_by_line.items():
        event_id = record.get("event_id")
        if isinstance(event_id, str) and event_id:
            line_to_metadata_ids.setdefault(line_no, []).append(event_id)
    for line_no, record in map_by_line.items():
        event_id = record.get("event_id")
        if isinstance(event_id, str) and event_id and event_id not in line_to_metadata_ids.get(line_no, []):
            line_to_metadata_ids.setdefault(line_no, []).append(event_id)

    resolved: List[Tuple[int, str, str]] = []  # (line_no, event_id, resolution)
    seen_lines: Dict[int, str] = {}
    for event_id in keep_ids:
        line_no: Optional[int] = None
        resolution = ""
        norm = norm_by_id.get(event_id)
        map_rec = map_by_id.get(event_id)
        if norm is not None or map_rec is not None:
            candidates: List[int] = []
            for record in (norm, map_rec):
                if isinstance(record, dict) and isinstance(record.get("source_line_1based"), int) and not isinstance(record.get("source_line_1based"), bool):
                    candidates.append(int(record["source_line_1based"]))
            if not candidates:
                raise CandidatePreparationError("event %s has metadata without source_line_1based" % event_id, "CANDIDATE_EVENT_UNKNOWN")
            if len(set(candidates)) != 1:
                raise CandidatePreparationError("event %s has conflicting source lines across uploaded metadata" % event_id, "CANDIDATE_METADATA_INVALID")
            line_no = candidates[0]
            resolution = "uploaded_metadata"
        else:
            suffix_line = _event_id_line_number(event_id)
            if suffix_line is None:
                raise CandidatePreparationError("event %r does not exist in uploaded package metadata and has no source line suffix" % event_id, "CANDIDATE_EVENT_UNKNOWN")
            line_no = suffix_line
            resolution = "source_line_suffix"
        if not (1 <= line_no <= len(raw_lines)):
            raise CandidatePreparationError("event %s resolves to line %d outside uploaded steps.log (1..%d)" % (event_id, line_no, len(raw_lines)), "CANDIDATE_LINE_OUT_OF_RANGE")
        if metadata_present and resolution == "source_line_suffix":
            owners = line_to_metadata_ids.get(line_no) or []
            if owners and event_id not in owners:
                raise CandidatePreparationError(
                    "event %r does not exist in uploaded package metadata; source line %d belongs to %s" % (event_id, line_no, owners[0]),
                    "CANDIDATE_EVENT_UNKNOWN",
                )
        if line_no in seen_lines:
            raise CandidatePreparationError(
                "candidate keep maps two events to the same source line %d: %s and %s" % (line_no, seen_lines[line_no], event_id),
                "CANDIDATE_DUPLICATE_LINE",
            )
        seen_lines[line_no] = event_id
        resolved.append((line_no, event_id, resolution))

    source_lines = [line_no for line_no, _, _ in resolved]
    if source_lines != sorted(source_lines):
        raise CandidatePreparationError(
            "candidate keep is not in source order: source lines %s" % source_lines,
            "CANDIDATE_ORDER_INVALID",
        )

    chosen_lines: List[bytes] = []
    events: List[Dict[str, Any]] = []
    for candidate_index, (line_no, event_id, resolution) in enumerate(resolved):
        raw_line = raw_lines[line_no - 1]
        if not raw_line.strip():
            raise CandidatePreparationError("candidate source line %d is blank" % line_no, "CANDIDATE_LINE_EMPTY")
        try:
            raw = json.loads(raw_line.decode("utf-8"))
        except Exception as exc:
            raise CandidatePreparationError("candidate source line %d is not UTF-8 JSON: %s" % (line_no, exc), "CANDIDATE_LINE_INVALID") from exc
        if not isinstance(raw, dict):
            raise CandidatePreparationError("candidate source line %d is not a JSON object" % line_no, "CANDIDATE_LINE_INVALID")
        event_type = raw.get("Type")
        replayer_type = {"ScriptInfo": "script_info", "Script": "script", "Monkey": "monkey"}.get(event_type)
        if not replayer_type:
            raise CandidatePreparationError("candidate line %d has unsupported event Type=%r" % (line_no, event_type), "CANDIDATE_EVENT_TYPE_UNSUPPORTED")
        raw_boundary, raw_action, raw_prop_name = _derive_boundary_from_raw(raw)

        norm = norm_by_line.get(line_no) or norm_by_id.get(event_id)
        map_rec = map_by_line.get(line_no) or map_by_id.get(event_id)
        if norm is not None:
            if isinstance(norm.get("source_line_1based"), int) and norm.get("source_line_1based") != line_no:
                raise CandidatePreparationError("normalized metadata event %s line mismatch" % event_id, "CANDIDATE_METADATA_INVALID")
            boundary = norm.get("boundary")
            action = norm.get("action")
            pbt_id = norm.get("pbt_id")
            evidence_refs = dict(norm.get("evidence_refs") or {})
        else:
            boundary, action = raw_boundary, raw_action
            pbt_id = None
            evidence_refs = {"pre_xml": None, "post_xml": None, "screenshot": raw.get("Screenshot")}
        prop_name = raw_prop_name
        if map_rec and isinstance(map_rec.get("xml_mapping"), dict):
            mapping = map_rec["xml_mapping"]
            for key in ("pre_xml", "post_xml"):
                if not evidence_refs.get(key) and mapping.get(key):
                    evidence_refs[key] = mapping[key]
        if raw.get("Screenshot") and not evidence_refs.get("screenshot"):
            evidence_refs["screenshot"] = "screenshots/" + raw["Screenshot"] if not str(raw["Screenshot"]).startswith("screenshots/") else raw["Screenshot"]
        if boundary is None:
            raise CandidatePreparationError("cannot derive boundary for event %s (line %d)" % (event_id, line_no), "CANDIDATE_BOUNDARY_UNKNOWN")
        if boundary in ("pbt_start", "pbt_pass", "pbt_fail") and action is not None:
            raise CandidatePreparationError("boundary event %s unexpectedly has action %r" % (event_id, action), "CANDIDATE_BOUNDARY_INVALID")
        if boundary == "action" and not action:
            raise CandidatePreparationError("action event %s has no action method" % event_id, "CANDIDATE_ACTION_UNKNOWN")
        chosen_lines.append(raw_line)
        events.append({
            "event_id": event_id,
            "candidate_index": candidate_index,
            "source_line_1based": line_no,
            "event_type": event_type,
            "replayer_type": replayer_type,
            "boundary": boundary,
            "action": action,
            "pbt_id": pbt_id,
            "prop_name": prop_name,
            "monkey_steps_count": raw.get("MonkeyStepsCount"),
            "raw_line_sha256": _sha256_bytes(raw_line),
            "raw_line_bytes": len(raw_line),
            "record_evidence_refs": evidence_refs,
            "event_resolution": resolution,
        })

    candidate_bytes = b"".join(chosen_lines)
    candidate_sha = _sha256_bytes(candidate_bytes)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(candidate_bytes)
    action_count = sum(1 for event in events if event["boundary"] == "action")
    return {
        "path": str(out_path),
        "relative_path": "candidate.jsonl",
        "sha256": candidate_sha,
        "bytes": len(candidate_bytes),
        "line_count": len(events),
        "action_count": action_count,
        "boundary_count": len(events) - action_count,
        "source_lines": source_lines,
        "event_ids": [event["event_id"] for event in events],
        "mock_candidate": mock_candidate,
        "candidate_keep_path": str(candidate_keep_path),
        "candidate_keep_sha256": keep_sha,
        "candidate_keep": keep_ids,
        "candidate_adapter": adapter,
        "candidate_keep_document": keep_doc,
        "uploaded_package_dir": str(uploaded_package_dir),
        "steps_log_path": str(steps_path),
        "steps_log_sha256": steps_sha,
        "normalized_path": str(normalized_path) if normalized_path.is_file() else None,
        "normalized_sha256": normalized_sha,
        "source_map_path": str(source_map_path) if source_map_path.is_file() else None,
        "source_map_sha256": source_map_sha,
        "events": events,
        "derivation_policy": "dynamic: keep ids -> uploaded package events; non-empty, exists, source-order, duplicate-free; no fixed event count/hash/line range/MonkeyStepsCount",
    }
