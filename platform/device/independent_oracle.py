# -*- coding: utf-8 -*-
"""LT-WO-12 independent Wiki rename Oracle (D8).

This module is intentionally standalone and independent of the historical
Replayer and VC stack:

* it never imports ``violation_checks.py``, ``Replayer_Mode1.py``,
  ``agentic_replayer``, or any recorded property script;
* it never reads ``bug_reproduced`` / ``verdict_kind`` / old Replayer results;
* it only reads (a) a post-action UI hierarchy XML (and optionally records a
  screenshot hash as evidence) and (b) the frozen input contract
  ``oracle_inputs/wiki_rename102_v2.json``.

Classification for ``wiki_rename102_v2`` / pbt-03:
  TARGET_VIOLATION
      Rename dialog is closed and the Saved page is visible; the target row at
      the recorded row slot/geometry (old title "gamma" now gone, surrounding
      rows ":xXL" / "s];Tv)|[" unchanged) shows the *strict prefix* "f}&(" of
      the expected full new name "f}&(<%xW".  The target binding must be
      established first; a truncated string found elsewhere is not enough.
  NOT_REPRODUCED
      Same target binding, but the row shows the complete expected name
      "f}&(<%xW".
  PRECONDITION_MISSING
      Rename dialog still open, Saved page not visible, Saved page empty, target
      row missing, target list still showing old name "gamma", or target
      binding/row-order/geometry/layout failed.  Never TARGET_VIOLATION.
  NOT_EVALUABLE
      Used only when execution itself is unresolved (e.g. the recorded confirm
      click missed the OK button); no target assertion is made.

Target-binding policy (fail-closed)
-----------------------------------
Before any assertion on the Saved page:
1. The rename dialog must be closed.
2. The Saved page context (Saved header/nav) must be present.
3. The target row must still be at the recorded target slot/index and geometry
   (within the contract tolerance), with the recorded surrounding rows in the
   recorded order; row reorder / vertical shift is rejected as
   ``TARGET_BINDING_MISMATCH`` rather than re-bound by text alone.
4. The old target title "gamma" must be absent and the row must show either the
   full expected name or a strict prefix of it; a prefix found at another row
   is rejected as ``TARGET_ROW_MISMATCH`` / ``ROW_ORDER_OR_GEOMETRY_MISMATCH``.
5. When the rename dialog is still visible (as in the LT-10 replay), the
   recorded OK click point (842, 1060) is checked against the *observed* OK
   button bounds and against the widget actually hit at that point.  If the
   point hits a text field (name or description) or another widget instead of
   the OK button, the action target mismatch is recorded; the dialog being open
   and an empty item_title list are treated as missing precondition/action
   evidence, never as a title-truncation violation.
"""
from __future__ import annotations

import hashlib
import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

ORACLE_VERSION = "independent-wiki-rename-oracle-1"
ORACLE_SCHEMA = "llm-tr-independent-oracle-result-1"
ORACLE_INPUT_SCHEMA = "llm-tr-oracle-input-1"
SUPPORTED_EXECUTION_STATUSES = (
    "COMPLETED",
    "INVALID_TRACE",
    "PRECONDITION_MISSING",
    "EXECUTION_UNRESOLVED",
    "INFRA_ERROR",
    "DEVICE_MISMATCH",
)
ORACLE_STATUSES = ("TARGET_VIOLATION", "NOT_REPRODUCED", "PRECONDITION_MISSING", "NOT_EVALUABLE")

RELATIVE_PATH_RE = re.compile(r"^(?!/)(?!.*[\r\n])(?!.*\.\.)(?!.*:)(?!.*\\).+$")


class OracleInputError(RuntimeError):
    """Malformed XML/contract/evidence input; callers must fail closed."""


class OracleContractError(OracleInputError):
    """Frozen input contract fails validation."""


# ---------------------------------------------------------------------------
# Small generic helpers
# ---------------------------------------------------------------------------
def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _validate_point(value: Any, label: str) -> Tuple[float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 2 or not all(_is_number(v) for v in value):
        raise OracleContractError("%s must be [x, y] numbers" % label)
    return float(value[0]), float(value[1])


def _validate_bounds_contract(value: Any, label: str) -> Tuple[int, int, int, int]:
    if not isinstance(value, (list, tuple)) or len(value) != 4 or not all(isinstance(v, int) and not isinstance(v, bool) for v in value):
        raise OracleContractError("%s must be [x1, y1, x2, y2] integers" % label)
    x1, y1, x2, y2 = value
    if x2 <= x1 or y2 <= y1:
        raise OracleContractError("%s must have x2>x1 and y2>y1" % label)
    return x1, y1, x2, y2


def validate_relative_evidence_path(value: Any, label: str = "evidence_path") -> str:
    """Reject absolute paths, traversal, drive letters, backslashes, CR/LF."""
    if not isinstance(value, str) or not value:
        raise OracleInputError("%s must be a non-empty relative path" % label)
    if not RELATIVE_PATH_RE.fullmatch(value):
        raise OracleInputError("%s is unsafe: %r" % (label, value))
    if value.startswith("/") or "\\" in value or ":" in value or "\r" in value or "\n" in value:
        raise OracleInputError("%s must be POSIX-relative without drive/colon/backslash: %r" % (label, value))
    if any(part in ("", ".", "..") for part in value.split("/")):
        raise OracleInputError("%s contains an empty/./.. segment: %r" % (label, value))
    return value


def resolve_evidence_path(value: Any, run_dir: Optional[Path], label: str = "evidence_path") -> Path:
    rel = validate_relative_evidence_path(value, label)
    if run_dir is None:
        return Path(rel)
    run_dir = Path(run_dir).resolve()
    target = (run_dir / rel).resolve()
    try:
        target.relative_to(run_dir)
    except ValueError as exc:
        raise OracleInputError("%s escapes run_dir: %r" % (label, rel)) from exc
    return target


# ---------------------------------------------------------------------------
# Input contract
# ---------------------------------------------------------------------------
def load_contract(path: Path) -> Dict[str, Any]:
    path = Path(path)
    if not path.is_file():
        raise OracleContractError("Oracle input contract not found: %s" % path)
    raw_bytes = path.read_bytes()
    try:
        contract = json.loads(raw_bytes.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise OracleContractError("cannot parse Oracle input contract %s: %r" % (path, exc)) from exc
    if not isinstance(contract, dict):
        raise OracleContractError("Oracle input contract must be a JSON object")
    if contract.get("schema") != ORACLE_INPUT_SCHEMA:
        raise OracleContractError("unexpected contract schema: %r" % (contract.get("schema"),))
    for key in ("contract_id", "trace_id", "expected_new_name", "old_target_name", "pbt_id"):
        if not isinstance(contract.get(key), str) or not contract.get(key):
            raise OracleContractError("contract.%s must be a non-empty string" % key)
    if "<" not in contract["expected_new_name"]:
        raise OracleContractError("expected_new_name must contain '<' for this target bug")
    if contract["old_target_name"] == contract["expected_new_name"]:
        raise OracleContractError("old_target_name must differ from expected_new_name")
    action = contract.get("target_action")
    if not isinstance(action, dict):
        raise OracleContractError("contract.target_action missing")
    _validate_point(action.get("point"), "target_action.point")
    intended = action.get("intended_target")
    if not isinstance(intended, dict) or not intended.get("resource_id") or not intended.get("text"):
        raise OracleContractError("target_action.intended_target requires resource_id/text")
    observation = contract.get("observation")
    if not isinstance(observation, dict) or not isinstance(observation.get("step"), int) or not observation.get("event_id"):
        raise OracleContractError("contract.observation requires event_id/step")
    target_row = contract.get("target_row")
    if not isinstance(target_row, dict):
        raise OracleContractError("contract.target_row missing")
    if not isinstance(target_row.get("row_index"), int) or target_row["row_index"] < 0:
        raise OracleContractError("target_row.row_index must be a non-negative int")
    if not isinstance(target_row.get("expected_row_count"), int) or target_row["expected_row_count"] < 1:
        raise OracleContractError("target_row.expected_row_count must be a positive int")
    _validate_bounds_contract(target_row.get("recorded_old_container_bounds"), "target_row.recorded_old_container_bounds")
    _validate_point(target_row.get("long_press_point"), "target_row.long_press_point")
    if not isinstance(target_row.get("geometry_tolerance_px", 16), int):
        raise OracleContractError("target_row.geometry_tolerance_px must be int")
    context_rows = contract.get("context_rows")
    if not isinstance(context_rows, list) or not context_rows:
        raise OracleContractError("contract.context_rows must be non-empty list")
    for item in context_rows:
        if not isinstance(item, dict) or item.get("relative_position") not in ("before", "after") or not isinstance(item.get("title"), str):
            raise OracleContractError("context_rows entries require relative_position=before/after and title")
        if "offset" in item:
            if not isinstance(item["offset"], int) or isinstance(item["offset"], bool) or item["offset"] == 0:
                raise OracleContractError("context_rows offset must be a non-zero integer")
    saved_page = contract.get("saved_page")
    if not isinstance(saved_page, dict):
        raise OracleContractError("contract.saved_page missing")
    for key in ("item_title_resource_id", "row_container_resource_id", "nav_tab_resource_id", "header_text"):
        if not isinstance(saved_page.get(key), str) or not saved_page.get(key):
            raise OracleContractError("saved_page.%s must be a non-empty string" % key)
    dialog = contract.get("rename_dialog")
    if not isinstance(dialog, dict):
        raise OracleContractError("contract.rename_dialog missing")
    for key in ("name_input_resource_id", "description_input_resource_id", "confirm_button_resource_id", "confirm_button_text", "cancel_button_resource_id"):
        if not isinstance(dialog.get(key), str) or not dialog.get(key):
            raise OracleContractError("rename_dialog.%s must be a non-empty string" % key)
    truncation = contract.get("truncation")
    if not isinstance(truncation, dict) or truncation.get("rule") != "strict_prefix_of_expected":
        raise OracleContractError("only truncation.rule=strict_prefix_of_expected is supported")
    contract["_source_path"] = str(path)
    contract["_file_sha256"] = hashlib.sha256(raw_bytes).hexdigest()
    return contract


def contract_identity(contract: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        "contract_id": contract.get("contract_id"),
        "contract_version": contract.get("contract_version"),
        "sha256": contract.get("_file_sha256") or contract.get("sha256"),
        "source_path": contract.get("_source_path"),
    }


# ---------------------------------------------------------------------------
# XML hierarchy observation
# ---------------------------------------------------------------------------
_BOUNDS_RE = re.compile(r"^\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]$")


def parse_bounds(text: Optional[str]) -> Optional[Tuple[int, int, int, int]]:
    if not isinstance(text, str):
        return None
    match = _BOUNDS_RE.match(text.strip())
    if not match:
        return None
    x1, y1, x2, y2 = (int(match.group(i)) for i in range(1, 5))
    if x2 <= x1 or y2 <= y1:
        return None
    return x1, y1, x2, y2


def point_in_bounds(point: Sequence[float], bounds: Optional[Sequence[int]]) -> bool:
    if bounds is None:
        return False
    x, y = float(point[0]), float(point[1])
    return bounds[0] <= x <= bounds[2] and bounds[1] <= y <= bounds[3]


def bounds_area(bounds: Optional[Sequence[int]]) -> int:
    if bounds is None:
        return 0
    return max(0, bounds[2] - bounds[0]) * max(0, bounds[3] - bounds[1])


def bounds_close(actual: Optional[Sequence[int]], expected: Sequence[int], tolerance: int) -> bool:
    if actual is None:
        return False
    return all(abs(int(actual[i]) - int(expected[i])) <= tolerance for i in range(4))


def _walk_nodes(root: ET.Element) -> List[Dict[str, Any]]:
    nodes: List[Dict[str, Any]] = []
    order = [0]

    def visit(element: ET.Element, depth: int, parent_index: Optional[int]) -> None:
        attrs = element.attrib
        bounds = parse_bounds(attrs.get("bounds"))
        node = {
            "index": len(nodes),
            "order": order[0],
            "depth": depth,
            "tag": element.tag,
            "class": attrs.get("class", ""),
            "resource_id": attrs.get("resource-id", ""),
            "text": attrs.get("text", ""),
            "content_desc": attrs.get("content-desc", ""),
            "clickable": attrs.get("clickable", "false") == "true",
            "focused": attrs.get("focused", "false") == "true",
            "enabled": attrs.get("enabled", "true") == "true",
            "bounds_text": attrs.get("bounds", ""),
            "bounds": bounds,
            "parent_index": parent_index,
        }
        index = len(nodes)
        nodes.append(node)
        order[0] += 1
        for child in list(element):
            visit(child, depth + 1, index)

    visit(root, 0, None)
    return nodes


def _brief(node: Optional[Mapping[str, Any]]) -> Optional[Dict[str, Any]]:
    if node is None:
        return None
    return {
        "class": node.get("class"),
        "resource_id": node.get("resource_id"),
        "text": node.get("text"),
        "content_desc": node.get("content_desc"),
        "clickable": node.get("clickable"),
        "focused": node.get("focused"),
        "bounds": list(node["bounds"]) if node.get("bounds") else None,
        "bounds_text": node.get("bounds_text"),
        "order": node.get("order"),
    }


def _find_by_rid(nodes: Sequence[Mapping[str, Any]], resource_id: str) -> List[Mapping[str, Any]]:
    return [node for node in nodes if node.get("resource_id") == resource_id]


def _select_node(nodes: Sequence[Mapping[str, Any]], *, resource_id: Optional[str] = None, text: Optional[str] = None) -> Optional[Mapping[str, Any]]:
    matches = list(nodes)
    if resource_id is not None:
        matches = [node for node in matches if node.get("resource_id") == resource_id]
    if text is not None:
        matches = [node for node in matches if node.get("text") == text]
    if not matches:
        return None
    # Prefer clickable, then deeper/newer node (last in document order).
    matches.sort(key=lambda node: (0 if node.get("clickable") else 1, -node.get("order", 0)))
    return matches[0]


def _smallest_node_at_point(nodes: Sequence[Mapping[str, Any]], point: Sequence[float]) -> Optional[Mapping[str, Any]]:
    candidates = [node for node in nodes if node.get("bounds") and point_in_bounds(point, node["bounds"])]
    if not candidates:
        return None
    # Deepest / smallest clickable widget wins; fall back to smallest area.
    candidates.sort(key=lambda node: (
        0 if node.get("clickable") else 1,
        bounds_area(node.get("bounds")) or 10 ** 12,
        -node.get("depth", 0),
        -node.get("order", 0),
    ))
    return candidates[0]


def _detect_dialog(nodes: Sequence[Mapping[str, Any]], contract: Mapping[str, Any]) -> Dict[str, Any]:
    dialog = contract["rename_dialog"]
    name_input = _select_node(nodes, resource_id=dialog["name_input_resource_id"])
    description_input = _select_node(nodes, resource_id=dialog["description_input_resource_id"])
    confirm_button = _select_node(nodes, resource_id=dialog["confirm_button_resource_id"], text=dialog["confirm_button_text"])
    if confirm_button is None:
        confirm_button = _select_node(nodes, resource_id=dialog["confirm_button_resource_id"])
    cancel_button = _select_node(nodes, resource_id=dialog["cancel_button_resource_id"])
    marker_nodes: List[Mapping[str, Any]] = []
    for marker in dialog.get("marker_texts") or []:
        for node in nodes:
            if marker and marker in (node.get("text") or ""):
                marker_nodes.append(node)
    # Dialog is considered open if any dialog-specific widget or marker is visible.
    dialog_open = bool(name_input or description_input or marker_nodes or (confirm_button is not None and cancel_button is not None))
    return {
        "dialog_open": dialog_open,
        "name_input": name_input,
        "description_input": description_input,
        "confirm_button": confirm_button,
        "cancel_button": cancel_button,
        "marker_nodes": marker_nodes,
    }


def _assess_click_target(
    nodes: Sequence[Mapping[str, Any]],
    contract: Mapping[str, Any],
    dialog: Mapping[str, Any],
) -> Dict[str, Any]:
    point = _validate_point(contract["target_action"]["point"], "target_action.point")
    intended = contract["target_action"]["intended_target"]
    confirm = dialog.get("confirm_button")
    hit = _smallest_node_at_point(nodes, point)
    hit_brief = _brief(hit)
    confirm_bounds = confirm.get("bounds") if confirm else None
    confirm_contains = point_in_bounds(point, confirm_bounds) if confirm_bounds else False
    hit_matches_confirm = bool(
        hit is not None
        and confirm is not None
        and hit.get("resource_id") == intended["resource_id"]
        and (not intended.get("text") or hit.get("text") == intended["text"])
    )
    # When the dialog is visible the confirm click target can be checked directly.
    evaluated = bool(dialog.get("dialog_open")) and confirm is not None
    if evaluated:
        target_hit = bool(confirm_contains and hit_matches_confirm)
    else:
        target_hit = None
    return {
        "evaluated": evaluated,
        "click_point": [point[0], point[1]],
        "expected_target": dict(intended),
        "expected_target_bounds": list(confirm_bounds) if confirm_bounds else None,
        "expected_target_contains_point": confirm_contains if evaluated else None,
        "hit_object": hit_brief,
        "hit_matches_expected_target": hit_matches_confirm if evaluated else None,
        "hit_is_name_input": bool(hit is not None and hit.get("resource_id") == contract["rename_dialog"]["name_input_resource_id"]),
        "hit_is_description_input": bool(hit is not None and hit.get("resource_id") == contract["rename_dialog"]["description_input_resource_id"]),
        "hit_is_confirm_button": hit_matches_confirm if evaluated else None,
        "target_hit": target_hit,
    }


def _extract_rows(nodes: Sequence[Mapping[str, Any]], contract: Mapping[str, Any]) -> List[Dict[str, Any]]:
    saved = contract["saved_page"]
    title_nodes = [node for node in nodes if node.get("resource_id") == saved["item_title_resource_id"] and node.get("bounds")]
    title_nodes.sort(key=lambda node: (node["bounds"][1], node["bounds"][0], node.get("order", 0)))
    container_nodes = [node for node in nodes if node.get("resource_id") == saved["row_container_resource_id"] and node.get("bounds")]
    rows: List[Dict[str, Any]] = []
    for index, title in enumerate(title_nodes):
        # Choose the smallest container that contains the title centre (or matches its top edge).
        tx1, ty1, tx2, ty2 = title["bounds"]
        cx, cy = (tx1 + tx2) / 2.0, (ty1 + ty2) / 2.0
        best_container = None
        best_area = None
        for container in container_nodes:
            cb = container["bounds"]
            if cb[0] <= cx <= cb[2] and cb[1] <= cy <= cb[3]:
                area = bounds_area(cb)
                if best_area is None or area < best_area:
                    best_area = area
                    best_container = container
        if best_container is None:
            same_top = [c for c in container_nodes if abs(c["bounds"][1] - ty1) <= 8]
            if same_top:
                best_container = min(same_top, key=lambda c: abs(c["bounds"][1] - ty1))
        rows.append({
            "row_index": index,
            "title": title.get("text", ""),
            "title_node": _brief(title),
            "title_bounds": list(title["bounds"]),
            "container_bounds": list(best_container["bounds"]) if best_container else None,
            "container_node": _brief(best_container),
        })
    return rows


def observe_post_state(xml_path: Path, contract: Mapping[str, Any]) -> Dict[str, Any]:
    """Parse a post-action XML and describe dialog/Saved-page/target geometry."""
    xml_path = Path(xml_path)
    if not xml_path.is_file():
        raise OracleInputError("post-action XML not found: %s" % xml_path)
    try:
        raw_bytes = xml_path.read_bytes()
        root = ET.fromstring(raw_bytes)
    except Exception as exc:  # noqa: BLE001
        raise OracleInputError("cannot parse post-action XML %s: %r" % (xml_path, exc)) from exc
    nodes = _walk_nodes(root)
    dialog = _detect_dialog(nodes, contract)
    saved = contract["saved_page"]
    rows = _extract_rows(nodes, contract)
    titles = [row["title"] for row in rows]
    header_present = any((node.get("text") or "") == saved["header_text"] for node in nodes)
    nav_present = any(node.get("resource_id") == saved["nav_tab_resource_id"] for node in nodes)
    item_title_count = sum(1 for node in nodes if node.get("resource_id") == saved["item_title_resource_id"])
    saved_page_visible = bool(not dialog["dialog_open"] and (rows or header_present or nav_present))
    action_target = _assess_click_target(nodes, contract, dialog)
    all_texts = [node.get("text") for node in nodes if node.get("text")]
    return {
        "xml_path": str(xml_path),
        "xml_sha256": hashlib.sha256(raw_bytes).hexdigest(),
        "xml_bytes": len(raw_bytes),
        "node_count": len(nodes),
        "dialog": dialog,
        "dialog_open": dialog["dialog_open"],
        "name_input": _brief(dialog.get("name_input")),
        "description_input": _brief(dialog.get("description_input")),
        "confirm_button": _brief(dialog.get("confirm_button")),
        "cancel_button": _brief(dialog.get("cancel_button")),
        "action_target": action_target,
        "saved_header_present": header_present,
        "saved_nav_tab_present": nav_present,
        "saved_page_visible": saved_page_visible,
        "item_title_count": item_title_count,
        "rows": rows,
        "titles": titles,
        "empty_item_titles": len(rows) == 0,
        "all_texts": all_texts,
        "_nodes": nodes,
    }


# ---------------------------------------------------------------------------
# Target binding / row-position perturbation
# ---------------------------------------------------------------------------
def _strict_prefix_candidates(rows: Sequence[Mapping[str, Any]], expected: str, old: str, min_len: int) -> List[Dict[str, Any]]:
    candidates = []
    for row in rows:
        title = row.get("title") or ""
        if title and title != expected and title != old and len(title) >= min_len and expected.startswith(title):
            candidates.append(row)
    return candidates


def check_target_binding(observation: Mapping[str, Any], contract: Mapping[str, Any]) -> Dict[str, Any]:
    """Verify action target == assertion object; fail closed on any mismatch."""
    dialog_open = bool(observation.get("dialog_open"))
    action_target = observation.get("action_target") or {}
    rows = list(observation.get("rows") or [])
    titles = [row.get("title", "") for row in rows]
    expected = contract["expected_new_name"]
    old = contract["old_target_name"]
    target_cfg = contract["target_row"]
    target_index = int(target_cfg["row_index"])
    expected_count = int(target_cfg["expected_row_count"])
    tolerance = int(target_cfg.get("geometry_tolerance_px", 16))
    anchor_bounds = tuple(target_cfg["recorded_old_container_bounds"])
    long_press_point = tuple(target_cfg["long_press_point"])
    min_len = int(contract.get("truncation", {}).get("min_observed_length", 1))
    policy = contract.get("binding_policy") or {}

    base: Dict[str, Any] = {
        "binding_ok": False,
        "status": "UNBOUND",
        "codes": [],
        "dialog_open": dialog_open,
        "expected_new_name": expected,
        "old_target_name": old,
        "target_row_index": target_index,
        "recorded_target_container_bounds": list(anchor_bounds),
        "observed_row_count": len(rows),
        "observed_titles": titles,
        "action_target": action_target,
        "policy": {
            "allow_row_reorder": bool(policy.get("allow_row_reorder", False)),
            "allow_target_row_geometry_shift": bool(policy.get("allow_target_row_geometry_shift", False)),
            "require_dialog_closed_for_assertion": bool(policy.get("require_dialog_closed_for_assertion", True)),
            "require_surrounding_row_context": bool(policy.get("require_surrounding_row_context", True)),
        },
    }

    if dialog_open:
        codes = ["RENAME_DIALOG_OPEN"]
        action_mismatch = bool(action_target.get("evaluated") and action_target.get("target_hit") is False)
        if action_mismatch:
            codes.append("ACTION_TARGET_MISMATCH")
            if action_target.get("hit_is_name_input"):
                codes.append("CLICK_HIT_NAME_INPUT")
            if action_target.get("hit_is_description_input"):
                codes.append("CLICK_HIT_DESCRIPTION_INPUT")
        name_text = (observation.get("name_input") or {}).get("text")
        if name_text != expected:
            codes.append("DIALOG_NAME_INPUT_MISMATCH")
        base.update({
            "binding_ok": False,
            "status": "ACTION_TARGET_MISMATCH" if action_mismatch else "RENAME_DIALOG_OPEN",
            "codes": codes,
            "action_target_mismatch": action_mismatch,
            "action_target_binding": {
                "direct_ok_click_observed": True,
                "basis": "recorded confirm click point vs observed OK button bounds and the widget actually hit at that point",
                "note": "dialog still open; neither OK nor the target Saved-page row can be treated as bound; empty item_title list is not a violation",
            },
            "action_target_mismatch_evidence": {
                "expected_target": action_target.get("expected_target"),
                "click_point": action_target.get("click_point"),
                "expected_target_bounds": action_target.get("expected_target_bounds"),
                "expected_target_contains_point": action_target.get("expected_target_contains_point"),
                "observed_hit_object": action_target.get("hit_object"),
                "hit_matches_expected_target": action_target.get("hit_matches_expected_target"),
                "dialog_open": True,
                "name_input_text": name_text,
                "name_input_bounds": (observation.get("name_input") or {}).get("bounds"),
                "description_input_bounds": (observation.get("description_input") or {}).get("bounds"),
                "confirm_button_bounds": (observation.get("confirm_button") or {}).get("bounds"),
            },
            "precondition_evidence": {
                "reason": "rename dialog is still visible; Saved page and target row are not available for assertion",
                "item_title_count": observation.get("item_title_count"),
                "saved_page_visible": observation.get("saved_page_visible"),
            },
        })
        return base

    if not observation.get("saved_page_visible"):
        base.update({
            "status": "SAVED_PAGE_NOT_VISIBLE",
            "codes": ["SAVED_PAGE_NOT_VISIBLE"],
            "precondition_evidence": {
                "reason": "Saved page context not visible after dialog closed",
                "saved_header_present": observation.get("saved_header_present"),
                "saved_nav_tab_present": observation.get("saved_nav_tab_present"),
                "item_title_count": observation.get("item_title_count"),
            },
        })
        return base

    old_present = old in titles
    target_row = rows[target_index] if 0 <= target_index < len(rows) else None
    target_title = target_row.get("title") if target_row else None
    target_container_bounds = target_row.get("container_bounds") if target_row else None
    geometry_ok = bool(target_row and bounds_close(target_container_bounds, anchor_bounds, tolerance))
    long_press_ok = bool(target_row and point_in_bounds(long_press_point, target_container_bounds))
    row_count_ok = len(rows) == expected_count
    context_results: List[Dict[str, Any]] = []
    context_ok = True
    for item in contract.get("context_rows") or []:
        position = item["relative_position"]
        expected_title = item["title"]
        if "offset" in item:
            relative_index = int(item["offset"])
        else:
            relative_index = -1 if position == "before" else 1
        probe_index = target_index + relative_index
        probe_row = rows[probe_index] if 0 <= probe_index < len(rows) else None
        probe_title = probe_row.get("title") if probe_row else None
        ok = probe_title == expected_title
        context_results.append({
            "relative_position": position,
            "probe_row_index": probe_index,
            "expected_title": expected_title,
            "observed_title": probe_title,
            "ok": ok,
        })
        if not ok:
            context_ok = False
    prefix_candidates = _strict_prefix_candidates(rows, expected, old, min_len)
    prefix_at_target = bool(target_title and target_title != expected and target_title != old and len(target_title) >= min_len and expected.startswith(target_title))
    target_is_expected = target_title == expected
    unique_prefix = len(prefix_candidates) <= 1
    prefix_indices = [row["row_index"] for row in prefix_candidates]

    codes: List[str] = []
    if old_present:
        codes.append("TARGET_STILL_OLD_NAME")
    if not row_count_ok:
        codes.append("ROW_COUNT_MISMATCH")
    if target_row is None:
        codes.append("TARGET_ROW_MISSING")
    if not geometry_ok:
        codes.append("TARGET_ROW_GEOMETRY_MISMATCH")
    if not long_press_ok:
        codes.append("LONG_PRESS_POINT_NOT_IN_TARGET_ROW")
    if not context_ok:
        codes.append("CONTEXT_ROWS_MISMATCH")
    if len(prefix_candidates) > 1:
        codes.append("AMBIGUOUS_PREFIX")
    if prefix_candidates and not prefix_at_target:
        codes.append("PREFIX_OUTSIDE_TARGET_SLOT")

    if not rows:
        status = "EMPTY_SAVED_PAGE"
        codes.append("EMPTY_ITEM_TITLES")
    elif old_present:
        status = "TARGET_STILL_OLD_NAME"
    elif target_row is None:
        status = "TARGET_ROW_MISSING"
    elif not row_count_ok or not geometry_ok or not long_press_ok or not context_ok:
        status = "ROW_ORDER_OR_GEOMETRY_MISMATCH"
        if not geometry_ok and policy.get("allow_target_row_geometry_shift"):
            pass
    elif not unique_prefix:
        status = "AMBIGUOUS_PREFIX"
    elif prefix_at_target:
        status = "TARGET_ROW_BOUND_TRUNCATED_PREFIX"
    elif target_is_expected:
        status = "TARGET_ROW_BOUND_FULL_NAME"
    elif prefix_candidates:
        status = "TARGET_ROW_MISMATCH"
    else:
        status = "TARGET_ROW_UNRECOGNIZED"

    binding_ok = bool(
        not old_present
        and row_count_ok
        and geometry_ok
        and long_press_ok
        and context_ok
        and unique_prefix
        and (target_is_expected or prefix_at_target)
    )
    if not binding_ok and not codes:
        codes.append(status)
    if binding_ok:
        # Binding codes describe the positive binding basis; keep empty failure codes.
        failure_codes: List[str] = []
    else:
        failure_codes = list(dict.fromkeys(codes))
    base.update({
        "binding_ok": binding_ok,
        "status": status,
        "codes": failure_codes if not binding_ok else [],
        "failure_codes": failure_codes,
        "action_target_binding": {
            "direct_ok_click_observed": False,
            "basis": "post-state assertion binding: dialog closed + target row at recorded slot/geometry + surrounding row context + old target name absent + expected-or-strict-prefix title at target slot",
            "note": "The OK/input widgets are no longer in the post-state hierarchy once the dialog has closed; this binding deliberately avoids relying on coordinates or old Replayer exec_log=OK alone.",
        },
        "target_row": target_row,
        "target_title": target_title,
        "target_is_expected": target_is_expected,
        "target_is_strict_prefix": prefix_at_target,
        "old_name_present": old_present,
        "expected_name_present": expected in titles,
        "prefix_candidates": [{"row_index": row["row_index"], "title": row["title"]} for row in prefix_candidates],
        "prefix_candidate_indices": prefix_indices,
        "unique_prefix": unique_prefix,
        "target_row_count_ok": row_count_ok,
        "target_row_geometry_ok": geometry_ok,
        "long_press_point_in_target_row": long_press_ok,
        "context_rows_ok": context_ok,
        "context_rows": context_results,
        "row_order_or_geometry_mismatch": bool(not row_count_ok or not geometry_ok or not long_press_ok or not context_ok or (prefix_candidates and not prefix_at_target)),
        "binding_basis": [
            "post_state_saved_page_visible",
            "rename_dialog_closed",
            "target_row_slot_and_geometry",
            "surrounding_row_context",
            "old_target_name_absent",
            "expected_name_or_strict_prefix_at_target_slot",
        ],
    })
    return base


# ---------------------------------------------------------------------------
# Classification / raw Oracle result
# ---------------------------------------------------------------------------
def _finding(
    *,
    code: str,
    observed: Any,
    expected: Any,
    step: int,
    context: str,
    evidence_path: str,
    event_id: Optional[str] = None,
    pbt_id: Optional[str] = None,
) -> Dict[str, Any]:
    finding: Dict[str, Any] = {
        "observed": observed,
        "expected": expected,
        "step": int(step),
        "context": context,
        "evidence_path": evidence_path,
        "code": code,
    }
    if event_id:
        finding["event_id"] = event_id
    if pbt_id:
        finding["pbt_id"] = pbt_id
    return finding


def _compact_observation(observation: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        "xml_path": observation.get("xml_path"),
        "xml_sha256": observation.get("xml_sha256"),
        "node_count": observation.get("node_count"),
        "dialog_open": observation.get("dialog_open"),
        "saved_page_visible": observation.get("saved_page_visible"),
        "saved_header_present": observation.get("saved_header_present"),
        "saved_nav_tab_present": observation.get("saved_nav_tab_present"),
        "item_title_count": observation.get("item_title_count"),
        "titles": observation.get("titles"),
        "rows": observation.get("rows"),
        "name_input": observation.get("name_input"),
        "description_input": observation.get("description_input"),
        "confirm_button": observation.get("confirm_button"),
        "cancel_button": observation.get("cancel_button"),
        "action_target": observation.get("action_target"),
    }


def _classify_completed_state(
    observation: Mapping[str, Any],
    binding: Mapping[str, Any],
    contract: Mapping[str, Any],
    evidence_path: str,
) -> Dict[str, Any]:
    """Map an observed completed post-state + binding to Oracle status/details."""
    expected = contract["expected_new_name"]
    old = contract["old_target_name"]
    pbt_id = contract.get("pbt_id")
    pbt_label = pbt_id or "unknown-pbt"
    target_event_id = contract["target_action"]["event_id"]
    target_step = int(contract["target_action"]["step"])
    observation_event_id = contract["observation"]["event_id"]
    observation_step = int(contract["observation"]["step"])
    titles = observation.get("titles") or []
    status = binding.get("status")

    if binding.get("binding_ok") and binding.get("target_is_strict_prefix"):
        observed = binding.get("target_title")
        context = (
            "post-replay Saved page at %s fail boundary (step %d): target reading list at recorded "
            "row index %d (container bounds %s) displays truncated item_title %r; old target title %r is "
            "absent; surrounding rows match recorded context; rename dialog is closed; target binding "
            "established (row slot/geometry + context + old-name removal)."
            % (
                pbt_label,
                observation_step,
                int(binding.get("target_row_index")),
                binding.get("target_row", {}).get("container_bounds") if binding.get("target_row") else None,
                observed,
                old,
            )
        )
        violation = _finding(
            code="TITLE_TRUNCATED_PREFIX",
            observed=observed,
            expected=expected,
            step=observation_step,
            context=context,
            evidence_path=evidence_path,
            event_id=observation_event_id,
            pbt_id=pbt_id,
        )
        return {
            "oracle_status": "TARGET_VIOLATION",
            "target_reproduced": True,
            "violation_details": [violation],
            "precondition_missing_events": [],
            "classification_context": {
                "target_action_event_id": target_event_id,
                "target_action_step": target_step,
                "observation_method": "post-replay Saved page XML; target binding verified before assertion",
            },
        }

    if binding.get("binding_ok") and binding.get("target_is_expected"):
        return {
            "oracle_status": "NOT_REPRODUCED",
            "target_reproduced": False,
            "violation_details": [],
            "precondition_missing_events": [],
            "classification_context": {
                "target_title": binding.get("target_title"),
                "expected": expected,
                "old_name_absent": not binding.get("old_name_present"),
                "target_binding_ok": True,
            },
        }

    # ---- PRECONDITION_MISSING: dialog open / binding failure ------------- #
    dialog_open = bool(observation.get("dialog_open"))
    findings: List[Dict[str, Any]] = []
    primary_event_id = observation_event_id
    primary_step = observation_step
    primary_code = status or "TARGET_BINDING_MISMATCH"
    reason_codes: List[str] = list(binding.get("codes") or [])

    if dialog_open:
        primary_event_id = target_event_id
        primary_step = target_step
        action_evidence = binding.get("action_target_mismatch_evidence") or {}
        observed_dialog = {
            "dialog_open": True,
            "name_input": observation.get("name_input"),
            "description_input": observation.get("description_input"),
            "confirm_button": observation.get("confirm_button"),
            "click_point": action_evidence.get("click_point"),
            "expected_target": action_evidence.get("expected_target"),
            "expected_target_bounds": action_evidence.get("expected_target_bounds"),
            "observed_hit_object": action_evidence.get("observed_hit_object"),
            "expected_target_contains_point": action_evidence.get("expected_target_contains_point"),
            "hit_matches_expected_target": action_evidence.get("hit_matches_expected_target"),
            "item_title_count": observation.get("item_title_count"),
            "titles": titles,
        }
        expected_dialog = (
            "rename dialog must be closed after the line-37 OK click, with the Saved page target row "
            "showing the full name %r or a strict prefix; dialog-open state cannot be asserted as a Saved-page violation" % expected
        )
        codes_to_emit = ["RENAME_DIALOG_OPEN"]
        if binding.get("action_target_mismatch"):
            codes_to_emit.insert(0, "ACTION_TARGET_MISMATCH")
            primary_code = "ACTION_TARGET_MISMATCH"
        for code in codes_to_emit:
            findings.append(_finding(
                code=code,
                observed=observed_dialog,
                expected=expected_dialog,
                step=target_step,
                context=(
                    "post-replay %s state: rename dialog is still open; recorded confirm click point %s "
                    "was checked against the observed OK button bounds %s and the widget actually hit at that "
                    "point; click target matched=%s; no Saved-page title assertion is possible"
                    % (pbt_label, action_evidence.get("click_point"), action_evidence.get("expected_target_bounds"), action_evidence.get("hit_matches_expected_target"))
                ),
                evidence_path=evidence_path,
                event_id=target_event_id,
                pbt_id=pbt_id,
            ))
        primary_event_id = target_event_id
        primary_step = target_step
        reason_codes = list(dict.fromkeys(reason_codes or codes_to_emit))
    elif not observation.get("saved_page_visible"):
        primary_code = "SAVED_PAGE_NOT_VISIBLE"
        findings.append(_finding(
            code=primary_code,
            observed={
                "saved_page_visible": False,
                "saved_header_present": observation.get("saved_header_present"),
                "saved_nav_tab_present": observation.get("saved_nav_tab_present"),
                "item_title_count": observation.get("item_title_count"),
                "titles": titles,
            },
            expected="Saved page with target row at recorded slot/context",
            step=observation_step,
            context="post-replay state does not show the Saved page; cannot assert on target list",
            evidence_path=evidence_path,
            event_id=observation_event_id,
            pbt_id=pbt_id,
        ))
    elif not titles:
        primary_code = "TARGET_LIST_MISSING"
        findings.append(_finding(
            code=primary_code,
            observed={"titles": [], "item_title_count": observation.get("item_title_count")},
            expected={"target_row_index": binding.get("target_row_index"), "target_titles": [expected, "strict prefix of " + expected]},
            step=observation_step,
            context="Saved page has no item_title rows; an empty list is missing precondition evidence, not a title-truncation violation",
            evidence_path=evidence_path,
            event_id=observation_event_id,
            pbt_id=pbt_id,
        ))
    elif binding.get("old_name_present"):
        primary_code = "TARGET_STILL_OLD_NAME"
        findings.append(_finding(
            code=primary_code,
            observed={"titles": titles, "target_row": binding.get("target_row")},
            expected={"old_target_absent": old, "target_row_index": binding.get("target_row_index"), "expected_new_name": expected},
            step=observation_step,
            context="Saved page still contains old target title %r; target rename precondition is not established" % old,
            evidence_path=evidence_path,
            event_id=observation_event_id,
            pbt_id=pbt_id,
        ))
    elif (
        not binding.get("expected_name_present")
        and not binding.get("prefix_candidates")
        and not binding.get("target_is_expected")
        and not binding.get("target_is_strict_prefix")
    ):
        primary_code = "TARGET_LIST_MISSING"
        findings.append(_finding(
            code=primary_code,
            observed={
                "titles": titles,
                "target_row_index": binding.get("target_row_index"),
                "target_title": binding.get("target_title"),
                "failure_codes": binding.get("failure_codes"),
            },
            expected={
                "target_row_index": binding.get("target_row_index"),
                "recorded_target_container_bounds": binding.get("recorded_target_container_bounds"),
                "old_target_absent": old,
                "title": expected + " or strict prefix of " + expected,
                "surrounding_rows": contract.get("context_rows"),
            },
            step=observation_step,
            context="Saved page has no target list row showing the expected name or its strict prefix, and the old target name is absent; target list is missing/not bound",
            evidence_path=evidence_path,
            event_id=observation_event_id,
            pbt_id=pbt_id,
        ))
    else:
        primary_code = "TARGET_BINDING_MISMATCH"
        findings.append(_finding(
            code=primary_code,
            observed={
                "titles": titles,
                "rows": observation.get("rows"),
                "target_row_index": binding.get("target_row_index"),
                "target_title": binding.get("target_title"),
                "target_row_geometry_ok": binding.get("target_row_geometry_ok"),
                "long_press_point_in_target_row": binding.get("long_press_point_in_target_row"),
                "context_rows_ok": binding.get("context_rows_ok"),
                "context_rows": binding.get("context_rows"),
                "prefix_candidates": binding.get("prefix_candidates"),
                "binding_status": status,
                "failure_codes": binding.get("failure_codes"),
            },
            expected={
                "target_row_index": binding.get("target_row_index"),
                "recorded_target_container_bounds": binding.get("recorded_target_container_bounds"),
                "old_target_absent": old,
                "title": expected + " or strict prefix of " + expected,
                "surrounding_rows": contract.get("context_rows"),
            },
            step=observation_step,
            context=(
                "target binding failed (%s): the target row must remain at the recorded row slot/geometry with "
                "recorded surrounding rows and no old target name; a prefix/expected string found elsewhere or "
                "under a shifted row order is fail-closed, not a target violation" % (status or "UNBOUND")
            ),
            evidence_path=evidence_path,
            event_id=observation_event_id,
            pbt_id=pbt_id,
        ))

    precondition_event = {
        "event_id": primary_event_id,
        "reason": {
            "code": primary_code,
            "codes": reason_codes,
            "binding_status": status,
            "message": "Oracle could not assert on the target reading list in this post-state; see violation_details for observed/expected evidence.",
            "evidence_path": evidence_path,
        },
    }
    return {
        "oracle_status": "PRECONDITION_MISSING",
        "target_reproduced": None,
        "violation_details": findings,
        "precondition_missing_events": [precondition_event],
        "classification_context": {
            "target_action_event_id": target_event_id,
            "target_action_step": target_step,
            "observation_event_id": observation_event_id,
            "observation_step": observation_step,
            "binding_status": status,
            "binding_codes": binding.get("codes"),
            "no_target_violation": True,
            "why_not_target_violation": "fail-closed: dialog open / target binding not established; empty or shifted content is not title-truncation evidence",
        },
    }


def evaluate_wiki_rename(
    xml_path: Path,
    contract: Mapping[str, Any],
    evidence_path: str,
    *,
    run_dir: Optional[Path] = None,
    screenshot_path: Optional[str] = None,
    execution_status: str = "COMPLETED",
    unresolved_events: Optional[Sequence[Mapping[str, Any]]] = None,
    execution_context_note: Optional[str] = None,
) -> Dict[str, Any]:
    """Evaluate the independent Oracle for one post-action XML.

    ``execution_status != COMPLETED`` forces NOT_EVALUABLE per replay-result-1
    invariants; the detailed observation/binding is still recorded for audit.
    The function never consults legacy Replayer/VC outputs.
    """
    if execution_status not in SUPPORTED_EXECUTION_STATUSES:
        raise OracleInputError("invalid execution_status: %r" % (execution_status,))
    if not isinstance(contract, Mapping):
        raise OracleInputError("contract must be an object")
    if contract.get("schema") != ORACLE_INPUT_SCHEMA:
        raise OracleContractError("contract was not loaded via load_contract")
    xml_path = Path(xml_path)
    evidence_path = validate_relative_evidence_path(evidence_path)
    resolved_xml = resolve_evidence_path(evidence_path, run_dir, "evidence_path")
    if resolved_xml != xml_path.resolve():
        # Allow caller to pass a resolved xml path; the evidence path must point to it.
        if not resolved_xml.is_file():
            raise OracleInputError("evidence_path does not resolve to a file: %r (run_dir=%r)" % (evidence_path, run_dir))
    screenshot_evidence = None
    if screenshot_path is not None:
        screenshot_rel = validate_relative_evidence_path(screenshot_path, "screenshot_path")
        screenshot_resolved = resolve_evidence_path(screenshot_rel, run_dir, "screenshot_path")
        if not screenshot_resolved.is_file():
            raise OracleInputError("screenshot_path does not exist: %r" % screenshot_path)
        screenshot_evidence = {
            "path": screenshot_rel,
            "sha256": sha256_file(screenshot_resolved),
            "bytes": screenshot_resolved.stat().st_size,
        }
    observation = observe_post_state(xml_path, contract)
    binding = check_target_binding(observation, contract)
    # Oracle sees only XML/contract; do not let legacy verdicts in.
    observed_xml_path = evidence_path
    raw_evidence = {
        "xml": {
            "path": observed_xml_path,
            "sha256": observation["xml_sha256"],
            "bytes": observation["xml_bytes"],
        },
        "screenshot": screenshot_evidence,
    }
    target_event_id = contract["target_action"]["event_id"]
    if execution_status != "COMPLETED":
        unresolved = [dict(item) for item in (unresolved_events or [])]
        if not unresolved:
            unresolved = [{
                "event_id": target_event_id,
                "reason": {
                    "code": "EXECUTION_UNRESOLVED",
                    "message": execution_context_note or "execution did not complete; Oracle cannot issue a target verdict",
                    "evidence_path": evidence_path,
                },
            }]
        raw = {
            "schema": ORACLE_SCHEMA,
            "oracle_version": ORACLE_VERSION,
            "evaluated_at": _utc_now_iso(),
            "trace_id": contract["trace_id"],
            "contract": contract_identity(contract),
            "evaluation_mode": "post_state_with_unresolved_execution",
            "execution_status_context": execution_status,
            "oracle_status": "NOT_EVALUABLE",
            "target_reproduced": None,
            "violation_details": [],
            "precondition_missing_events": [],
            "unresolved_events": unresolved,
            "target_binding": binding,
            "post_state_observation": _compact_observation(observation),
            "evidence": raw_evidence,
            "notes": [
                "Execution is %s; by replay-result-1 invariant the Oracle must return NOT_EVALUABLE, target_reproduced=null and empty violation_details." % execution_status,
                execution_context_note or "",
                "The post-state binding is still recorded for audit; it is not promoted to a target verdict.",
            ],
        }
        raw["notes"] = [note for note in raw["notes"] if note]
        return raw

    classification = _classify_completed_state(observation, binding, contract, evidence_path)
    raw = {
        "schema": ORACLE_SCHEMA,
        "oracle_version": ORACLE_VERSION,
        "evaluated_at": _utc_now_iso(),
        "trace_id": contract["trace_id"],
        "contract": contract_identity(contract),
        "evaluation_mode": "post_state_with_completed_execution",
        "execution_status_context": "COMPLETED",
        "oracle_status": classification["oracle_status"],
        "target_reproduced": classification["target_reproduced"],
        "violation_details": classification["violation_details"],
        "precondition_missing_events": classification["precondition_missing_events"],
        "unresolved_events": [],
        "target_binding": binding,
        "post_state_observation": _compact_observation(observation),
        "classification_context": classification["classification_context"],
        "evidence": raw_evidence,
        "notes": [
            "Independent Oracle classification; input is only the post-action XML + frozen input contract.",
            "Target binding is checked before assertion; dialog-open, empty Saved page, old-name present, and row-order/layout mismatch are PRECONDITION_MISSING, never TARGET_VIOLATION.",
        ],
    }
    return raw


def evaluate_lt10_audit_post_state(
    xml_path: Path,
    contract: Mapping[str, Any],
    evidence_path: str,
    *,
    run_dir: Optional[Path] = None,
    screenshot_path: Optional[str] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Audit the LT-10 replay_after state without issuing a target verdict.

    Returns ``(raw_oracle_result, unresolved_event)``.  If the recorded OK click
    point is proven to miss the observed OK button (as in lt10_replay_v81_v1 /
    lt10_replay_v90_v1), the action is marked unresolved and the raw Oracle
    returns NOT_EVALUABLE with the full binding evidence.
    """
    observation = observe_post_state(Path(xml_path), contract)
    binding = check_target_binding(observation, contract)
    action_evidence = binding.get("action_target_mismatch_evidence") or {}
    action_mismatch = bool(binding.get("dialog_open") and binding.get("action_target_mismatch"))
    target_event_id = contract["target_action"]["event_id"]
    target_step = int(contract["target_action"]["step"])
    unresolved_event: Optional[Dict[str, Any]] = None
    if action_mismatch:
        hit = action_evidence.get("observed_hit_object") or {}
        unresolved_event = {
            "event_id": target_event_id,
            "reason": {
                "code": "ACTION_TARGET_MISMATCH",
                "message": (
                    "line %d click point %s was expected to hit %s (%r), but in the observed replay state the "
                    "point falls inside %s (resource_id=%r, bounds=%s); the OK button is at %s; the rename dialog "
                    "remains open, so the action target does not match the expected target and no Saved-page "
                    "assertion can be made."
                    % (
                        target_step,
                        action_evidence.get("click_point"),
                        action_evidence.get("expected_target", {}).get("resource_id"),
                        action_evidence.get("expected_target", {}).get("text"),
                        hit.get("class"),
                        hit.get("resource_id"),
                        hit.get("bounds"),
                        action_evidence.get("expected_target_bounds"),
                    )
                ),
                "step": target_step,
                "expected_target": action_evidence.get("expected_target"),
                "click_point": action_evidence.get("click_point"),
                "expected_target_bounds": action_evidence.get("expected_target_bounds"),
                "expected_target_contains_point": action_evidence.get("expected_target_contains_point"),
                "observed_hit_object": hit,
                "hit_matches_expected_target": action_evidence.get("hit_matches_expected_target"),
                "dialog_open": True,
                "name_input_text": action_evidence.get("name_input_text"),
                "name_input_bounds": action_evidence.get("name_input_bounds"),
                "description_input_bounds": action_evidence.get("description_input_bounds"),
                "confirm_button_bounds": action_evidence.get("confirm_button_bounds"),
                "item_title_count_during_dialog": observation.get("item_title_count"),
                "evidence_paths": [evidence_path] + ([screenshot_path] if screenshot_path else []),
                "binding_codes": binding.get("codes"),
                "remediation_note": (
                    "The recorded OK coordinate (842,1060) only hits OK when the IME is open and the dialog is "
                    "shifted up. In LT-10 no keyboard was visible, so the dialog sat lower and the same coordinate "
                    "hit the Name input. Future real positive replay must restore the IME/dialog geometry or target "
                    "the OK widget by locator/identity rather than a bare coordinate."
                ),
            },
        }
    if action_mismatch:
        raw = evaluate_wiki_rename(
            Path(xml_path),
            contract,
            evidence_path,
            run_dir=run_dir,
            screenshot_path=screenshot_path,
            execution_status="EXECUTION_UNRESOLVED",
            unresolved_events=[unresolved_event],
            execution_context_note=(
                "line %d action target mismatch: expected OK button, observed click point hitting %s; dialog remains open"
                % (target_step, (action_evidence.get("observed_hit_object") or {}).get("resource_id"))
            ),
        )
        # Also record what the post-state would mean under an assumed completed run, for audit transparency only.
        if_completed = evaluate_wiki_rename(
            Path(xml_path), contract, evidence_path, run_dir=run_dir, screenshot_path=screenshot_path, execution_status="COMPLETED"
        )
        raw["if_execution_had_completed"] = {
            "oracle_status": if_completed["oracle_status"],
            "target_reproduced": if_completed["target_reproduced"],
            "violation_details": if_completed["violation_details"],
            "precondition_missing_events": if_completed["precondition_missing_events"],
            "binding_status": if_completed["target_binding"].get("status"),
            "note": "Hypothetical only; execution is EXECUTION_UNRESOLVED, so replay-result-1 uses NOT_EVALUABLE.",
        }
        raw["evaluation_mode"] = "lt10_false_positive_audit"
        raw["notes"].append(
            "Line 37 click hit a dialog text field instead of OK; audit keeps the action unresolved and does not promote the dialog-open/empty-title windows to a target violation."
        )
        return raw, unresolved_event
    # No action-target mismatch proven; evaluate normally and let caller decide execution_status.
    raw = evaluate_wiki_rename(
        Path(xml_path), contract, evidence_path, run_dir=run_dir, screenshot_path=screenshot_path, execution_status="COMPLETED"
    )
    raw["evaluation_mode"] = "lt10_false_positive_audit"
    return raw, None


def summarize_result(raw: Mapping[str, Any]) -> Dict[str, Any]:
    """Compact summary for selftest/audit reports (never includes legacy fields)."""
    binding = raw.get("target_binding") or {}
    observation = raw.get("post_state_observation") or {}
    return {
        "oracle_version": raw.get("oracle_version"),
        "execution_status_context": raw.get("execution_status_context"),
        "oracle_status": raw.get("oracle_status"),
        "target_reproduced": raw.get("target_reproduced"),
        "violation_details": raw.get("violation_details") or [],
        "precondition_missing_events": raw.get("precondition_missing_events") or [],
        "unresolved_events": raw.get("unresolved_events") or [],
        "binding_status": binding.get("status"),
        "binding_ok": binding.get("binding_ok"),
        "binding_codes": binding.get("codes"),
        "target_title": binding.get("target_title"),
        "observed_action_hit": (observation.get("action_target") or {}).get("hit_object"),
        "evidence_xml_path": ((raw.get("evidence") or {}).get("xml") or {}).get("path"),
        "evidence_xml_sha256": ((raw.get("evidence") or {}).get("xml") or {}).get("sha256"),
    }
