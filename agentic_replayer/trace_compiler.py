from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .errors import TraceValidationError, UnsupportedActionError
from .trace_schema import TraceEvent

SUPPORTED_ACTIONS = frozenset({"click", "setText"})


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _reject_constant(value: str) -> None:
    raise TraceValidationError(f"non-finite JSON number is forbidden: {value}")


def _parse_line(line: str, line_number: int) -> Any:
    try:
        return json.loads(line, parse_constant=_reject_constant)
    except (json.JSONDecodeError, UnicodeError) as exc:
        raise TraceValidationError(f"invalid candidate JSONL at physical line {line_number}: {exc}") from exc


def compile_trace_bytes(raw: bytes) -> tuple[TraceEvent, ...]:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise TraceValidationError("candidate trace must be UTF-8") from exc
    lines = [(number, line) for number, line in enumerate(text.splitlines(), 1) if line.strip()]
    if not lines:
        raise TraceValidationError("candidate trace is empty")

    events: list[TraceEvent] = []
    seen_ids: set[str] = set()
    for physical_line, line in lines:
        try:
            event = TraceEvent.from_dict(_parse_line(line, physical_line))
        except TraceValidationError as exc:
            raise TraceValidationError(f"physical line {physical_line}: {exc}", code=exc.code) from exc
        if event.event_id in seen_ids:
            raise TraceValidationError(f"duplicate event_id: {event.event_id}", code="DUPLICATE_EVENT_ID")
        seen_ids.add(event.event_id)
        if event.is_action and event.action not in SUPPORTED_ACTIONS:
            raise UnsupportedActionError(
                f"event {event.event_id} uses unsupported action {event.action!r}",
                code="UNSUPPORTED_ACTION",
            )
        if event.action == "click" and event.payload:
            raise TraceValidationError(f"event {event.event_id}: click payload must be empty", code="INVALID_PAYLOAD")
        if event.action == "setText":
            if set(event.payload) != {"text"} or not isinstance(event.payload["text"], str):
                raise TraceValidationError(
                    f"event {event.event_id}: setText payload must contain only string text",
                    code="INVALID_PAYLOAD",
                )
        events.append(event)
    return tuple(events)


def compile_trace_file(path: str | Path) -> tuple[tuple[TraceEvent, ...], bytes]:
    raw = Path(path).read_bytes()
    return compile_trace_bytes(raw), raw


def canonical_jsonl(events: tuple[TraceEvent, ...]) -> bytes:
    lines = [json.dumps(event.to_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":")) for event in events]
    return ("\n".join(lines) + "\n").encode("utf-8")
