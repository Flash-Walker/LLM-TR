"""LLM reducer: prompt/model adapter + deterministic keep-list validator.

This module implements the reducer flow:

* prompt template rendering (``prompts/reducer_prompt_v1.txt``),
* a pluggable model-adapter protocol plus a deterministic offline mock adapter
  (the default), and an explicit, lazily-imported real-model adapter
  (LT-WO-16A; ``--adapter real-model --allow-real-model`` + external config),
* strict JSON keep-list parsing,
* deterministic validation: out-of-bounds IDs, duplicates, out-of-order IDs,
  lost anchors, plus two guardrails (must keep an action event; any kept PBT
  round must keep at least one boundary marker of that round),
* artifact writing: ``candidate_keep.json`` + ``validation.json`` (and the
  rendered prompt / raw response for audit); real calls additionally write
  ``reducer_model_call.json``.

The default remains the offline mock: it never imports the network-capable
adapter module, reads external configuration or calls a model.  LT-WO-16A does
not perform any real model/network call; real calls require explicit
authorization and external configuration (LT-WO-16B is pending such
authorization).
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Protocol, Sequence

try:  # script/import-path usage (platform/backend on sys.path)
    from contract_validation import validate_instance
    from graph_builder import (
        ROOT,
        canonical_json_bytes,
        read_jsonl,
        sha256_bytes,
        sha256_file,
    )
except ImportError:  # pragma: no cover - package-style fallback
    from .contract_validation import validate_instance
    from .graph_builder import (
        ROOT,
        canonical_json_bytes,
        read_jsonl,
        sha256_bytes,
        sha256_file,
    )

PROMPT_VERSION = "reducer-prompt-v1"
PROMPT_TEMPLATE_PATH = Path(__file__).resolve().parent / "prompts" / "reducer_prompt_v1.txt"
CANDIDATE_SCHEMA = "llm-tr-candidate-keep-1"
VALIDATION_SCHEMA = "llm-tr-keep-validation-1"
DEFAULT_NORMALIZED = ROOT / "experiments" / "wiki_rename102_v2" / "organized" / "normalized.jsonl"
DEFAULT_CANONICAL = ROOT / "experiments" / "wiki_rename102_v2" / "canonical.json"
DEFAULT_GRAPH = ROOT / "runs" / "graph_smoke_v1" / "graph.json"
DEFAULT_OUTPUT_DIR = ROOT / "runs" / "graph_smoke_v1"
DEFAULT_CONTRACT = ROOT / "contracts" / "graph-1.schema.json"
# Corrected app baseline (manifest 2.12.0/149 is known-wrong metadata; see
# docs/sample_metadata_erratum_v1.md).  The prompt never repeats the wrong value.
APP_BASELINE = "org.wikipedia.alpha 2.7.50550-alpha-2025-11-17 (versionCode 50550)"

ALLOWED_BOUNDARIES = ("action", "pbt_start", "pbt_pass", "pbt_fail")
PBT_BOUNDARY_ROLES = ("pbt_start", "pbt_pass", "pbt_fail")
PROMPT_ARTIFACT = "reducer_prompt.txt"
RAW_RESPONSE_ARTIFACT = "reducer_raw_response.txt"
CANDIDATE_ARTIFACT = "candidate_keep.json"
VALIDATION_ARTIFACT = "validation.json"
# LT-WO-16A: written only when a real-model reducer call is made; mock/default
# runs remain byte-compatible and never emit this artifact.
MODEL_CALL_ARTIFACT = "reducer_model_call.json"
REAL_MODEL_ADAPTER_NAME = "real-model"
MOCK_SCOPE = "Offline deterministic keep-list validation only; no replay, Oracle verdict, device or model call."
REAL_MODEL_SCOPE = (
    "Deterministic keep-list validation only; a real model reducer call occurred "
    "(see reducer_model_call.json); no replay, Oracle verdict or device operation."
)

_FENCE_RE = re.compile(r"```(?:json|JSON)?\s*(.*?)```", re.DOTALL)


class ReducerError(RuntimeError):
    """Raised for reducer configuration/input errors (not candidate validation)."""

    def __init__(self, message: str, *, code: str = "REDUCER_ERROR", details: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.details = details


# --------------------------------------------------------------------------- #
# Data structures
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Anchor:
    event_id: str
    role: str
    source_line_1based: int
    event_type: str
    action: str | None
    pbt_id: str | None
    coverage: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "role": self.role,
            "source_line_1based": self.source_line_1based,
            "event_type": self.event_type,
            "action": self.action,
            "pbt_id": self.pbt_id,
            "coverage": self.coverage,
        }


@dataclass(frozen=True)
class ParsedModelOutput:
    ok: bool
    keep: list[str] | None
    rationale: str | None
    raw_output: str
    format: str
    error: dict[str, Any] | None

    def to_parse_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "format": self.format, "error": self.error}


class ReducerModelAdapter(Protocol):
    """Protocol for reducer model adapters.

    The default is always the offline mock.  A real adapter (LT-WO-16A) is only
    accepted when explicitly selected *and* ``allow_real_model=True``; it may
    expose an allowlisted ``get_last_call()`` / ``last_call`` record.
    """

    name: str
    kind: str
    provider: str
    model: str
    is_mock: bool

    def generate(self, prompt: str, *, context: Mapping[str, Any]) -> str: ...


@dataclass
class ReducerEvaluation:
    trace_id: str
    graph_sha256: str
    prompt: str
    prompt_sha256: str
    raw_output: str
    candidate: dict[str, Any]
    validation: dict[str, Any]
    event_rows: list[dict[str, Any]]
    anchors: list[Anchor]
    anchor_source: str
    call_metadata: dict[str, Any] | None = None


@dataclass
class ReducerOutcome:
    evaluation: ReducerEvaluation
    out_dir: Path | None
    prompt_path: Path | None
    raw_response_path: Path | None
    candidate_path: Path | None
    validation_path: Path | None
    candidate_sha256: str | None
    validation_sha256: str | None
    model_call_path: Path | None = None
    model_call_sha256: str | None = None
    call_metadata: dict[str, Any] | None = None


# --------------------------------------------------------------------------- #
# Adapters: default mock; real-model adapter is lazy-imported + explicit opt-in
# --------------------------------------------------------------------------- #


class MockTargetRoundAdapter:
    """Deterministic offline stand-in: keep every event of the anchor PBT round(s).

    This is NOT a model judgment.  It exists so the reducer pipeline, parser and
    validator can be exercised end to end without calling a real model.
    """

    name = "mock-target-round"
    kind = "mock"
    provider = "offline-mock"
    model = "mock-target-round-v1"
    is_mock = True

    def generate(self, prompt: str, *, context: Mapping[str, Any]) -> str:
        rows: Sequence[Mapping[str, Any]] = context["events"]
        anchors: Sequence[Anchor] = context["anchors"]
        anchor_ids = {anchor.event_id for anchor in anchors}
        target_rounds: list[str] = []
        for anchor in anchors:
            if anchor.pbt_id and anchor.pbt_id not in target_rounds:
                target_rounds.append(anchor.pbt_id)
        if target_rounds:
            keep_ids = {row["event_id"] for row in rows if row.get("pbt_id") in target_rounds}
            rationale = (
                "Mock target-round strategy: keep all events of the PBT round(s) containing the required "
                f"anchors ({', '.join(target_rounds)}), plus any anchor outside those rounds. "
                "Deterministic offline mock, not a real model judgment."
            )
        else:
            keep_ids = set()
            rationale = (
                "Mock target-round strategy: no PBT round anchors found; keep only the required anchors. "
                "Deterministic offline mock, not a real model judgment."
            )
        keep_ids |= anchor_ids
        ordered = [row["event_id"] for row in rows if row["event_id"] in keep_ids]
        return json.dumps({"keep": ordered, "rationale": rationale}, ensure_ascii=False)


class StubAdapter:
    """Test adapter returning a fixed raw response (never used by the CLI)."""

    kind = "mock"
    provider = "offline-test"
    is_mock = True

    def __init__(self, raw_output: str, *, name: str = "stub-test", model: str = "stub-test-v1") -> None:
        self.name = name
        self.model = model
        self.raw_output = raw_output

    def generate(self, prompt: str, *, context: Mapping[str, Any]) -> str:
        return self.raw_output


def _adapter_metadata(adapter: ReducerModelAdapter) -> dict[str, Any]:
    return {
        "name": str(getattr(adapter, "name", type(adapter).__name__)),
        "kind": str(getattr(adapter, "kind", "mock")),
        "provider": str(getattr(adapter, "provider", "offline")),
        "model": str(getattr(adapter, "model", getattr(adapter, "name", "unknown"))),
        "mock": bool(getattr(adapter, "is_mock", True)),
    }


# --------------------------------------------------------------------------- #
# Graph / trace loading and event rows
# --------------------------------------------------------------------------- #


def load_graph_file(
    graph_path: str | Path = DEFAULT_GRAPH,
    *,
    contract_path: str | Path = DEFAULT_CONTRACT,
) -> tuple[dict[str, Any], str, str]:
    """Load and schema-validate graph.json; return (graph, sha256_of_file_bytes, schema_sha256)."""

    path = Path(graph_path)
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ReducerError(f"cannot read graph file {path}: {exc}", code="GRAPH_READ_ERROR") from exc
    try:
        graph = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ReducerError(f"graph file {path} is not valid JSON: {exc}", code="GRAPH_JSON_ERROR") from exc
    if not isinstance(graph, dict):
        raise ReducerError(f"graph file {path} must contain a JSON object", code="GRAPH_SCHEMA_ERROR")
    contract_file = Path(contract_path)
    try:
        contract_raw = contract_file.read_bytes()
        contract = json.loads(contract_raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ReducerError(f"cannot load contract schema {contract_file}: {exc}", code="CONTRACT_READ_ERROR") from exc
    errors = validate_instance(graph, contract)
    if errors:
        raise ReducerError(
            "graph.json does not conform to contracts/graph-1.schema.json",
            code="GRAPH_INVALID",
            details=[str(error) for error in errors[:10]],
        )
    return graph, sha256_bytes(raw), sha256_bytes(contract_raw)


def build_event_rows(graph: Mapping[str, Any], events: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Join graph event_state with normalized trace events into prompt/validation rows."""

    graph_entries = graph.get("event_state")
    if not isinstance(graph_entries, list) or not graph_entries:
        raise ReducerError("graph.json has no event_state entries", code="GRAPH_SCHEMA_ERROR")
    events_by_id: dict[str, Mapping[str, Any]] = {}
    for event in events:
        event_id = event.get("event_id")
        if not isinstance(event_id, str) or not event_id:
            raise ReducerError("normalized trace event has no event_id", code="TRACE_SCHEMA_ERROR")
        if event_id in events_by_id:
            raise ReducerError(f"duplicate event_id in normalized trace: {event_id}", code="TRACE_SCHEMA_ERROR")
        events_by_id[event_id] = event
    if len(events_by_id) != len(graph_entries):
        raise ReducerError(
            f"event count mismatch: normalized trace has {len(events_by_id)}, graph event_state has {len(graph_entries)}",
            code="GRAPH_TRACE_MISMATCH",
        )

    coverage = graph.get("coverage") or {}
    coverage_lists = {
        "event_level": list(coverage.get("event_level_events") or []),
        "boundary_only": list(coverage.get("boundary_only_events") or []),
        "missing": list(coverage.get("missing_events") or []),
    }
    flat_coverage = [event_id for values in coverage_lists.values() for event_id in values]
    if len(flat_coverage) != len(set(flat_coverage)) or set(flat_coverage) != {entry["event_id"] for entry in graph_entries}:
        raise ReducerError("graph coverage lists do not partition event_state", code="GRAPH_COVERAGE_INCONSISTENT")

    rows: list[dict[str, Any]] = []
    previous_line = 0
    for entry in graph_entries:
        event_id = entry.get("event_id")
        event = events_by_id.get(event_id)
        if event is None:
            raise ReducerError(f"graph event {event_id!r} is missing from the normalized trace", code="GRAPH_TRACE_MISMATCH")
        line = entry.get("source_line_1based")
        if event.get("source_line_1based") != line:
            raise ReducerError(f"{event_id}: source_line mismatch between graph and normalized trace", code="GRAPH_TRACE_MISMATCH")
        if event.get("pbt_id") != entry.get("pbt_id"):
            raise ReducerError(f"{event_id}: pbt_id mismatch between graph and normalized trace", code="GRAPH_TRACE_MISMATCH")
        if not isinstance(line, int) or line < previous_line:
            raise ReducerError(f"{event_id}: graph event_state is not ordered by source_line_1based", code="GRAPH_ORDER_ERROR")
        previous_line = line
        boundary = event.get("boundary")
        if boundary not in ALLOWED_BOUNDARIES:
            raise ReducerError(f"{event_id}: unsupported boundary {boundary!r}", code="TRACE_SCHEMA_ERROR")
        rows.append(
            {
                "event_id": event_id,
                "source_line_1based": line,
                "event_type": entry.get("event_type"),
                "boundary": boundary,
                "action": event.get("action"),
                "pbt_id": entry.get("pbt_id"),
                "coverage": entry.get("coverage"),
                "state_id": entry.get("state_id"),
                "pre_state_id": entry.get("pre_state_id"),
                "post_state_id": entry.get("post_state_id"),
                "payload": event.get("payload") if isinstance(event.get("payload"), Mapping) else {},
                "locator_hints": event.get("locator_hints") if isinstance(event.get("locator_hints"), Mapping) else {},
            }
        )
    return rows


# --------------------------------------------------------------------------- #
# Anchors
# --------------------------------------------------------------------------- #


def _anchor_from_row(row: Mapping[str, Any], role: str) -> Anchor:
    return Anchor(
        event_id=str(row["event_id"]),
        role=role,
        source_line_1based=int(row["source_line_1based"]),
        event_type=str(row["event_type"]),
        action=row.get("action"),
        pbt_id=row.get("pbt_id"),
        coverage=str(row["coverage"]),
    )


def resolve_anchors(
    rows: Sequence[Mapping[str, Any]],
    canonical: Mapping[str, Any] | None = None,
    *,
    explicit: Sequence[str] | None = None,
) -> tuple[list[Anchor], str]:
    """Resolve required anchor events and the anchor source.

    Priority: explicit IDs > canonical third-round anchors > first trace event.
    """

    row_by_id = {row["event_id"]: row for row in rows}
    row_by_line = {row["source_line_1based"]: row for row in rows}

    if explicit:
        anchor_ids: list[str] = []
        for raw in explicit:
            anchor_id = str(raw).strip()
            if anchor_id and anchor_id not in anchor_ids:
                anchor_ids.append(anchor_id)
        if anchor_ids:
            unknown = [anchor_id for anchor_id in anchor_ids if anchor_id not in row_by_id]
            if unknown:
                raise ReducerError(f"unknown explicit anchor event id(s): {unknown}", code="ANCHOR_UNKNOWN", details=unknown)
            anchors = [_anchor_from_row(row_by_id[anchor_id], "explicit") for anchor_id in anchor_ids]
            anchors.sort(key=lambda anchor: (anchor.source_line_1based, anchor.event_id))
            return anchors, "explicit"

    target = (canonical or {}).get("target") or {}
    key_line = target.get("third_round_source_line_1based")
    fail_line = target.get("third_round_fail_boundary_line_1based")
    if isinstance(key_line, int) and isinstance(fail_line, int):
        key_row = row_by_line.get(key_line)
        fail_row = row_by_line.get(fail_line)
        if key_row is None or fail_row is None:
            raise ReducerError(
                f"canonical target anchors (lines {key_line}, {fail_line}) do not exist in the trace",
                code="ANCHOR_DERIVATION_FAILED",
            )
        if key_row.get("action") is None:
            raise ReducerError(f"canonical key-input anchor line {key_line} is not an action event", code="ANCHOR_DERIVATION_FAILED")
        if fail_row.get("boundary") not in ("pbt_fail", "pbt_pass"):
            raise ReducerError(
                f"canonical fail-boundary anchor line {fail_line} has boundary {fail_row.get('boundary')!r}",
                code="ANCHOR_DERIVATION_FAILED",
            )
        round_start = None
        for row in rows:
            if (
                row.get("boundary") == "pbt_start"
                and row.get("pbt_id") == key_row.get("pbt_id")
                and row["source_line_1based"] <= key_row["source_line_1based"]
            ):
                if round_start is None or row["source_line_1based"] > round_start["source_line_1based"]:
                    round_start = row
        if round_start is None:
            raise ReducerError(
                f"no enclosing pbt_start marker found for key-input line {key_line} (pbt_id={key_row.get('pbt_id')!r})",
                code="ANCHOR_DERIVATION_FAILED",
            )
        anchors = [
            _anchor_from_row(round_start, "round_start"),
            _anchor_from_row(key_row, "key_input"),
            _anchor_from_row(fail_row, "fail_boundary"),
        ]
        anchors.sort(key=lambda anchor: (anchor.source_line_1based, anchor.event_id))
        return anchors, "canonical_target_round"

    if not rows:
        raise ReducerError("cannot derive anchors from an empty trace", code="ANCHOR_DERIVATION_FAILED")
    return [_anchor_from_row(rows[0], "trace_start")], "default_trace_start"


# --------------------------------------------------------------------------- #
# Prompt rendering
# --------------------------------------------------------------------------- #


def _compact_json(value: Any, limit: int = 260) -> str:
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if len(text) > limit:
        return text[: limit - 1] + "…"
    return text


def _target_context(canonical: Mapping[str, Any] | None) -> tuple[str, str, list[str]]:
    target = (canonical or {}).get("target") or {}
    property_name = target.get("property") or "Wikipedia_RenameListTest.test_rename_list"
    bug = target.get("violation") or "A renamed reading-list title containing '<' is displayed as a truncated prefix on the Saved page."
    failing_inputs = target.get("recorded_failing_inputs")
    if not isinstance(failing_inputs, list) or not failing_inputs:
        failing_inputs = [":xXL<2+-", "f}&(<%xW"]
    return str(property_name), str(bug), [str(item) for item in failing_inputs]


def _graph_summary(graph: Mapping[str, Any], rows: Sequence[Mapping[str, Any]]) -> str:
    event_state = graph.get("event_state") or []
    nodes = graph.get("nodes") or []
    edges = graph.get("edges") or []
    self_loops = graph.get("self_loops") or []
    coverage = graph.get("coverage") or {}
    by_type = coverage.get("by_event_type") or {}
    action_count = sum(1 for row in rows if row.get("boundary") == "action")
    lines = [
        f"- trace_id={graph.get('trace_id')}; events={len(event_state)} (action={action_count}, non-action={len(event_state) - action_count}); nodes={len(nodes)}; edges={len(edges)} (transitions={sum(edge.get('count', 0) for edge in edges)}); self_loops={len(self_loops)} (transitions={sum(loop.get('count', 0) for loop in self_loops)}).",
        f"- coverage all events: event_level={len(coverage.get('event_level_events') or [])}, boundary_only={len(coverage.get('boundary_only_events') or [])}, missing={len(coverage.get('missing_events') or [])}.",
    ]
    action_rows = [row for row in rows if row.get("boundary") == "action"]
    action_level = sum(1 for row in action_rows if row.get("coverage") == "event_level")
    action_boundary = sum(1 for row in action_rows if row.get("coverage") == "boundary_only")
    action_missing = sum(1 for row in action_rows if row.get("coverage") == "missing")
    lines.append(f"- coverage action events: event_level={action_level}, boundary_only={action_boundary}, missing={action_missing}.")
    for event_type in ("Monkey", "Script", "ScriptInfo"):
        counts = by_type.get(event_type) or {}
        lines.append(
            f"- {event_type}: total={counts.get('total', 0)}, event_level={counts.get('event_level', 0)}, "
            f"boundary_only={counts.get('boundary_only', 0)}, missing={counts.get('missing', 0)}."
        )
    return "\n".join(lines)


def _coverage_note(graph: Mapping[str, Any], rows: Sequence[Mapping[str, Any]]) -> str:
    coverage = graph.get("coverage") or {}
    by_type = coverage.get("by_event_type") or {}
    lines = [
        f"- all events: event_level={len(coverage.get('event_level_events') or [])}, boundary_only={len(coverage.get('boundary_only_events') or [])}, missing={len(coverage.get('missing_events') or [])}; action events: event_level={sum(1 for r in rows if r.get('boundary') == 'action' and r.get('coverage') == 'event_level')}, boundary_only={sum(1 for r in rows if r.get('boundary') == 'action' and r.get('coverage') == 'boundary_only')}, missing={sum(1 for r in rows if r.get('boundary') == 'action' and r.get('coverage') == 'missing')}.",
        f"- Monkey: total={by_type.get('Monkey', {}).get('total', 0)} (event_level={by_type.get('Monkey', {}).get('event_level', 0)}, boundary_only={by_type.get('Monkey', {}).get('boundary_only', 0)}, missing={by_type.get('Monkey', {}).get('missing', 0)}); Script: total={by_type.get('Script', {}).get('total', 0)} (event_level={by_type.get('Script', {}).get('event_level', 0)}, boundary_only={by_type.get('Script', {}).get('boundary_only', 0)}, missing={by_type.get('Script', {}).get('missing', 0)}); ScriptInfo: total={by_type.get('ScriptInfo', {}).get('total', 0)} (event_level={by_type.get('ScriptInfo', {}).get('event_level', 0)}, boundary_only={by_type.get('ScriptInfo', {}).get('boundary_only', 0)}, missing={by_type.get('ScriptInfo', {}).get('missing', 0)}).",
        "- Events with coverage=boundary_only have NO event-level XML and state=null; they only carry enclosing PBT start/end context. Never assign them a state and never reuse the previous frame.",
        "- Events with coverage=event_level have state_id non-null (pbt_start uses the start-boundary state; pbt_pass/pbt_fail use the end-boundary state; actions use the post-action state).",
        "- Events with coverage=missing have state=null and no usable XML; they exist only in the coverage report.",
        "- State signatures use only the non-empty resource-id set (MD5 first 10 hex). Structurally equal states may carry different text (for example initial vs truncated title states); the graph is NOT an Oracle.",
    ]
    return "\n".join(lines)


def _anchor_block(anchors: Sequence[Anchor]) -> str:
    if not anchors:
        return "- (none: no anchors configured)"
    return "\n".join(
        f"- {anchor.event_id} | role={anchor.role} | line={anchor.source_line_1based} | type={anchor.event_type} | "
        f"action={anchor.action or '-'} | pbt={anchor.pbt_id or '-'} | coverage={anchor.coverage}"
        for anchor in anchors
    )


def _event_table(rows: Sequence[Mapping[str, Any]], anchors: Sequence[Anchor]) -> str:
    role_by_id: dict[str, list[str]] = {}
    for anchor in anchors:
        role_by_id.setdefault(anchor.event_id, []).append(anchor.role)
    lines: list[str] = []
    for index, row in enumerate(rows, 1):
        if row.get("coverage") == "event_level":
            state = f"state={row.get('state_id')}(pre={row.get('pre_state_id') or 'none'},post={row.get('post_state_id') or 'none'})"
        elif row.get("coverage") == "boundary_only":
            state = "state=none (boundary_only: only enclosing PBT start/end context)"
        else:
            state = "state=none (missing)"
        hints = {key: value for key, value in (row.get("locator_hints") or {}).items() if value is not None}
        anchor_roles = ",".join(role_by_id.get(row["event_id"], [])) or "-"
        lines.append(
            f"[{index:03d}] {row['event_id']} | line={row['source_line_1based']} | type={row.get('event_type')} | "
            f"boundary={row.get('boundary')} | action={row.get('action') or '-'} | pbt={row.get('pbt_id') or '-'} | "
            f"coverage={row.get('coverage')} | {state} | anchor={anchor_roles} | "
            f"payload={_compact_json(row.get('payload') or {})} | hints={_compact_json(hints) if hints else '-'}"
        )
    return "\n".join(lines)


def render_prompt(
    graph: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    anchors: Sequence[Anchor],
    canonical: Mapping[str, Any] | None = None,
) -> str:
    template_path = PROMPT_TEMPLATE_PATH
    try:
        template = template_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ReducerError(f"cannot read prompt template {template_path}: {exc}", code="PROMPT_TEMPLATE_ERROR") from exc
    property_name, bug, failing_inputs = _target_context(canonical)
    replacements = {
        "{{TRACE_ID}}": str(graph.get("trace_id")),
        "{{APP_BASELINE}}": APP_BASELINE,
        "{{TARGET_PROPERTY}}": property_name,
        "{{TARGET_BUG}}": bug,
        "{{FAILING_INPUTS}}": json.dumps(failing_inputs, ensure_ascii=False),
        "{{GRAPH_SUMMARY}}": _graph_summary(graph, rows),
        "{{COVERAGE_NOTE}}": _coverage_note(graph, rows),
        "{{ANCHORS}}": _anchor_block(anchors),
        "{{EVENT_COUNT}}": str(len(rows)),
        "{{EVENT_TABLE}}": _event_table(rows, anchors),
    }
    rendered = template
    for placeholder, value in replacements.items():
        rendered = rendered.replace(placeholder, value)
    leftovers = re.findall(r"\{\{[A-Z_]+\}\}", rendered)
    if leftovers:
        raise ReducerError(f"unresolved prompt placeholders: {sorted(set(leftovers))}", code="PROMPT_RENDER_ERROR")
    return rendered


# --------------------------------------------------------------------------- #
# Model output parsing
# --------------------------------------------------------------------------- #


def _parse_error(code: str, message: str, **details: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {"code": code, "message": message}
    if details:
        payload["details"] = details
    return payload


def _decode_keep_value(value: Any) -> tuple[list[str] | None, str | None, str | None, dict[str, Any] | None, str]:
    """Return (keep, rationale, format_kind, error, structure)."""

    if isinstance(value, list):
        keep_raw, rationale = value, None
        structure = "json_array"
    elif isinstance(value, dict):
        if "keep" not in value:
            return None, None, None, _parse_error("MODEL_OUTPUT_SCHEMA", "JSON object must contain a 'keep' list"), "json_object"
        keep_raw = value.get("keep")
        rationale = value.get("rationale")
        structure = "json_object"
        if rationale is not None and not isinstance(rationale, str):
            return None, None, None, _parse_error("MODEL_OUTPUT_SCHEMA", "'rationale' must be a string when present"), structure
        if not isinstance(keep_raw, list):
            return None, None, None, _parse_error("MODEL_OUTPUT_SCHEMA", "'keep' must be a JSON array of event IDs"), structure
    else:
        return None, None, None, _parse_error("MODEL_OUTPUT_SCHEMA", "top-level JSON must be an object with 'keep' or an array of event IDs"), "json_scalar"

    for index, item in enumerate(keep_raw):
        if not isinstance(item, str) or not item:
            return None, None, None, _parse_error("KEEP_NOT_STRING", f"keep[{index}] must be a non-empty string", index=index, value=repr(item)), structure
    return list(keep_raw), rationale, structure, None, structure


def parse_model_output(raw: str) -> ParsedModelOutput:
    """Strictly parse a model response into a keep list.

    Accepts a raw JSON object ``{"keep": [...], "rationale": "..."}``, a raw
    JSON array, or the same JSON inside one fenced code block.  Any other
    preamble/postamble is rejected (no silent best-of or greedy extraction).
    """

    if not isinstance(raw, str):
        return ParsedModelOutput(False, None, None, "" if raw is None else str(raw), "none", _parse_error("MODEL_OUTPUT_NOT_TEXT", "model output must be text"))
    text = raw.strip()
    if not text:
        return ParsedModelOutput(False, None, None, raw, "empty", _parse_error("MODEL_OUTPUT_EMPTY", "model output is empty"))

    candidates: list[tuple[str, str]] = []
    fenced = [match.group(1).strip() for match in _FENCE_RE.finditer(raw) if match.group(1).strip()]
    for block in fenced:
        candidates.append(("fenced", block))
    candidates.append(("raw", text))

    last_error = "no JSON candidate found"
    for origin, candidate_text in candidates:
        try:
            value = json.loads(candidate_text)
        except json.JSONDecodeError as exc:
            last_error = f"{origin}: {exc}"
            continue
        keep, rationale, structure, error, detected_structure = _decode_keep_value(value)
        if error is not None:
            return ParsedModelOutput(False, None, rationale, raw, f"{origin}_{detected_structure}", error)
        return ParsedModelOutput(True, keep, rationale, raw, f"{origin}_{structure}", None)
    return ParsedModelOutput(False, None, None, raw, "invalid_json", _parse_error("MODEL_OUTPUT_NOT_JSON", f"no valid JSON value found ({last_error})"))


# --------------------------------------------------------------------------- #
# Deterministic validation
# --------------------------------------------------------------------------- #


def _check(check_id: str, description: str, status: str, detail: str) -> dict[str, Any]:
    return {"id": check_id, "description": description, "status": status, "detail": detail}


def validate_candidate(
    candidate: Mapping[str, Any],
    *,
    graph: Mapping[str, Any],
    graph_sha256: str,
    rows: Sequence[Mapping[str, Any]],
    anchors: Sequence[Anchor],
    anchor_source: str = "unknown",
) -> dict[str, Any]:
    """Deterministically validate a parsed candidate keep list."""

    rank = {row["event_id"]: index for index, row in enumerate(rows)}
    row_by_id = {row["event_id"]: row for row in rows}
    row_by_line = {row["source_line_1based"]: row for row in rows}
    anchor_ids = [anchor.event_id for anchor in anchors]
    unknown_anchor_config = [anchor_id for anchor_id in anchor_ids if anchor_id not in rank]

    expected_trace_id = str(graph.get("trace_id"))
    candidate_trace_id = candidate.get("trace_id")
    candidate_graph_sha = candidate.get("graph_sha256")
    parse_info = candidate.get("parse")
    if not isinstance(parse_info, Mapping):
        parse_info = {"ok": isinstance(candidate.get("keep"), list), "format": "direct", "error": None}
    keep_raw = candidate.get("keep")
    rationale = candidate.get("rationale")

    errors: list[dict[str, Any]] = []
    checks: list[dict[str, Any]] = []

    def finish(keep_block: dict[str, Any] | None, guardrails: dict[str, Any] | None) -> dict[str, Any]:
        anchor_present = [anchor_id for anchor_id in anchor_ids if keep_block and anchor_id in set(keep_block.get("event_ids") or [])]
        anchor_missing_ids = [anchor_id for anchor_id in anchor_ids if anchor_id not in anchor_present]
        validation = {
            "schema": VALIDATION_SCHEMA,
            "trace_id": expected_trace_id,
            "graph_sha256": graph_sha256,
            "candidate": {
                "schema": candidate.get("schema"),
                "trace_id": candidate_trace_id,
                "graph_sha256": candidate_graph_sha,
                "mock": bool(candidate.get("mock_run", False)),
                "adapter": candidate.get("adapter"),
                "prompt_version": candidate.get("prompt_version"),
                "prompt_sha256": candidate.get("prompt_sha256"),
            },
            "valid": False,
            "status": "FAIL",
            "checks": checks,
            "errors": errors,
            "anchors": {
                "source": anchor_source,
                "required": [anchor.to_dict() for anchor in anchors],
                "present": anchor_present,
                "missing": [anchor.to_dict() for anchor in anchors if anchor.event_id in set(anchor_missing_ids)],
                "unknown": unknown_anchor_config,
            },
            "keep": keep_block,
            "guardrails": guardrails,
            "events_total": len(rows),
            "candidate_path": None,
            "prompt_file": None,
            "raw_output_file": None,
            "scope": REAL_MODEL_SCOPE if not bool(candidate.get("mock_run", False)) else MOCK_SCOPE,
        }
        passed = not errors and all(check["status"] == "PASS" for check in checks)
        validation["valid"] = passed
        validation["status"] = "PASS" if passed else "FAIL"
        return validation

    # --- parse / shape --------------------------------------------------- #
    parse_ok = bool(parse_info.get("ok")) and isinstance(keep_raw, list)
    if not parse_ok:
        parse_error = parse_info.get("error") if isinstance(parse_info.get("error"), Mapping) else None
        if parse_error is None:
            parse_error = _parse_error("MODEL_OUTPUT_SCHEMA", "candidate has no parsed keep list")
        errors.append(dict(parse_error))
        checks.append(_check("parse", "model output parses to a JSON keep list", "FAIL", str(parse_error.get("message", "parse failed"))))
        if candidate_trace_id != expected_trace_id:
            errors.append(_parse_error("TRACE_ID_MISMATCH", "candidate trace_id does not match graph", expected=expected_trace_id, actual=candidate_trace_id))
            checks.append(_check("context", "candidate trace_id and graph hash match the graph", "FAIL", f"trace_id {candidate_trace_id!r} != {expected_trace_id!r}"))
        else:
            checks.append(_check("context", "candidate trace_id and graph hash match the graph", "PASS", "trace_id matches"))
        for check_id, description in (
            ("non_empty", "keep list is non-empty"),
            ("out_of_bounds", "every keep ID exists in the trace"),
            ("duplicates", "keep list contains no duplicate IDs"),
            ("order", "keep list follows trace order"),
            ("anchors", "every required anchor is present"),
            ("action_guard", "keep list contains at least one actionable event"),
            ("pbt_boundary_guard", "every kept PBT round keeps at least one boundary marker"),
        ):
            checks.append(_check(check_id, description, "SKIP", "skipped: parse failed"))
        return finish(None, {"evaluated": False})

    keep: list[str] = list(keep_raw)
    invalid_items = [item for item in keep if not isinstance(item, str) or not item]
    if invalid_items:
        errors.append(_parse_error("KEEP_NOT_STRING", "every keep item must be a non-empty string", invalid_count=len(invalid_items)))
        checks.append(_check("parse", "model output parses to a JSON keep list", "FAIL", "keep contains non-string or empty items"))
        for check_id, description in (
            ("non_empty", "keep list is non-empty"),
            ("out_of_bounds", "every keep ID exists in the trace"),
            ("duplicates", "keep list contains no duplicate IDs"),
            ("order", "keep list follows trace order"),
            ("anchors", "every required anchor is present"),
            ("action_guard", "keep list contains at least one actionable event"),
            ("pbt_boundary_guard", "every kept PBT round keeps at least one boundary marker"),
        ):
            checks.append(_check(check_id, description, "SKIP", "skipped: keep list shape invalid"))
        return finish(None, {"evaluated": False})
    checks.append(_check("parse", "model output parses to a JSON keep list", "PASS", f"format={parse_info.get('format')}"))

    # --- context --------------------------------------------------------- #
    context_errors: list[str] = []
    if candidate_trace_id != expected_trace_id:
        context_errors.append(f"trace_id {candidate_trace_id!r} != {expected_trace_id!r}")
        errors.append(_parse_error("TRACE_ID_MISMATCH", "candidate trace_id does not match graph", expected=expected_trace_id, actual=candidate_trace_id))
    if candidate_graph_sha != graph_sha256:
        context_errors.append(f"graph_sha256 {candidate_graph_sha!r} != {graph_sha256!r}")
        errors.append(_parse_error("GRAPH_HASH_MISMATCH", "candidate graph_sha256 does not match graph bytes", expected=graph_sha256, actual=candidate_graph_sha))
    checks.append(
        _check(
            "context",
            "candidate trace_id and graph hash match the graph",
            "FAIL" if context_errors else "PASS",
            "; ".join(context_errors) if context_errors else "trace_id and graph_sha256 match",
        )
    )

    # --- non-empty ------------------------------------------------------- #
    if not keep:
        errors.append(_parse_error("KEEP_EMPTY", "keep list is empty"))
        checks.append(_check("non_empty", "keep list is non-empty", "FAIL", "keep is empty"))
    else:
        checks.append(_check("non_empty", "keep list is non-empty", "PASS", f"{len(keep)} keep item(s)"))

    # --- out of bounds --------------------------------------------------- #
    out_of_bounds = [event_id for event_id in keep if event_id not in rank]
    if out_of_bounds:
        errors.append(_parse_error("KEEP_OUT_OF_BOUNDS", "keep contains event IDs that are not in the trace", unknown_ids=out_of_bounds, count=len(out_of_bounds)))
        checks.append(_check("out_of_bounds", "every keep ID exists in the trace", "FAIL", f"unknown IDs: {out_of_bounds}"))
    else:
        checks.append(_check("out_of_bounds", "every keep ID exists in the trace", "PASS", "all IDs belong to the trace"))

    # --- duplicates ------------------------------------------------------ #
    counts = Counter(keep)
    duplicate_ids = [event_id for event_id, count in counts.items() if count > 1]
    if duplicate_ids:
        errors.append(
            _parse_error(
                "KEEP_DUPLICATE",
                "keep contains duplicate event IDs",
                duplicate_ids=duplicate_ids,
                counts={event_id: counts[event_id] for event_id in duplicate_ids},
            )
        )
        checks.append(_check("duplicates", "keep list contains no duplicate IDs", "FAIL", f"duplicates: {duplicate_ids}"))
    else:
        checks.append(_check("duplicates", "keep list contains no duplicate IDs", "PASS", "no duplicate IDs"))

    # --- order ----------------------------------------------------------- #
    in_bounds = [event_id for event_id in keep if event_id in rank]
    order_violations: list[dict[str, Any]] = []
    for position in range(1, len(in_bounds)):
        previous_id, current_id = in_bounds[position - 1], in_bounds[position]
        if rank[current_id] < rank[previous_id]:
            order_violations.append(
                {
                    "position": position,
                    "previous": previous_id,
                    "current": current_id,
                    "previous_source_line": row_by_id[previous_id]["source_line_1based"],
                    "current_source_line": row_by_id[current_id]["source_line_1based"],
                }
            )
    if order_violations:
        errors.append(_parse_error("KEEP_OUT_OF_ORDER", "keep list is not in trace order", violations=order_violations, count=len(order_violations)))
        checks.append(_check("order", "keep list follows trace order", "FAIL", f"{len(order_violations)} inversion(s) in trace order"))
    else:
        checks.append(_check("order", "keep list follows trace order", "PASS", "ascending source_line_1based order"))

    # --- anchors --------------------------------------------------------- #
    keep_set = set(keep)
    missing_anchors = [anchor for anchor in anchors if anchor.event_id not in keep_set]
    anchor_errors: list[str] = []
    if unknown_anchor_config:
        errors.append(_parse_error("ANCHOR_UNKNOWN", "configured anchor event IDs do not exist in the trace", unknown_anchor_ids=unknown_anchor_config))
        anchor_errors.append(f"unknown anchors: {unknown_anchor_config}")
    if missing_anchors:
        errors.append(
            _parse_error(
                "ANCHOR_MISSING",
                "keep list is missing required anchor event(s)",
                missing_anchors=[anchor.to_dict() for anchor in missing_anchors],
            )
        )
        anchor_errors.append(f"missing anchors: {[anchor.event_id for anchor in missing_anchors]}")
    checks.append(
        _check(
            "anchors",
            "every required anchor is present",
            "FAIL" if anchor_errors else "PASS",
            "; ".join(anchor_errors) if anchor_errors else f"{len(anchors)}/{len(anchors)} required anchors present",
        )
    )

    # --- action guard ---------------------------------------------------- #
    known_kept_rows = [row_by_id[event_id] for event_id in in_bounds]
    kept_action_rows = [row for row in known_kept_rows if row.get("action") is not None]
    if not kept_action_rows:
        errors.append(_parse_error("KEEP_NO_ACTION_EVENT", "keep list contains no actionable event (action is null for all kept events)"))
        checks.append(_check("action_guard", "keep list contains at least one actionable event", "FAIL", "no kept event has an action"))
    else:
        checks.append(_check("action_guard", "keep list contains at least one actionable event", "PASS", f"{len(kept_action_rows)} actionable kept event(s)"))

    # --- PBT boundary guard ---------------------------------------------- #
    kept_by_round: dict[str, list[dict[str, Any]]] = {}
    for row in known_kept_rows:
        pbt_id = row.get("pbt_id")
        if pbt_id:
            kept_by_round.setdefault(pbt_id, []).append(row)
    unbounded_rounds: list[str] = []
    round_details: dict[str, dict[str, Any]] = {}
    for pbt_id in sorted(kept_by_round):
        rows_in_round = kept_by_round[pbt_id]
        markers = [row["event_id"] for row in rows_in_round if row.get("boundary") in PBT_BOUNDARY_ROLES]
        unbounded = not markers
        if unbounded:
            unbounded_rounds.append(pbt_id)
        round_details[pbt_id] = {
            "kept_event_ids": [row["event_id"] for row in rows_in_round],
            "kept_boundary_markers": markers,
            "unbounded": unbounded,
        }
    if unbounded_rounds:
        errors.append(
            _parse_error(
                "KEEP_PBT_ROUND_UNBOUNDED",
                "keep includes events from PBT round(s) without keeping any boundary marker of those rounds",
                pbt_ids=unbounded_rounds,
                rounds={pbt_id: round_details[pbt_id] for pbt_id in unbounded_rounds},
            )
        )
        checks.append(
            _check(
                "pbt_boundary_guard",
                "every kept PBT round keeps at least one boundary marker",
                "FAIL",
                f"unbounded PBT round(s): {unbounded_rounds}",
            )
        )
    else:
        checks.append(
            _check(
                "pbt_boundary_guard",
                "every kept PBT round keeps at least one boundary marker",
                "PASS",
                f"kept PBT rounds: {sorted(kept_by_round) or 'none'}",
            )
        )

    kept_known_unique = {event_id for event_id in keep if event_id in rank}
    keep_block = {
        "count": len(keep),
        "event_ids": keep,
        "source_lines": [row_by_id[event_id]["source_line_1based"] if event_id in row_by_id else None for event_id in keep],
        "dropped_count": len(rows) - len(kept_known_unique),
        "out_of_bounds_ids": out_of_bounds,
        "duplicate_ids": duplicate_ids,
        "order_violations": order_violations,
    }
    guardrails = {
        "evaluated": True,
        "has_action_event": bool(kept_action_rows),
        "kept_action_count": len(kept_action_rows),
        "pbt_rounds_kept": round_details,
        "unbounded_pbt_rounds": unbounded_rounds,
    }
    return finish(keep_block, guardrails)


# --------------------------------------------------------------------------- #
# Evaluation / run / CLI
# --------------------------------------------------------------------------- #


def _load_canonical(path: str | Path | None) -> dict[str, Any] | None:
    if path is None:
        return None
    canonical_path = Path(path)
    if not canonical_path.is_file():
        return None
    try:
        value = json.loads(canonical_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ReducerError(f"cannot read canonical file {canonical_path}: {exc}", code="CANONICAL_READ_ERROR") from exc
    return value if isinstance(value, dict) else None


def evaluate_trace(
    graph: Mapping[str, Any],
    events: Sequence[Mapping[str, Any]],
    *,
    canonical: Mapping[str, Any] | None = None,
    anchors: Sequence[str] | None = None,
    adapter: ReducerModelAdapter | None = None,
    adapter_name: str = "mock",
    graph_sha256: str | None = None,
    contract_schema: Mapping[str, Any] | None = None,
    allow_real_model: bool = False,
) -> ReducerEvaluation:
    """Build prompt, call the adapter, parse and deterministically validate.

    Default/mock behavior is unchanged.  A non-mock adapter is only accepted when
    the caller explicitly passes ``allow_real_model=True`` (LT-WO-16A); otherwise
    ``ADAPTER_NOT_AUTHORIZED`` is raised before any model call or config read.
    """

    if contract_schema is not None:
        graph_errors = validate_instance(graph, contract_schema)
        if graph_errors:
            raise ReducerError(
                "graph does not conform to graph-1 schema",
                code="GRAPH_INVALID",
                details=[str(error) for error in graph_errors[:10]],
            )
    rows = build_event_rows(graph, events)
    resolved_sha = graph_sha256 or sha256_bytes(canonical_json_bytes(graph))
    resolved_anchors, anchor_source = resolve_anchors(rows, canonical, explicit=anchors)

    if adapter is None:
        if adapter_name != "mock":
            raise ReducerError(
                f"adapter {adapter_name!r} is not authorized without an explicit real-model opt-in; only 'mock' is available by default "
                "(real model requires --adapter real-model --allow-real-model and an external configuration)",
                code="ADAPTER_NOT_AUTHORIZED",
            )
        adapter = MockTargetRoundAdapter()
    metadata = _adapter_metadata(adapter)
    if not metadata["mock"] and not allow_real_model:
        raise ReducerError(
            "real model adapter requires explicit allow_real_model=True (--allow-real-model); default remains mock",
            code="ADAPTER_NOT_AUTHORIZED",
        )

    prompt = render_prompt(graph, rows, resolved_anchors, canonical)
    prompt_sha = sha256_bytes(prompt.encode("utf-8"))
    context = {
        "trace_id": graph.get("trace_id"),
        "anchor_source": anchor_source,
        "anchors": resolved_anchors,
        "events": rows,
        "graph_sha256": resolved_sha,
    }
    raw_output = adapter.generate(prompt, context=context)
    if not isinstance(raw_output, str):
        raise ReducerError("adapter.generate() must return a string", code="ADAPTER_OUTPUT_INVALID")

    call_metadata: dict[str, Any] | None = None
    getter = getattr(adapter, "get_last_call", None)
    if callable(getter):
        try:
            raw_call = getter()
        except Exception:  # noqa: BLE001 - optional audit hook
            raw_call = None
        if isinstance(raw_call, Mapping):
            call_metadata = copy.deepcopy(dict(raw_call))
    if call_metadata is None:
        raw_call = getattr(adapter, "last_call", None)
        if isinstance(raw_call, Mapping):
            call_metadata = copy.deepcopy(dict(raw_call))

    parsed = parse_model_output(raw_output)
    if not metadata["mock"] and call_metadata is not None and call_metadata.get("status") == "error" and not raw_output:
        call_error = call_metadata.get("error") if isinstance(call_metadata.get("error"), Mapping) else {}
        call_message = str(call_error.get("message") or "model call failed")
        parsed = ParsedModelOutput(
            False,
            None,
            None,
            raw_output,
            "model_call_error",
            _parse_error(
                "MODEL_CALL_FAILED",
                f"real model call failed before producing text: {call_message}",
                cause_code=call_error.get("code"),
                http_status=call_metadata.get("http_status"),
            ),
        )

    candidate: dict[str, Any] = {
        "schema": CANDIDATE_SCHEMA,
        "trace_id": graph.get("trace_id"),
        "graph_sha256": resolved_sha,
        "prompt_version": PROMPT_VERSION,
        "prompt_sha256": prompt_sha,
        "adapter": metadata,
        "mock_run": metadata["mock"],
        "parse": parsed.to_parse_dict(),
        "keep": parsed.keep,
        "rationale": parsed.rationale,
        "prompt_file": None,
        "raw_output_file": None,
    }
    if metadata["mock"]:
        candidate["note"] = "Offline mock adapter output; NOT a real model response and NOT a replay/Oracle verdict."
        call_metadata = None
    else:
        candidate["note"] = "Real model adapter output; model decision, NOT a replay/Oracle verdict (see reducer_model_call.json)."
        call = call_metadata if isinstance(call_metadata, Mapping) else {}
        candidate["model_call_file"] = MODEL_CALL_ARTIFACT
        candidate["model_call"] = {
            "call_id": call.get("call_id"),
            "model": metadata["model"],
            "config_source": call.get("config_source"),
            "transport": call.get("transport"),
            "status": call.get("status"),
            "http_status": call.get("http_status"),
            "finish_reason": call.get("finish_reason"),
            "truncated": call.get("truncated"),
            "usage": call.get("usage"),
            "latency_ms": call.get("latency_ms"),
        }
    validation = validate_candidate(
        candidate,
        graph=graph,
        graph_sha256=resolved_sha,
        rows=rows,
        anchors=resolved_anchors,
        anchor_source=anchor_source,
    )
    if not metadata["mock"]:
        validation["model_call_file"] = MODEL_CALL_ARTIFACT
    return ReducerEvaluation(
        trace_id=str(graph.get("trace_id")),
        graph_sha256=resolved_sha,
        prompt=prompt,
        prompt_sha256=prompt_sha,
        raw_output=raw_output,
        candidate=candidate,
        validation=validation,
        event_rows=rows,
        anchors=resolved_anchors,
        anchor_source=anchor_source,
        call_metadata=call_metadata,
    )


def _write_lf(path: Path, text: str) -> None:
    """Write UTF-8/LF text on Python 3.9+ (Path.write_text newline= is 3.10+)."""

    with path.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(text)


def _write_text(path: Path, text: str) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    _write_lf(temporary, text)
    temporary.replace(path)
    return sha256_bytes(text.encode("utf-8"))


def _write_json(path: Path, value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    _write_lf(temporary, text)
    temporary.replace(path)
    return sha256_bytes(text.encode("utf-8"))


def build_real_adapter(
    *,
    provider: str | None = None,
    providers_config: str | Path | None = None,
    config_source: str = "auto",
    model: str | None = None,
    temperature: float | None = None,
    max_tokens: int | None = None,
    timeout_seconds: float | None = None,
    transport: Any = None,
    env: Mapping[str, str] | None = None,
) -> ReducerModelAdapter:
    """Explicitly build the real-model adapter (lazy import; no import-time I/O).

    Configuration errors are converted to fail-closed ``ReducerError`` values
    without echoing credential values, provider labels or raw provider metadata.
    """

    try:
        from llm_model_adapter import ModelAdapterError, build_real_model_adapter
    except ImportError:  # pragma: no cover - package-style fallback
        from .llm_model_adapter import ModelAdapterError, build_real_model_adapter
    try:
        return build_real_model_adapter(
            provider=provider,
            providers_config=providers_config,
            config_source=config_source,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            timeout_seconds=timeout_seconds,
            transport=transport,
            env=env,
        )
    except ModelAdapterError as exc:
        raise ReducerError(str(exc), code=exc.code, details=exc.details) from exc


def run_reducer(
    *,
    graph_path: str | Path = DEFAULT_GRAPH,
    normalized_path: str | Path = DEFAULT_NORMALIZED,
    canonical_path: str | Path | None = DEFAULT_CANONICAL,
    contract_path: str | Path = DEFAULT_CONTRACT,
    out_dir: str | Path | None = DEFAULT_OUTPUT_DIR,
    anchors: Sequence[str] | None = None,
    adapter: ReducerModelAdapter | None = None,
    adapter_name: str = "mock",
    write: bool = True,
    allow_real_model: bool = False,
    provider: str | None = None,
    providers_config: str | Path | None = None,
    config_source: str = "auto",
    model: str | None = None,
    temperature: float | None = None,
    max_tokens: int | None = None,
    timeout_seconds: float | None = None,
    transport: Any = None,
    env: Mapping[str, str] | None = None,
) -> ReducerOutcome:
    """Load real artifacts, evaluate the reducer and (optionally) write outputs.

    LT-WO-16A: real model calls require ``adapter_name="real-model"`` (or an
    injected non-mock adapter) **and** ``allow_real_model=True``; real calls must
    be recorded (``write=True``).  The default mock path is unchanged and never
    imports the network-capable module or reads external configuration.
    """

    effective_adapter = adapter
    if effective_adapter is None and adapter_name == REAL_MODEL_ADAPTER_NAME:
        if not allow_real_model:
            raise ReducerError(
                "real model adapter requires explicit --allow-real-model; default remains mock (no model call)",
                code="ADAPTER_NOT_AUTHORIZED",
            )
        if not write:
            raise ReducerError(
                "real model calls must be recorded; --no-write is not allowed for the real model adapter",
                code="REAL_MODEL_ARTIFACTS_REQUIRED",
            )
        effective_adapter = build_real_adapter(
            provider=provider,
            providers_config=providers_config,
            config_source=config_source,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            timeout_seconds=timeout_seconds,
            transport=transport,
            env=env,
        )
    if effective_adapter is not None:
        adapter_is_real = not bool(getattr(effective_adapter, "is_mock", True))
        if adapter_is_real and not allow_real_model:
            raise ReducerError(
                "real model adapter requires explicit allow_real_model=True (--allow-real-model); default remains mock",
                code="ADAPTER_NOT_AUTHORIZED",
            )
        if adapter_is_real and not write:
            raise ReducerError(
                "real model calls must be recorded; --no-write is not allowed for the real model adapter",
                code="REAL_MODEL_ARTIFACTS_REQUIRED",
            )

    graph, graph_sha, _ = load_graph_file(graph_path, contract_path=contract_path)
    try:
        events = read_jsonl(normalized_path)
    except Exception as exc:  # graph_builder.GraphBuildError or OSError
        raise ReducerError(f"cannot read normalized trace {normalized_path}: {exc}", code="TRACE_READ_ERROR") from exc
    canonical = _load_canonical(canonical_path)
    contract_raw = Path(contract_path).read_bytes()
    contract = json.loads(contract_raw.decode("utf-8"))
    evaluation = evaluate_trace(
        graph,
        events,
        canonical=canonical,
        anchors=anchors,
        adapter=effective_adapter,
        adapter_name=adapter_name,
        graph_sha256=graph_sha,
        contract_schema=contract,
        allow_real_model=allow_real_model,
    )

    resolved_dir = Path(out_dir) if out_dir is not None else None
    prompt_path = raw_path = candidate_path = validation_path = model_call_path = None
    candidate_sha = validation_sha = model_call_sha = None
    call_record: dict[str, Any] | None = None
    is_real_run = not bool((evaluation.candidate.get("adapter") or {}).get("mock", True))
    if write:
        if resolved_dir is None:
            resolved_dir = DEFAULT_OUTPUT_DIR
        prompt_path = resolved_dir / PROMPT_ARTIFACT
        raw_path = resolved_dir / RAW_RESPONSE_ARTIFACT
        candidate_path = resolved_dir / CANDIDATE_ARTIFACT
        validation_path = resolved_dir / VALIDATION_ARTIFACT
        evaluation.candidate["prompt_file"] = PROMPT_ARTIFACT
        evaluation.candidate["raw_output_file"] = RAW_RESPONSE_ARTIFACT
        evaluation.validation["candidate_path"] = CANDIDATE_ARTIFACT
        evaluation.validation["prompt_file"] = PROMPT_ARTIFACT
        evaluation.validation["raw_output_file"] = RAW_RESPONSE_ARTIFACT
        if is_real_run:
            raw_call = evaluation.call_metadata
            if not isinstance(raw_call, Mapping) or not raw_call:
                raise ReducerError(
                    "real model adapter did not expose call metadata; refusing an unrecorded real call",
                    code="MODEL_CALL_METADATA_MISSING",
                )
            call_record = copy.deepcopy(dict(raw_call))
            call_record.setdefault("schema", "llm-tr-reducer-model-call-1")
            call_record["trace_id"] = evaluation.trace_id
            call_record["graph_sha256"] = evaluation.graph_sha256
            call_record["prompt_version"] = PROMPT_VERSION
            call_record["prompt_sha256"] = evaluation.prompt_sha256
            call_record["prompt_bytes"] = len(evaluation.prompt.encode("utf-8"))
            call_record["raw_output_sha256"] = sha256_bytes(evaluation.raw_output.encode("utf-8"))
            call_record["raw_output_bytes"] = len(evaluation.raw_output.encode("utf-8"))
            call_record["artifacts"] = {
                "prompt": PROMPT_ARTIFACT,
                "raw_response": RAW_RESPONSE_ARTIFACT,
                "candidate": CANDIDATE_ARTIFACT,
                "validation": VALIDATION_ARTIFACT,
            }
            call_record["outcome"] = {
                "parse_ok": bool((evaluation.candidate.get("parse") or {}).get("ok")),
                "validation_valid": bool(evaluation.validation.get("valid")),
                "validation_status": evaluation.validation.get("status"),
                "error_codes": [error.get("code") for error in evaluation.validation.get("errors", [])],
                "keep_count": (evaluation.validation.get("keep") or {}).get("count"),
            }
            evaluation.candidate["model_call_file"] = MODEL_CALL_ARTIFACT
            evaluation.validation["model_call_file"] = MODEL_CALL_ARTIFACT
        _write_text(prompt_path, evaluation.prompt)
        _write_text(raw_path, evaluation.raw_output)
        candidate_sha = _write_json(candidate_path, evaluation.candidate)
        validation_sha = _write_json(validation_path, evaluation.validation)
        if is_real_run and call_record is not None:
            call_record["candidate_sha256"] = candidate_sha
            call_record["candidate_bytes"] = candidate_path.stat().st_size
            call_record["validation_sha256"] = validation_sha
            call_record["validation_bytes"] = validation_path.stat().st_size
            model_call_path = resolved_dir / MODEL_CALL_ARTIFACT
            model_call_sha = _write_json(model_call_path, call_record)
            evaluation.call_metadata = call_record
    return ReducerOutcome(
        evaluation=evaluation,
        out_dir=resolved_dir if write else None,
        prompt_path=prompt_path,
        raw_response_path=raw_path,
        candidate_path=candidate_path,
        validation_path=validation_path,
        candidate_sha256=candidate_sha,
        validation_sha256=validation_sha,
        model_call_path=model_call_path,
        model_call_sha256=model_call_sha,
        call_metadata=call_record,
    )


def _parse_anchor_arg(value: str | None) -> list[str] | None:
    if value is None:
        return None
    items = [item.strip() for item in value.split(",")]
    items = [item for item in items if item]
    return items or None


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Reducer: prompt + model adapter + deterministic candidate validation. Default adapter is the offline mock; "
            "real-model requires explicit --adapter real-model --allow-real-model plus external provider configuration."
        )
    )
    parser.add_argument("--graph", default=str(DEFAULT_GRAPH), help="graph.json path produced by the graph builder")
    parser.add_argument("--normalized", default=str(DEFAULT_NORMALIZED), help="normalized.jsonl path")
    parser.add_argument("--canonical", default=str(DEFAULT_CANONICAL), help="canonical.json path (anchor derivation)")
    parser.add_argument("--contract", default=str(DEFAULT_CONTRACT), help="graph-1 schema path")
    parser.add_argument("--out-dir", default=str(DEFAULT_OUTPUT_DIR), help="directory for prompt/raw/candidate/validation artifacts")
    parser.add_argument("--anchors", default=None, help="comma-separated explicit anchor event IDs (default: derived from canonical target round)")
    parser.add_argument("--adapter", choices=["mock", REAL_MODEL_ADAPTER_NAME], default="mock", help="'mock' (default) or explicit 'real-model' (also requires --allow-real-model)")
    parser.add_argument("--allow-real-model", action="store_true", help="explicit opt-in for a real model call; default off (fail-closed, no config read/network)")
    parser.add_argument("--provider", default=None, help="provider entry label to select from the external providers file (label is never printed or recorded)")
    parser.add_argument("--providers-config", default=None, help="external providers.json path outside the repository (default: %%USERPROFILE%%\\.llm_probe\\providers.json)")
    parser.add_argument("--config-source", choices=["auto", "providers-file", "env"], default="auto", help="real-model config source: auto (env if present else file), providers-file, or env")
    parser.add_argument("--model", default=None, help="optional model-name override (recorded in call metadata; no key)")
    parser.add_argument("--temperature", type=float, default=None, help="optional temperature override")
    parser.add_argument("--max-tokens", type=int, default=None, help="optional max_tokens override")
    parser.add_argument("--timeout-seconds", type=float, default=None, help="optional HTTP timeout override")
    parser.add_argument("--no-write", action="store_true", help="validate only; do not write artifacts (not allowed for real-model)")
    return parser


def _redact_cli_error(message: str, *, real_model: bool) -> str:
    """Return a CLI-safe error message.

    Adapter configuration/transport errors are already generic/redacted before
    they become ``ReducerError``; importantly this helper never imports the
    network-capable adapter module, so an unauthorized ``--adapter real-model``
    request is rejected before that module is even loaded.
    """

    return message


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_arg_parser().parse_args(argv)
    try:
        outcome = run_reducer(
            graph_path=args.graph,
            normalized_path=args.normalized,
            canonical_path=args.canonical,
            contract_path=args.contract,
            out_dir=args.out_dir,
            anchors=_parse_anchor_arg(args.anchors),
            adapter_name=args.adapter,
            write=not args.no_write,
            allow_real_model=bool(args.allow_real_model),
            provider=args.provider,
            providers_config=args.providers_config,
            config_source=args.config_source,
            model=args.model,
            temperature=args.temperature,
            max_tokens=args.max_tokens,
            timeout_seconds=args.timeout_seconds,
        )
    except ReducerError as exc:
        message = _redact_cli_error(str(exc), real_model=args.adapter == REAL_MODEL_ADAPTER_NAME)
        print(json.dumps({"status": "FAIL", "code": exc.code, "message": message}, ensure_ascii=False, indent=2), file=sys.stderr)
        return 2
    evaluation = outcome.evaluation
    validation = evaluation.validation
    payload = {
        "status": validation["status"],
        "valid": validation["valid"],
        "trace_id": evaluation.trace_id,
        "adapter": evaluation.candidate["adapter"],
        "mock": evaluation.candidate["mock_run"],
        "prompt_version": evaluation.candidate["prompt_version"],
        "prompt_sha256": evaluation.prompt_sha256,
        "graph_sha256": evaluation.graph_sha256,
        "anchor_source": evaluation.anchor_source,
        "anchors": [anchor.to_dict() for anchor in evaluation.anchors],
        "keep": evaluation.candidate.get("keep"),
        "keep_count": (validation.get("keep") or {}).get("count"),
        "errors": [error["code"] for error in validation["errors"]],
        "checks": {check["id"]: check["status"] for check in validation["checks"]},
        "candidate_path": str(outcome.candidate_path) if outcome.candidate_path is not None else None,
        "validation_path": str(outcome.validation_path) if outcome.validation_path is not None else None,
    }
    if outcome.model_call_path is not None:
        call = outcome.call_metadata or {}
        payload.update(
            {
                "model": call.get("model") or (evaluation.candidate.get("adapter") or {}).get("model"),
                "config_source": call.get("config_source"),
                "transport": call.get("transport"),
                "usage": call.get("usage"),
                "latency_ms": call.get("latency_ms"),
                "finish_reason": call.get("finish_reason"),
                "truncated": call.get("truncated"),
                "http_status": call.get("http_status"),
                "call_status": call.get("status"),
                "model_call_path": str(outcome.model_call_path),
                "model_call_sha256": outcome.model_call_sha256,
                "outcome": call.get("outcome"),
            }
        )
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if validation["valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
