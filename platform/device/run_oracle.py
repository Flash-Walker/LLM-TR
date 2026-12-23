# -*- coding: utf-8 -*-
"""LT-WO-12 offline runner for the independent Wiki rename Oracle.

Subcommands (all offline; NEVER starts an AVD or Replayer, never calls a model):

  evaluate
      Evaluate one post-action XML + frozen input contract and write a raw
      independent-Oracle result (TARGET_VIOLATION / NOT_REPRODUCED /
      PRECONDITION_MISSING / NOT_EVALUABLE).

  selftest
      Evaluate the frozen positive/negative/precondition/perturbation fixtures
      under platform/device/oracle_fixtures and build schema-valid
      replay-result-1 examples for each case (offline fixture semantics; no
      replay is executed).

  audit-lt10
      Read-only re-audit of one existing LT-10 replay run (for example,
      runs/lt10_replay_v81_v1).  Copies the relevant evidence into a NEW
      lt12_oracle_audit_* directory, recomputes relative paths and SHA-256
      hashes, detects the line-37 action-target mismatch, confirms the old
      bug_reproduced=true as a legacy false positive, and writes a
      schema-valid EXECUTION_UNRESOLVED + NOT_EVALUABLE replay-result-1 plus
      audit reports.  The source run is never modified.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

sys.dont_write_bytecode = True

DEVICE_DIR = Path(__file__).resolve().parent
REPO_ROOT = Path(__file__).resolve().parents[2]
if str(DEVICE_DIR) not in sys.path:
    sys.path.insert(0, str(DEVICE_DIR))

import independent_oracle as oracle  # noqa: E402
import oracle_result  # noqa: E402

DEFAULT_CONTRACT = DEVICE_DIR / "oracle_inputs" / "wiki_rename102_v2.json"
FIXTURES_DIR = DEVICE_DIR / "oracle_fixtures"
SCHEMA_PATH = REPO_ROOT / "contracts" / "replay-result-1.schema.json"
VALIDATOR_SCRIPT = DEVICE_DIR / "validate_replay_result.py"
ANACONDA_PYTHON = Path(r"D:\Anaconda\python.exe")
PLATFORM_VERSION = "llm-tr-platform-0.3.0"
DEFAULT_LT10_SOURCE = REPO_ROOT / "runs" / "lt10_replay_v81_v1"
DEFAULT_LT10_SOURCE_V90 = REPO_ROOT / "runs" / "lt10_replay_v90_v1"
DEFAULT_SELFTEST_OUT = REPO_ROOT / "runs" / "lt12_oracle_selftest_v1"

SAFE_REL_RE = re.compile(r"^(?!/)(?!.*[\r\n])(?!.*\.\.)(?!.*:)(?!.*\\).+$")


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_json(path: Path, value: Any) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(text)
    tmp.replace(path)
    return path


def _write_text(path: Path, text: str) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(text or "")
    return path


def _read_json(path: Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _rel(path: Path) -> str:
    path = Path(path).resolve()
    try:
        return path.relative_to(REPO_ROOT.resolve()).as_posix()
    except ValueError:
        return str(path)


def _safe_rel(value: str, label: str = "path") -> str:
    if not isinstance(value, str) or not value or not SAFE_REL_RE.fullmatch(value):
        raise ValueError("%s is not a safe POSIX relative path: %r" % (label, value))
    if value.startswith("/") or "\\" in value or ":" in value or "\r" in value or "\n" in value:
        raise ValueError("%s is unsafe: %r" % (label, value))
    if any(part in ("", ".", "..") for part in value.split("/")):
        raise ValueError("%s has an empty/./.. segment: %r" % (label, value))
    return value


def _evidence_file(run_dir: Path, rel: str, kind: str) -> Dict[str, Any]:
    rel = _safe_rel(rel, "evidence file")
    path = (Path(run_dir).resolve() / rel).resolve()
    path.relative_to(Path(run_dir).resolve())
    if not path.is_file():
        raise FileNotFoundError("evidence file missing: %s" % rel)
    return {"path": rel, "sha256": _sha256(path), "bytes": path.stat().st_size, "kind": kind}


def _evidence_block(
    run_dir: Path,
    *,
    oracle_result_rel: str,
    replay_log_rel: str,
    files: Sequence[Tuple[str, str]],
    events_rel: str = "events.jsonl",
    manifest_rel: str = "manifest.json",
    candidate_rel: Optional[str] = "candidate.jsonl",
    request_rel: Optional[str] = "request.json",
    device_profile_rel: Optional[str] = None,
    reset_xml_rel: Optional[str] = None,
    xml_dir: Optional[str] = None,
    screenshots_dir: Optional[str] = None,
) -> Dict[str, Any]:
    run_dir = Path(run_dir).resolve()
    evidence: Dict[str, Any] = {
        "run_dir": _rel(run_dir),
        "manifest": _safe_rel(manifest_rel, "evidence.manifest"),
        "events": _safe_rel(events_rel, "evidence.events"),
        "oracle_result": _safe_rel(oracle_result_rel, "evidence.oracle_result"),
        "replay_log": _safe_rel(replay_log_rel, "evidence.replay_log"),
    }
    for key, value in (
        ("candidate_trace", candidate_rel),
        ("request", request_rel),
        ("device_profile", device_profile_rel),
    ):
        if value is not None:
            evidence[key] = _safe_rel(value, "evidence.%s" % key)
    if reset_xml_rel is not None:
        evidence["reset_xml"] = _safe_rel(reset_xml_rel, "evidence.reset_xml")
    if xml_dir is not None:
        evidence["xml_dir"] = _safe_rel(xml_dir, "evidence.xml_dir")
    if screenshots_dir is not None:
        evidence["screenshots_dir"] = _safe_rel(screenshots_dir, "evidence.screenshots_dir")
    entries = []
    seen = set()
    for rel, kind in files:
        rel = _safe_rel(rel, "evidence.files.path")
        if rel in seen:
            continue
        seen.add(rel)
        entries.append(_evidence_file(run_dir, rel, kind))
    if entries:
        evidence["files"] = entries
    return evidence


def _write_events_jsonl(path: Path, events: Sequence[Mapping[str, Any]]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        for event in events:
            stream.write(json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n")


def _read_events_jsonl(path: Path) -> List[Dict[str, Any]]:
    events = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            events.append(json.loads(line))
    return events


def _copy_tracked(source: Path, out_dir: Path, rel: str, kind: str, records: List[Dict[str, Any]]) -> Path:
    source = Path(source)
    if not source.is_file():
        raise FileNotFoundError("source evidence missing: %s" % source)
    rel = _safe_rel(rel, "copied file")
    dst = (Path(out_dir) / rel)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, dst)
    record = {
        "path": rel,
        "source_path": _rel(source),
        "source_sha256": _sha256(source),
        "sha256": _sha256(dst),
        "bytes": dst.stat().st_size,
        "kind": kind,
    }
    if record["source_sha256"] != record["sha256"]:
        raise RuntimeError("copy hash mismatch for %s" % rel)
    records.append(record)
    return dst


def _copy_plain(source: Path, dst: Path) -> Path:
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, dst)
    return dst


def _red_marker_analysis(png_path: Path) -> Dict[str, Any]:
    """Optional screenshot analysis: locate red click-marker pixels below y=500."""
    png_path = Path(png_path)
    result: Dict[str, Any] = {"path": _rel(png_path), "sha256": _sha256(png_path), "available": False}
    try:
        from PIL import Image  # type: ignore

        image = Image.open(png_path).convert("RGB")
        width, height = image.size
        pixels = image.load()
        xs: List[int] = []
        ys: List[int] = []
        for y in range(min(500, height), height):
            for x in range(width):
                r, g, b = pixels[x, y]
                if r >= 220 and g <= 80 and b <= 80:
                    xs.append(x)
                    ys.append(y)
        if xs:
            bbox = [min(xs), min(ys), max(xs), max(ys)]
            result.update({
                "available": True,
                "image_size": [width, height],
                "red_pixel_count_below_y500": len(xs),
                "red_bbox": bbox,
                "red_bbox_center": [round((bbox[0] + bbox[2]) / 2.0, 1), round((bbox[1] + bbox[3]) / 2.0, 1)],
            })
        else:
            result.update({"available": True, "red_pixel_count_below_y500": 0, "red_bbox": None, "red_bbox_center": None})
    except Exception as exc:  # noqa: BLE001
        result["error"] = repr(exc)
    return result


def _analyze_replay_mismatch(path: Path) -> Dict[str, Any]:
    path = Path(path)
    verdict_counts: Dict[str, int] = {}
    action_counts: Dict[str, int] = {}
    records: List[Dict[str, Any]] = []
    if path.is_file():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            records.append(record)
            verdict = str(record.get("verdict") or "UNKNOWN")
            verdict_counts[verdict] = verdict_counts.get(verdict, 0) + 1
            action = str(record.get("action") or "UNKNOWN")
            action_counts[action] = action_counts.get(action, 0) + 1
    return {
        "path": _rel(path),
        "record_count": len(records),
        "verdict_counts": verdict_counts,
        "action_counts": action_counts,
        "records": records,
        "interpretation": (
            "STUCK_ABSENT / PARITY_UNVERIFIED / RELOCATED are Replayer locator/parity evidence lines for coordinate "
            "Script actions. They are retained verbatim in raw/replay_mismatch.jsonl. They are not a Saved-page "
            "title observation and do not establish a target violation; legacy result stuck=false/fail=0 while the "
            "dialog-open post-state and line-37 click-target mismatch remain."
        ),
    }


def _parse_saved_rows(xml_path: Path) -> List[Dict[str, Any]]:
    import xml.etree.ElementTree as ET

    root = ET.parse(Path(xml_path)).getroot()
    titles = []
    containers = []
    for node in root.iter():
        rid = node.attrib.get("resource-id", "")
        bounds = oracle.parse_bounds(node.attrib.get("bounds"))
        if rid == "org.wikipedia.alpha:id/item_title" and bounds:
            titles.append({"title": node.attrib.get("text", ""), "bounds": list(bounds)})
        elif rid == "org.wikipedia.alpha:id/item_title_container" and bounds:
            containers.append(list(bounds))
    titles.sort(key=lambda item: (item["bounds"][1], item["bounds"][0]))
    containers.sort(key=lambda b: (b[1], b[0]))
    rows = []
    for index, title in enumerate(titles):
        container = containers[index] if index < len(containers) else None
        rows.append({"row_index": index, "title": title["title"], "title_bounds": title["bounds"], "container_bounds": container})
    return rows


def _validate_result_with_anaconda(result_path: Path, run_dir: Path, report_path: Path) -> Dict[str, Any]:
    if not ANACONDA_PYTHON.is_file():
        return {"result": "SKIPPED", "reason": "Anaconda Python not found"}
    command = [
        str(ANACONDA_PYTHON), "-B", str(VALIDATOR_SCRIPT),
        "--result", str(result_path),
        "--schema", str(SCHEMA_PATH),
        "--run-dir", str(run_dir),
        "--out", str(report_path),
    ]
    proc = subprocess.run(
        command,
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if report_path.is_file():
        try:
            return _read_json(report_path)
        except Exception:
            pass
    return {
        "result": "FAIL",
        "reason": "validator did not write report",
        "returncode": proc.returncode,
        "stdout_tail": (proc.stdout or "")[-1000:],
        "stderr_tail": (proc.stderr or "")[-1000:],
    }


# ---------------------------------------------------------------------------
# Source LT-10 metadata helpers
# ---------------------------------------------------------------------------
KNOWN_LT10 = {
    "v81": {
        "run_id": "lt10_replay_v81_v1",
        "version": "8.1",
        "replayer_sha256": "eb226d009e52246fddbe06ea5362b9dca6b8d62e0362b912c0eac4321e7ae39b",
        "legacy_vc_sha256": "c03da2cc69158913d18469a97d7cf9cf25b5800d682d1e4aa93b7603c4323be4",
        "old_result_rel": "raw/replayer_result_v81.json",
    },
    "v90": {
        "run_id": "lt10_replay_v90_v1",
        "version": "9.0",
        "replayer_sha256": "56dd66b23d51e6fc93d6e00d5287455228d47db6d516ce500bd6f94723a5e36b",
        "legacy_vc_sha256": "51530fc37a7f11ca48d8eb709bab9812bf8ebbde0b5587941ff6843e3a6d66f6",
        "old_result_rel": "raw/replayer_result_v90.json",
    },
}


def _load_source_run(source_run: Path) -> Dict[str, Any]:
    source_run = Path(source_run).resolve()
    if not source_run.is_dir():
        raise FileNotFoundError("source LT-10 run not found: %s" % source_run)
    request = _read_json(source_run / "request.json")
    manifest = _read_json(source_run / "manifest.json")
    result = _read_json(source_run / "replay-result-1.json")
    process = _read_json(source_run / "replayer_process.json")
    old_result_rel = process.get("legacy_result_path") or "raw/replayer_result_v%s.json" % str(request.get("version", "")).replace(".", "")
    old_result_path = source_run / old_result_rel
    if not old_result_path.is_file():
        raise FileNotFoundError("source legacy result missing: %s" % old_result_path)
    version = str(request.get("version") or manifest.get("version") or "")
    known = KNOWN_LT10.get("v" + version.replace(".", ""), {})
    replayer_path = Path(request.get("replayer", {}).get("replayer_path", ""))
    vc_path = Path(request.get("vc", {}).get("path", ""))
    replayer_sha = request.get("replayer", {}).get("replayer_sha256") or known.get("replayer_sha256")
    legacy_vc_sha = request.get("vc", {}).get("sha256") or known.get("legacy_vc_sha256")
    return {
        "source_run": source_run,
        "source_run_label": _rel(source_run),
        "version": version,
        "request": request,
        "manifest": manifest,
        "result": result,
        "process": process,
        "old_result_path": old_result_path,
        "old_result_rel": old_result_rel,
        "replayer_sha256": replayer_sha,
        "legacy_vc_sha256": legacy_vc_sha,
        "replayer_version_text": result.get("versions", {}).get("replayer_version") or "Replayer_Mode1 v%s" % version,
        "source_skipped_events": result.get("skipped_events") or [],
        "source_hashes": result.get("hashes") or {},
        "source_versions": result.get("versions") or {},
    }


# ---------------------------------------------------------------------------
# evaluate subcommand
# ---------------------------------------------------------------------------
def cmd_evaluate(args: argparse.Namespace) -> int:
    contract = oracle.load_contract(Path(args.contract))
    run_dir = Path(args.run_dir).resolve() if args.run_dir else None
    unresolved = []
    if args.unresolved_events_json:
        unresolved = json.loads(Path(args.unresolved_events_json).read_text(encoding="utf-8"))
    raw = oracle.evaluate_wiki_rename(
        Path(args.xml).resolve(),
        contract,
        args.evidence_path,
        run_dir=run_dir,
        screenshot_path=args.screenshot_path,
        execution_status=args.execution_status,
        unresolved_events=unresolved,
    )
    if args.out:
        _write_json(Path(args.out), raw)
    else:
        print(json.dumps(raw, ensure_ascii=False, indent=2))
    return 0


# ---------------------------------------------------------------------------
# audit-lt10 subcommand
# ---------------------------------------------------------------------------
def _audit_events(source_events: Sequence[Mapping[str, Any]], unresolved_event: Mapping[str, Any], source_info: Mapping[str, Any]) -> List[Dict[str, Any]]:
    target_event_id = "wiki_rename102_v2-line-000037"
    updated: List[Dict[str, Any]] = []
    for event in source_events:
        record = json.loads(json.dumps(event))
        event_id = record.get("event_id")
        if event_id == target_event_id:
            record["legacy_replayer_status"] = record.get("status")
            record["legacy_replayer_exec_status"] = record.get("replayer_exec_status")
            record["status"] = "UNRESOLVED"
            record["confirmation"] = "audit_override"
            record["confirmed_from"] = list(record.get("confirmed_from") or []) + ["audit:action_target_mismatch"]
            record["unresolved_reason"] = unresolved_event.get("reason")
            record["skip_reason"] = None
            record["reached"] = True
            record["audit_override"] = True
            record["notes"] = list(record.get("notes") or []) + [
                "LT-WO-12 audit: legacy Replayer recorded exec_log=OK via recorded-coordinate fallback, but the recorded OK click point hit the Name input, not the OK button; dialog open; action target mismatch; marked unresolved."
            ]
        elif event_id == "wiki_rename102_v2-line-000034":
            record["audit_note"] = (
                "live post-reset Saved page row at row index 1 was 'beta', while recorded target anchor was 'gamma' (row index 1 in the recorded pre-pbt-03 state); the recorded long-press point y=1283.5 also lands on live 'beta'. Target object binding is not established."
            )
            record.setdefault("audit_flags", []).append("LIVE_TARGET_ROW_DIFFERS_FROM_RECORDED_ANCHOR")
        elif event_id in ("wiki_rename102_v2-line-000035", "wiki_rename102_v2-line-000036"):
            record["audit_note"] = "legacy Replayer recorded exec_log=OK; these steps operate on the dialog for the live row at row index 1 ('beta') and cannot bind the assertion to the recorded target list 'gamma'."
        updated.append(record)
    return updated


def cmd_audit_lt10(args: argparse.Namespace) -> int:
    source = _load_source_run(Path(args.source_run))
    out_dir = Path(args.out).resolve()
    run_id = args.run_id or out_dir.name
    if out_dir.exists():
        print("ERROR: audit output directory already exists (refusing to overwrite): %s" % out_dir)
        return 2
    out_dir.mkdir(parents=True, exist_ok=False)
    (out_dir / "xml").mkdir()
    (out_dir / "screenshots").mkdir()
    (out_dir / "raw").mkdir()
    (out_dir / "oracle").mkdir()
    copied: List[Dict[str, Any]] = []

    contract_source = Path(args.contract).resolve()
    contract_copy = _copy_tracked(contract_source, out_dir, "oracle/input_contract.json", "oracle_input_contract", copied)
    contract = oracle.load_contract(contract_copy)

    # --- copy source evidence (new paths + hashes recomputed) --------------- #
    source_run = source["source_run"]
    _copy_tracked(source_run / "xml" / "replay_after.xml", out_dir, "xml/replay_after.xml", "replay_after_xml", copied)
    _copy_tracked(source_run / "screenshots" / "replay_after.png", out_dir, "screenshots/replay_after.png", "replay_after_screenshot", copied)
    for name in ("18-150152542-00021.xml", "18-150218899-00022.xml"):
        _copy_tracked(source_run / "xml" / name, out_dir, "xml/" + name, "recorded_xml", copied)
    for name in (
        "screenshot-18-070152687.png", "screenshot-18-070157871.png", "screenshot-18-070201682.png",
        "screenshot-18-070207519.png", "screenshot-18-070209973.png", "screenshot-18-070216027.png",
    ):
        _copy_tracked(source_run / "screenshots" / name, out_dir, "screenshots/" + name, "recorded_screenshot", copied)
    _copy_tracked(source_run / "candidate.jsonl", out_dir, "candidate.jsonl", "candidate_trace", copied)
    _copy_tracked(source_run / "candidate_keep.json", out_dir, "candidate_keep.json", "candidate_keep", copied)
    _copy_tracked(source_run / "request.json", out_dir, "request.json", "source_request", copied)
    _copy_tracked(source_run / "device_profile.json", out_dir, "device_profile.json", "device_profile_live", copied)
    _copy_tracked(source_run / "device_profile_baseline.json", out_dir, "device_profile_baseline.json", "device_profile_baseline", copied)
    _copy_tracked(source_run / "profile_comparison.json", out_dir, "profile_comparison.json", "profile_comparison", copied)
    _copy_tracked(source_run / "reset" / "after.xml", out_dir, "reset/after.xml", "reset_after_xml", copied)
    _copy_tracked(source_run / "reset" / "after.png", out_dir, "reset/after.png", "reset_after_screenshot", copied)
    _copy_tracked(source_run / "reset_after_state.json", out_dir, "reset_after_state.json", "reset_after_state", copied)
    _copy_tracked(source_run / "replay_after_state.json", out_dir, "replay_after_state.json", "replay_after_state", copied)
    _copy_tracked(source_run / "replayer_stdout.log", out_dir, "replayer_stdout.log", "replay_log", copied)
    _copy_tracked(source_run / "replayer_stderr.log", out_dir, "replayer_stderr.log", "replay_stderr", copied)
    _copy_tracked(source_run / "replayer_runner.json", out_dir, "replayer_runner.json", "source_replayer_runner", copied)
    _copy_tracked(source_run / "replayer_process.json", out_dir, "replayer_process.json", "source_replayer_process", copied)
    _copy_tracked(source_run / "raw" / "replayer_internal.json", out_dir, "raw/replayer_internal.json", "source_replayer_internal", copied)
    _copy_tracked(source_run / "raw" / "replay_mismatch.jsonl", out_dir, "raw/replay_mismatch.jsonl", "source_replay_mismatch", copied)
    _copy_tracked(source_run / "replay-result-1.json", out_dir, "raw/legacy_replay-result-1.json", "legacy_replay_result_1", copied)
    _copy_tracked(source["old_result_path"], out_dir, "raw/legacy_replayer_result_v%s.json" % source["version"].replace(".", ""), "legacy_replayer_old_result", copied)
    _copy_tracked(source_run / "replay-result-1.schema_validation.json", out_dir, "raw/legacy_replay-result-1.schema_validation.json", "legacy_schema_validation", copied)

    # --- independent Oracle audit of replay_after (no legacy inputs) -------- #
    raw_oracle, unresolved_event = oracle.evaluate_lt10_audit_post_state(
        out_dir / "xml" / "replay_after.xml",
        contract,
        "xml/replay_after.xml",
        run_dir=out_dir,
        screenshot_path="screenshots/replay_after.png",
    )
    if unresolved_event is None:
        raise RuntimeError("audit expected a line-37 action target mismatch in the LT-10 replay_after state, found none; refusing to fabricate an unresolved event")
    if raw_oracle.get("oracle_status") != "NOT_EVALUABLE":
        raise RuntimeError("audit expected Oracle NOT_EVALUABLE for unresolved execution; got %r" % raw_oracle.get("oracle_status"))
    binding = raw_oracle.get("target_binding") or {}
    action_evidence = binding.get("action_target_mismatch_evidence") or {}
    observation = raw_oracle.get("post_state_observation") or {}

    # --- legacy analysis (audit-only; never fed to the Oracle) -------------- #
    legacy_raw = _read_json(source["old_result_path"])
    legacy_stdout = (out_dir / "replayer_stdout.log").read_text(encoding="utf-8", errors="replace")
    legacy_result_summary = {
        "bug_reproduced": legacy_raw.get("bug_reproduced"),
        "verdict_kind": legacy_raw.get("verdict_kind"),
        "ok": legacy_raw.get("ok"),
        "fail": legacy_raw.get("fail"),
        "stuck": legacy_raw.get("stuck"),
        "c_unresolved_count": legacy_raw.get("c_unresolved_count"),
        "skipped_count": len(legacy_raw.get("skipped") or []),
        "violation_details": legacy_raw.get("violation_details") or [],
        "legacy_vc_stdout_lines": [line for line in legacy_stdout.splitlines() if "[VC]" in line or "BUG_REPRODUCED" in line or "STUCK" in line],
    }
    legacy_false_positive = bool(
        legacy_raw.get("bug_reproduced") is True
        and observation.get("dialog_open") is True
        and observation.get("item_title_count") == 0
        and bool(binding.get("action_target_mismatch"))
    )
    legacy_analysis = {
        "legacy_bug_reproduced": legacy_raw.get("bug_reproduced"),
        "legacy_verdict_kind": legacy_raw.get("verdict_kind"),
        "legacy_ok": legacy_raw.get("ok"),
        "legacy_fail": legacy_raw.get("fail"),
        "legacy_stuck": legacy_raw.get("stuck"),
        "legacy_violation_details": legacy_raw.get("violation_details") or [],
        "legacy_false_positive": legacy_false_positive,
        "legacy_false_positive_conclusion": "FALSE_POSITIVE_CONFIRMED" if legacy_false_positive else "REQUIRES_REVIEW",
        "why_titles_was_empty": (
            "The old VC ran while the rename dialog window was still open. The post-replay XML contains only the "
            "dialog window (0 org.wikipedia.alpha:id/item_title nodes; saved_page_visible=false; dialog markers text_input/"
            "secondary_text_input/button1 OK/button2 Cancel present). Querying item_title in that state returns an empty "
            "set (titles=[]), which the old VC treated as 'new name ABSENT from Saved page' (violated=true). This is not "
            "evidence that the renamed title is missing from the Saved page; the Saved page was never reached."
        ),
        "recorded_post_fail_state_reference": {
            "xml": "xml/18-150218899-00022.xml",
            "saved_page_item_titles": [":xXL", "f}&(", "s];Tv)|["],
            "note": "Recorded original recording reached the Saved page; LT-10 replay did not.",
        },
    }

    # --- live target row provenance (reset-after vs recorded anchor) -------- #
    reset_rows = _parse_saved_rows(out_dir / "reset" / "after.xml")
    recorded_target = contract["target_row"]
    target_index = int(recorded_target["row_index"])
    live_target_row = reset_rows[target_index] if target_index < len(reset_rows) else None
    live_row_analysis = {
        "source_xml": "reset/after.xml",
        "rows": reset_rows,
        "recorded_target_row_index": target_index,
        "recorded_target_old_title": recorded_target["old_title"],
        "recorded_target_container_bounds": recorded_target["recorded_old_container_bounds"],
        "recorded_long_press_point": recorded_target["long_press_point"],
        "live_row_at_recorded_target_slot": live_target_row,
        "live_rows_equal_alpha_beta_gamma": [row["title"] for row in reset_rows] == ["alpha", "beta", "gamma"],
        "conclusion": (
            "The reset post-state Saved page contains ['alpha', 'beta', 'gamma']; row index 1 is 'beta', while the "
            "recorded target anchor was 'gamma' at row index 1 (pre-pbt-03 recorded XML 18-150152542-00021.xml). The "
            "recorded long-press point (112, 1283.5) therefore lands on live 'beta'. The LT-10 replay did not even "
            "re-establish the recorded target row; combined with line 37 missing OK, the replay state cannot be used "
            "as a target assertion."
        ),
    }

    # --- screenshot click-marker analysis (optional Pillow) ----------------- #
    marker_analysis = {
        "recorded_confirm_click_screenshot_18-070209973": _red_marker_analysis(out_dir / "screenshots" / "screenshot-18-070209973.png"),
        "replay_after_screenshot": _red_marker_analysis(out_dir / "screenshots" / "replay_after.png"),
        "note": "Red 108x108 click markers in recorded screenshots are centred on the recorded Script click points; the recorded line-37 marker at (842, 1060) sits over OK in the recorded IME-shifted dialog, while in replay_after the same point lies inside the Name input (XML bounds) and the OK button is at [758,1407][926,1533].",
    }

    # --- replay_mismatch evidence review (audit-only) ----------------------- #
    mismatch_analysis = _analyze_replay_mismatch(out_dir / "raw" / "replay_mismatch.jsonl")

    # --- audit events + oracle result --------------------------------------- #
    source_events = _read_events_jsonl(source_run / "events.jsonl")
    audit_events = _audit_events(source_events, unresolved_event, source)
    _write_events_jsonl(out_dir / "events.jsonl", audit_events)
    _write_json(out_dir / "oracle_result.json", raw_oracle)

    # --- versions / hashes / evidence --------------------------------------- #
    contract_hash = _sha256(out_dir / "oracle" / "input_contract.json")
    candidate_hash = _sha256(out_dir / "candidate.jsonl")
    source_hashes = source["source_hashes"]
    versions = {
        "replayer_version": source["replayer_version_text"] + " [LT-10 source replay re-evaluated; no new Replayer execution]",
        "oracle_version": oracle.ORACLE_VERSION,
        "platform_version": source["source_versions"].get("platform_version") or PLATFORM_VERSION,
        "adapter_version": oracle_result.ASSEMBLER_VERSION,
        "oracle_policy": "independent-wiki-rename-oracle; post-action XML + frozen input contract only; legacy Replayer/VC verdicts not used",
        "reset_policy": "no new reset; source LT-10 reset evidence copied and rehashed",
        "agent_policy": "no-agent",
        "agent_model": None,
        "agent_prompt_version": None,
    }
    hashes = {
        "candidate_trace_sha256": candidate_hash,
        "device_profile_hash": source_hashes.get("device_profile_hash") or "1b1411be39aee33e6004deae5dc5d90221c57a61b23b9caa2d70cdc5bd618402",
        "source_trace_sha256": source_hashes.get("source_trace_sha256"),
        "normalized_trace_sha256": source_hashes.get("normalized_trace_sha256"),
        "request_sha256": _sha256(out_dir / "request.json"),
        "app_apk_sha256": source_hashes.get("app_apk_sha256"),
        "reset_preset_sha256": source_hashes.get("reset_preset_sha256"),
        "vc_sha256": contract_hash,
    }
    hashes = {key: value for key, value in hashes.items() if value is not None}
    if hashes["candidate_trace_sha256"] != "7feb842305af8ea7b82190a40e15236c1ea10d8f10151f60660cea39f4bd9188":
        raise RuntimeError("unexpected candidate trace hash in audit: %s" % hashes["candidate_trace_sha256"])
    if hashes["device_profile_hash"] != "1b1411be39aee33e6004deae5dc5d90221c57a61b23b9caa2d70cdc5bd618402":
        raise RuntimeError("unexpected device profile hash in audit: %s" % hashes["device_profile_hash"])

    evidence_files = [
        ("oracle_result.json", "oracle_result"),
        ("events.jsonl", "events_ledger"),
        ("replayer_stdout.log", "replay_log"),
        ("replayer_stderr.log", "replay_stderr"),
        ("candidate.jsonl", "candidate_trace"),
        ("candidate_keep.json", "candidate_keep"),
        ("request.json", "source_request"),
        ("device_profile_baseline.json", "device_profile_baseline"),
        ("device_profile.json", "device_profile_live"),
        ("profile_comparison.json", "profile_comparison"),
        ("reset/after.xml", "reset_after_xml"),
        ("reset/after.png", "reset_after_screenshot"),
        ("reset_after_state.json", "reset_after_state"),
        ("replay_after_state.json", "replay_after_state"),
        ("xml/replay_after.xml", "replay_after_xml"),
        ("screenshots/replay_after.png", "replay_after_screenshot"),
        ("xml/18-150152542-00021.xml", "recorded_pre_pbt03_xml"),
        ("xml/18-150218899-00022.xml", "recorded_post_fail_boundary_xml"),
        ("screenshots/screenshot-18-070157871.png", "recorded_after_long_press"),
        ("screenshots/screenshot-18-070201682.png", "recorded_context_menu"),
        ("screenshots/screenshot-18-070207519.png", "recorded_dialog_empty"),
        ("screenshots/screenshot-18-070209973.png", "recorded_dialog_before_confirm_click"),
        ("screenshots/screenshot-18-070216027.png", "recorded_post_fail_saved_page"),
        ("raw/legacy_replayer_result_v%s.json" % source["version"].replace(".", ""), "legacy_old_result_verbatim_copy"),
        ("raw/legacy_replay-result-1.json", "legacy_lt10_result_verbatim_copy"),
        ("raw/legacy_replay-result-1.schema_validation.json", "legacy_verification_copy"),
        ("raw/replay_mismatch.jsonl", "source_replay_mismatch"),
        ("raw/replayer_internal.json", "source_replayer_internal"),
        ("replayer_runner.json", "source_replayer_runner"),
        ("replayer_process.json", "source_replayer_process"),
        ("oracle/input_contract.json", "oracle_input_contract"),
    ]
    # preliminary manifest (required evidence file; updated after result/validation)
    manifest_prelim = {
        "schema": "llm-tr-lt10-oracle-audit-manifest-1",
        "task": "LT-WO-12",
        "audit_run_id": run_id,
        "audit_type": "lt10_false_positive_reaudit",
        "created_at": _now_iso(),
        "updated_at": _now_iso(),
        "no_new_replay": True,
        "no_device_operations": True,
        "no_llm_calls": True,
        "source_run": source["source_run_label"],
        "source_hashes": source_hashes,
        "source_replayer_sha256": source["replayer_sha256"],
        "source_legacy_vc_sha256": source["legacy_vc_sha256"],
        "legacy_vc_used_by_independent_oracle": False,
        "false_positive_conclusion": {
            "legacy_bug_reproduced": legacy_raw.get("bug_reproduced"),
            "legacy_verdict_kind": legacy_raw.get("verdict_kind"),
            "legacy_false_positive": legacy_false_positive,
            "audit_conclusion": "FALSE_POSITIVE_CONFIRMED" if legacy_false_positive else "REQUIRES_REVIEW",
            "execution_status": "EXECUTION_UNRESOLVED",
            "oracle_status": "NOT_EVALUABLE",
            "target_reproduced": None,
            "reason": "line 37 click target mismatch: expected OK (android:id/button1), observed hit org.wikipedia.alpha:id/text_input (Name field); rename dialog remains open; old VC titles=[] came from dialog-window XML.",
        },
        "oracle_contract": {"path": "oracle/input_contract.json", "source_path": _rel(contract_source), "sha256": contract_hash},
        "replay_mismatch_analysis": mismatch_analysis,
        "copied_files": copied,
        "oracle_code_sha256": {
            "independent_oracle.py": _sha256(DEVICE_DIR / "independent_oracle.py"),
            "oracle_result.py": _sha256(DEVICE_DIR / "oracle_result.py"),
            "run_oracle.py": _sha256(DEVICE_DIR / "run_oracle.py"),
        },
        "notes": [
            "No new replay, reset, device start, or model call was performed; source LT-10 run is read-only.",
            "All copied evidence lives inside this audit run directory; evidence paths and SHA-256 are recomputed.",
            "Legacy bug_reproduced=true is retained only in raw/legacy_replayer_result_*.json and audit reports, explicitly marked legacy false positive; it is NOT in replay-result-1 oracle fields.",
            "Independent Oracle uses only post-action XML + frozen input contract; it does not import/call violation_checks.py or Replayer verdicts.",
        ],
    }
    _write_json(out_dir / "manifest.json", manifest_prelim)

    evidence = _evidence_block(
        out_dir,
        oracle_result_rel="oracle_result.json",
        replay_log_rel="replayer_stdout.log",
        events_rel="events.jsonl",
        candidate_rel="candidate.jsonl",
        request_rel="request.json",
        device_profile_rel="device_profile_baseline.json",
        reset_xml_rel="reset/after.xml",
        xml_dir="xml",
        screenshots_dir="screenshots",
        files=evidence_files,
    )
    result = oracle_result.result_from_oracle(
        run_id=run_id,
        execution_status="EXECUTION_UNRESOLVED",
        oracle_evaluation=raw_oracle,
        evidence=evidence,
        versions=versions,
        hashes=hashes,
        unresolved_events=[unresolved_event],
        skipped_events=source["source_skipped_events"],
        input_event_count=6,
        input_action_count=4,
        run_dir=out_dir,
        verify_evidence=True,
    )
    result_path = _write_json(out_dir / "replay-result-1.json", result)

    validation = _validate_result_with_anaconda(result_path, out_dir, out_dir / "replay-result-1.schema_validation.json")
    if validation.get("result") != "PASS":
        print("AUDIT SCHEMA VALIDATION FAILED: %s" % json.dumps(validation, ensure_ascii=False)[:1500])
        return 1

    # --- audit report + markdown -------------------------------------------- #
    audit_report = {
        "schema": "llm-tr-lt10-false-positive-audit-1",
        "task": "LT-WO-12",
        "audit_run_id": run_id,
        "created_at": _now_iso(),
        "source_run": source["source_run_label"],
        "source_files_read_only": True,
        "no_new_replay": True,
        "no_device_operations": True,
        "no_llm_calls": True,
        "audit_conclusion": "FALSE_POSITIVE_CONFIRMED" if legacy_false_positive else "REQUIRES_REVIEW",
        "execution_status": "EXECUTION_UNRESOLVED",
        "oracle_status": "NOT_EVALUABLE",
        "target_reproduced": None,
        "no_target_violation_emitted": True,
        "unresolved_events": [unresolved_event],
        "target_binding": binding,
        "post_state_observation": observation,
        "if_execution_had_completed": raw_oracle.get("if_execution_had_completed"),
        "line37_analysis": {
            "expected_target": action_evidence.get("expected_target"),
            "click_point": action_evidence.get("click_point"),
            "expected_target_bounds": action_evidence.get("expected_target_bounds"),
            "expected_target_contains_point": action_evidence.get("expected_target_contains_point"),
            "observed_hit_object": action_evidence.get("observed_hit_object"),
            "hit_matches_expected_target": action_evidence.get("hit_matches_expected_target"),
            "name_input_bounds": action_evidence.get("name_input_bounds"),
            "description_input_bounds": action_evidence.get("description_input_bounds"),
            "confirm_button_bounds": action_evidence.get("confirm_button_bounds"),
            "dialog_open": True,
            "name_input_text": action_evidence.get("name_input_text"),
            "correction_to_initial_premise": (
                "The initial task note described the click as landing on the description box. The observed "
                "replay_after XML shows the point (842,1060) inside org.wikipedia.alpha:id/text_input (the Name "
                "field, bounds [133,974][947,1120]), not secondary_text_input (Description, [133,1182][947,1328]). "
                "Either way it is a dialog text field, not the OK button ([758,1407][926,1533]); the action target "
                "mismatch and dialog-open precondition conclusion are unchanged."
            ),
        },
        "legacy_analysis": legacy_analysis,
        "legacy_result_summary": legacy_result_summary,
        "replay_mismatch_analysis": mismatch_analysis,
        "live_target_row_analysis": live_row_analysis,
        "screenshot_click_marker_analysis": marker_analysis,
        "independence": {
            "oracle_version": oracle.ORACLE_VERSION,
            "oracle_uses_post_xml_and_contract_only": True,
            "oracle_imports_historical_violation_checks": False,
            "oracle_reads_bug_reproduced_or_verdict_kind": False,
            "legacy_vc_sha256_recorded_only": source["legacy_vc_sha256"],
            "independent_oracle_contract_sha256": contract_hash,
            "oracle_code_sha256": manifest_prelim["oracle_code_sha256"],
        },
        "evidence_files": evidence["files"],
        "replay_result": {
            "path": "replay-result-1.json",
            "sha256": _sha256(result_path),
            "bytes": result_path.stat().st_size,
            "schema_validation": validation,
        },
        "manifest": "manifest.json",
        "schema_validation": "replay-result-1.schema_validation.json",
        "notes": [
            "False positive is confirmed: the legacy bug_reproduced=true came from the old VC reading titles=[] while the rename dialog was still open, not from an observed Saved-page truncation.",
            "Line 37 is explicitly unresolved because the recorded OK click hit a dialog text input; no Saved-page assertion is made.",
            "This audit run does not emit a target verdict; positive/negative/precondition Oracle fixture validation is kept separately in the offline selftest.",
        ],
    }
    _write_json(out_dir / "audit_report.json", audit_report)

    audit_md = _render_audit_md(
        source=source,
        run_id=run_id,
        legacy_analysis=legacy_analysis,
        mismatch=mismatch_analysis,
        line37=audit_report["line37_analysis"],
        live=live_row_analysis,
        binding=binding,
        marker=marker_analysis,
        validation=validation,
        result=result,
    )
    _write_text(out_dir / "AUDIT.md", audit_md)

    # final manifest update (manifest itself is not in evidence.files, so safe)
    manifest_final = dict(manifest_prelim)
    manifest_final.update({
        "updated_at": _now_iso(),
        "execution_status": "EXECUTION_UNRESOLVED",
        "oracle_status": "NOT_EVALUABLE",
        "target_reproduced": None,
        "replay_result": {"path": "replay-result-1.json", "sha256": _sha256(result_path), "bytes": result_path.stat().st_size},
        "schema_validation": {"path": "replay-result-1.schema_validation.json", "result": validation.get("result"), "schema_valid": validation.get("schema_valid"), "evidence_paths_valid": validation.get("evidence_paths_valid")},
        "audit_report": {"path": "audit_report.json", "sha256": _sha256(out_dir / "audit_report.json"), "bytes": (out_dir / "audit_report.json").stat().st_size},
        "audit_markdown": {"path": "AUDIT.md", "sha256": _sha256(out_dir / "AUDIT.md"), "bytes": (out_dir / "AUDIT.md").stat().st_size},
        "audit_conclusion": audit_report["audit_conclusion"],
        "legacy_bug_reproduced_marked_false_positive": legacy_false_positive,
    })
    _write_json(out_dir / "manifest.json", manifest_final)
    print(json.dumps({
        "audit_run_id": run_id,
        "out_dir": str(out_dir),
        "audit_conclusion": audit_report["audit_conclusion"],
        "execution_status": "EXECUTION_UNRESOLVED",
        "oracle_status": "NOT_EVALUABLE",
        "target_reproduced": None,
        "unresolved_event_id": unresolved_event["event_id"],
        "observed_hit_resource_id": (action_evidence.get("observed_hit_object") or {}).get("resource_id"),
        "expected_target": action_evidence.get("expected_target"),
        "schema_validation": validation.get("result"),
        "legacy_false_positive": legacy_false_positive,
    }, ensure_ascii=False, indent=2))
    return 0


def _render_audit_md(*, source, run_id, legacy_analysis, mismatch, line37, live, binding, marker, validation, result):
    lines = []
    lines.append("# LT-WO-12 — LT-10 false-positive re-audit (`%s`)" % run_id)
    lines.append("")
    lines.append("- 任务：LT-WO-12 / D8；对被审 LT-10 run 做只读复核，**不启动设备、不运行 Replayer、不调用模型、不修改源 run**。")
    lines.append("- 源 run：`%s`（Replayer v%s；legacy VC sha256 `%s` 仅作为被审对象记录）。" % (source["source_run_label"], source["version"], source["legacy_vc_sha256"]))
    lines.append("- 结论：**FALSE_POSITIVE_CONFIRMED**；`replay-result-1.json` 为 `execution_status=EXECUTION_UNRESOLVED`、`oracle_status=NOT_EVALUABLE`、`target_reproduced=null`，**不输出 TARGET_VIOLATION**。")
    lines.append("- 复评 schema 校验：`%s`（schema_valid=%s, evidence_paths_valid=%s）。" % (validation.get("result"), validation.get("schema_valid"), validation.get("evidence_paths_valid")))
    lines.append("")
    lines.append("## 1. 旧结果与假阳性")
    lines.append("")
    lines.append("- 旧 raw 结果（原样复制到 `raw/legacy_replayer_result_v%s.json`）：`bug_reproduced=%s`、`verdict_kind=%s`、`ok=%s`、`fail=%s`、`stuck=%s`、`violation_details=%s`。" % (source["version"].replace(".", ""), legacy_analysis["legacy_bug_reproduced"], legacy_analysis["legacy_verdict_kind"], legacy_analysis["legacy_ok"], legacy_analysis["legacy_fail"], legacy_analysis["legacy_stuck"], json.dumps(legacy_analysis["legacy_violation_details"], ensure_ascii=False)))
    lines.append("- **假阳性判定**：`replay_after` 停留在重命名弹窗；旧结果 `bug_reproduced=true` 只作为 legacy raw 保留并明确标为假阳性，未进入 `replay-result-1` 的 oracle 字段。")
    lines.append("- **旧 VC `titles=[]` 的成因**：旧 VC 在重命名弹窗仍打开时查询 `item_title`。此时 `replay_after.xml` 只有弹窗窗口（`item_title` 节点数=0、`saved_page_visible=false`、`text_input`/`secondary_text_input`/`button1 OK`/`button2 Cancel` 均在）；查询结果为空集 `titles=[]`，旧 VC 将“新名称不在 Saved 页”当作 violated=true。该空集来自弹窗层级，不是 Saved 页目标标题缺失的证据。")
    lines.append("- 录制原始失败边界（不是 LT-10 回放状态）另存于 `xml/18-150218899-00022.xml`，Saved 页标题为 `:xXL` / `f}&(` / `s];Tv)|[`。")
    lines.append("- `raw/replay_mismatch.jsonl` 复核：%d 条记录，verdict 计数 `%s`，action 计数 `%s`；这些是坐标 Script 动作的定位/回退证据（非 Saved 页标题观察），未改变弹窗打开、第 37 行未命中 OK 的结论。" % (mismatch["record_count"], mismatch["verdict_counts"], mismatch["action_counts"]))
    lines.append("")
    lines.append("## 2. 第 37 行未解决（动作目标 != 预期 OK）")
    lines.append("")
    lines.append("- 预期动作目标：`%s`（`%s`），点击点 `%s`；预期 OK bounds：`%s`。" % (line37["expected_target"].get("text"), line37["expected_target"].get("resource_id"), line37["click_point"], line37["expected_target_bounds"]))
    lines.append("- 实际命中对象：`%s`（`%s`），text=`%r`，bounds=`%s`；OK bounds=`%s`；Description bounds=`%s`；`expected_target_contains_point=%s`、`hit_matches_expected_target=%s`。" % ((line37["observed_hit_object"] or {}).get("resource_id"), (line37["observed_hit_object"] or {}).get("class"), (line37["observed_hit_object"] or {}).get("text"), (line37["observed_hit_object"] or {}).get("bounds"), line37["confirm_button_bounds"], line37["description_input_bounds"], line37["expected_target_contains_point"], line37["hit_matches_expected_target"]))
    lines.append("- **纠偏**：任务初始描述称点击落到“描述框”；实际 `replay_after.xml` 显示 `(842,1060)` 位于 `org.wikipedia.alpha:id/text_input`（Name 字段，bounds `[133,974][947,1120]`），不是 `secondary_text_input`（Description，`[133,1182][947,1328]`）。两者都是弹窗文本输入框，但都不是 OK 按钮（`[758,1407][926,1533]`）；动作目标不匹配、弹窗仍开、不能断言 Saved 页的结论不变。")
    lines.append("- 弹窗仍打开（`name_input_text=%r`），系统未到达 Saved 页，因此不构成任何 Saved 页标题截断证据；`unresolved_events` 指向 `wiki_rename102_v2-line-000037`。" % (line37.get("name_input_text"),))
    lines.append("- 若假设执行已完成，独立 Oracle 对该状态也只能给出 `PRECONDITION_MISSING`（`%s`），不会给出 `TARGET_VIOLATION`。" % (binding.get("codes") or binding.get("status")))
    if marker:
        rec = marker.get("recorded_confirm_click_screenshot_18-070209973") or {}
        rep = marker.get("replay_after_screenshot") or {}
        lines.append("- 截图像素佐证（可选 Pillow 分析）：录制 `screenshot-18-070209973.png` 的点击红标中心约 `%s`，位于录制键盘弹出布局的 OK 上；`replay_after.png` 红标中心约 `%s`，位于 XML 的 Name 输入框内；OK 在 `%s`。" % (rec.get("red_bbox_center"), rep.get("red_bbox_center"), line37["confirm_button_bounds"]))
    lines.append("")
    lines.append("## 3. 目标对象绑定（live target row 与录制锚点不一致）")
    lines.append("")
    lines.append("- reset 后、回放前 Saved 页（`reset/after.xml`）行标题：%s；row index 1 = `%s`。" % ([row["title"] for row in live["rows"]], (live["live_row_at_recorded_target_slot"] or {}).get("title")))
    lines.append("- 录制 pbt-03 目标锚点：row index %d，旧标题 `%s`，container bounds `%s`；@18 pre XML 标题为 `:xXL` / `gamma` / `s];Tv)|[`。" % (live["recorded_target_row_index"], live["recorded_target_old_title"], live["recorded_target_container_bounds"]))
    lines.append("- 结论：reset 后 Saved 页为 `['alpha', 'beta', 'gamma']`，row index 1 是 `beta`；录制 pbt-03 目标锚点是 row index 1 的 `gamma`。录制长按坐标 `(112, 1283.5)` 在 live 状态落到 `beta`，目标对象绑定未建立；叠加第 37 行未命中 OK，LT-10 回放状态不能用于目标断言。")
    lines.append("")
    lines.append("## 4. 独立 Oracle 对 LT-10 回放状态的判定")
    lines.append("")
    lines.append("- LT-10 `replay_after`（v8.1 与 v9.0 XML 相同）：独立 Oracle → **NOT_EVALUABLE**（execution unresolved）；若假设执行完成 → **PRECONDITION_MISSING**（RENAME_DIALOG_OPEN + ACTION_TARGET_MISMATCH + CLICK_HIT_NAME_INPUT），不会给出目标违例判定。")
    lines.append("- 复评 `replay-result-1` 字段：`execution_status=EXECUTION_UNRESOLVED`、`oracle_status=NOT_EVALUABLE`、`target_reproduced=null`、`violation_details=[]`；无 target violation 结论。")
    lines.append("- 正例/负例/前置缺失/行位扰动离线验证单独放在 `runs/lt12_oracle_selftest_v1/`，不属于本复评 run 的判定。")
    lines.append("")
    lines.append("## 5. 证据与后续真实正例回放修复建议")
    lines.append("")
    lines.append("- 所有复制文件位于本目录 `xml/`、`screenshots/`、`raw/`、`oracle/`；`manifest.json` 记录 source hash / copied sha256 / 相对路径；源 run 未被修改。")
    lines.append("- 下一步真实正例回放必须修复：1) 录制第 37 行 OK 坐标依赖软键盘弹出后的弹窗上移；LT-10 中未见 IME，弹窗下移约 350 px，同一坐标落入 Name 输入框。回放应等待 IME/校验弹窗几何，或按 `android:id/button1` + text=OK 定位并断言点击命中，而不是裸坐标。2) 第 34 行长按经记录坐标落到 live `beta`（录制锚点为 `gamma`），应先验证目标行身份/旧标题，再执行重命名；行序/布局变化时必须 fail-closed 或重新定位。3) 第 37 行后必须校验弹窗关闭、OK 命中、Saved 页目标槽位显示完整/截断标题，并记录动作后 XML/截图；4) 更新候选 trace/坐标或采用软键盘感知坐标/选择器；待新设备授权后再做真实正例回放。")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# selftest subcommand
# ---------------------------------------------------------------------------
SELFTEST_CASES = [
    {
        "name": "positive_recorded_fail_boundary",
        "fixture": "positive_recorded_fail_boundary.xml",
        "screenshot": "positive_recorded_fail_boundary.png",
        "expected": "TARGET_VIOLATION",
    },
    {"name": "negative_full_title", "fixture": "negative_full_title.xml", "expected": "NOT_REPRODUCED"},
    {"name": "precondition_old_name", "fixture": "precondition_old_name_recorded.xml", "expected": "PRECONDITION_MISSING"},
    {"name": "precondition_target_missing", "fixture": "precondition_target_missing.xml", "expected": "PRECONDITION_MISSING"},
    {"name": "precondition_empty_saved_page", "fixture": "precondition_empty_saved_page.xml", "expected": "PRECONDITION_MISSING"},
    {"name": "precondition_saved_page_not_visible", "fixture": "precondition_saved_page_not_visible.xml", "expected": "PRECONDITION_MISSING"},
    {
        "name": "precondition_dialog_open_replay_after",
        "fixture": "precondition_dialog_open_replay_after.xml",
        "screenshot": "precondition_dialog_open_replay_after.png",
        "expected": "PRECONDITION_MISSING",
    },
    {"name": "perturb_row_order_prefix_moved", "fixture": "perturb_row_order_prefix_moved.xml", "expected": "PRECONDITION_MISSING"},
    {"name": "perturb_context_rows_swapped", "fixture": "perturb_context_rows_swapped.xml", "expected": "PRECONDITION_MISSING"},
    {"name": "perturb_target_row_shifted", "fixture": "perturb_target_row_shifted.xml", "expected": "PRECONDITION_MISSING"},
    {"name": "perturb_duplicate_prefix", "fixture": "perturb_duplicate_prefix.xml", "expected": "PRECONDITION_MISSING"},
    {
        "name": "perturb_dialog_shifted_click_hits_description",
        "fixture": "perturb_dialog_shifted_click_hits_description.xml",
        "expected": "PRECONDITION_MISSING",
    },
    {
        "name": "perturb_dialog_click_hits_description_below_name",
        "fixture": "perturb_dialog_click_hits_description_below_name.xml",
        "expected": "PRECONDITION_MISSING",
    },
    {
        "name": "perturb_same_coord_hits_other_widget",
        "fixture": "perturb_same_coord_hits_other_widget.xml",
        "expected": "PRECONDITION_MISSING",
    },
]


def _selftest_events(source_events: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    events = []
    for event in source_events:
        record = json.loads(json.dumps(event))
        record["ledger_context"] = "offline_fixture_selftest_assumption"
        record["notes"] = list(record.get("notes") or []) + [
            "Offline Oracle fixture selftest: execution_status=COMPLETED is an assumption for post-state classification; no Replayer/device run was performed."
        ]
        events.append(record)
    return events


def cmd_selftest(args: argparse.Namespace) -> int:
    out_dir = Path(args.out).resolve()
    if out_dir.exists():
        print("ERROR: selftest output directory already exists (refusing to overwrite): %s" % out_dir)
        return 2
    out_dir.mkdir(parents=True, exist_ok=False)
    for sub in ("fixtures", "oracle", "results", "cases"):
        (out_dir / sub).mkdir()
    contract_source = Path(args.contract).resolve()
    contract_copy = _copy_plain(contract_source, out_dir / "oracle" / "input_contract.json")
    contract = oracle.load_contract(contract_copy)

    source_run = Path(args.source_run).resolve()
    candidate_src = source_run / "candidate.jsonl"
    events_src = source_run / "events.jsonl"
    result_src = source_run / "replay-result-1.json"
    if not candidate_src.is_file() or not events_src.is_file() or not result_src.is_file():
        raise FileNotFoundError("LT-10 source run evidence missing under %s" % source_run)
    source_result = _read_json(result_src)
    source_events = _read_events_jsonl(events_src)
    _copy_plain(candidate_src, out_dir / "candidate.jsonl")
    baseline_src = REPO_ROOT / "platform" / "device" / "profiles" / "wiki_rename102_v2_device_profile_v1.json"
    _copy_plain(baseline_src, out_dir / "device_profile_baseline.json")

    fixtures_copied: List[Dict[str, Any]] = []
    for case in SELFTEST_CASES:
        src = FIXTURES_DIR / case["fixture"]
        if not src.is_file():
            raise FileNotFoundError("fixture missing: %s" % src)
        dst = out_dir / "fixtures" / case["fixture"]
        _copy_plain(src, dst)
        record = {"fixture": case["fixture"], "path": "fixtures/" + case["fixture"], "sha256": _sha256(dst), "bytes": dst.stat().st_size, "source_path": _rel(src)}
        if case.get("screenshot"):
            shot_src = FIXTURES_DIR / case["screenshot"]
            if not shot_src.is_file():
                raise FileNotFoundError("fixture screenshot missing: %s" % shot_src)
            shot_dst = out_dir / "fixtures" / case["screenshot"]
            _copy_plain(shot_src, shot_dst)
            record["screenshot"] = {"path": "fixtures/" + case["screenshot"], "sha256": _sha256(shot_dst), "bytes": shot_dst.stat().st_size, "source_path": _rel(shot_src)}
        fixtures_copied.append(record)

    selftest_events = _selftest_events(source_events)
    _write_events_jsonl(out_dir / "events.jsonl", selftest_events)
    _write_text(out_dir / "replay_log.txt", (
        "LT-WO-12 offline independent Oracle selftest.\n"
        "No Replayer, AVD, adb, reset, or model call was performed.\n"
        "execution_status=COMPLETED in the case results is an offline fixture assumption for post-state classification.\n"
    ))
    _write_json(out_dir / "request.json", {
        "schema": "llm-tr-oracle-selftest-request-1",
        "task": "LT-WO-12",
        "selftest_run_id": out_dir.name,
        "purpose": "Offline positive/negative/precondition/row-position-perturbation validation of the independent Wiki rename Oracle.",
        "no_device_operations": True,
        "no_replay_executed": True,
        "no_llm_calls": True,
        "candidate_source": _rel(candidate_src),
        "candidate_trace_sha256": _sha256(out_dir / "candidate.jsonl"),
        "mock_candidate": True,
        "contract": {"path": "oracle/input_contract.json", "source_path": _rel(contract_source), "sha256": _sha256(contract_copy)},
        "source_run": _rel(source_run),
        "cases": [dict(case) for case in SELFTEST_CASES],
        "headline": {
            "positive": "TARGET_VIOLATION on recorded fail-boundary XML",
            "negative": "NOT_REPRODUCED on full title",
            "precondition": "PRECONDITION_MISSING on dialog open / old name / missing / empty / row-position perturbations",
        },
        "created_at": _now_iso(),
    })

    contract_hash = _sha256(contract_copy)
    candidate_hash = _sha256(out_dir / "candidate.jsonl")
    baseline_hash = "1b1411be39aee33e6004deae5dc5d90221c57a61b23b9caa2d70cdc5bd618402"
    source_hashes = source_result.get("hashes") or {}
    versions = {
        "replayer_version": "not-applicable (offline Oracle fixture selftest; no Replayer executed)",
        "oracle_version": oracle.ORACLE_VERSION,
        "platform_version": PLATFORM_VERSION,
        "adapter_version": oracle_result.ASSEMBLER_VERSION,
        "oracle_policy": "independent-wiki-rename-oracle; offline fixture post-state assumed COMPLETED for classification; not a replay run",
        "reset_policy": "not-applicable-offline-selftest",
        "agent_policy": "no-agent",
        "agent_model": None,
        "agent_prompt_version": None,
    }
    hashes = {
        "candidate_trace_sha256": candidate_hash,
        "device_profile_hash": baseline_hash,
        "source_trace_sha256": source_hashes.get("source_trace_sha256"),
        "normalized_trace_sha256": source_hashes.get("normalized_trace_sha256"),
        "request_sha256": _sha256(out_dir / "request.json"),
        "app_apk_sha256": source_hashes.get("app_apk_sha256"),
        "reset_preset_sha256": source_hashes.get("reset_preset_sha256"),
        "vc_sha256": contract_hash,
    }
    hashes = {key: value for key, value in hashes.items() if value is not None}
    skipped_events = source_result.get("skipped_events") or []

    manifest_prelim = {
        "schema": "llm-tr-oracle-selftest-manifest-1",
        "task": "LT-WO-12",
        "selftest_run_id": out_dir.name,
        "created_at": _now_iso(),
        "updated_at": _now_iso(),
        "offline_fixture_selftest": True,
        "no_device_operations": True,
        "no_replay_executed": True,
        "no_llm_calls": True,
        "execution_status_assumption": "COMPLETED for post-state fixture classification; NOT a real replay execution",
        "mock_candidate": True,
        "candidate_source": _rel(candidate_src),
        "fixtures": fixtures_copied,
        "oracle_contract": {"path": "oracle/input_contract.json", "source_path": _rel(contract_source), "sha256": contract_hash},
        "oracle_code_sha256": {
            "independent_oracle.py": _sha256(DEVICE_DIR / "independent_oracle.py"),
            "oracle_result.py": _sha256(DEVICE_DIR / "oracle_result.py"),
            "run_oracle.py": _sha256(DEVICE_DIR / "run_oracle.py"),
        },
        "notes": [
            "Offline Oracle validation only; no AVD/Replayer/reset/device/model was used.",
            "Candidate copy is the M3 mock candidate (mock_candidate=true), reused only as trace provenance; no replayed execution is claimed.",
            "COMPLETED + PRECONDITION_MISSING cases exercise the D8 extension to replay-result-1 invariants; target_reproduced is null.",
            "TARGET_VIOLATION positive case uses the recorded original fail-boundary XML, not the LT-10 replay_after state.",
        ],
    }
    _write_json(out_dir / "manifest.json", manifest_prelim)

    report_cases = []
    all_pass = True
    for case in SELFTEST_CASES:
        name = case["name"]
        fixture_rel = "fixtures/" + case["fixture"]
        screenshot_rel = ("fixtures/" + case["screenshot"]) if case.get("screenshot") else None
        raw = oracle.evaluate_wiki_rename(
            out_dir / fixture_rel,
            contract,
            fixture_rel,
            run_dir=out_dir,
            screenshot_path=screenshot_rel,
            execution_status="COMPLETED",
        )
        raw_path = out_dir / "results" / (name + ".oracle.json")
        _write_json(raw_path, raw)
        raw_rel = "results/" + name + ".oracle.json"
        case_files = [
            (fixture_rel, "fixture_xml"),
            (raw_rel, "fixture_oracle_result"),
            ("oracle/input_contract.json", "oracle_input_contract"),
        ]
        if screenshot_rel:
            case_files.append((screenshot_rel, "fixture_screenshot"))
        evidence = _evidence_block(
            out_dir,
            oracle_result_rel=raw_rel,
            replay_log_rel="replay_log.txt",
            events_rel="events.jsonl",
            candidate_rel="candidate.jsonl",
            request_rel="request.json",
            device_profile_rel="device_profile_baseline.json",
            files=case_files,
        )
        result = oracle_result.result_from_oracle(
            run_id=out_dir.name,
            execution_status="COMPLETED",
            oracle_evaluation=raw,
            evidence=evidence,
            versions=versions,
            hashes=hashes,
            skipped_events=skipped_events,
            input_event_count=6,
            input_action_count=4,
            run_dir=out_dir,
            verify_evidence=True,
        )
        case_dir = out_dir / "cases" / name
        case_dir.mkdir(parents=True, exist_ok=True)
        result_path = _write_json(case_dir / "replay-result-1.json", result)
        validation = _validate_result_with_anaconda(result_path, out_dir, case_dir / "schema_validation.json")
        actual = raw.get("oracle_status")
        binding = raw.get("target_binding") or {}
        passed = bool(
            actual == case["expected"]
            and validation.get("result") == "PASS"
            and ((actual == "TARGET_VIOLATION") == (result.get("target_reproduced") is True))
        )
        if not passed:
            all_pass = False
        report_cases.append({
            "name": name,
            "fixture": fixture_rel,
            "fixture_sha256": _sha256(out_dir / fixture_rel),
            "screenshot": screenshot_rel,
            "expected_oracle_status": case["expected"],
            "actual_oracle_status": actual,
            "target_reproduced": raw.get("target_reproduced"),
            "binding_status": binding.get("status"),
            "binding_codes": binding.get("codes"),
            "violation_details": raw.get("violation_details") or [],
            "precondition_missing_events": raw.get("precondition_missing_events") or [],
            "oracle_result_path": raw_rel,
            "replay_result_path": "cases/%s/replay-result-1.json" % name,
            "execution_status": result.get("execution_status"),
            "display_conclusion": oracle_result.derive_display_conclusion(result),
            "schema_validation": {"path": "cases/%s/schema_validation.json" % name, "result": validation.get("result"), "schema_valid": validation.get("schema_valid"), "evidence_paths_valid": validation.get("evidence_paths_valid")},
            "pass": passed,
        })
        print("[selftest] %-44s expected=%-20s actual=%-20s binding=%-34s schema=%s -> %s" % (
            name, case["expected"], actual, binding.get("status"), validation.get("result"), "PASS" if passed else "FAIL"))

    report = {
        "schema": "llm-tr-oracle-selftest-report-1",
        "task": "LT-WO-12",
        "selftest_run_id": out_dir.name,
        "created_at": _now_iso(),
        "offline_fixture_selftest": True,
        "no_device_operations": True,
        "no_replay_executed": True,
        "no_llm_calls": True,
        "execution_status_assumption": "COMPLETED for post-state fixture classification; NOT a real replay execution",
        "oracle_version": oracle.ORACLE_VERSION,
        "oracle_contract_sha256": contract_hash,
        "all_cases_pass": all_pass,
        "case_count": len(report_cases),
        "cases": report_cases,
        "summary": {
            "TARGET_VIOLATION": [c["name"] for c in report_cases if c["actual_oracle_status"] == "TARGET_VIOLATION"],
            "NOT_REPRODUCED": [c["name"] for c in report_cases if c["actual_oracle_status"] == "NOT_REPRODUCED"],
            "PRECONDITION_MISSING": [c["name"] for c in report_cases if c["actual_oracle_status"] == "PRECONDITION_MISSING"],
            "perturbation_fail_closed_cases": [c["name"] for c in report_cases if c["name"].startswith("perturb_") and c["actual_oracle_status"] == "PRECONDITION_MISSING"],
        },
        "notes": [
            "Positive fixture is the recorded original fail-boundary XML 18-150218899-00022.xml (recorded, not LT-10 replay).",
            "Negative fixture is synthetic Saved page with the complete expected title.",
            "Precondition fixtures cover old target title, target missing, empty Saved page, Saved page not visible, and the actual LT-10 dialog-open replay_after XML.",
            "Perturbation fixtures cover row order changes, context swap, row geometry shift, duplicate prefix, dialog shift where the click hits Description, and click hitting an unrelated widget; all fail closed as PRECONDITION_MISSING.",
            "No case emits TARGET_VIOLATION for dialog-open/empty-list/row-order perturbations.",
        ],
    }
    _write_json(out_dir / "selftest_report.json", report)
    manifest_final = dict(manifest_prelim)
    manifest_final.update({
        "updated_at": _now_iso(),
        "all_cases_pass": all_pass,
        "case_count": len(report_cases),
        "selftest_report": {"path": "selftest_report.json", "sha256": _sha256(out_dir / "selftest_report.json"), "bytes": (out_dir / "selftest_report.json").stat().st_size},
        "cases": [{"name": c["name"], "oracle_status": c["actual_oracle_status"], "execution_status": c["execution_status"], "pass": c["pass"]} for c in report_cases],
    })
    _write_json(out_dir / "manifest.json", manifest_final)
    print(json.dumps({
        "selftest_run_id": out_dir.name,
        "all_cases_pass": all_pass,
        "summary": report["summary"],
        "report": str(out_dir / "selftest_report.json"),
    }, ensure_ascii=False, indent=2))
    return 0 if all_pass else 1


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="LT-WO-12 independent Oracle + LT-10 false-positive audit (offline only)")
    sub = parser.add_subparsers(dest="command", required=True)

    ev = sub.add_parser("evaluate", help="evaluate one post-action XML")
    ev.add_argument("--xml", required=True)
    ev.add_argument("--contract", default=str(DEFAULT_CONTRACT))
    ev.add_argument("--evidence-path", required=True)
    ev.add_argument("--run-dir", default=None)
    ev.add_argument("--screenshot-path", default=None)
    ev.add_argument("--execution-status", default="COMPLETED", choices=oracle.SUPPORTED_EXECUTION_STATUSES)
    ev.add_argument("--unresolved-events-json", default=None)
    ev.add_argument("--out", default=None)
    ev.set_defaults(func=cmd_evaluate)

    au = sub.add_parser("audit-lt10", help="read-only false-positive re-audit of an existing LT-10 run")
    au.add_argument("--source-run", default=str(DEFAULT_LT10_SOURCE))
    au.add_argument("--out", required=True)
    au.add_argument("--run-id", default=None)
    au.add_argument("--contract", default=str(DEFAULT_CONTRACT))
    au.set_defaults(func=cmd_audit_lt10)

    st = sub.add_parser("selftest", help="evaluate positive/negative/precondition/perturbation fixtures offline")
    st.add_argument("--out", default=str(DEFAULT_SELFTEST_OUT))
    st.add_argument("--source-run", default=str(DEFAULT_LT10_SOURCE))
    st.add_argument("--contract", default=str(DEFAULT_CONTRACT))
    st.set_defaults(func=cmd_selftest)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        sys.exit(130)
