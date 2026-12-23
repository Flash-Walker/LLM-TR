from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .errors import TraceValidationError
from .trace_compiler import compile_trace_bytes
from .trace_schema import TraceEvent

DETAILED_XML = re.compile(r"^(\d+)-(\d{9})-(\d{5})\.xml$")
BASE_XML = re.compile(r"^(\d+)\.xml$")
EMPTY_HINTS = {
    "resource_id": None,
    "content_desc": None,
    "text": None,
    "class_name": None,
    "bounds": None,
}


class Kea2AdapterError(TraceValidationError):
    code = "KEA2_ADAPTER_ERROR"


@dataclass(frozen=True)
class Capture:
    step: int
    time_ms: int
    sequence: int
    relative_path: str
    sha256: str


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _event_id(trace_id: str, line: int) -> str:
    return f"{trace_id}-line-{line:06d}"


def _info(event: dict[str, Any]) -> dict[str, Any]:
    raw = event.get("Info")
    if not isinstance(raw, str) or not raw:
        raise Kea2AdapterError(f"line {event['_line']}: Info must be a non-empty JSON string")
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise Kea2AdapterError(f"line {event['_line']}: Info must decode to an object")
    return parsed


def _local_time_ms(event: dict[str, Any]) -> int:
    raw = event.get("Time")
    if not isinstance(raw, str):
        raise Kea2AdapterError(f"line {event['_line']}: Time must be a string")
    try:
        local = datetime.fromisoformat(raw) + timedelta(hours=8)
    except ValueError as exc:
        raise Kea2AdapterError(f"line {event['_line']}: invalid Time") from exc
    return ((local.hour * 60 + local.minute) * 60 + local.second) * 1000 + local.microsecond // 1000


def _filename_time_ms(value: str) -> int:
    hour, minute, second = int(value[0:2]), int(value[2:4]), int(value[4:6])
    millisecond = int(value[6:9])
    if hour > 23 or minute > 59 or second > 59:
        raise Kea2AdapterError(f"invalid XML capture time: {value}")
    return ((hour * 60 + minute) * 60 + second) * 1000 + millisecond


def _load_events(raw: bytes) -> list[dict[str, Any]]:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise Kea2AdapterError("steps.log must be UTF-8") from exc
    events = []
    for line_number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        event = json.loads(line)
        if not isinstance(event, dict):
            raise Kea2AdapterError(f"line {line_number}: event must be an object")
        event["_line"] = line_number
        events.append(event)
    if not events:
        raise Kea2AdapterError("steps.log is empty")
    return events


def _load_captures(package_dir: Path) -> tuple[list[Capture], dict[int, str]]:
    detailed: list[Capture] = []
    base: dict[int, str] = {}
    xml_dir = package_dir / "xml"
    for path in xml_dir.glob("*.xml"):
        match = DETAILED_XML.fullmatch(path.name)
        if match:
            detailed.append(Capture(
                step=int(match.group(1)),
                time_ms=_filename_time_ms(match.group(2)),
                sequence=int(match.group(3)),
                relative_path=f"xml/{path.name}",
                sha256=_sha256(path.read_bytes()),
            ))
            continue
        match = BASE_XML.fullmatch(path.name)
        if match:
            base[int(match.group(1))] = _sha256(path.read_bytes())
    if not detailed:
        raise Kea2AdapterError("no detailed Kea2 XML captures found")
    detailed.sort(key=lambda capture: capture.sequence)
    sequences = [capture.sequence for capture in detailed]
    if sequences != list(range(1, len(detailed) + 1)):
        raise Kea2AdapterError("XML capture sequence must be unique and consecutive from 1")
    by_step: dict[int, list[Capture]] = defaultdict(list)
    for capture in detailed:
        by_step[capture.step].append(capture)
    if set(base) != set(by_step):
        raise Kea2AdapterError("base XML steps and detailed XML steps differ")
    for step, captures in by_step.items():
        if base[step] != captures[-1].sha256:
            raise Kea2AdapterError(f"base {step}.xml does not equal the last detailed capture")
    return detailed, base


def _screenshot(event: dict[str, Any], package_dir: Path) -> str | None:
    name = event.get("Screenshot")
    if name is None:
        return None
    if not isinstance(name, str) or not name or Path(name).name != name:
        raise Kea2AdapterError(f"line {event['_line']}: unsafe Screenshot reference")
    if not (package_dir / "screenshots" / name).is_file():
        raise Kea2AdapterError(f"line {event['_line']}: Screenshot does not exist: {name}")
    return f"screenshots/{name}"


def _hints_from_widget(widget: Any) -> dict[str, Any]:
    hints = deepcopy(EMPTY_HINTS)
    if widget in (None, ""):
        return hints
    if not isinstance(widget, str):
        raise Kea2AdapterError("Monkey widget must be a JSON string")
    parsed = json.loads(widget)
    if not isinstance(parsed, dict):
        raise Kea2AdapterError("Monkey widget must decode to an object")
    mapping = {
        "resource-id": "resource_id",
        "content-desc": "content_desc",
        "text": "text",
        "class": "class_name",
        "bounds": "bounds",
    }
    for source, target in mapping.items():
        value = parsed.get(source)
        hints[target] = value if isinstance(value, str) and value else None
    return hints


def _hints_from_selector(selector: Any) -> dict[str, Any]:
    hints = deepcopy(EMPTY_HINTS)
    if not isinstance(selector, dict):
        return hints
    mapping = {
        "resourceId": "resource_id",
        "contentDesc": "content_desc",
        "text": "text",
        "className": "class_name",
    }
    for source, target in mapping.items():
        value = selector.get(source)
        hints[target] = value if isinstance(value, str) and value else None
    bounds = selector.get("bounds")
    if isinstance(bounds, str) and bounds:
        hints["bounds"] = bounds
    elif isinstance(bounds, dict) and all(isinstance(bounds.get(key), int) for key in ("left", "top", "right", "bottom")):
        hints["bounds"] = f"[{bounds['left']},{bounds['top']}][{bounds['right']},{bounds['bottom']}]"
    return hints


def _normalize_action(event: dict[str, Any]) -> tuple[str, str | None, dict[str, Any], dict[str, Any], str]:
    event_type = event.get("Type")
    info = _info(event)
    if event_type == "Monkey":
        action = info.get("act")
        if not isinstance(action, str) or not action:
            raise Kea2AdapterError(f"line {event['_line']}: Monkey act must be non-empty")
        normalized_action = action.lower()
        payload: dict[str, Any] = {}
        if "TEXT" in action.upper() and isinstance(info.get("text"), str):
            payload = {"text": info["text"]}
        return "action", normalized_action, payload, _hints_from_widget(info.get("widget")), "MONKEY_EVENT_CAPTURE"
    if event_type == "Script":
        method = info.get("method")
        params = info.get("params")
        if not isinstance(method, str) or not method or not isinstance(params, list):
            raise Kea2AdapterError(f"line {event['_line']}: invalid Script method or params")
        if method == "setText":
            if len(params) != 2 or not isinstance(params[1], str):
                raise Kea2AdapterError(f"line {event['_line']}: invalid setText params")
            return "action", "setText", {"text": params[1]}, _hints_from_selector(params[0]), "PBT_BOUNDARY_CONTEXT_ONLY"
        if method == "pressKey":
            if len(params) != 1 or not isinstance(params[0], str):
                raise Kea2AdapterError(f"line {event['_line']}: invalid pressKey params")
            return "action", "pressKey", {"key": params[0]}, deepcopy(EMPTY_HINTS), "PBT_BOUNDARY_CONTEXT_ONLY"
        return "action", method, {"jsonrpc_params": deepcopy(params)}, deepcopy(EMPTY_HINTS), "PBT_BOUNDARY_CONTEXT_ONLY"
    if event_type == "ScriptInfo":
        state = info.get("state")
        boundaries = {"start": "pbt_start", "pass": "pbt_pass", "fail": "pbt_fail"}
        if state not in boundaries:
            raise Kea2AdapterError(f"line {event['_line']}: unsupported ScriptInfo state {state!r}")
        kind = "PBT_START_CAPTURE" if state == "start" else "PBT_END_CAPTURE"
        return boundaries[state], None, {}, deepcopy(EMPTY_HINTS), kind
    raise Kea2AdapterError(f"line {event['_line']}: unsupported Kea2 Type {event_type!r}")


def organize_trace(package_dir: str | Path, trace_id: str, output_dir: str | Path) -> dict[str, Any]:
    package_dir = Path(package_dir).resolve()
    output_dir = Path(output_dir).resolve()
    source_bytes = (package_dir / "steps.log").read_bytes()
    events = _load_events(source_bytes)
    captures, _ = _load_captures(package_dir)
    captures_by_step: dict[int, list[Capture]] = defaultdict(list)
    for capture in captures:
        captures_by_step[capture.step].append(capture)

    monkey_post: dict[int, Capture] = {}
    for event in events:
        if event.get("Type") != "Monkey":
            continue
        step = event.get("MonkeyStepsCount")
        if isinstance(step, bool) or not isinstance(step, int) or step < 1:
            raise Kea2AdapterError(f"line {event['_line']}: invalid MonkeyStepsCount")
        candidates = captures_by_step.get(step, [])
        if not candidates:
            raise Kea2AdapterError(f"line {event['_line']}: no XML capture for Monkey step {step}")
        capture = candidates[0]
        if capture.time_ms < _local_time_ms(event):
            raise Kea2AdapterError(f"line {event['_line']}: Monkey capture predates the event")
        monkey_post[step] = capture

    normalized_events: list[dict[str, Any]] = []
    source_map: list[dict[str, Any]] = []
    contexts: dict[int, dict[str, Any]] = {}
    unresolved: list[dict[str, Any]] = []
    rounds: list[dict[str, Any]] = []
    open_round: dict[str, Any] | None = None
    pbt_counter = 0

    for source_idx, event in enumerate(events):
        line = event["_line"]
        event_id = _event_id(trace_id, line)
        event_type = event.get("Type")
        boundary, action, payload, hints, mapping_kind = _normalize_action(event)
        monkey_steps = event.get("MonkeyStepsCount")
        if isinstance(monkey_steps, bool) or not isinstance(monkey_steps, int) or monkey_steps < 0:
            raise Kea2AdapterError(f"line {line}: invalid MonkeyStepsCount")
        screenshot = _screenshot(event, package_dir)
        evidence = {"pre_xml": None, "post_xml": None, "screenshot": screenshot}
        context: dict[str, Any] = {
            "status": mapping_kind,
            "event_level_xml_available": False,
            "pbt_start_xml": None,
            "pbt_end_xml": None,
        }
        pbt_id = open_round["pbt_id"] if open_round is not None else None

        if event_type == "Monkey":
            post = monkey_post[monkey_steps]
            pre = captures[post.sequence - 2] if post.sequence >= 2 else None
            # If an earlier boundary capture is unresolved, do not claim that an
            # older XML is the exact immediate pre-state of this Monkey action.
            pre_is_unresolved = bool(unresolved)
            evidence["pre_xml"] = pre.relative_path if pre and not pre_is_unresolved else None
            evidence["post_xml"] = post.relative_path
            context.update({
                "event_level_xml_available": True,
                "pre_xml": evidence["pre_xml"],
                "pre_xml_unresolved": pre_is_unresolved,
                "post_xml": evidence["post_xml"],
                "post_capture_sequence": post.sequence,
            })
        elif event_type == "ScriptInfo":
            info = _info(event)
            state = info["state"]
            step_captures = captures_by_step.get(monkey_steps, [])
            if state == "start":
                if open_round is not None:
                    raise Kea2AdapterError(f"line {line}: nested PBT start")
                pbt_counter += 1
                pbt_id = f"pbt-{pbt_counter:02d}"
                eligible = [capture for capture in step_captures if capture.time_ms <= _local_time_ms(event)]
                start_capture = eligible[-1] if eligible else None
                if start_capture is None:
                    unresolved.append({"event_id": event_id, "source_line": line, "reason": "PBT_START_XML_NOT_FOUND"})
                else:
                    evidence["pre_xml"] = start_capture.relative_path
                    context.update({
                        "event_level_xml_available": True,
                        "pre_xml": start_capture.relative_path,
                        "capture_sequence": start_capture.sequence,
                    })
                open_round = {
                    "pbt_id": pbt_id,
                    "start_line": line,
                    "start_capture": start_capture,
                    "script_lines": [],
                }
            else:
                if open_round is None:
                    raise Kea2AdapterError(f"line {line}: PBT end without start")
                start_capture = open_round["start_capture"]
                eligible = [
                    capture for capture in step_captures
                    if start_capture is not None
                    and capture.sequence > start_capture.sequence
                    and capture.time_ms >= _local_time_ms(event)
                ]
                end_capture = eligible[0] if eligible else None
                if end_capture is None:
                    unresolved.append({"event_id": event_id, "source_line": line, "reason": "PBT_END_XML_NOT_FOUND"})
                else:
                    evidence["post_xml"] = end_capture.relative_path
                    context.update({
                        "event_level_xml_available": True,
                        "post_xml": end_capture.relative_path,
                        "capture_sequence": end_capture.sequence,
                    })
                for script_line in open_round["script_lines"]:
                    contexts[script_line].update({
                        "pbt_start_xml": start_capture.relative_path if start_capture else None,
                        "pbt_end_xml": end_capture.relative_path if end_capture else None,
                    })
                rounds.append({
                    "pbt_id": open_round["pbt_id"],
                    "start_line": open_round["start_line"],
                    "end_line": line,
                    "state": state,
                    "start_xml": start_capture.relative_path if start_capture else None,
                    "end_xml": end_capture.relative_path if end_capture else None,
                    "script_lines": list(open_round["script_lines"]),
                })
                open_round = None
        elif event_type == "Script":
            if open_round is None:
                unresolved.append({"event_id": event_id, "source_line": line, "reason": "SCRIPT_WITHOUT_PBT_CONTEXT"})
            else:
                open_round["script_lines"].append(line)

        normalized = {
            "schema_version": "ar-event-1",
            "event_id": event_id,
            "source_line_1based": line,
            "source_idx_0based": source_idx,
            "monkey_steps_count": monkey_steps,
            "pbt_id": pbt_id,
            "boundary": boundary,
            "action": action,
            "payload": payload,
            "locator_hints": hints,
            "evidence_refs": evidence,
        }
        TraceEvent.from_dict(normalized)
        normalized_events.append(normalized)
        contexts[line] = context
        source_map.append({
            "event_id": event_id,
            "source_line_1based": line,
            "source_idx_0based": source_idx,
            "source_event": {key: deepcopy(value) for key, value in event.items() if key != "_line"},
            "xml_mapping": deepcopy(context),
        })

    if open_round is not None:
        raise Kea2AdapterError("trace ends with an unterminated PBT")

    # The per-Script boundary context is finalized only when its PBT ends.
    for record in source_map:
        if record["source_event"].get("Type") == "Script":
            line = record["source_line_1based"]
            record["xml_mapping"] = deepcopy(contexts[line])

    normalized_bytes = ("\n".join(
        json.dumps(event, ensure_ascii=False, separators=(",", ":")) for event in normalized_events
    ) + "\n").encode("utf-8")
    source_map_bytes = ("\n".join(
        json.dumps(record, ensure_ascii=False, separators=(",", ":")) for record in source_map
    ) + "\n").encode("utf-8")

    # Losslessness checks compare actual serialized artifacts, not only in-memory objects.
    reloaded_map = [json.loads(line) for line in source_map_bytes.decode("utf-8").splitlines()]
    original_without_lines = [
        {key: value for key, value in event.items() if key != "_line"} for event in events
    ]
    if [record["source_event"] for record in reloaded_map] != original_without_lines:
        raise Kea2AdapterError("source map does not preserve every raw event")
    if len(normalized_events) != len(events):
        raise Kea2AdapterError("normalized event count differs from source")
    for source, normalized in zip(events, normalized_events):
        if normalized["source_line_1based"] != source["_line"]:
            raise Kea2AdapterError("source line order changed")
        if normalized["monkey_steps_count"] != source["MonkeyStepsCount"]:
            raise Kea2AdapterError("MonkeyStepsCount changed")
        if source.get("Type") == "Script" and _info(source).get("method") == "setText":
            if normalized["payload"] != {"text": _info(source)["params"][1]}:
                raise Kea2AdapterError("setText payload changed")

    try:
        compile_trace_bytes(normalized_bytes)
    except TraceValidationError as exc:
        p0_compile = {"executable": False, "status": "INVALID_TRACE", "error_code": exc.code, "message": str(exc)}
    else:
        p0_compile = {"executable": True, "status": "COMPILABLE", "error_code": None, "message": None}

    if output_dir.exists() and any(output_dir.iterdir()):
        raise Kea2AdapterError(f"refusing to overwrite non-empty output directory: {output_dir}")
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "source.steps.log").write_bytes(source_bytes)
    (output_dir / "normalized.jsonl").write_bytes(normalized_bytes)
    (output_dir / "source_map.jsonl").write_bytes(source_map_bytes)

    unsupported = Counter(
        event["action"] for event in normalized_events
        if event["boundary"] == "action" and event["action"] not in {"click", "setText"}
    )
    coordinate_clicks = sum(
        event["action"] == "click" and "jsonrpc_params" in event["payload"]
        for event in normalized_events
    )
    report = {
        "schema": "ar-kea2-organization-1",
        "status": "ORGANIZED_OFFLINE",
        "trace_id": trace_id,
        "source_package": str(package_dir),
        "source_steps_sha256": _sha256(source_bytes),
        "events": len(events),
        "event_types": dict(Counter(event.get("Type") for event in events)),
        "normalized_events": len(normalized_events),
        "source_map_events": len(source_map),
        "normalized_sha256": _sha256(normalized_bytes),
        "source_map_sha256": _sha256(source_map_bytes),
        "lossless_checks_passed": True,
        "xml_captures": {
            "base": len(captures_by_step),
            "detailed": len(captures),
            "base_equals_last_detailed_for_every_step": True,
            "monkey_event_level_mappings": len(monkey_post),
            "pbt_rounds": len(rounds),
            "script_boundary_contexts": sum(event.get("Type") == "Script" for event in events),
            "script_event_level_xml": 0,
            "unresolved": unresolved,
        },
        "pbt_rounds_detail": rounds,
        "unsupported_actions_retained": dict(unsupported),
        "coordinate_payload_click_events": coordinate_clicks,
        "p0_compile": p0_compile,
        "evidence_root": str(package_dir),
        "evidence_paths_in_normalized_trace_are_relative_to_evidence_root": True,
        "scope": "offline organization only; no device, network, model, or replay",
    }
    report_bytes = (json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    (output_dir / "organization_report.json").write_bytes(report_bytes)
    return report
