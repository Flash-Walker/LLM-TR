# -*- coding: utf-8 -*-
"""Clean-reset target-binding validation (formal device replay entry).

Task labels are parameterized via ``task`` / ``--task``; the neutral default
``LLM-TR`` carries no stale ticket id.  The caller (device_replay) passes the
run's effective task so the request, manifest, summary and this binding
validation report carry one consistent label.

The original fixed-state contract ``oracle_inputs/wiki_rename102_v2.json`` binds the
*recorded pbt-03* state (row1=gamma, context :xXL / s];Tv)|[).  A clean reset
produces a different Saved page (alpha / beta / gamma).  This module validates
the run-specific ``wiki_rename102_v2_clean_reset.json`` contract against the
actual reset-after XML *before* Replayer execution:

  * reset page is the Saved page with the rename dialog closed;
  * row1 old title is exactly ``beta`` and row1 container/title geometry match
    the contract anchor;
  * context rows are ``alpha`` (before) and ``gamma`` (after);
  * recorded line-34 long-press point (112, 1283.5) lies inside row1;
  * expected new name ``f}&(<%xW`` is not already present (and no truncated
    prefix is present in the clean reset state).

Any failure is fail-closed and must abort the attempt before Replayer executes.
The original recorded-state contract is not modified.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

import independent_oracle as oracle

CLEAN_RESET_PROFILE = "clean_reset_alpha_beta_gamma"
CLEAN_RESET_CONTRACT_ID = "wiki_rename102_v2_clean_reset"
REPORT_SCHEMA = "llm-tr-clean-reset-binding-validation-1"
DEFAULT_TASK = "LLM-TR"


def resolve_task(task: Optional[str] = None) -> str:
    """Return a normalized, explicit task label (neutral default; no stale ticket id)."""
    value = DEFAULT_TASK if task is None else str(task)
    value = value.strip()
    if not value or len(value) > 120 or "\n" in value or "\r" in value:
        raise ValueError("task must be a non-empty single-line string of at most 120 characters")
    return value


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


TUTORIAL_CLEAN_RESET_CONTRACT_ID = "wiki_rename_tutorial_r1_v1_clean_reset"
CREATE_CLEAN_RESET_CONTRACT_ID = "wiki_create_lt23_r1_v1_clean_reset"
CREATE_OLD_TARGET_SENTINEL = "__NO_OLD_TARGET_CREATE__"
CREATE_EXPECTED_NEW_NAME = "P$<bHtzH"


def load_clean_reset_contract(path: Path) -> Dict[str, Any]:
    import markor_oracle

    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(raw, dict) and raw.get("oracle_kind") == markor_oracle.ORACLE_KIND:
        return markor_oracle.load_contract(Path(path))
    contract = oracle.load_contract(Path(path))
    contract_id = contract.get("contract_id")
    if contract_id not in (CLEAN_RESET_CONTRACT_ID, TUTORIAL_CLEAN_RESET_CONTRACT_ID) and not (
        isinstance(contract_id, str)
        and contract_id.startswith("wiki_create_lt23_")
        and contract_id.endswith("_clean_reset")
    ):
        raise oracle.OracleContractError(
            "expected clean-reset contract_id in (%r, %r, %r), got %r"
            % (CLEAN_RESET_CONTRACT_ID, TUTORIAL_CLEAN_RESET_CONTRACT_ID, CREATE_CLEAN_RESET_CONTRACT_ID, contract_id)
        )
    if contract.get("binding_profile") != CLEAN_RESET_PROFILE:
        raise oracle.OracleContractError(
            "expected binding_profile=%r, got %r" % (CLEAN_RESET_PROFILE, contract.get("binding_profile"))
        )
    if contract_id == CLEAN_RESET_CONTRACT_ID:
        if contract.get("old_target_name") != "beta":
            raise oracle.OracleContractError("clean-reset old_target_name must be 'beta'")
        context = {item.get("relative_position"): item.get("title") for item in contract.get("context_rows") or []}
        if context != {"before": "alpha", "after": "gamma"}:
            raise oracle.OracleContractError("clean-reset context_rows must be before=alpha / after=gamma")
        if contract.get("expected_new_name") != "f}&(<%xW":
            raise oracle.OracleContractError("clean-reset expected_new_name must be 'f}&(<%xW'")
    elif contract_id == TUTORIAL_CLEAN_RESET_CONTRACT_ID:
        if contract.get("old_target_name") != "alpha":
            raise oracle.OracleContractError("tutorial clean-reset old_target_name must be 'alpha'")
        context = [
            (item.get("relative_position"), int(item.get("offset", 1 if item.get("relative_position") == "after" else -1)), item.get("title"))
            for item in contract.get("context_rows") or []
        ]
        if sorted(context) != sorted([("after", 1, "beta"), ("after", 2, "gamma")]):
            raise oracle.OracleContractError("tutorial clean-reset context_rows must be after beta/gamma at offsets 1/2")
        if contract.get("expected_new_name") != ":xXL<2+-":
            raise oracle.OracleContractError("tutorial clean-reset expected_new_name must be ':xXL<2+-'")
    else:
        if contract.get("assertion_mode") != "create_new_row":
            raise oracle.OracleContractError("create clean-reset assertion_mode must be 'create_new_row'")
        if contract.get("old_target_name") != CREATE_OLD_TARGET_SENTINEL:
            raise oracle.OracleContractError(
                "create clean-reset old_target_name must be sentinel %r" % CREATE_OLD_TARGET_SENTINEL
            )
        context = [
            (
                item.get("relative_position"),
                int(item.get("offset", -1 if item.get("relative_position") == "before" else 1)),
                item.get("title"),
            )
            for item in contract.get("context_rows") or []
        ]
        if sorted(context, key=lambda item: (item[1], item[2])) != sorted(
            [("before", -1, "gamma"), ("before", -2, "beta"), ("before", -3, "alpha")],
            key=lambda item: (item[1], item[2]),
        ):
            raise oracle.OracleContractError(
                "create clean-reset context_rows must be before offsets -1/-2/-3 = gamma/beta/alpha"
            )
        if contract.get("expected_new_name") != CREATE_EXPECTED_NEW_NAME:
            raise oracle.OracleContractError(
                "create clean-reset expected_new_name must be %r" % CREATE_EXPECTED_NEW_NAME
            )
        baseline = contract.get("reset_baseline")
        if not isinstance(baseline, dict):
            raise oracle.OracleContractError("create clean-reset requires reset_baseline")
        if baseline.get("expected_titles") != ["alpha", "beta", "gamma"]:
            raise oracle.OracleContractError("create clean-reset reset_baseline.expected_titles must be alpha/beta/gamma")
        if baseline.get("expected_row_count") != 3:
            raise oracle.OracleContractError("create clean-reset reset_baseline.expected_row_count must be 3")
        anchors = baseline.get("recorded_row_container_bounds")
        if not isinstance(anchors, list) or len(anchors) != 3:
            raise oracle.OracleContractError("create clean-reset reset_baseline requires 3 recorded_row_container_bounds")
        for index, bounds in enumerate(anchors):
            oracle._validate_bounds_contract(bounds, "reset_baseline.recorded_row_container_bounds[%d]" % index)
    return contract


def _validate_create_clean_reset_binding(
    contract: Mapping[str, Any],
    observation: Mapping[str, Any],
    reset_xml_path: Path,
    evidence_path: str,
    resolved_task: str,
) -> Dict[str, Any]:
    """Create-mode clean-reset validation: reset must show the untouched 3-row baseline."""
    rows = list(observation.get("rows") or [])
    titles = [row.get("title", "") for row in rows]
    baseline = contract["reset_baseline"]
    expected_titles = list(baseline["expected_titles"])
    expected_count = int(baseline["expected_row_count"])
    anchors = baseline["recorded_row_container_bounds"]
    tolerance = int(baseline.get("geometry_tolerance_px", 16))
    old_title = contract["old_target_name"]
    expected_new = contract["expected_new_name"]
    min_len = int(contract.get("truncation", {}).get("min_observed_length", 1))
    prefix_candidates = []
    for row in rows:
        title = row.get("title") or ""
        if title and title != expected_new and title != old_title and len(title) >= min_len and expected_new.startswith(title):
            prefix_candidates.append({"row_index": row.get("row_index"), "title": title})

    checks: List[Dict[str, Any]] = []

    def check(name: str, ok: bool, expected: Any, observed: Any) -> None:
        checks.append({"check": name, "ok": bool(ok), "expected": expected, "observed": observed})

    check("rename_dialog_closed", not observation.get("dialog_open"), False, observation.get("dialog_open"))
    check("saved_page_visible", bool(observation.get("saved_page_visible")), True, observation.get("saved_page_visible"))
    check("saved_page_markers", bool(observation.get("saved_header_present") and observation.get("saved_nav_tab_present")), True, {
        "saved_header_present": observation.get("saved_header_present"),
        "saved_nav_tab_present": observation.get("saved_nav_tab_present"),
    })
    check("baseline_row_count", len(rows) == expected_count, expected_count, len(rows))
    check("baseline_titles", titles == expected_titles, expected_titles, titles)
    geometry_checks = []
    for index, anchor in enumerate(anchors):
        row = rows[index] if 0 <= index < len(rows) else None
        observed_bounds = row.get("container_bounds") if row else None
        ok = bool(row is not None and oracle.bounds_close(observed_bounds, anchor, tolerance))
        geometry_checks.append({
            "row_index": index,
            "expected_title": expected_titles[index],
            "observed_title": row.get("title") if row else None,
            "expected_bounds": list(anchor),
            "observed_bounds": observed_bounds,
            "ok": ok,
        })
        check("baseline_row_%d_geometry" % index, ok, list(anchor), observed_bounds)
    check("expected_new_name_absent_in_reset", expected_new not in titles, expected_new, expected_new in titles)
    check("prefix_absent_in_reset", len(prefix_candidates) == 0, [], prefix_candidates)

    failed = [item["check"] for item in checks if not item["ok"]]
    report = {
        "schema": REPORT_SCHEMA,
        "task": resolved_task,
        "validated_at": _now_iso(),
        "contract": oracle.contract_identity(contract),
        "reset_xml": {
            "evidence_path": evidence_path,
            "sha256": observation.get("xml_sha256"),
            "bytes": observation.get("xml_bytes"),
        },
        "valid": len(failed) == 0,
        "failure_codes": failed,
        "binding_profile": contract.get("binding_profile"),
        "assertion_mode": "create_new_row",
        "target_row_index": int(contract["target_row"]["row_index"]),
        "old_target_title": old_title,
        "expected_new_name": expected_new,
        "observed_rows": rows,
        "observed_titles": titles,
        "target_row": None,
        "baseline_rows": geometry_checks,
        "context_checks": [],
        "checks": checks,
        "note": (
            "Fail-closed create-mode precondition validation: reset-after must show the untouched alpha/beta/gamma "
            "Saved page (rows, order and recorded geometry), dialog closed, and neither the expected new list name nor "
            "any strict prefix already present. The created row is asserted only after replay."
        ),
    }
    return report


def validate_clean_reset_binding(
    contract: Mapping[str, Any],
    reset_xml_path: Path,
    *,
    run_dir: Optional[Path] = None,
    evidence_path: Optional[str] = None,
    task: Optional[str] = None,
) -> Dict[str, Any]:
    """Validate that the actual reset-after XML supports this clean-reset contract."""
    if contract.get("oracle_kind") == "markor_file_type_suffix":
        import markor_oracle
        return markor_oracle.validate_reset_xml(
            contract, reset_xml_path, run_dir=run_dir, evidence_path=evidence_path, task=resolve_task(task)
        )
    resolved_task = resolve_task(task)
    reset_xml_path = Path(reset_xml_path)
    if evidence_path is None:
        if run_dir is not None:
            run_dir = Path(run_dir).resolve()
            evidence_path = reset_xml_path.resolve().relative_to(run_dir).as_posix()
        else:
            evidence_path = reset_xml_path.name
    evidence_path = oracle.validate_relative_evidence_path(evidence_path, "reset_xml_evidence_path")
    resolved = oracle.resolve_evidence_path(evidence_path, run_dir, "reset_xml_evidence_path")
    if run_dir is not None and resolved != reset_xml_path.resolve():
        # If the caller passed a different path, require the evidence path to exist.
        if not resolved.is_file():
            raise oracle.OracleInputError("reset XML evidence path does not resolve to file: %r" % evidence_path)

    observation = oracle.observe_post_state(reset_xml_path, contract)
    if contract.get("assertion_mode") == "create_new_row":
        return _validate_create_clean_reset_binding(
            contract, observation, reset_xml_path, evidence_path, resolved_task
        )
    rows = list(observation.get("rows") or [])
    titles = [row.get("title", "") for row in rows]
    target_cfg = contract["target_row"]
    target_index = int(target_cfg["row_index"])
    expected_count = int(target_cfg["expected_row_count"])
    tolerance = int(target_cfg.get("geometry_tolerance_px", 16))
    anchor_container = tuple(target_cfg["recorded_old_container_bounds"])
    anchor_old_title = tuple(target_cfg["recorded_old_title_bounds"])
    long_press_point = tuple(target_cfg["long_press_point"])
    old_title = contract["old_target_name"]
    expected_new = contract["expected_new_name"]
    target_row = rows[target_index] if 0 <= target_index < len(rows) else None
    prefix_candidates = []
    for row in rows:
        title = row.get("title") or ""
        if title and title != expected_new and title != old_title and expected_new.startswith(title):
            prefix_candidates.append({"row_index": row.get("row_index"), "title": title})

    checks: List[Dict[str, Any]] = []

    def check(name: str, ok: bool, expected: Any, observed: Any) -> None:
        checks.append({"check": name, "ok": bool(ok), "expected": expected, "observed": observed})

    check("rename_dialog_closed", not observation.get("dialog_open"), False, observation.get("dialog_open"))
    check("saved_page_visible", bool(observation.get("saved_page_visible")), True, observation.get("saved_page_visible"))
    check("saved_page_markers", bool(observation.get("saved_header_present") and observation.get("saved_nav_tab_present")), True, {
        "saved_header_present": observation.get("saved_header_present"),
        "saved_nav_tab_present": observation.get("saved_nav_tab_present"),
    })
    check("row_count", len(rows) == expected_count, expected_count, len(rows))
    check("target_row_index_present", target_row is not None, target_index, target_row.get("row_index") if target_row else None)
    if target_row is not None:
        check("target_row_old_title", target_row.get("title") == old_title, old_title, target_row.get("title"))
        check(
            "target_row_container_geometry",
            oracle.bounds_close(target_row.get("container_bounds"), anchor_container, tolerance),
            list(anchor_container),
            target_row.get("container_bounds"),
        )
        check(
            "target_row_old_title_bounds",
            oracle.bounds_close(target_row.get("title_bounds"), anchor_old_title, tolerance),
            list(anchor_old_title),
            target_row.get("title_bounds"),
        )
        check(
            "long_press_point_in_target_row",
            oracle.point_in_bounds(long_press_point, target_row.get("container_bounds")),
            list(long_press_point),
            target_row.get("container_bounds"),
        )
    else:
        for name, expected in (
            ("target_row_old_title", old_title),
            ("target_row_container_geometry", list(anchor_container)),
            ("target_row_old_title_bounds", list(anchor_old_title)),
            ("long_press_point_in_target_row", list(long_press_point)),
        ):
            check(name, False, expected, None)
    context_checks = []
    for item in contract.get("context_rows") or []:
        position = item["relative_position"]
        if "offset" in item:
            relative_index = int(item["offset"])
        else:
            relative_index = -1 if position == "before" else 1
        probe_index = target_index + relative_index
        probe_row = rows[probe_index] if 0 <= probe_index < len(rows) else None
        probe_title = probe_row.get("title") if probe_row else None
        ok = probe_title == item["title"]
        context_checks.append({
            "relative_position": position,
            "probe_row_index": probe_index,
            "expected_title": item["title"],
            "observed_title": probe_title,
            "ok": ok,
        })
        check_name = "context_%s" % position if "offset" not in item else "context_%s_%s" % (position, item["offset"])
        check(check_name, ok, item["title"], probe_title)
    check("expected_new_name_absent_in_reset", expected_new not in titles, expected_new, expected_new in titles)
    check("prefix_absent_in_reset", len(prefix_candidates) == 0, [], prefix_candidates)

    failed = [item["check"] for item in checks if not item["ok"]]
    report = {
        "schema": REPORT_SCHEMA,
        "task": resolved_task,
        "validated_at": _now_iso(),
        "contract": oracle.contract_identity(contract),
        "reset_xml": {
            "evidence_path": evidence_path,
            "sha256": observation.get("xml_sha256"),
            "bytes": observation.get("xml_bytes"),
        },
        "valid": len(failed) == 0,
        "failure_codes": failed,
        "binding_profile": contract.get("binding_profile"),
        "target_row_index": target_index,
        "old_target_title": old_title,
        "expected_new_name": expected_new,
        "long_press_point": list(long_press_point),
        "observed_rows": rows,
        "observed_titles": titles,
        "target_row": target_row,
        "context_checks": context_checks,
        "checks": checks,
        "note": (
            "Fail-closed precondition validation. If any check fails, the formal replay entry must not execute "
            "Replayer/target-action click; the run is reported as PRECONDITION_MISSING/execution-blocked rather than attempting a blind click."
        ),
    }
    return report


def validate_clean_reset_contract_file(
    contract_path: Path,
    reset_xml_path: Path,
    *,
    run_dir: Optional[Path] = None,
    evidence_path: Optional[str] = None,
    task: Optional[str] = None,
) -> Dict[str, Any]:
    contract = load_clean_reset_contract(contract_path)
    return validate_clean_reset_binding(
        contract,
        reset_xml_path,
        run_dir=run_dir,
        evidence_path=evidence_path,
        task=task,
    )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Validate the clean-reset contract against reset-after XML")
    parser.add_argument("--contract", required=True)
    parser.add_argument("--reset-xml", required=True)
    parser.add_argument("--run-dir", default=None)
    parser.add_argument("--evidence-path", default=None)
    parser.add_argument("--out", default=None)
    parser.add_argument("--task", default=None, help="optional task label recorded in the validation report (default: neutral LLM-TR)")
    args = parser.parse_args()
    result = validate_clean_reset_contract_file(
        Path(args.contract),
        Path(args.reset_xml),
        run_dir=Path(args.run_dir).resolve() if args.run_dir else None,
        evidence_path=args.evidence_path,
        task=args.task,
    )
    text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        with Path(args.out).open("w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
    else:
        print(text)
    raise SystemExit(0 if result["valid"] else 1)
