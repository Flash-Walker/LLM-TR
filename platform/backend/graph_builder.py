"""Offline trace graph builder for LLM-TR (LT-WO-05).

Implements the frozen ``contracts/graph-1.schema.json`` semantics over:

* ``experiments/wiki_rename102_v2/organized/normalized.jsonl``
* ``experiments/wiki_rename102_v2/organized/source_map.jsonl``
* the source package XML frames (``<source_package>/xml/*.xml``)

Design rules (frozen in ``contracts/README.md`` §2):

* A state signature is the first 10 hex characters of MD5 over the sorted,
  unique, non-empty ``resource-id`` attribute values of all XML elements,
  joined by ``\\n`` (no trailing newline).
* ``state_id`` values are ``S01``, ``S02`` ... in first-observation order
  (events by ascending ``source_line_1based``; within one event pre before post).
* Nodes record ``resource_id_count``, ``first_event`` and ``visit_count``;
  ``visit_count`` counts distinct trace events observing the state in an
  event-level capture (``state_id`` / ``pre_state_id`` / ``post_state_id``).
* Edges exist only for event-level *action* events with both a resolved
  pre-state and post-state.  PBT boundary markers never create edges.
* Boundary-only and missing events carry ``state_id = pre_state_id =
  post_state_id = null``.  The previous frame is never silently reused and no
  boundary transition is fabricated.
* The output always includes ``coverage.by_event_type``.

The builder is deliberately offline: no device, network, or model access.
It writes ``graph.json`` and an audit report ``graph_build_report.json``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence
from xml.etree import ElementTree as ET

try:  # script/import-path usage (platform/backend on sys.path)
    from contract_validation import ValidationError, validate_instance
except ImportError:  # pragma: no cover - package-style fallback
    from .contract_validation import ValidationError, validate_instance

BUILDER_NAME = "llm-tr-graph-builder"
BUILDER_VERSION = "0.1.0"
GENERATOR = f"{BUILDER_NAME}/{BUILDER_VERSION}"
DEFAULT_ITEM_TITLE_RESOURCE_ID = "org.wikipedia.alpha:id/item_title"
DEFAULT_APP_PACKAGE = "org.wikipedia.alpha"
EVENT_TYPES = ("Monkey", "Script", "ScriptInfo")
BOUNDARIES = ("action", "pbt_start", "pbt_pass", "pbt_fail")
COVERAGE_CLASSES = ("event_level", "boundary_only", "missing")
TEXT_FINGERPRINT_LENGTH = 16

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_NORMALIZED = ROOT / "experiments" / "wiki_rename102_v2" / "organized" / "normalized.jsonl"
DEFAULT_SOURCE_MAP = ROOT / "experiments" / "wiki_rename102_v2" / "organized" / "source_map.jsonl"
DEFAULT_CANONICAL = ROOT / "experiments" / "wiki_rename102_v2" / "canonical.json"
DEFAULT_CONTRACT = ROOT / "contracts" / "graph-1.schema.json"
DEFAULT_OUTPUT_DIR = ROOT / "runs" / "graph_smoke_v1"


class GraphBuildError(RuntimeError):
    """Raised when the graph cannot be built or fails schema/business validation."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "GRAPH_BUILD_ERROR",
        report: dict[str, Any] | None = None,
        details: Any = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.report = report
        self.details = details


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | Path) -> str:
    return sha256_bytes(Path(path).read_bytes())


def canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _write_lf(path: Path, text: str) -> None:
    """Write UTF-8 text with LF line endings on every Python version (3.9+).

    ``Path.write_text(..., newline=...)`` only exists on Python 3.10+; the local
    FastAPI runtime is Python 3.9, so open() is used to keep artifact bytes
    identical across interpreters.
    """

    with path.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(text)


def _write_json(path: str | Path, value: Any) -> str:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    temporary = target.with_name(target.name + ".tmp")
    _write_lf(temporary, text)
    temporary.replace(target)
    return sha256_bytes(text.encode("utf-8"))


def _display_path(path: Path, repo_root: Path = ROOT) -> str:
    try:
        return path.resolve().relative_to(repo_root.resolve()).as_posix()
    except ValueError:
        return str(path.resolve())


def _state_number(state_id: str) -> int:
    return int(state_id[1:])


# --------------------------------------------------------------------------- #
# XML frames
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Frame:
    """Parsed accessibility frame plus the derived state signature."""

    relative_path: str
    resource_ids: tuple[str, ...]
    resource_id_count: int
    signature: str
    all_text_fingerprint: str
    app_text_fingerprint: str
    item_titles: tuple[str, ...]
    text_values: tuple[str, ...]
    content_desc_values: tuple[str, ...]
    app_text_values: tuple[str, ...]
    app_content_desc_values: tuple[str, ...]


def _frame_from_root(
    relative_path: str,
    root: ET.Element,
    *,
    item_title_resource_id: str = DEFAULT_ITEM_TITLE_RESOURCE_ID,
    app_package: str = DEFAULT_APP_PACKAGE,
) -> Frame:
    resource_ids: set[str] = set()
    all_pairs: list[tuple[str, str, str]] = []
    app_pairs: list[tuple[str, str, str]] = []
    item_titles: list[str] = []
    text_values: set[str] = set()
    desc_values: set[str] = set()
    app_text_values: set[str] = set()
    app_desc_values: set[str] = set()

    for element in root.iter():
        resource_id = element.get("resource-id")
        if resource_id:
            resource_ids.add(resource_id)
        text = element.get("text") or ""
        content_desc = element.get("content-desc") or ""
        if resource_id == item_title_resource_id:
            item_titles.append(text)
        if text or content_desc:
            node_key = resource_id or element.get("class") or element.tag
            pair = (node_key, text, content_desc)
            all_pairs.append(pair)
            if text:
                text_values.add(text)
            if content_desc:
                desc_values.add(content_desc)
            if element.get("package") == app_package:
                app_pairs.append(pair)
                if text:
                    app_text_values.add(text)
                if content_desc:
                    app_desc_values.add(content_desc)

    ordered_ids = tuple(sorted(resource_ids))
    signature = hashlib.md5("\n".join(ordered_ids).encode("utf-8")).hexdigest()[:10]
    all_pairs_sorted = sorted(all_pairs)
    app_pairs_sorted = sorted(app_pairs)
    return Frame(
        relative_path=relative_path,
        resource_ids=ordered_ids,
        resource_id_count=len(ordered_ids),
        signature=signature,
        all_text_fingerprint=sha256_bytes(canonical_json_bytes(all_pairs_sorted))[:TEXT_FINGERPRINT_LENGTH],
        app_text_fingerprint=sha256_bytes(canonical_json_bytes(app_pairs_sorted))[:TEXT_FINGERPRINT_LENGTH],
        item_titles=tuple(item_titles),
        text_values=tuple(sorted(text_values)),
        content_desc_values=tuple(sorted(desc_values)),
        app_text_values=tuple(sorted(app_text_values)),
        app_content_desc_values=tuple(sorted(app_desc_values)),
    )


class XmlFrameStore:
    """Resolves relative XML paths under a source package and caches parsed frames."""

    def __init__(
        self,
        source_package: str | Path,
        *,
        item_title_resource_id: str = DEFAULT_ITEM_TITLE_RESOURCE_ID,
        app_package: str = DEFAULT_APP_PACKAGE,
    ) -> None:
        self.source_package = Path(source_package).resolve()
        self.item_title_resource_id = item_title_resource_id
        self.app_package = app_package
        self._cache: dict[str, tuple[Frame | None, str | None]] = {}

    def load(self, relative_path: str | None) -> tuple[Frame | None, str | None]:
        if relative_path is None:
            return None, "NO_PATH"
        if relative_path in self._cache:
            return self._cache[relative_path]
        result = self._load_uncached(relative_path)
        self._cache[relative_path] = result
        return result

    def _load_uncached(self, relative_path: str) -> tuple[Frame | None, str | None]:
        candidate = Path(relative_path)
        if candidate.is_absolute() or ".." in candidate.parts:
            return None, "UNSAFE_PATH"
        resolved = (self.source_package / candidate).resolve()
        try:
            resolved.relative_to(self.source_package)
        except ValueError:
            return None, "PATH_ESCAPES_PACKAGE"
        if not resolved.is_file():
            return None, "FILE_NOT_FOUND"
        try:
            root = ET.parse(resolved).getroot()
        except (ET.ParseError, OSError) as exc:
            return None, f"XML_PARSE_ERROR: {exc}"
        frame = _frame_from_root(
            candidate.as_posix(),
            root,
            item_title_resource_id=self.item_title_resource_id,
            app_package=self.app_package,
        )
        return frame, None


# --------------------------------------------------------------------------- #
# Input loading and pairing
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class PairedEvent:
    event: dict[str, Any]
    mapping: dict[str, Any]
    event_type: str
    source_line: int

    @property
    def event_id(self) -> str:
        return str(self.event["event_id"])


@dataclass
class EventPlan:
    paired: PairedEvent
    pre_xml: str | None
    post_xml: str | None
    pre_frame: Frame | None
    post_frame: Frame | None
    pre_xml_error: str | None
    post_xml_error: str | None
    pbt_start_xml: str | None
    pbt_end_xml: str | None
    boundary_context: list[dict[str, Any]]
    expected_event_level: bool
    coverage: str
    state_sig: str | None = None
    pre_sig: str | None = None
    post_sig: str | None = None
    state_id: str | None = None
    pre_state_id: str | None = None
    post_state_id: str | None = None
    missing_reason: str | None = None

    @property
    def event(self) -> dict[str, Any]:
        return self.paired.event

    @property
    def event_id(self) -> str:
        return self.paired.event_id

    @property
    def event_type(self) -> str:
        return self.paired.event_type

    @property
    def source_line(self) -> int:
        return self.paired.source_line

    @property
    def boundary(self) -> str:
        return str(self.event["boundary"])

    @property
    def action(self) -> str | None:
        return self.event.get("action")

    @property
    def pbt_id(self) -> str | None:
        return self.event.get("pbt_id")


def read_jsonl(path: str | Path) -> list[dict[str, Any]]:
    source = Path(path)
    try:
        text = source.read_text(encoding="utf-8")
    except OSError as exc:
        raise GraphBuildError(f"cannot read {source}: {exc}", code="INPUT_READ_ERROR") from exc
    items: list[dict[str, Any]] = []
    for line_number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError as exc:
            raise GraphBuildError(f"{source}:{line_number}: invalid JSON: {exc}", code="INPUT_JSON_ERROR") from exc
        if not isinstance(value, dict):
            raise GraphBuildError(f"{source}:{line_number}: JSONL line must be an object", code="INPUT_SCHEMA_ERROR")
        items.append(value)
    if not items:
        raise GraphBuildError(f"{source}: empty JSONL", code="INPUT_EMPTY")
    return items


def _require_text(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value:
        raise GraphBuildError(f"{where} must be a non-empty string", code="INPUT_SCHEMA_ERROR")
    return value


def pair_inputs(events: Sequence[Mapping[str, Any]], mappings: Sequence[Mapping[str, Any]]) -> list[PairedEvent]:
    """Validate, align and sort normalized events with source_map rows."""

    if not events:
        raise GraphBuildError("normalized trace is empty", code="INPUT_EMPTY")
    if not mappings:
        raise GraphBuildError("source map is empty", code="INPUT_EMPTY")

    event_by_id: dict[str, Mapping[str, Any]] = {}
    line_to_id: dict[int, str] = {}
    for index, event in enumerate(events):
        if not isinstance(event, Mapping):
            raise GraphBuildError(f"event[{index}] must be an object", code="INPUT_SCHEMA_ERROR")
        event_id = _require_text(event.get("event_id"), f"event[{index}].event_id")
        if event_id in event_by_id:
            raise GraphBuildError(f"duplicate event_id: {event_id}", code="DUPLICATE_EVENT_ID")
        line = event.get("source_line_1based")
        if isinstance(line, bool) or not isinstance(line, int) or line < 1:
            raise GraphBuildError(f"{event_id}: source_line_1based must be an integer >= 1", code="INPUT_SCHEMA_ERROR")
        if line in line_to_id:
            raise GraphBuildError(f"duplicate source_line_1based {line}: {line_to_id[line]} / {event_id}", code="DUPLICATE_SOURCE_LINE")
        line_to_id[line] = event_id
        boundary = event.get("boundary")
        if boundary not in BOUNDARIES:
            raise GraphBuildError(f"{event_id}: unsupported boundary {boundary!r}", code="INPUT_SCHEMA_ERROR")
        event_by_id[event_id] = event

    mapping_by_id: dict[str, Mapping[str, Any]] = {}
    for index, mapping in enumerate(mappings):
        if not isinstance(mapping, Mapping):
            raise GraphBuildError(f"source_map[{index}] must be an object", code="INPUT_SCHEMA_ERROR")
        event_id = _require_text(mapping.get("event_id"), f"source_map[{index}].event_id")
        if event_id in mapping_by_id:
            raise GraphBuildError(f"duplicate source_map event_id: {event_id}", code="DUPLICATE_EVENT_ID")
        mapping_by_id[event_id] = mapping
    if set(mapping_by_id) != set(event_by_id):
        missing = sorted(set(event_by_id) - set(mapping_by_id))[:5]
        extra = sorted(set(mapping_by_id) - set(event_by_id))[:5]
        raise GraphBuildError(
            f"event_id sets differ between normalized trace and source_map; missing={missing}, extra={extra}",
            code="INPUT_ID_MISMATCH",
        )

    ordered_events = sorted(event_by_id.values(), key=lambda item: (item["source_line_1based"], item["event_id"]))
    paired: list[PairedEvent] = []
    for event in ordered_events:
        event_id = str(event["event_id"])
        mapping = mapping_by_id[event_id]
        if mapping.get("source_line_1based") not in (None, event["source_line_1based"]):
            raise GraphBuildError(f"{event_id}: source_line mismatch between normalized trace and source_map", code="INPUT_MISMATCH")
        source_event = mapping.get("source_event")
        if not isinstance(source_event, Mapping):
            raise GraphBuildError(f"{event_id}: source_map.source_event must be an object", code="INPUT_SCHEMA_ERROR")
        event_type = source_event.get("Type")
        if event_type not in EVENT_TYPES:
            raise GraphBuildError(f"{event_id}: unsupported source event Type {event_type!r}", code="INPUT_SCHEMA_ERROR")
        xml_mapping = mapping.get("xml_mapping")
        if not isinstance(xml_mapping, Mapping):
            raise GraphBuildError(f"{event_id}: source_map.xml_mapping must be an object", code="INPUT_SCHEMA_ERROR")

        boundary = event["boundary"]
        is_action = boundary == "action"
        if is_action and event_type not in ("Monkey", "Script"):
            raise GraphBuildError(f"{event_id}: boundary=action requires Type Monkey/Script, got {event_type}", code="INPUT_MISMATCH")
        if not is_action and event_type != "ScriptInfo":
            raise GraphBuildError(f"{event_id}: non-action boundary requires Type ScriptInfo, got {event_type}", code="INPUT_MISMATCH")
        if is_action:
            _require_text(event.get("action"), f"{event_id}.action")
        elif event.get("action") is not None:
            raise GraphBuildError(f"{event_id}: PBT boundary marker must have action=null", code="INPUT_MISMATCH")
        if "payload" in event and not isinstance(event["payload"], Mapping):
            raise GraphBuildError(f"{event_id}: payload must be an object", code="INPUT_SCHEMA_ERROR")
        pbt_id = event.get("pbt_id")
        if pbt_id is not None and (not isinstance(pbt_id, str) or not pbt_id):
            raise GraphBuildError(f"{event_id}: pbt_id must be null or a non-empty string", code="INPUT_SCHEMA_ERROR")
        raw_steps = source_event.get("MonkeyStepsCount")
        if raw_steps is not None and event.get("monkey_steps_count") is not None and raw_steps != event["monkey_steps_count"]:
            raise GraphBuildError(f"{event_id}: MonkeyStepsCount mismatch between normalized trace and source_map", code="INPUT_MISMATCH")

        evidence = event.get("evidence_refs")
        if evidence is not None and not isinstance(evidence, Mapping):
            raise GraphBuildError(f"{event_id}: evidence_refs must be an object", code="INPUT_SCHEMA_ERROR")
        evidence = evidence or {}
        for key in ("pre_xml", "post_xml"):
            map_value = xml_mapping.get(key)
            ev_value = evidence.get(key)
            if map_value is not None and ev_value is not None and map_value != ev_value:
                raise GraphBuildError(
                    f"{event_id}: {key} mismatch between normalized trace and source_map ({ev_value!r} vs {map_value!r})",
                    code="EVIDENCE_REF_MISMATCH",
                )
            if map_value is None and ev_value is not None:
                raise GraphBuildError(f"{event_id}: {key} present in normalized trace but absent in source_map", code="EVIDENCE_REF_MISMATCH")

        paired.append(PairedEvent(event=dict(event), mapping=dict(mapping), event_type=str(event_type), source_line=int(event["source_line_1based"])))
    return paired


# --------------------------------------------------------------------------- #
# Event classification
# --------------------------------------------------------------------------- #


def _plan_event(paired: PairedEvent, store: XmlFrameStore) -> EventPlan:
    event = paired.event
    xml_mapping = paired.mapping["xml_mapping"]
    pre_xml = xml_mapping.get("pre_xml")
    post_xml = xml_mapping.get("post_xml")
    pbt_start_xml = xml_mapping.get("pbt_start_xml")
    pbt_end_xml = xml_mapping.get("pbt_end_xml")
    expected_event_level = bool(xml_mapping.get("event_level_xml_available", False))

    pre_frame, pre_error = store.load(pre_xml)
    post_frame, post_error = store.load(post_xml)
    boundary_context: list[dict[str, Any]] = []
    for role, rel in (("pbt_start", pbt_start_xml), ("pbt_end", pbt_end_xml)):
        if rel is None:
            continue
        frame, error = store.load(rel)
        boundary_context.append(
            {
                "role": role,
                "xml": rel,
                "resolved": frame is not None,
                "signature": frame.signature if frame is not None else None,
                "error": error,
            }
        )
    boundary_context_usable = any(item["resolved"] for item in boundary_context)

    plan = EventPlan(
        paired=paired,
        pre_xml=pre_xml,
        post_xml=post_xml,
        pre_frame=pre_frame,
        post_frame=post_frame,
        pre_xml_error=pre_error,
        post_xml_error=post_error,
        pbt_start_xml=pbt_start_xml,
        pbt_end_xml=pbt_end_xml,
        boundary_context=boundary_context,
        expected_event_level=expected_event_level,
        coverage="missing",
    )

    boundary = paired.event["boundary"]
    if boundary == "action":
        if post_frame is not None:
            plan.coverage = "event_level"
            plan.state_sig = post_frame.signature
            plan.post_sig = post_frame.signature
            plan.pre_sig = pre_frame.signature if pre_frame is not None else None
        elif (not expected_event_level) and boundary_context_usable:
            plan.coverage = "boundary_only"
        else:
            plan.coverage = "missing"
            if (not expected_event_level) and (not boundary_context_usable):
                plan.missing_reason = "no_event_level_xml_and_no_resolved_boundary_context"
            elif post_xml is None:
                plan.missing_reason = "no_post_xml_mapping"
            elif post_error:
                plan.missing_reason = f"post_xml_unresolved:{post_error}"
            else:
                plan.missing_reason = "no_event_level_post_state"
    elif boundary == "pbt_start":
        if pre_frame is not None:
            plan.coverage = "event_level"
            plan.state_sig = pre_frame.signature
            plan.pre_sig = pre_frame.signature
            plan.post_sig = post_frame.signature if post_frame is not None else None
        elif (not expected_event_level) and boundary_context_usable:
            plan.coverage = "boundary_only"
        else:
            plan.coverage = "missing"
            if pre_xml is None:
                plan.missing_reason = "no_pre_xml_mapping_for_pbt_start"
            elif pre_error:
                plan.missing_reason = f"pre_xml_unresolved:{pre_error}"
            else:
                plan.missing_reason = "no_start_boundary_state"
    elif boundary in ("pbt_pass", "pbt_fail"):
        if post_frame is not None:
            plan.coverage = "event_level"
            plan.state_sig = post_frame.signature
            plan.post_sig = post_frame.signature
            plan.pre_sig = pre_frame.signature if pre_frame is not None else None
        elif (not expected_event_level) and boundary_context_usable:
            plan.coverage = "boundary_only"
        else:
            plan.coverage = "missing"
            if post_xml is None:
                plan.missing_reason = f"no_post_xml_mapping_for_{boundary}"
            elif post_error:
                plan.missing_reason = f"post_xml_unresolved:{post_error}"
            else:
                plan.missing_reason = "no_end_boundary_state"
    else:  # pragma: no cover - pair_inputs already rejects unknown boundaries
        raise GraphBuildError(f"{paired.event_id}: unsupported boundary {boundary!r}", code="INPUT_SCHEMA_ERROR")
    return plan


def _assign_state_ids(plans: Sequence[EventPlan]) -> tuple[list[dict[str, Any]], dict[str, list[Frame]], list[str]]:
    """Assign S01.. ids in first-observation order and return observations."""

    state_order: list[str] = []
    frames_by_sig: dict[str, list[Frame]] = defaultdict(list)
    observations: list[dict[str, Any]] = []

    def note_frame(sig: str, frame: Frame) -> None:
        if sig not in state_order:
            state_order.append(sig)
        frames_by_sig[sig].append(frame)

    for plan in plans:
        if plan.coverage != "event_level":
            continue
        if plan.pre_sig is not None and plan.pre_frame is not None:
            note_frame(plan.pre_sig, plan.pre_frame)
            observations.append(
                {
                    "event_id": plan.event_id,
                    "source_line_1based": plan.source_line,
                    "phase": "pre",
                    "xml": plan.pre_xml,
                    "signature": plan.pre_sig,
                }
            )
        if plan.post_sig is not None and plan.post_frame is not None:
            note_frame(plan.post_sig, plan.post_frame)
            observations.append(
                {
                    "event_id": plan.event_id,
                    "source_line_1based": plan.source_line,
                    "phase": "post",
                    "xml": plan.post_xml,
                    "signature": plan.post_sig,
                }
            )

    # MD5-10 truncation could theoretically collide; fail closed if two frames
    # sharing a signature do not carry the same resource-id set.
    for sig, frames in frames_by_sig.items():
        rid_sets = {frame.resource_ids for frame in frames}
        if len(rid_sets) != 1:
            raise GraphBuildError(
                f"signature {sig} maps to different resource-id sets (truncated MD5 collision?)",
                code="SIGNATURE_RID_COLLISION",
            )

    state_ids = {sig: f"S{index:02d}" for index, sig in enumerate(state_order, 1)}

    for plan in plans:
        if plan.coverage != "event_level":
            continue
        plan.state_id = state_ids[plan.state_sig] if plan.state_sig else None
        plan.pre_state_id = state_ids[plan.pre_sig] if plan.pre_sig else None
        plan.post_state_id = state_ids[plan.post_sig] if plan.post_sig else None
        if plan.state_id is None:  # defensive; event_level requires a state
            raise GraphBuildError(f"{plan.event_id}: event_level mapping has no state", code="INTERNAL_STATE_ERROR")
        if plan.boundary == "pbt_start" and plan.state_id != plan.pre_state_id:
            raise GraphBuildError(f"{plan.event_id}: pbt_start state must equal pre_state_id", code="INTERNAL_STATE_ERROR")
        if plan.boundary in ("pbt_pass", "pbt_fail") and plan.state_id != plan.post_state_id:
            raise GraphBuildError(f"{plan.event_id}: {plan.boundary} state must equal post_state_id", code="INTERNAL_STATE_ERROR")
        if plan.boundary == "action" and plan.state_id != plan.post_state_id:
            raise GraphBuildError(f"{plan.event_id}: action state must equal post_state_id", code="INTERNAL_STATE_ERROR")
    return observations, frames_by_sig, state_order


# --------------------------------------------------------------------------- #
# Graph assembly
# --------------------------------------------------------------------------- #


def build_graph(
    events: Sequence[Mapping[str, Any]],
    mappings: Sequence[Mapping[str, Any]],
    store: XmlFrameStore,
    *,
    trace_id: str,
    source_trace_sha256: str,
    normalized_trace_sha256: str | None = None,
    contract_schema: Mapping[str, Any] | None = None,
    contract_meta: Mapping[str, Any] | None = None,
    inputs_meta: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build ``graph.json`` and its audit report from in-memory inputs.

    Raises :class:`GraphBuildError` (with ``.report`` attached) if schema
    validation or any business assertion fails.
    """

    paired = pair_inputs(events, mappings)
    plans = [_plan_event(item, store) for item in paired]
    observations, frames_by_sig, state_order = _assign_state_ids(plans)
    state_ids = {sig: f"S{index:02d}" for index, sig in enumerate(state_order, 1)}

    # ---- nodes ---------------------------------------------------------- #
    nodes: list[dict[str, Any]] = []
    for sig in state_order:
        frames = frames_by_sig[sig]
        first_frame = frames[0]
        state_id = state_ids[sig]
        observing = [
            plan
            for plan in plans
            if plan.coverage == "event_level"
            and state_id in {plan.state_id, plan.pre_state_id, plan.post_state_id}
        ]
        if not observing:
            raise GraphBuildError(f"state {state_id} ({sig}) is not observed by any event", code="INTERNAL_STATE_ERROR")
        first_plan = min(observing, key=lambda item: (item.source_line, item.event_id))
        nodes.append(
            {
                "state_id": state_id,
                "signature": sig,
                "resource_id_count": first_frame.resource_id_count,
                "first_event": first_plan.event_id,
                "visit_count": len({plan.event_id for plan in observing}),
                "resource_ids": list(first_frame.resource_ids),
            }
        )

    # ---- event_state ---------------------------------------------------- #
    event_state: list[dict[str, Any]] = []
    for plan in plans:
        event_state.append(
            {
                "event_id": plan.event_id,
                "state_id": plan.state_id,
                "coverage": plan.coverage,
                "event_type": plan.event_type,
                "source_line_1based": plan.source_line,
                "pre_state_id": plan.pre_state_id,
                "post_state_id": plan.post_state_id,
                "pbt_id": plan.pbt_id,
            }
        )

    # ---- edges / self-loops -------------------------------------------- #
    edge_witnesses: dict[tuple[str, str], list[str]] = defaultdict(list)
    for plan in plans:
        if plan.boundary != "action" or plan.coverage != "event_level":
            continue
        if plan.pre_state_id is not None and plan.post_state_id is not None:
            edge_witnesses[(plan.pre_state_id, plan.post_state_id)].append(plan.event_id)

    edges: list[dict[str, Any]] = []
    for (source, target) in sorted(edge_witnesses, key=lambda pair: (_state_number(pair[0]), _state_number(pair[1]))):
        witnesses = edge_witnesses[(source, target)]
        edges.append({"from": source, "to": target, "count": len(witnesses), "events": list(witnesses)})
    self_loops: list[dict[str, Any]] = [
        {"state_id": edge["from"], "count": edge["count"], "events": list(edge["events"])}
        for edge in edges
        if edge["from"] == edge["to"]
    ]

    # ---- coverage ------------------------------------------------------- #
    coverage_lists: dict[str, list[str]] = {name: [] for name in COVERAGE_CLASSES}
    for entry in event_state:
        coverage_lists[entry["coverage"]].append(entry["event_id"])
    by_event_type: dict[str, dict[str, int]] = {}
    for event_type in EVENT_TYPES:
        type_entries = [entry for entry in event_state if entry["event_type"] == event_type]
        counts = Counter(entry["coverage"] for entry in type_entries)
        by_event_type[event_type] = {
            "total": len(type_entries),
            "event_level": counts.get("event_level", 0),
            "boundary_only": counts.get("boundary_only", 0),
            "missing": counts.get("missing", 0),
        }
    coverage: dict[str, Any] = {
        "event_level_events": coverage_lists["event_level"],
        "boundary_only_events": coverage_lists["boundary_only"],
        "missing_events": coverage_lists["missing"],
        "by_event_type": by_event_type,
    }

    # ---- graph document ------------------------------------------------- #
    graph: dict[str, Any] = {
        "schema_version": "graph-1",
        "trace_id": trace_id,
        "source_trace_sha256": source_trace_sha256,
        "generator": GENERATOR,
        "nodes": nodes,
        "edges": edges,
        "self_loops": self_loops,
        "event_state": event_state,
        "coverage": coverage,
    }
    if normalized_trace_sha256 is not None:
        graph["normalized_trace_sha256"] = normalized_trace_sha256

    # ---- audit report: captures, collisions, decisions ------------------ #
    capture_usage: dict[str, dict[str, Any]] = {}
    for observation in observations:
        rel = observation["xml"]
        entry = capture_usage.get(rel)
        if entry is None:
            entry = {
                "xml": rel,
                "signature": observation["signature"],
                "state_id": state_ids[observation["signature"]],
                "observations": [],
            }
            capture_usage[rel] = entry
        entry["observations"].append(
            {
                "event_id": observation["event_id"],
                "source_line_1based": observation["source_line_1based"],
                "phase": observation["phase"],
            }
        )

    # Resolve each capture's Frame object deterministically (frames_by_sig was
    # filled in first-observation order).
    frame_by_xml: dict[str, Frame] = {}
    for plan in plans:
        if plan.coverage != "event_level":
            continue
        if plan.pre_frame is not None and plan.pre_xml is not None:
            frame_by_xml.setdefault(plan.pre_xml, plan.pre_frame)
        if plan.post_frame is not None and plan.post_xml is not None:
            frame_by_xml.setdefault(plan.post_xml, plan.post_frame)

    signature_groups: list[dict[str, Any]] = []
    signature_collisions: list[dict[str, Any]] = []
    for sig in state_order:
        frames = frames_by_sig[sig]
        state_id = state_ids[sig]
        captures = [capture_usage[rel] for rel in capture_usage if capture_usage[rel]["signature"] == sig]
        frame_list = [frame_by_xml[item["xml"]] for item in captures]
        all_fps = sorted({frame.all_text_fingerprint for frame in frame_list})
        app_fps = sorted({frame.app_text_fingerprint for frame in frame_list})
        title_lists = sorted({tuple(frame.item_titles) for frame in frame_list})
        event_ids: list[str] = []
        seen: set[str] = set()
        for item in captures:
            for observation in item["observations"]:
                if observation["event_id"] not in seen:
                    seen.add(observation["event_id"])
                    event_ids.append(observation["event_id"])
        event_ids.sort(key=lambda event_id: next(plan.source_line for plan in plans if plan.event_id == event_id))
        item_title_divergence = len(title_lists) > 1
        app_text_divergence = len(app_fps) > 1
        all_text_divergence = len(all_fps) > 1
        if item_title_divergence:
            risk = "item_title_divergence"
        elif app_text_divergence:
            risk = "app_text_divergence"
        elif all_text_divergence:
            risk = "system_ui_or_non_app_text_divergence"
        else:
            risk = "none"
        group = {
            "signature": sig,
            "state_id": state_id,
            "resource_id_count": frames[0].resource_id_count,
            "capture_count": len(captures),
            "observation_count": sum(len(item["observations"]) for item in captures),
            "event_ids": event_ids,
            "distinct_all_text_fingerprints": len(all_fps),
            "distinct_app_text_fingerprints": len(app_fps),
            "distinct_item_title_lists": [list(titles) for titles in title_lists],
            "item_title_divergence": item_title_divergence,
            "app_text_divergence": app_text_divergence,
            "all_text_divergence": all_text_divergence,
            "content_risk": risk,
        }
        signature_groups.append(group)
        if not (all_text_divergence or app_text_divergence):
            continue
        capture_rows: list[dict[str, Any]] = []
        for item, frame in zip(captures, frame_list):
            capture_rows.append(
                {
                    "xml": item["xml"],
                    "event_ids": [obs["event_id"] for obs in item["observations"]],
                    "observations": item["observations"],
                    "all_text_fingerprint": frame.all_text_fingerprint,
                    "app_text_fingerprint": frame.app_text_fingerprint,
                    "item_titles": list(frame.item_titles),
                    "text_count": len(frame.text_values),
                    "content_desc_count": len(frame.content_desc_values),
                }
            )
        distinct_text = sorted({value for frame in frame_list for value in frame.text_values})
        distinct_desc = sorted({value for frame in frame_list for value in frame.content_desc_values})
        distinct_app_text = sorted({value for frame in frame_list for value in frame.app_text_values})
        distinct_app_desc = sorted({value for frame in frame_list for value in frame.app_content_desc_values})
        if item_title_divergence:
            risk_note = (
                "Same resource-id signature but different item_title text across captures; "
                "the structural graph cannot distinguish these states and must not be used as an Oracle. "
                "Oracle must decode XML text and compare the exact title."
            )
        elif app_text_divergence:
            risk_note = (
                "Same resource-id signature but different app text/content-desc across captures; "
                "the structural graph collapses these content states. Oracle must read XML text."
            )
        else:
            risk_note = "Same resource-id signature; only non-app (for example system UI) text differs."
        collision = dict(group)
        collision.update(
            {
                "captures": capture_rows,
                "distinct_text_values": distinct_text,
                "distinct_content_desc_values": distinct_desc,
                "distinct_app_text_values": distinct_app_text,
                "distinct_app_content_desc_values": distinct_app_desc,
                "note": risk_note,
            }
        )
        signature_collisions.append(collision)

    action_edge_decisions: list[dict[str, Any]] = []
    pbt_marker_events: list[dict[str, Any]] = []
    boundary_only_details: list[dict[str, Any]] = []
    missing_details: list[dict[str, Any]] = []
    edge_event_ids = {event_id for edge in edges for event_id in edge["events"]}

    for plan in plans:
        row = {
            "event_id": plan.event_id,
            "source_line_1based": plan.source_line,
            "event_type": plan.event_type,
            "action": plan.action,
            "boundary": plan.boundary,
            "pbt_id": plan.pbt_id,
            "coverage": plan.coverage,
            "pre_xml": plan.pre_xml,
            "post_xml": plan.post_xml,
            "pre_xml_error": plan.pre_xml_error,
            "post_xml_error": plan.post_xml_error,
            "pre_state_id": plan.pre_state_id,
            "post_state_id": plan.post_state_id,
            "state_id": plan.state_id,
            "missing_reason": plan.missing_reason,
        }
        if plan.boundary == "action":
            created = plan.event_id in edge_event_ids
            edge_from = plan.pre_state_id if created else None
            edge_to = plan.post_state_id if created else None
            if created:
                decision, reason = "EDGE_CREATED", None
            elif plan.coverage == "boundary_only":
                decision, reason = "NO_EDGE_BOUNDARY_ONLY", "BOUNDARY_ONLY_NO_EVENT_LEVEL_XML"
            elif plan.coverage == "missing":
                decision, reason = "NO_EDGE_MISSING", "MISSING_EVENT_LEVEL_XML"
            elif plan.pre_state_id is None:
                decision, reason = "NO_EDGE_PARTIAL", "PRE_STATE_UNAVAILABLE"
            else:  # pragma: no cover - defensive
                decision, reason = "NO_EDGE_UNKNOWN", "UNEXPECTED_STATE_COMBINATION"
            row.update(
                {
                    "edge_created": created,
                    "from": edge_from,
                    "to": edge_to,
                    "decision": decision,
                    "reason": reason,
                }
            )
            action_edge_decisions.append(row)
        else:
            row.update(
                {
                    "edge_created": False,
                    "from": None,
                    "to": None,
                    "decision": "NO_EDGE_PBT_MARKER",
                    "reason": "PBT_BOUNDARY_MARKER",
                }
            )
            pbt_marker_events.append(row)
        if plan.coverage == "boundary_only":
            boundary_only_details.append(
                {
                    "event_id": plan.event_id,
                    "source_line_1based": plan.source_line,
                    "event_type": plan.event_type,
                    "action": plan.action,
                    "pbt_id": plan.pbt_id,
                    "boundary_context": plan.boundary_context,
                    "state_id": None,
                    "pre_state_id": None,
                    "post_state_id": None,
                    "note": "No event-level XML; only enclosing PBT start/end context exists. No state assigned and no edge created.",
                }
            )
        if plan.coverage == "missing":
            missing_details.append(
                {
                    "event_id": plan.event_id,
                    "source_line_1based": plan.source_line,
                    "event_type": plan.event_type,
                    "boundary": plan.boundary,
                    "action": plan.action,
                    "pbt_id": plan.pbt_id,
                    "pre_xml": plan.pre_xml,
                    "post_xml": plan.post_xml,
                    "pre_xml_error": plan.pre_xml_error,
                    "post_xml_error": plan.post_xml_error,
                    "boundary_context": plan.boundary_context,
                    "missing_reason": plan.missing_reason,
                    "state_id": None,
                    "pre_state_id": None,
                    "post_state_id": None,
                }
            )

    all_event_level_count = sum(1 for entry in event_state if entry["coverage"] == "event_level")
    boundary_only_count = sum(1 for entry in event_state if entry["coverage"] == "boundary_only")
    missing_count = sum(1 for entry in event_state if entry["coverage"] == "missing")
    action_plans = [plan for plan in plans if plan.boundary == "action"]
    action_coverage = Counter(plan.coverage for plan in action_plans)
    transition_count = sum(edge["count"] for edge in edges)
    self_loop_transition_count = sum(loop["count"] for loop in self_loops)
    summary: dict[str, Any] = {
        "event_count": len(event_state),
        "action_event_count": len(action_plans),
        "non_action_event_count": len(plans) - len(action_plans),
        "node_count": len(nodes),
        "edge_count": len(edges),
        "transition_count": transition_count,
        "self_loop_count": len(self_loops),
        "self_loop_transition_count": self_loop_transition_count,
        "event_level_capture_count": len(capture_usage),
        "distinct_signature_count": len(state_order),
        "signature_collision_count": len(signature_collisions),
        "signature_collision_groups": sorted(
            (item["signature"] for item in signature_collisions),
            key=lambda sig: _state_number(state_ids[sig]),
        ),
        "coverage": {
            "all_events": {"event_level": all_event_level_count, "boundary_only": boundary_only_count, "missing": missing_count},
            "action_events": {
                "event_level": action_coverage.get("event_level", 0),
                "boundary_only": action_coverage.get("boundary_only", 0),
                "missing": action_coverage.get("missing", 0),
            },
        },
        "by_event_type": by_event_type,
        "boundary_only_event_ids": list(coverage_lists["boundary_only"]),
        "missing_event_ids": list(coverage_lists["missing"]),
    }

    # ---- schema validation --------------------------------------------- #
    schema_errors: list[ValidationError] = []
    schema_meta = dict(contract_meta or {})
    if contract_schema is not None:
        schema_errors = validate_instance(graph, contract_schema)
        schema_meta.setdefault("schema_version", "graph-1")
        schema_meta.setdefault("validator", "platform/backend/contract_validation.py (Draft 2020-12 subset)")
        schema_meta["valid"] = not schema_errors
        schema_meta["errors"] = [error.to_dict() for error in schema_errors]
    else:
        schema_meta = {
            "schema_version": "graph-1",
            "validator": None,
            "valid": None,
            "errors": [],
            "note": "No contract schema supplied to build_graph(); schema validation skipped (core tests only).",
        }

    report: dict[str, Any] = {
        "schema": "llm-tr-graph-build-report-1",
        "builder": {"name": BUILDER_NAME, "version": BUILDER_VERSION, "generator": GENERATOR},
        "scope": "Offline graph build only; no device, model, network or replay. The graph is structural context, not an Oracle.",
        "trace": {
            "trace_id": trace_id,
            "source_trace_sha256": source_trace_sha256,
            "normalized_trace_sha256": normalized_trace_sha256,
            "event_count": len(plans),
        },
        "inputs": dict(inputs_meta or {}),
        "summary": summary,
        "action_edge_decisions": action_edge_decisions,
        "pbt_marker_events": pbt_marker_events,
        "boundary_only_details": boundary_only_details,
        "missing_details": missing_details,
        "signature_groups": signature_groups,
        "signature_collisions": signature_collisions,
        "schema_validation": schema_meta,
        "business_assertions": [],
        "known_limitations": [
            "State signatures use only the non-empty resource-id set (MD5 first 10 hex). Structurally equal states with different text collapse; see signature_collisions and contracts/README.md §2.1.",
            "Boundary-only events (14 Script actions in wiki_rename102_v2) have no state and no edges; their enclosing PBT start/end XML is reported in boundary_only_details but is not turned into fabricated transitions.",
            "The graph is not an Oracle and cannot decide TARGET_VIOLATION / NOT_REPRODUCED; exact item_title comparisons must be done from XML text by the independent Oracle.",
            "No wall-clock timestamp is written to graph.json so repeated builds are byte-reproducible.",
        ],
    }

    report["business_assertions"] = _run_business_assertions(graph, plans, observations, capture_usage, frames_by_sig, signature_groups, signature_collisions, action_edge_decisions, pbt_marker_events, boundary_only_details, missing_details, schema_errors, summary, state_order)
    failed = [item for item in report["business_assertions"] if item["status"] != "PASS"]
    report["status"] = "PASS" if (not schema_errors and not failed) else "FAIL"
    report["validation_summary"] = {
        "schema_valid": not schema_errors,
        "schema_error_count": len(schema_errors),
        "business_assertion_count": len(report["business_assertions"]),
        "business_failed_count": len(failed),
    }
    if schema_errors or failed:
        messages = [f"schema:{error}" for error in schema_errors[:5]] + [f"{item['id']}: {item['detail']}" for item in failed[:5]]
        raise GraphBuildError("graph validation failed: " + "; ".join(messages), code="GRAPH_VALIDATION_FAILED", report=report)
    return graph, report


# --------------------------------------------------------------------------- #
# Business assertions
# --------------------------------------------------------------------------- #


def _run_business_assertions(
    graph: Mapping[str, Any],
    plans: Sequence[EventPlan],
    observations: Sequence[Mapping[str, Any]],
    capture_usage: Mapping[str, Mapping[str, Any]],
    frames_by_sig: Mapping[str, Sequence[Frame]],
    signature_groups: Sequence[Mapping[str, Any]],
    signature_collisions: Sequence[Mapping[str, Any]],
    action_edge_decisions: Sequence[Mapping[str, Any]],
    pbt_marker_events: Sequence[Mapping[str, Any]],
    boundary_only_details: Sequence[Mapping[str, Any]],
    missing_details: Sequence[Mapping[str, Any]],
    schema_errors: Sequence[ValidationError],
    summary: Mapping[str, Any],
    state_order: Sequence[str],
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []

    def check(condition: Any, message: str) -> None:
        if not condition:
            raise AssertionError(message)

    def assertion(assertion_id: str, description: str, function: Callable[[], str | None]) -> None:
        try:
            detail = function()
            results.append({"id": assertion_id, "description": description, "status": "PASS", "detail": detail or "ok"})
        except AssertionError as exc:
            results.append({"id": assertion_id, "description": description, "status": "FAIL", "detail": str(exc)})
        except Exception as exc:  # an assertion bug must surface as FAIL, never hidden
            results.append({"id": assertion_id, "description": description, "status": "FAIL", "detail": f"assertion error: {exc}"})

    event_state = graph["event_state"]
    nodes = graph["nodes"]
    edges = graph["edges"]
    self_loops = graph["self_loops"]
    coverage = graph["coverage"]
    by_event_type = coverage["by_event_type"]
    node_ids = [node["state_id"] for node in nodes]
    node_id_set = set(node_ids)
    plan_by_id = {plan.event_id: plan for plan in plans}
    entry_by_id = {entry["event_id"]: entry for entry in event_state}
    state_by_id = {node["state_id"]: node for node in nodes}

    def a_event_state() -> str:
        check(len(event_state) == len(plans), f"event_state count {len(event_state)} != trace events {len(plans)}")
        for index, (entry, plan) in enumerate(zip(event_state, plans)):
            check(entry["event_id"] == plan.event_id, f"event_state[{index}] event_id mismatch")
            check(entry["event_type"] == plan.event_type, f"{plan.event_id}: event_type mismatch")
            check(entry["source_line_1based"] == plan.source_line, f"{plan.event_id}: source_line mismatch")
            check(entry["pbt_id"] == plan.pbt_id, f"{plan.event_id}: pbt_id mismatch")
            check(entry["coverage"] == plan.coverage, f"{plan.event_id}: coverage mismatch")
        lines = [entry["source_line_1based"] for entry in event_state]
        check(lines == sorted(lines) and len(set(lines)) == len(lines), "event_state is not strictly ordered by source_line_1based")
        return f"{len(event_state)} entries aligned with trace order"

    def a_coverage_partition() -> str:
        arrays = {
            "event_level": coverage["event_level_events"],
            "boundary_only": coverage["boundary_only_events"],
            "missing": coverage["missing_events"],
        }
        seen: set[str] = set()
        for name, values in arrays.items():
            check(len(values) == len(set(values)), f"coverage.{name} contains duplicates")
            check(not (seen & set(values)), f"coverage.{name} overlaps another coverage list")
            seen.update(values)
            check(
                all(entry_by_id.get(event_id, {}).get("coverage") == name for event_id in values),
                f"coverage.{name} disagrees with event_state.coverage",
            )
        check(seen == {entry["event_id"] for entry in event_state}, "coverage arrays do not partition event_state")
        check(len(coverage["event_level_events"]) == sum(1 for entry in event_state if entry["coverage"] == "event_level"), "event_level count mismatch")
        check(len(coverage["boundary_only_events"]) == sum(1 for entry in event_state if entry["coverage"] == "boundary_only"), "boundary_only count mismatch")
        check(len(coverage["missing_events"]) == sum(1 for entry in event_state if entry["coverage"] == "missing"), "missing count mismatch")
        for name, values in arrays.items():
            lines = [entry_by_id[event_id]["source_line_1based"] for event_id in values]
            check(lines == sorted(lines), f"coverage.{name} not ordered by source_line_1based")
        check(set(by_event_type) == set(EVENT_TYPES), f"by_event_type keys must be {EVENT_TYPES}")
        for event_type in EVENT_TYPES:
            counts = by_event_type[event_type]
            type_entries = [entry for entry in event_state if entry["event_type"] == event_type]
            check(counts["total"] == len(type_entries), f"by_event_type.{event_type}.total mismatch")
            for name in COVERAGE_CLASSES:
                check(counts[name] == sum(1 for entry in type_entries if entry["coverage"] == name), f"by_event_type.{event_type}.{name} mismatch")
            check(counts["event_level"] + counts["boundary_only"] + counts["missing"] == counts["total"], f"by_event_type.{event_type} sum mismatch")
        check(sum(by_event_type[t]["total"] for t in EVENT_TYPES) == len(event_state), "by_event_type totals do not sum to event count")
        for name in COVERAGE_CLASSES:
            check(sum(by_event_type[t][name] for t in EVENT_TYPES) == len(arrays[name]), f"by_event_type {name} does not sum to coverage list")
        return f"partition {len(arrays['event_level'])}/{len(arrays['boundary_only'])}/{len(arrays['missing'])}; by_event_type consistent"

    def a_coverage_semantics() -> str:
        for entry in event_state:
            plan = plan_by_id[entry["event_id"]]
            if entry["coverage"] == "event_level":
                check(entry["state_id"] in node_id_set, f"{entry['event_id']}: event_level state_id missing from nodes")
                check(entry["state_id"] == plan.state_id, f"{entry['event_id']}: state_id disagrees with plan")
                for key in ("pre_state_id", "post_state_id"):
                    check(entry[key] is None or entry[key] in node_id_set, f"{entry['event_id']}: {key} missing from nodes")
            else:
                check(
                    entry["state_id"] is None and entry["pre_state_id"] is None and entry["post_state_id"] is None,
                    f"{entry['event_id']}: {entry['coverage']} must have null state_id/pre_state_id/post_state_id",
                )
            if entry["coverage"] == "boundary_only":
                check(any(item["resolved"] for item in plan.boundary_context), f"{entry['event_id']}: boundary_only without resolved PBT boundary context")
            if entry["coverage"] == "missing":
                check(bool(plan.missing_reason), f"{entry['event_id']}: missing event has no recorded reason")
        return "event_level=>state; boundary_only/missing=>all null; boundary context/missing reasons recorded"

    def a_nodes_recompute() -> str:
        check(node_ids == [f"S{index:02d}" for index in range(1, len(nodes) + 1)], "node state_ids are not contiguous S01..Snn")
        observed_signatures: list[str] = []
        for entry in event_state:
            for sig in (entry["state_id"], entry["pre_state_id"], entry["post_state_id"]):
                if sig is not None:
                    observed_signatures.append(sig)
        check(set(observed_signatures) == node_id_set, "node set differs from states referenced by event_state")
        check(len(nodes) == len(state_order), "node count differs from unique signature count")
        first_lines: list[int] = []
        for node in nodes:
            sig = node["signature"]
            resource_ids = node.get("resource_ids")
            check(isinstance(resource_ids, list), f"{node['state_id']}: resource_ids missing")
            check(resource_ids == sorted(set(resource_ids)), f"{node['state_id']}: resource_ids not sorted/unique")
            check(len(resource_ids) == node["resource_id_count"], f"{node['state_id']}: resource_id_count mismatch")
            recomputed = hashlib.md5("\n".join(resource_ids).encode("utf-8")).hexdigest()[:10]
            check(recomputed == sig, f"{node['state_id']}: signature does not recompute from resource_ids")
            frame_rids = {frame.resource_ids for frame in frames_by_sig[sig]}
            check(len(frame_rids) == 1 and tuple(sorted(resource_ids)) == next(iter(frame_rids)), f"{node['state_id']}: frames disagree on resource_ids")
            observing = [
                entry
                for entry in event_state
                if node["state_id"] in {entry["state_id"], entry["pre_state_id"], entry["post_state_id"]}
            ]
            visits = {entry["event_id"] for entry in observing}
            check(node["visit_count"] == len(visits), f"{node['state_id']}: visit_count {node['visit_count']} != {len(visits)}")
            first_entry = min(observing, key=lambda item: (item["source_line_1based"], item["event_id"]))
            check(node["first_event"] == first_entry["event_id"], f"{node['state_id']}: first_event mismatch")
            first_lines.append(first_entry["source_line_1based"])
        check(first_lines == sorted(first_lines), "state_ids are not assigned in first-observation order")
        return f"{len(nodes)} nodes; signatures/resource_ids/visit_count/first_event recomputed"

    def a_edges_recompute() -> str:
        expected: dict[tuple[str, str], list[str]] = defaultdict(list)
        for entry in event_state:
            plan = plan_by_id[entry["event_id"]]
            if plan.boundary == "action" and entry["coverage"] == "event_level" and entry["pre_state_id"] and entry["post_state_id"]:
                expected[(entry["pre_state_id"], entry["post_state_id"])].append(entry["event_id"])
        actual_keys: list[tuple[str, str]] = []
        seen_witnesses: set[str] = set()
        for edge in edges:
            key = (edge["from"], edge["to"])
            actual_keys.append(key)
            check(edge["from"] in node_id_set and edge["to"] in node_id_set, f"edge {key} references unknown state")
            check(edge["count"] == len(edge["events"]), f"edge {key}: count != len(events)")
            check(edge["count"] >= 1, f"edge {key}: empty edge")
            check(len(edge["events"]) == len(set(edge["events"])), f"edge {key}: duplicate witness event")
            check(not (seen_witnesses & set(edge["events"])), f"edge {key}: event witnesses multiple edges")
            seen_witnesses.update(edge["events"])
            lines = [entry_by_id[event_id]["source_line_1based"] for event_id in edge["events"]]
            check(lines == sorted(lines), f"edge {key}: events not in trace order")
            for event_id in edge["events"]:
                entry = entry_by_id[event_id]
                plan = plan_by_id[event_id]
                check(plan.boundary == "action", f"edge {key}: witness {event_id} is not an action event")
                check(entry["coverage"] == "event_level", f"edge {key}: witness {event_id} is not event_level")
                check(entry["pre_state_id"] == edge["from"] and entry["post_state_id"] == edge["to"], f"edge {key}: witness {event_id} state mismatch")
        expected_keys = sorted(expected, key=lambda pair: (_state_number(pair[0]), _state_number(pair[1])))
        check(actual_keys == expected_keys, "edge set differs from event-level action transitions")
        for key, events in expected.items():
            edge = next(item for item in edges if (item["from"], item["to"]) == key)
            check(edge["events"] == events, f"edge {key}: witness list mismatch")
        check(sum(edge["count"] for edge in edges) == sum(len(events) for events in expected.values()), "transition count mismatch")
        return f"{len(edges)} edges / {len(seen_witnesses)} transitions reconstructed from event_state"

    def a_self_loops() -> str:
        expected = [
            {"state_id": edge["from"], "count": edge["count"], "events": list(edge["events"])}
            for edge in edges
            if edge["from"] == edge["to"]
        ]
        check(self_loops == expected, "self_loops does not mirror edges with from == to")
        return f"{len(self_loops)} self-loop pairs mirror edges"

    def a_boundary_isolation() -> str:
        edge_event_ids = {event_id for edge in edges for event_id in edge["events"]}
        for entry in event_state:
            plan = plan_by_id[entry["event_id"]]
            if entry["coverage"] != "event_level":
                check(entry["event_id"] not in edge_event_ids, f"{entry['event_id']}: non-event_level event appears in an edge")
            if plan.boundary != "action":
                check(entry["event_id"] not in edge_event_ids, f"{entry['event_id']}: PBT marker appears in an edge")
        check(len(action_edge_decisions) == sum(1 for plan in plans if plan.boundary == "action"), "action_edge_decisions does not cover every action event")
        created = [row for row in action_edge_decisions if row["edge_created"]]
        check({row["event_id"] for row in created} == edge_event_ids, "edge_created decisions disagree with edges")
        check(len(created) == len(edge_event_ids), "edge_created decision count mismatch")
        for row in action_edge_decisions:
            if row["edge_created"]:
                check(row["coverage"] == "event_level", f"{row['event_id']}: edge created for non-event-level action")
                check(row["pre_state_id"] is not None and row["post_state_id"] is not None, f"{row['event_id']}: edge created without both states")
                check((row["from"], row["to"]) == (row["pre_state_id"], row["post_state_id"]), f"{row['event_id']}: decision edge endpoints mismatch")
            else:
                check(row["from"] is None and row["to"] is None, f"{row['event_id']}: non-created decision carries edge endpoints")
                check(row["reason"] is not None, f"{row['event_id']}: non-created decision has no reason")
        check(all(not row["edge_created"] for row in pbt_marker_events), "PBT marker row claims an edge")
        boundary_only_ids = set(coverage["boundary_only_events"])
        missing_ids = set(coverage["missing_events"])
        for row in action_edge_decisions:
            if row["event_id"] in boundary_only_ids:
                check(row["decision"] == "NO_EDGE_BOUNDARY_ONLY", f"{row['event_id']}: boundary_only action not marked NO_EDGE_BOUNDARY_ONLY")
                check(row["coverage"] == "boundary_only" and not row["edge_created"], f"{row['event_id']}: boundary_only action created an edge")
            if row["event_id"] in missing_ids:
                check(row["decision"] == "NO_EDGE_MISSING" and not row["edge_created"], f"{row['event_id']}: missing action created an edge")
        return f"{len(created)} created / {len(action_edge_decisions) - len(created)} not created; boundary-only and missing isolated from edges"

    def a_capture_accounting() -> str:
        expected_observations = sum(
            1
            for entry in event_state
            if entry["coverage"] == "event_level"
            for value in (entry["pre_state_id"], entry["post_state_id"])
            if value is not None
        )
        check(len(observations) == expected_observations, "observation count differs from event_state pre/post states")
        check(len(capture_usage) == summary["event_level_capture_count"], "capture count mismatch")
        check(len(boundary_only_details) == len(coverage["boundary_only_events"]), "boundary_only_details count mismatch")
        check(len(missing_details) == len(coverage["missing_events"]), "missing_details count mismatch")
        for item in boundary_only_details:
            check(item["state_id"] is None and item["pre_state_id"] is None and item["post_state_id"] is None, f"{item['event_id']}: boundary_only detail has state")
            check(any(ctx["resolved"] for ctx in item["boundary_context"]), f"{item['event_id']}: boundary_only detail has no resolved context")
        for item in missing_details:
            check(item["state_id"] is None and item["pre_state_id"] is None and item["post_state_id"] is None, f"{item['event_id']}: missing detail has state")
            check(bool(item["missing_reason"]), f"{item['event_id']}: missing detail has no reason")
        total_capture_events = sum(group["capture_count"] for group in signature_groups)
        check(total_capture_events == len(capture_usage), "signature_groups capture_count does not sum to capture_usage")
        check(sum(group["observation_count"] for group in signature_groups) == len(observations), "signature_groups observation_count does not sum to observations")
        return f"{len(capture_usage)} captures / {len(observations)} observations; {len(boundary_only_details)} boundary_only; {len(missing_details)} missing"

    def a_collisions() -> str:
        for group in signature_collisions:
            check(group["all_text_divergence"] and group["distinct_all_text_fingerprints"] > 1, f"{group['signature']}: collision group without text divergence")
            check(group["capture_count"] >= 2, f"{group['signature']}: collision group with <2 captures")
            check(all(row["all_text_fingerprint"] in {r["all_text_fingerprint"] for r in group["captures"]} for row in group["captures"]), f"{group['signature']}: capture fingerprint set mismatch")
            check(group["item_title_divergence"] == (len(group["distinct_item_title_lists"]) > 1), f"{group['signature']}: item_title_divergence flag mismatch")
        collision_ids = {group["signature"] for group in signature_collisions}
        for group in signature_groups:
            expected_collision = group["all_text_divergence"] or group["app_text_divergence"]
            check((group["signature"] in collision_ids) == expected_collision, f"{group['signature']}: collision membership mismatch")
        check(sum(group["capture_count"] for group in signature_groups) == len(capture_usage), "signature group capture counts inconsistent")
        return f"{len(signature_collisions)} collision groups among {len(signature_groups)} signature groups"

    def a_summary_consistency() -> str:
        check(summary["event_count"] == len(event_state), "summary event_count mismatch")
        check(summary["node_count"] == len(nodes), "summary node_count mismatch")
        check(summary["edge_count"] == len(edges), "summary edge_count mismatch")
        check(summary["transition_count"] == sum(edge["count"] for edge in edges), "summary transition_count mismatch")
        check(summary["self_loop_count"] == len(self_loops), "summary self_loop_count mismatch")
        check(summary["self_loop_transition_count"] == sum(loop["count"] for loop in self_loops), "summary self_loop_transition_count mismatch")
        check(summary["action_event_count"] == sum(1 for plan in plans if plan.boundary == "action"), "summary action_event_count mismatch")
        check(summary["distinct_signature_count"] == len(nodes), "summary distinct_signature_count mismatch")
        check(summary["coverage"]["all_events"]["event_level"] == len(coverage["event_level_events"]), "summary event_level mismatch")
        check(summary["coverage"]["all_events"]["boundary_only"] == len(coverage["boundary_only_events"]), "summary boundary_only mismatch")
        check(summary["coverage"]["all_events"]["missing"] == len(coverage["missing_events"]), "summary missing mismatch")
        action_rows = action_edge_decisions
        check(
            summary["coverage"]["action_events"]["event_level"] == sum(1 for row in action_rows if row["coverage"] == "event_level"),
            "summary action event_level mismatch",
        )
        check(
            summary["coverage"]["action_events"]["boundary_only"] == sum(1 for row in action_rows if row["coverage"] == "boundary_only"),
            "summary action boundary_only mismatch",
        )
        check(
            summary["coverage"]["action_events"]["missing"] == sum(1 for row in action_rows if row["coverage"] == "missing"),
            "summary action missing mismatch",
        )
        check(summary["by_event_type"] == dict(by_event_type), "summary by_event_type mismatch")
        return "summary matches graph sections"

    def a_schema() -> str:
        check(not schema_errors, f"{len(schema_errors)} schema errors: {[str(error) for error in schema_errors[:3]]}")
        return "0 schema errors"

    def a_inputs() -> str:
        check(bool(graph["trace_id"]), "trace_id must be non-empty")
        check(len(graph["source_trace_sha256"]) == 64, "source_trace_sha256 must be 64 hex chars")
        if graph.get("normalized_trace_sha256") is not None:
            check(len(graph["normalized_trace_sha256"]) == 64, "normalized_trace_sha256 must be 64 hex chars")
        check(len(plans) == len({plan.event_id for plan in plans}), "duplicate event_id in plans")
        return f"trace_id={graph['trace_id']}; {len(plans)} events paired with source_map"

    def a_ordering() -> str:
        edge_keys = [(_state_number(edge["from"]), _state_number(edge["to"])) for edge in edges]
        check(edge_keys == sorted(edge_keys), "edges are not ordered by (from, to)")
        check([node["state_id"] for node in nodes] == [f"S{index:02d}" for index in range(1, len(nodes) + 1)], "nodes not ordered S01..")
        lines = [entry["source_line_1based"] for entry in event_state]
        check(lines == sorted(lines), "event_state not ordered by source_line_1based")
        return "nodes/edges/event_state deterministic order"

    assertion("schema_valid", "graph.json validates against contracts/graph-1.schema.json", a_schema)
    assertion("event_state_alignment", "event_state has one ordered entry per trace event", a_event_state)
    assertion("coverage_partition", "coverage lists partition events and by_event_type sums are consistent", a_coverage_partition)
    assertion("coverage_class_semantics", "event_level carries state; boundary_only/missing carry null states and explicit reasons", a_coverage_semantics)
    assertion("nodes_recompute", "nodes/signature/resource_id_count/first_event/visit_count recompute from event_state", a_nodes_recompute)
    assertion("edges_recompute", "edges equal event-level action transitions with matching pre/post states", a_edges_recompute)
    assertion("self_loops_mirror", "self_loops mirror every edge with from == to", a_self_loops)
    assertion("boundary_isolation", "boundary-only/missing/PBT markers never create edges; decisions cover all actions", a_boundary_isolation)
    assertion("capture_accounting", "captures, observations, boundary-only and missing details account for all evidence", a_capture_accounting)
    assertion("signature_collisions", "signature collision groups and item_title divergence flags are consistent", a_collisions)
    assertion("summary_consistency", "report summary matches graph sections and per-action coverage", a_summary_consistency)
    assertion("input_integrity", "trace identity/hashes present and events paired uniquely", a_inputs)
    assertion("deterministic_ordering", "nodes, edges and event_state ordering are deterministic", a_ordering)
    return results


# --------------------------------------------------------------------------- #
# Path-level builder / CLI
# --------------------------------------------------------------------------- #


@dataclass
class BuildOutcome:
    graph: dict[str, Any]
    report: dict[str, Any]
    graph_sha256: str | None
    report_sha256: str | None
    output_path: Path | None
    report_path: Path | None


def load_contract(contract_path: str | Path) -> tuple[dict[str, Any], str, str]:
    path = Path(contract_path)
    try:
        raw = path.read_bytes()
        schema = json.loads(raw.decode("utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise GraphBuildError(f"cannot load contract schema {path}: {exc}", code="CONTRACT_READ_ERROR") from exc
    if not isinstance(schema, dict):
        raise GraphBuildError(f"contract schema {path} must be a JSON object", code="CONTRACT_SCHEMA_ERROR")
    return schema, sha256_bytes(raw), _display_path(path)


def build_from_paths(
    *,
    normalized_path: str | Path = DEFAULT_NORMALIZED,
    source_map_path: str | Path = DEFAULT_SOURCE_MAP,
    canonical_path: str | Path | None = DEFAULT_CANONICAL,
    source_package: str | Path | None = None,
    contract_path: str | Path = DEFAULT_CONTRACT,
    output_path: str | Path | None = None,
    report_path: str | Path | None = None,
    trace_id: str | None = None,
    item_title_resource_id: str = DEFAULT_ITEM_TITLE_RESOURCE_ID,
    app_package: str = DEFAULT_APP_PACKAGE,
    write: bool = True,
    repo_root: Path = ROOT,
) -> BuildOutcome:
    """Load real files, build graph.json + report, write artifacts (default smoke dir)."""

    normalized = Path(normalized_path)
    source_map = Path(source_map_path)
    canonical: Path | None = Path(canonical_path) if canonical_path is not None else None
    normalized_bytes = normalized.read_bytes() if normalized.is_file() else None
    if normalized_bytes is None:
        raise GraphBuildError(f"normalized trace not found: {normalized}", code="INPUT_READ_ERROR")
    normalized_sha = sha256_bytes(normalized_bytes)
    source_map_sha = sha256_file(source_map) if source_map.is_file() else None

    canonical_data: dict[str, Any] | None = None
    canonical_sha: str | None = None
    if canonical is not None:
        if not canonical.is_file():
            raise GraphBuildError(f"canonical registration not found: {canonical}", code="INPUT_READ_ERROR")
        canonical_sha = sha256_file(canonical)
        canonical_data = json.loads(canonical.read_text(encoding="utf-8"))

    resolved_trace_id = trace_id
    source_trace_sha = None
    source_package_path: Path | None = Path(source_package) if source_package is not None else None
    if canonical_data is not None:
        if resolved_trace_id is None:
            resolved_trace_id = canonical_data.get("trace_id")
        package_info = canonical_data.get("package") or {}
        if source_package_path is None and package_info.get("directory"):
            source_package_path = Path(package_info["directory"])
        source_trace_sha = package_info.get("steps_sha256")
    if resolved_trace_id is None:
        raise GraphBuildError("trace_id not provided and canonical has no trace_id", code="INPUT_SCHEMA_ERROR")
    if source_package_path is None:
        raise GraphBuildError("source_package not provided and canonical has no package.directory", code="INPUT_SCHEMA_ERROR")
    if source_trace_sha is None:
        steps = source_package_path / "steps.log"
        if not steps.is_file():
            raise GraphBuildError(f"source steps.log not found under {source_package_path}", code="INPUT_READ_ERROR")
        source_trace_sha = sha256_file(steps)
    source_trace_sha = str(source_trace_sha).lower()
    steps_path = source_package_path / "steps.log"
    steps_sha_actual = sha256_file(steps_path) if steps_path.is_file() else None
    if steps_sha_actual is not None and steps_sha_actual != source_trace_sha:
        raise GraphBuildError(
            f"source steps.log sha256 {steps_sha_actual} does not match canonical/registered {source_trace_sha}",
            code="SOURCE_HASH_MISMATCH",
        )

    events = read_jsonl(normalized)
    mappings = read_jsonl(source_map)
    schema, schema_sha, schema_display = load_contract(contract_path)
    store = XmlFrameStore(source_package_path, item_title_resource_id=item_title_resource_id, app_package=app_package)
    inputs_meta = {
        "normalized_trace": {"path": _display_path(normalized, repo_root), "sha256": normalized_sha},
        "source_map": {"path": _display_path(source_map, repo_root), "sha256": source_map_sha},
        "canonical": {"path": _display_path(canonical, repo_root), "sha256": canonical_sha} if canonical is not None else None,
        "contract": {"path": schema_display, "sha256": schema_sha},
        "source_package": {
            "path": str(source_package_path.resolve()),
            "steps_log_sha256": source_trace_sha,
            "steps_log_sha256_matches": steps_sha_actual == source_trace_sha,
        },
        "item_title_resource_id": item_title_resource_id,
        "app_package": app_package,
    }

    try:
        graph, report = build_graph(
            events,
            mappings,
            store,
            trace_id=str(resolved_trace_id),
            source_trace_sha256=source_trace_sha,
            normalized_trace_sha256=normalized_sha,
            contract_schema=schema,
            contract_meta={"path": schema_display, "sha256": schema_sha},
            inputs_meta=inputs_meta,
        )
    except GraphBuildError as exc:
        if exc.report is not None and report_path is not None and write:
            _write_json(report_path, exc.report)
        raise

    graph_text = json.dumps(graph, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    graph_sha = sha256_bytes(graph_text.encode("utf-8"))
    report["artifacts"] = {
        "graph": _display_path(Path(output_path), repo_root) if output_path is not None else None,
        "graph_sha256": graph_sha,
    }
    report_sha: str | None = None
    out_path: Path | None = Path(output_path) if output_path is not None else None
    rep_path: Path | None = Path(report_path) if report_path is not None else None
    if write:
        if out_path is None:
            out_path = DEFAULT_OUTPUT_DIR / "graph.json"
        if rep_path is None:
            rep_path = out_path.parent / "graph_build_report.json"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        _write_lf(out_path, graph_text)
        report["artifacts"]["graph"] = _display_path(out_path, repo_root)
        report_sha = _write_json(rep_path, report)
    return BuildOutcome(graph=graph, report=report, graph_sha256=graph_sha, report_sha256=report_sha, output_path=out_path, report_path=rep_path)


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Build graph.json from a normalized Kea2 trace (offline, no device/model).")
    parser.add_argument("--normalized", default=str(DEFAULT_NORMALIZED), help="normalized.jsonl path")
    parser.add_argument("--source-map", default=str(DEFAULT_SOURCE_MAP), help="source_map.jsonl path")
    parser.add_argument("--canonical", default=str(DEFAULT_CANONICAL), help="canonical.json path")
    parser.add_argument("--source-package", default=None, help="source trace package directory (default: canonical.package.directory)")
    parser.add_argument("--contract", default=str(DEFAULT_CONTRACT), help="graph-1 schema path")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT_DIR / "graph.json"), help="graph.json output path")
    parser.add_argument("--report", default=str(DEFAULT_OUTPUT_DIR / "graph_build_report.json"), help="build report output path")
    parser.add_argument("--trace-id", default=None, help="override trace_id")
    parser.add_argument("--no-write", action="store_true", help="validate only; do not write files")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_arg_parser().parse_args(argv)
    try:
        outcome = build_from_paths(
            normalized_path=args.normalized,
            source_map_path=args.source_map,
            canonical_path=args.canonical,
            source_package=args.source_package,
            contract_path=args.contract,
            output_path=args.output,
            report_path=args.report,
            trace_id=args.trace_id,
            write=not args.no_write,
        )
    except GraphBuildError as exc:
        print(json.dumps({"status": "FAIL", "code": exc.code, "message": str(exc)}, ensure_ascii=False, indent=2), file=sys.stderr)
        return 2
    summary = outcome.report["summary"]
    payload = {
        "status": outcome.report["status"],
        "trace_id": outcome.graph["trace_id"],
        "node_count": summary["node_count"],
        "edge_count": summary["edge_count"],
        "transition_count": summary["transition_count"],
        "self_loop_count": summary["self_loop_count"],
        "self_loop_transition_count": summary["self_loop_transition_count"],
        "coverage_all": summary["coverage"]["all_events"],
        "coverage_actions": summary["coverage"]["action_events"],
        "by_event_type": summary["by_event_type"],
        "signature_collision_groups": summary["signature_collision_groups"],
        "schema_valid": outcome.report["schema_validation"]["valid"],
        "business_assertions": len(outcome.report["business_assertions"]),
        "graph": str(outcome.output_path) if outcome.output_path is not None else None,
        "graph_sha256": outcome.graph_sha256,
        "report": str(outcome.report_path) if outcome.report_path is not None else None,
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
