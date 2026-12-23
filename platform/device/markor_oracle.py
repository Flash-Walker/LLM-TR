# -*- coding: utf-8 -*-
"""Independent clean-reset Oracle for Markor #2199 (new-file Type/extension).

This module is target-specific and is dispatched only when the uploaded
contract declares ``oracle_kind == "markor_file_type_suffix"``.  The older
Wikipedia rename/create contracts keep using independent_oracle.py unchanged.
"""
from __future__ import annotations

import hashlib
import json
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

ORACLE_SCHEMA = "llm-tr-independent-oracle-1"
ORACLE_VERSION = "independent-markor2199-file-type-suffix-oracle-1"
ORACLE_KIND = "markor_file_type_suffix"
BINDING_PROFILE = "clean_reset_markor2199_seed_md_todo"
CONTRACT_SCHEMA = "llm-tr-oracle-input-1"
REPORT_SCHEMA = "llm-tr-clean-reset-binding-validation-1"

EXPECTED_APP_PACKAGE = "net.gsantner.markor"
EXPECTED_SEED_FILES = ["Hello.md", "Hello3.md", "QuickNote.md"]
EXPECTED_TYPE = "todo.txt"
EXPECTED_BUG_SUFFIX = ".md"
EXPECTED_CORRECT_SUFFIX = ".todo.txt"


class MarkorOracleError(ValueError):
    """Raised when the Markor clean-reset contract is malformed."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha256_file(path: Path) -> tuple:
    data = Path(path).read_bytes()
    return hashlib.sha256(data).hexdigest(), len(data)


def _contract_identity(contract: Mapping[str, Any]) -> Dict[str, Any]:
    path = contract.get("_source_path") or contract.get("source_path") or ""
    data = Path(path).read_bytes() if path and Path(path).is_file() else b""
    return {
        "contract_id": contract.get("contract_id"),
        "contract_version": contract.get("contract_version"),
        "sha256": hashlib.sha256(data).hexdigest() if data else contract.get("sha256"),
        "source_path": str(path) if path else None,
    }


def load_contract(path: Path) -> Dict[str, Any]:
    p = Path(path)
    try:
        contract = json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise MarkorOracleError("cannot read Markor oracle contract: %r" % (exc,)) from exc
    if not isinstance(contract, dict):
        raise MarkorOracleError("Markor oracle contract must be a JSON object")
    if contract.get("schema") != CONTRACT_SCHEMA:
        raise MarkorOracleError("expected schema=%r, got %r" % (CONTRACT_SCHEMA, contract.get("schema")))
    if contract.get("oracle_kind") != ORACLE_KIND:
        raise MarkorOracleError("expected oracle_kind=%r, got %r" % (ORACLE_KIND, contract.get("oracle_kind")))
    if contract.get("binding_profile") != BINDING_PROFILE:
        raise MarkorOracleError(
            "expected binding_profile=%r, got %r" % (BINDING_PROFILE, contract.get("binding_profile"))
        )
    contract_id = contract.get("contract_id")
    if not (isinstance(contract_id, str) and contract_id.startswith("markor2199_") and contract_id.endswith("_clean_reset")):
        raise MarkorOracleError("unexpected Markor contract_id: %r" % (contract_id,))
    if contract.get("app_package") != EXPECTED_APP_PACKAGE:
        raise MarkorOracleError("unexpected app_package: %r" % (contract.get("app_package"),))
    if contract.get("assertion_mode") != "new_file_dialog_type_suffix":
        raise MarkorOracleError("unexpected assertion_mode: %r" % (contract.get("assertion_mode"),))
    expected = contract.get("expected")
    if not isinstance(expected, dict):
        raise MarkorOracleError("contract.expected must be an object")
    if expected.get("file_type") != EXPECTED_TYPE or expected.get("bug_suffix") != EXPECTED_BUG_SUFFIX:
        raise MarkorOracleError("contract.expected must declare file_type=todo.txt and bug_suffix=.md")
    if expected.get("expected_suffix") != EXPECTED_CORRECT_SUFFIX:
        raise MarkorOracleError("contract.expected.expected_suffix must be .todo.txt")
    baseline = contract.get("reset_baseline")
    if not isinstance(baseline, dict) or baseline.get("expected_seed_files") != EXPECTED_SEED_FILES:
        raise MarkorOracleError("contract.reset_baseline.expected_seed_files must be the 3 Markor seed files")
    target = contract.get("target_action")
    if not isinstance(target, dict) or target.get("method") != "click":
        raise MarkorOracleError("contract.target_action must be a click action")
    if not (isinstance(target.get("point"), list) and len(target["point"]) == 2):
        raise MarkorOracleError("contract.target_action.point must be [x, y]")
    intended = target.get("intended_target")
    if not isinstance(intended, dict) or intended.get("text") != EXPECTED_TYPE:
        raise MarkorOracleError("contract.target_action.intended_target.text must be todo.txt")
    observation = contract.get("observation")
    if not isinstance(observation, dict) or observation.get("state") != "fail":
        raise MarkorOracleError("contract.observation must record the fail boundary")
    out = dict(contract)
    out["_source_path"] = str(p.resolve())
    out["_sha256"] = _sha256_file(p)[0]
    return out


def _attr(node: ET.Element, name: str) -> str:
    return node.attrib.get(name, "") or ""


def _rid_suffix(node: ET.Element) -> str:
    rid = _attr(node, "resource-id")
    return rid.rsplit("/", 1)[-1] if "/" in rid else rid


def _parse_nodes(xml_path: Path) -> List[ET.Element]:
    try:
        root = ET.parse(str(xml_path)).getroot()
    except Exception as exc:  # noqa: BLE001
        raise MarkorOracleError("cannot parse UI XML %s: %r" % (xml_path, exc)) from exc
    return list(root.iter("node"))


def parse_ui_state(xml_path: Path) -> Dict[str, Any]:
    nodes = _parse_nodes(xml_path)
    dialog_nodes = [n for n in nodes if _rid_suffix(n).startswith("new_file_dialog__")]
    ext_nodes = [n for n in nodes if _rid_suffix(n) == "new_file_dialog__ext"]
    type_nodes = [n for n in nodes if _rid_suffix(n) == "new_file_dialog__type"]
    dialog_open = bool(dialog_nodes) or bool(ext_nodes) or bool(type_nodes)
    ext = _attr(ext_nodes[0], "text") if ext_nodes else None
    file_type = None
    if type_nodes:
        children = list(type_nodes[0])
        selected = None
        for child in children:
            if _rid_suffix(child) == "text1" or _attr(child, "resource-id") == "android:id/text1":
                selected = _attr(child, "text")
                break
        if selected is None:
            selected = _attr(type_nodes[0], "text") or None
        file_type = selected
    seed_titles = [
        _attr(n, "text")
        for n in nodes
        if _rid_suffix(n) == "opoc_filesystem_item__title"
        and _attr(n, "text") not in ("", "..")
    ]
    packages = sorted({_attr(n, "package") for n in nodes if _attr(n, "package")})
    fab_bounds = None
    for n in nodes:
        if _rid_suffix(n) == "fab_add_new_item":
            fab_bounds = _attr(n, "bounds")
            break
    return {
        "dialog_open": dialog_open,
        "new_file_dialog_resource_ids": sorted({_attr(n, "resource-id") for n in dialog_nodes if _attr(n, "resource-id")}),
        "file_type": file_type,
        "suffix": ext,
        "name_text": next((_attr(n, "text") for n in nodes if _rid_suffix(n) == "new_file_dialog__name"), None),
        "seed_titles": seed_titles,
        "packages": packages,
        "fab_bounds": fab_bounds,
        "has_markor_package": EXPECTED_APP_PACKAGE in packages,
    }


def _evidence_path(reset_xml_path: Path, run_dir: Optional[Path], evidence_path: Optional[str]) -> str:
    if evidence_path:
        return str(evidence_path).replace("\\", "/")
    if run_dir is not None:
        try:
            return Path(reset_xml_path).resolve().relative_to(Path(run_dir).resolve()).as_posix()
        except Exception:
            pass
    return Path(reset_xml_path).name


def validate_reset_xml(
    contract: Mapping[str, Any],
    reset_xml_path: Path,
    *,
    run_dir: Optional[Path] = None,
    evidence_path: Optional[str] = None,
    task: Optional[str] = None,
) -> Dict[str, Any]:
    """Fail-closed reset-after validation for the Markor #2199 clean reset."""
    xml_path = Path(reset_xml_path)
    if not xml_path.is_file():
        raise MarkorOracleError("reset-after XML missing: %s" % xml_path)
    state = parse_ui_state(xml_path)
    sha, size = _sha256_file(xml_path)
    expected_files = list(contract["reset_baseline"]["expected_seed_files"])
    checks: List[Dict[str, Any]] = []

    def check(name: str, ok: bool, expected: Any, observed: Any) -> None:
        checks.append({"check": name, "ok": bool(ok), "expected": expected, "observed": observed})

    check("markor_package_present", state["has_markor_package"], True, state["packages"])
    check("new_file_dialog_closed", not state["dialog_open"], False, state["dialog_open"])
    check("seed_files_exact", state["seed_titles"] == expected_files, expected_files, state["seed_titles"])
    check("fab_add_new_item_present", state["fab_bounds"] is not None, True, state["fab_bounds"])
    failed = [item["check"] for item in checks if not item["ok"]]
    report = {
        "schema": REPORT_SCHEMA,
        "task": task or "LT-28",
        "validated_at": _now_iso(),
        "contract": _contract_identity(contract),
        "reset_xml": {
            "evidence_path": _evidence_path(xml_path, run_dir, evidence_path),
            "sha256": sha,
            "bytes": size,
        },
        "valid": len(failed) == 0,
        "failure_codes": failed,
        "binding_profile": contract.get("binding_profile"),
        "oracle_kind": ORACLE_KIND,
        "assertion_mode": contract.get("assertion_mode"),
        "observed_titles": state["seed_titles"],
        "observed_rows": [],
        "target_row": None,
        "new_file_dialog_open": state["dialog_open"],
        "checks": checks,
        "note": (
            "Fail-closed Markor clean-reset precondition: reset-after must show Markor main page with exactly the "
            "3 empty seed files, no new-file dialog, and the add button present."
        ),
    }
    return report


def evaluate_markor(
    xml_path: Path,
    contract: Mapping[str, Any],
    xml_rel: str,
    *,
    run_dir: Optional[Path] = None,
    screenshot_path: Optional[str] = None,
    execution_status: str = "COMPLETED",
    unresolved_events: Optional[List[Dict[str, Any]]] = None,
    execution_context_note: Optional[str] = None,
) -> Dict[str, Any]:
    """Classify the actual replay-after XML against the frozen Markor contract."""
    xml_path = Path(xml_path)
    sha, size = _sha256_file(xml_path)
    expected = contract["expected"]
    target_action = contract["target_action"]
    observation = contract["observation"]
    base = {
        "schema": ORACLE_SCHEMA,
        "oracle_version": ORACLE_VERSION,
        "oracle_kind": ORACLE_KIND,
        "evaluated_at": _now_iso(),
        "trace_id": contract.get("trace_id"),
        "contract": _contract_identity(contract),
        "evaluation_mode": "clean_reset_post_state_xml",
        "execution_status_context": execution_status,
        "evidence": {
            "post_state_xml": xml_rel,
            "post_state_xml_sha256": sha,
            "post_state_xml_bytes": size,
            "post_state_png": screenshot_path,
            "reset_xml": observation.get("recorded_xml"),
        },
        "notes": [],
    }
    if execution_status != "COMPLETED":
        base.update({
            "oracle_status": "NOT_EVALUABLE",
            "target_reproduced": None,
            "violation_details": [],
            "precondition_missing_events": [],
            "unresolved_events": list(unresolved_events or []),
            "target_binding": {"dialog_open": None, "status": "NOT_EVALUATED"},
        })
        base["notes"].append(execution_context_note or "Replay execution did not complete; Oracle returns NOT_EVALUABLE.")
        return base

    state = parse_ui_state(xml_path)
    file_type = state["file_type"]
    suffix = state["suffix"]
    dialog_open = bool(state["dialog_open"])
    target_matches = bool(dialog_open and file_type == expected["file_type"])
    action_point = list(target_action["point"])
    action_point_in_spinner = False
    if dialog_open:
        # The post-selection spinner confirms which option was chosen; the click
        # coordinate itself is recorded in the trace and replayed by Replayer.
        action_point_in_spinner = False
    binding = {
        "dialog_open": dialog_open,
        "status": "MARKOR_NEW_FILE_DIALOG_OPEN" if dialog_open else "NEW_FILE_DIALOG_CLOSED",
        "observed_file_type": file_type,
        "observed_suffix": suffix,
        "expected_file_type": expected["file_type"],
        "bug_suffix": expected["bug_suffix"],
        "expected_suffix": expected["expected_suffix"],
        "target_action_point": action_point,
        "target_action_intended_text": target_action["intended_target"]["text"],
        "target_matches_assertion_object": target_matches,
        "codes": [],
    }
    checks = [
        {"check": "new_file_dialog_open", "ok": dialog_open, "expected": True, "observed": dialog_open},
        {"check": "type_selected_todo_txt", "ok": file_type == expected["file_type"], "expected": expected["file_type"], "observed": file_type},
        {"check": "extension_matches_or_bug", "ok": suffix in (expected["bug_suffix"], expected["expected_suffix"]), "expected": [expected["bug_suffix"], expected["expected_suffix"]], "observed": suffix},
    ]
    base["checks"] = checks
    base["observed_state"] = {
        "dialog_open": dialog_open,
        "file_type": file_type,
        "suffix": suffix,
        "name_text": state["name_text"],
        "seed_titles": state["seed_titles"],
        "fab_bounds": state["fab_bounds"],
        "has_markor_package": state["has_markor_package"],
    }
    base["target_binding"] = binding

    if not dialog_open or file_type != expected["file_type"]:
        codes = ["NEW_FILE_DIALOG_NOT_OPEN"] if not dialog_open else []
        if dialog_open and file_type != expected["file_type"]:
            codes.append("TYPE_SPINNER_NOT_TODO_TXT")
        binding["codes"] = codes
        base.update({
            "oracle_status": "PRECONDITION_MISSING",
            "target_reproduced": None,
            "violation_details": [],
            "precondition_missing_events": [{
                "event_id": observation.get("event_id"),
                "reason": {
                    "code": "MARKOR_PRIMARY_CONDITION_MISSING",
                    "codes": codes,
                    "observed_file_type": file_type,
                    "observed_suffix": suffix,
                    "dialog_open": dialog_open,
                    "message": "Replay did not reach the open new-file dialog with Type=todo.txt; no violation is claimed.",
                    "evidence_path": xml_rel,
                },
            }],
        })
        base["notes"].append("Primary condition missing: dialog_open=%r type=%r; fail-closed PRECONDITION_MISSING." % (dialog_open, file_type))
        return base

    if suffix == expected["expected_suffix"]:
        base.update({
            "oracle_status": "NOT_REPRODUCED",
            "target_reproduced": False,
            "violation_details": [],
            "precondition_missing_events": [],
        })
        base["notes"].append("Extension correctly updated to %s after selecting %s; bug not reproduced." % (expected["expected_suffix"], expected["file_type"]))
        return base

    if suffix == expected["bug_suffix"]:
        binding["codes"] = ["TYPE_EXTENSION_DESYNC_AFTER_RESELECT"]
        base.update({
            "oracle_status": "TARGET_VIOLATION",
            "target_reproduced": True,
            "violation_details": [{
                "code": "MARKOR2199_TYPE_EXTENSION_DESYNC",
                "pbt_id": "pbt-01",
                "step": int(observation.get("step", 8)),
                "event_id": observation.get("event_id"),
                "observed": {
                    "file_type": file_type,
                    "suffix": suffix,
                    "dialog_open": True,
                },
                "expected": {
                    "file_type": expected["file_type"],
                    "suffix": expected["expected_suffix"],
                },
                "context": (
                    "Markor new-file dialog after reopening and re-selecting Type=todo.txt: "
                    "Type spinner displays 'todo.txt' but extension field remains '.md'; "
                    "todo.txt must map to .todo.txt."
                ),
                "evidence_path": xml_rel,
            }],
            "precondition_missing_events": [],
        })
        base["notes"].append("Observed Type=todo.txt with extension .md (expected .todo.txt): Markor #2199 TARGET_VIOLATION.")
        return base

    binding["codes"] = ["UNEXPECTED_EXTENSION_VALUE"]
    base.update({
        "oracle_status": "PRECONDITION_MISSING",
        "target_reproduced": None,
        "violation_details": [],
        "precondition_missing_events": [{
            "event_id": observation.get("event_id"),
            "reason": {
                "code": "UNEXPECTED_EXTENSION_VALUE",
                "observed_suffix": suffix,
                "expected_any": [expected["bug_suffix"], expected["expected_suffix"]],
                "evidence_path": xml_rel,
            },
        }],
    })
    base["notes"].append("Unexpected extension value %r; fail-closed PRECONDITION_MISSING." % (suffix,))
    return base