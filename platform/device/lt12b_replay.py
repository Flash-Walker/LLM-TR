# -*- coding: utf-8 -*-
"""LT-WO-12B single-attempt real v8.1 positive replay on Pixel_9.

This orchestrator is authorized ONLY for:
  * AVD Pixel_9 / emulator-5554, same headless flags as LT-WO-07/10;
  * installing the package APK, profile-gate MATCH, ONE reset, running the frozen
    v8.1 Replayer with the platform-package VC, stopping the emulator;
  * temporary IME environment sanitation (Gboard default + show_ime_with_hard_keyboard=1)
    with full before/after recording and restoration;
  * independent Oracle classification of the actual replay_after state using the
    run-specific clean-reset contract (alpha/beta/gamma).

It never changes the candidate trace (6 raw lines 33-38), the frozen Replayer/VC,
contracts/, existing runs, or the Replayer verdict.  The old Replayer
bug_reproduced/verdict_kind is kept only as legacy summary, never as Oracle.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

sys.dont_write_bytecode = True

DEVICE_DIR = Path(__file__).resolve().parent
REPO_ROOT = Path(__file__).resolve().parents[2]
if str(DEVICE_DIR) not in sys.path:
    sys.path.insert(0, str(DEVICE_DIR))

from device_common import (  # noqa: E402
    ADB_PATH,
    APP_PACKAGE,
    APK_SHA256,
    EMULATOR_ARGS,
    EMULATOR_PATH,
    PRESET_SHA256,
    RESET_SCRIPT_SHA256,
    TARGET_AVD,
    TARGET_SERIAL,
    adb_devices,
    now_iso,
    port_in_use,
    run_adb,
    sha256_file,
    write_json,
    write_text,
)
from device_app import install_apk  # noqa: E402
from device_lifecycle import (  # noqa: E402
    launch_emulator,
    stop_emulator,
    verify_avd_name,
    wait_for_boot,
)
from device_profile import collect_profile  # noqa: E402
from device_reset import verify_reset_inputs  # noqa: E402
import device_replay as dr  # noqa: E402
import replayer_adapter as ra  # noqa: E402
import independent_oracle as oracle  # noqa: E402
import oracle_result as orr  # noqa: E402
import clean_reset_binding as crb  # noqa: E402

TASK = "LT-WO-12B"
ATTEMPT_SCHEMA = "llm-tr-lt12b-replay-attempt-1"
DEFAULT_RUN_ID = "lt12b_replay_v81_positive_v1"
CLEAN_CONTRACT_PATH = DEVICE_DIR / "oracle_inputs" / "wiki_rename102_v2_clean_reset.json"
ORIGINAL_CONTRACT_PATH = DEVICE_DIR / "oracle_inputs" / "wiki_rename102_v2.json"
ORIGINAL_CONTRACT_SHA256 = "102b684267c83860aa957d86bc3085fee02704c372e22913d14b36e9fe52a620"
CLEAN_CONTRACT_EXPECTED_SHA256 = "220f198062ae9eaf0eada2a77f11d2d541935725c82fb59d6fb44ff19a9e05f0"
REFERENCE_RESET_XML = REPO_ROOT / "runs" / "lt10_replay_v81_v1" / "reset" / "after.xml"
REPLAYER_PATH = ra.KNOWN_REPLAYERS["8.1"]["replayer_path"]
PLATFORM_VC_PATH = dr.DEFAULT_UPLOADED_PACKAGE_DIR / "vc" / "violation_checks.py"
DESIRED_IME = "com.google.android.inputmethod.latin/com.android.inputmethod.latin.LatinIME"
IME_SHOW_SETTING = "show_ime_with_hard_keyboard"
DEFAULT_IME_MODE = "gboard-show-ime"

EVIDENCE_CANDIDATES: List[Tuple[str, str]] = [
    ("oracle_result.json", "oracle_result"),
    ("events.jsonl", "events_ledger"),
    ("replayer_stdout.log", "replay_log"),
    ("replayer_stderr.log", "replay_stderr"),
    ("candidate.jsonl", "candidate_trace"),
    ("candidate_keep.json", "candidate_keep"),
    ("request.json", "request"),
    ("oracle/input_contract_clean_reset.json", "oracle_input_contract_clean_reset"),
    ("reference/lt10_v81_reset_after_reference.xml", "reference_reset_after_xml"),
    ("clean_reset_contract_precheck.json", "clean_reset_contract_precheck"),
    ("clean_reset_binding_validation.json", "clean_reset_binding_validation"),
    ("ime/ime_environment.json", "ime_environment"),
    ("ime/before_apply.json", "ime_before"),
    ("ime/after_apply.json", "ime_after_apply"),
    ("ime/after_reset.json", "ime_after_reset"),
    ("ime/after_restore.json", "ime_after_restore"),
    ("pre_replay_gate.json", "pre_replay_gate"),
    ("device_profile.json", "device_profile_live"),
    ("device_profile_baseline.json", "device_profile_baseline"),
    ("profile_comparison.json", "profile_comparison"),
    ("install_result.json", "install_result"),
    ("launch.json", "launch"),
    ("boot_wait.log", "boot_wait"),
    ("reset/reset_result.json", "reset_result"),
    ("reset/reset_stdout.log", "reset_stdout"),
    ("reset/reset_stderr.log", "reset_stderr"),
    ("reset/before.xml", "reset_before_xml"),
    ("reset/before.png", "reset_before_screenshot"),
    ("reset/after.xml", "reset_after_xml"),
    ("reset/after.png", "reset_after_screenshot"),
    ("reset_before_state.json", "reset_before_state"),
    ("reset_after_state.json", "reset_after_state"),
    ("xml/replay_after.xml", "replay_after_xml"),
    ("screenshots/replay_after.png", "replay_after_screenshot"),
    ("replay_after_state.json", "replay_after_state"),
    ("raw/replayer_result_v81.json", "legacy_replayer_result"),
    ("raw/replayer_internal.json", "replayer_internal"),
    ("raw/replay_mismatch.jsonl", "replay_mismatch"),
    ("replayer_runner.json", "replayer_runner"),
    ("replayer_process.json", "replayer_process"),
    ("xml/18-150152542-00021.xml", "recorded_pre_pbt03_xml"),
    ("xml/18-150218899-00022.xml", "recorded_post_fail_boundary_xml"),
    ("emulator_stop.json", "emulator_stop"),
    ("cleanup_verification.json", "cleanup_verification"),
]


class StageError(RuntimeError):
    def __init__(self, stage: str, message: str, code: str = "STAGE_ERROR"):
        super().__init__(message)
        self.stage = stage
        self.code = code


def _log(run_dir: Path, message: str) -> None:
    line = "[%s] %s" % (now_iso(), message)
    print(line, flush=True)
    try:
        with (Path(run_dir) / "run.log").open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(line + "\n")
    except Exception:
        pass


def _write_json(path: Path, value: Any) -> Path:
    return write_json(path, value)


def _rel(path: Path) -> str:
    path = Path(path).resolve()
    try:
        return path.relative_to(REPO_ROOT.resolve()).as_posix()
    except ValueError:
        return str(path)


# ---------------------------------------------------------------------------
# IME environment sanitation (recorded + restored)
# ---------------------------------------------------------------------------
def _read_ime_state(run_dir: Path, label: str) -> Dict[str, Any]:
    ime_dir = Path(run_dir) / "ime"
    ime_dir.mkdir(parents=True, exist_ok=True)
    commands: List[Dict[str, Any]] = []

    def sh(args: List[str], timeout: int = 40):
        proc = run_adb(ADB_PATH, TARGET_SERIAL, ["shell", *args], timeout=timeout)
        commands.append({
            "args": args,
            "returncode": proc.returncode,
            "stdout": (proc.stdout or "").strip(),
            "stderr": (proc.stderr or "").strip(),
        })
        return proc

    p_show = sh(["settings", "get", "secure", IME_SHOW_SETTING])
    p_default = sh(["settings", "get", "secure", "default_input_method"])
    p_list = sh(["ime", "list", "-s"])
    p_all = sh(["ime", "list", "-s", "-a"])
    p_enabled = sh(["settings", "get", "secure", "enabled_input_methods"])
    p_dump = sh(["dumpsys", "input_method"], timeout=60)
    show_value = (p_show.stdout or "").strip() or "null"
    default_ime = (p_default.stdout or "").strip() or "null"
    enabled_imes = [line.strip() for line in (p_list.stdout or "").splitlines() if line.strip()]
    all_imes = [line.strip() for line in (p_all.stdout or "").splitlines() if line.strip()]
    dumpsys_text = p_dump.stdout or ""
    with (ime_dir / (label + "_dumpsys_input_method.txt")).open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(dumpsys_text)
    with (ime_dir / (label + "_commands.json")).open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(commands, ensure_ascii=False, indent=2) + "\n")
    keys = (
        "mCurId", "mShowImeWithHardKeyboard", "ShowImeWithHardKeyboard", "showImeWithHardKeyboard",
        "SettingsObserver", "mInputShown", "mImeWindowVis", "mIsInputViewShown", "mWindowVisible",
        "mDecorViewVisible", "mCurMethodId",
    )
    dumpsys_lines = [line.strip() for line in dumpsys_text.splitlines() if any(key in line for key in keys)]
    cur_ime = None
    for line in dumpsys_lines:
        match = re.search(r"mCurId=([^\s]+)", line)
        if match:
            cur_ime = match.group(1).strip()
            break
    show_observer = None
    for line in dumpsys_lines:
        if "SettingsObserver" in line and "mShowImeWithHardKeyboard" in line:
            match = re.search(r"mShowImeWithHardKeyboard=([0-9]+)", line)
            if match:
                show_observer = int(match.group(1))
            break
    input_shown = None
    for line in dumpsys_lines:
        if "mInputShown=" in line:
            input_shown = "true" in line.lower()
            break
    state = {
        "label": label,
        "captured_at": now_iso(),
        "show_ime_with_hard_keyboard": show_value,
        "default_input_method": default_ime,
        "enabled_imes": enabled_imes,
        "all_imes": all_imes,
        "enabled_input_methods_setting": (p_enabled.stdout or "").strip(),
        "dumpsys": {
            "cur_ime": cur_ime,
            "show_ime_observer": show_observer,
            "input_shown": input_shown,
            "lines": dumpsys_lines,
            "raw_file": "ime/" + label + "_dumpsys_input_method.txt",
        },
        "commands_file": "ime/" + label + "_commands.json",
        "commands": commands,
    }
    _write_json(ime_dir / (label + ".json"), state)
    return state


def _ime_ready(state: Mapping[str, Any], desired_ime: str) -> Tuple[bool, List[str]]:
    failures: List[str] = []
    if state.get("show_ime_with_hard_keyboard") != "1":
        failures.append("show_ime_with_hard_keyboard=%r (want '1')" % state.get("show_ime_with_hard_keyboard"))
    if state.get("default_input_method") != desired_ime:
        failures.append("default_input_method=%r (want %r)" % (state.get("default_input_method"), desired_ime))
    if desired_ime not in (state.get("enabled_imes") or []):
        failures.append("desired IME not in enabled ime list")
    cur = (state.get("dumpsys") or {}).get("cur_ime")
    if cur is not None and cur != desired_ime:
        failures.append("dumpsys mCurId=%r (want %r)" % (cur, desired_ime))
    # NOTE: observe_post_reset `mSettingsObserver=SettingsObserver{mShowImeWithHardKeyboard=2}`
    # was observed after reset even though settings secure show_ime_with_hard_keyboard=1 and
    # mCurId=LatinIME; that observer integer is not the effective settings value and is NOT a
    # readiness failure. Readiness is decided by settings readback + default/current IME.
    return len(failures) == 0, failures


def _apply_ime_environment(run_dir: Path, *, mode: str, desired_ime: str) -> Dict[str, Any]:
    env: Dict[str, Any] = {
        "schema": "llm-tr-lt12b-ime-environment-1",
        "task": TASK,
        "mode": mode,
        "keyboard_setting": IME_SHOW_SETTING,
        "desired_value": "1" if mode != "none" else None,
        "desired_ime": desired_ime if mode != "none" else None,
        "recorded": False,
        "applied": False,
        "restored": False,
        "ready": False,
        "before": None,
        "after_apply": None,
        "after_restore": None,
        "commands": [],
        "notes": [
            "IME environment sanitation is run-specific and recorded here + request.json + summary.json; it is not part of device_profile stable fields.",
            "Original default_input_method and show_ime_with_hard_keyboard are captured before applying and restored after replay before stopping the emulator.",
        ],
    }
    before = _read_ime_state(run_dir, "before_apply")
    env["before"] = before
    env["recorded"] = True
    if mode == "none":
        env["ready"] = False
        env["notes"].append("IME mode=none: no keyboard/show-ime sanitation applied; replay layout may remain IME-less.")
        _write_json(run_dir / "ime" / "ime_environment.json", env)
        return env
    commands: List[Dict[str, Any]] = []

    def sh(args: List[str], timeout: int = 40):
        proc = run_adb(ADB_PATH, TARGET_SERIAL, ["shell", *args], timeout=timeout)
        commands.append({"args": args, "returncode": proc.returncode, "stdout": (proc.stdout or "").strip(), "stderr": (proc.stderr or "").strip()})
        return proc

    sh(["ime", "enable", desired_ime])
    sh(["ime", "set", desired_ime])
    sh(["settings", "put", "secure", "default_input_method", desired_ime])
    sh(["settings", "put", "secure", IME_SHOW_SETTING, "1"])
    time.sleep(1.0)
    after_apply = _read_ime_state(run_dir, "after_apply")
    ready, failures = _ime_ready(after_apply, desired_ime)
    env.update({
        "applied": True,
        "after_apply": after_apply,
        "ready": ready,
        "ready_failures": failures,
        "commands": commands,
    })
    _write_json(run_dir / "ime" / "ime_environment.json", env)
    return env


def _restore_ime_environment(run_dir: Path, env: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    if not env or not env.get("applied"):
        if env is not None:
            env["after_restore"] = None
            env["restored"] = True
            env["restore"] = {"needed": False, "restored": True, "reason": "IME settings were not changed"}
            _write_json(run_dir / "ime" / "ime_environment.json", env)
        return {"needed": False, "restored": True, "reason": "IME settings were not changed"}
    before = env.get("before") or {}
    orig_ime = before.get("default_input_method")
    orig_show = before.get("show_ime_with_hard_keyboard")
    commands: List[Dict[str, Any]] = []

    def sh(args: List[str], timeout: int = 40):
        proc = run_adb(ADB_PATH, TARGET_SERIAL, ["shell", *args], timeout=timeout)
        commands.append({"args": args, "returncode": proc.returncode, "stdout": (proc.stdout or "").strip(), "stderr": (proc.stderr or "").strip()})
        return proc

    errors: List[str] = []
    try:
        if orig_ime and orig_ime != "null":
            sh(["ime", "enable", orig_ime])
            sh(["ime", "set", orig_ime])
            sh(["settings", "put", "secure", "default_input_method", orig_ime])
        if orig_show in ("0", "1"):
            sh(["settings", "put", "secure", IME_SHOW_SETTING, orig_show])
        else:
            sh(["settings", "delete", "secure", IME_SHOW_SETTING])
        time.sleep(0.8)
        after_restore = _read_ime_state(run_dir, "after_restore")
        restored_ok = True
        if orig_ime and orig_ime != "null" and after_restore.get("default_input_method") != orig_ime:
            restored_ok = False
            errors.append("default_input_method not restored: %r != %r" % (after_restore.get("default_input_method"), orig_ime))
        if orig_show in ("0", "1") and after_restore.get("show_ime_with_hard_keyboard") != orig_show:
            restored_ok = False
            errors.append("show_ime_with_hard_keyboard not restored: %r != %r" % (after_restore.get("show_ime_with_hard_keyboard"), orig_show))
        if orig_show not in ("0", "1") and after_restore.get("show_ime_with_hard_keyboard") not in ("null", "", None):
            restored_ok = False
            errors.append("show_ime_with_hard_keyboard not deleted: %r" % after_restore.get("show_ime_with_hard_keyboard"))
    except Exception as exc:  # noqa: BLE001
        after_restore = None
        restored_ok = False
        errors.append(repr(exc))
    restore = {
        "needed": True,
        "restored": restored_ok,
        "errors": errors,
        "commands": commands,
        "original": {"default_input_method": orig_ime, "show_ime_with_hard_keyboard": orig_show},
        "after_restore": after_restore,
    }
    updated = dict(env)
    updated["after_restore"] = after_restore
    updated["restored"] = restored_ok
    updated["restore"] = restore
    _write_json(run_dir / "ime" / "ime_environment.json", updated)
    return restore


# ---------------------------------------------------------------------------
# Evidence/result helpers
# ---------------------------------------------------------------------------
def _override_line37(events: Sequence[Mapping[str, Any]], unresolved_event: Mapping[str, Any], contract: Mapping[str, Any]) -> List[Dict[str, Any]]:
    target_event_id = contract["target_action"]["event_id"]
    out = []
    for event in events:
        record = json.loads(json.dumps(event))
        if record.get("event_id") == target_event_id:
            record["legacy_replayer_status"] = record.get("status")
            record["legacy_replayer_exec_status"] = record.get("replayer_exec_status")
            record["status"] = "UNRESOLVED"
            record["confirmation"] = "audit_override"
            record["confirmed_from"] = list(record.get("confirmed_from") or []) + ["replay:action_target_mismatch"]
            record["unresolved_reason"] = unresolved_event.get("reason")
            record["skip_reason"] = None
            record["reached"] = True
            record["audit_override"] = True
            record["notes"] = list(record.get("notes") or []) + [
                "LT-WO-12B: expected OK (android:id/button1) at recorded click point, but observed hit object is not OK; dialog remains open; action target unresolved."
            ]
        out.append(record)
    return out


def _available_evidence_files(run_dir: Path) -> List[Tuple[str, str]]:
    files = []
    for rel, kind in EVIDENCE_CANDIDATES:
        if (Path(run_dir) / rel).is_file():
            files.append((rel, kind))
    return files


def _copy_extra_record_evidence(run_dir: Path, candidate_info: Mapping[str, Any], uploaded_package_dir: Path) -> Dict[str, Any]:
    return dr._copy_record_evidence(uploaded_package_dir, candidate_info["events"], run_dir)


def _make_versions(replayer_info: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        "replayer_version": "Replayer_Mode1 v8.1 (sha256=%s) [LT-WO-12B real replay]" % replayer_info["replayer_sha256"],
        "oracle_version": oracle.ORACLE_VERSION,
        "platform_version": "llm-tr-platform-0.3.0",
        "adapter_version": "lt-wo-12b-replay-orchestrator-1",
        "oracle_policy": "independent-wiki-rename-oracle; clean-reset run-specific contract; legacy Replayer bug_reproduced/verdict_kind not used",
        "reset_policy": "one reset per attempt; uploaded package RestartWiki_rename.py + preset_3lists.db; no -wipe-data",
        "agent_policy": "no-agent",
        "agent_model": None,
        "agent_prompt_version": None,
    }


def _make_hashes(*, candidate_info, request_path, contract_path, reset_preset_path, baseline_profile_hash) -> Dict[str, Any]:
    hashes = {
        "candidate_trace_sha256": candidate_info["sha256"],
        "device_profile_hash": baseline_profile_hash,
        "source_trace_sha256": candidate_info["steps_log_sha256"],
        "normalized_trace_sha256": candidate_info.get("normalized_sha256") or dr.NORMALIZED_TRACE_SHA256,
        "request_sha256": sha256_file(request_path),
        "app_apk_sha256": APK_SHA256,
        "reset_preset_sha256": sha256_file(reset_preset_path),
        "vc_sha256": sha256_file(contract_path),
    }
    return {k: v for k, v in hashes.items() if v}


def _build_evidence_block(run_dir: Path) -> Dict[str, Any]:
    candidate_profile = "device_profile_baseline.json" if (run_dir / "device_profile_baseline.json").is_file() else None
    reset_xml = "reset/after.xml" if (run_dir / "reset" / "after.xml").is_file() else None
    xml_dir = "xml" if (run_dir / "xml").is_dir() else None
    screenshots_dir = "screenshots" if (run_dir / "screenshots").is_dir() else None
    files = _available_evidence_files(run_dir)
    return ra.build_evidence_block(
        run_dir,
        manifest="manifest.json",
        events="events.jsonl",
        oracle_result="oracle_result.json",
        replay_log="replayer_stdout.log",
        candidate_trace="candidate.jsonl" if (run_dir / "candidate.jsonl").is_file() else None,
        request="request.json" if (run_dir / "request.json").is_file() else None,
        device_profile=candidate_profile,
        reset_xml=reset_xml,
        xml_dir=xml_dir,
        screenshots_dir=screenshots_dir,
        files=files,
    )


def finalize_result_bundle(
    *,
    run_dir: Path,
    run_id: str,
    outcome: Mapping[str, Any],
    raw_oracle: Mapping[str, Any],
    candidate_info: Mapping[str, Any],
    contract: Mapping[str, Any],
    contract_path: Path,
    baseline_profile_hash: str,
    reset_preset_path: Path,
    replayer_info: Mapping[str, Any],
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    run_dir = Path(run_dir).resolve()
    _write_json(run_dir / "oracle_result.json", raw_oracle)
    dr._write_events_jsonl(run_dir / "events.jsonl", outcome.get("events") or [])
    dr._ensure_file(run_dir / "replayer_stdout.log", "replayer did not produce stdout\n")
    if not (run_dir / "request.json").is_file():
        _write_json(run_dir / "request.json", {"schema": "llm-tr-lt12b-request-1", "run_id": run_id, "note": "placeholder"})
    if not (run_dir / "manifest.json").is_file():
        _write_json(run_dir / "manifest.json", {"schema": "llm-tr-lt12b-manifest-1", "run_id": run_id})
    versions = _make_versions(replayer_info)
    hashes = _make_hashes(
        candidate_info=candidate_info,
        request_path=run_dir / "request.json",
        contract_path=contract_path,
        reset_preset_path=reset_preset_path,
        baseline_profile_hash=baseline_profile_hash,
    )
    evidence = _build_evidence_block(run_dir)
    result = orr.result_from_oracle(
        run_id=run_id,
        execution_status=str(outcome["execution_status"]),
        oracle_evaluation=raw_oracle,
        evidence=evidence,
        versions=versions,
        hashes=hashes,
        unresolved_events=outcome.get("unresolved_events") or [],
        skipped_events=outcome.get("skipped_events") or [],
        errors=outcome.get("errors") or None,
        input_event_count=outcome.get("input_event_count", 6),
        input_action_count=outcome.get("input_action_count", 4),
        actual_action_count=(outcome.get("actual_action_count") if outcome.get("execution_status") == "COMPLETED" else None),
        run_dir=run_dir,
        verify_evidence=True,
    )
    result_path = run_dir / "replay-result-1.json"
    _write_json(result_path, result)
    validation = dr.run_schema_validator(run_dir, result_path, dr.REPLAY_SCHEMA_PATH)
    return result, validation


# ---------------------------------------------------------------------------
# Main attempt
# ---------------------------------------------------------------------------
def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="LT-WO-12B one-attempt real v8.1 clean-reset positive replay on Pixel_9")
    parser.add_argument("--run-id", default=DEFAULT_RUN_ID)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--attempt", type=int, default=1, choices=(1, 2))
    parser.add_argument("--attempt-note", default="")
    parser.add_argument("--contract", default=str(CLEAN_CONTRACT_PATH))
    parser.add_argument("--reference-reset-xml", default=str(REFERENCE_RESET_XML))
    parser.add_argument("--ime-mode", choices=(DEFAULT_IME_MODE, "none"), default=DEFAULT_IME_MODE)
    parser.add_argument("--desired-ime", default=DESIRED_IME)
    args = parser.parse_args(argv)
    run_id = args.run_id
    run_dir = (REPO_ROOT / "runs" / run_id).resolve()
    if not args.execute:
        print("refusing to touch the device without --execute (LT-WO-12B)")
        return 2
    if not replayer_adapter_run_id_ok(run_id):
        print("ERROR: invalid run_id: %r" % run_id)
        return 2
    if run_dir.exists():
        print("ERROR: run directory already exists; refusing to overwrite: %s" % run_dir)
        return 2
    if run_dir != (REPO_ROOT / "runs" / run_id):
        print("ERROR: run_dir must be runs/<run_id> under repository root")
        return 2

    uploaded_package_dir = dr.DEFAULT_UPLOADED_PACKAGE_DIR
    apk_path = uploaded_package_dir / "app" / "org.wikipedia.alpha-2.12.0-vc149.apk"
    reset_script = uploaded_package_dir / "restart" / "RestartWiki_rename.py"
    reset_preset = uploaded_package_dir / "restart" / "preset_3lists.db"
    candidate_keep = dr.DEFAULT_CANDIDATE_KEEP
    baseline_profile_path = dr.BASELINE_PROFILE_PATH
    contract_source = Path(args.contract).resolve()
    reference_reset_source = Path(args.reference_reset_xml).resolve()

    run_dir.mkdir(parents=True, exist_ok=False)
    for sub in ("raw", "xml", "screenshots", "reset", "ime", "oracle", "reference"):
        (run_dir / sub).mkdir(parents=True, exist_ok=True)
    started_at = now_iso()
    _log(run_dir, "LT-WO-12B attempt %s start: run_id=%s ime_mode=%s" % (args.attempt, run_id, args.ime_mode))

    summary: Dict[str, Any] = {
        "schema": "llm-tr-lt12b-attempt-summary-1",
        "task": TASK,
        "run_id": run_id,
        "attempt": args.attempt,
        "attempt_note": args.attempt_note,
        "status": "RUNNING",
        "started_at": started_at,
        "run_dir": str(run_dir),
        "mock_candidate": None,
        "execution_status": None,
        "oracle_status": None,
        "target_reproduced": None,
        "violation_details": [],
        "stages": {},
        "ime_environment": None,
        "clean_reset_binding": None,
        "clean_reset_precheck": None,
        "pre_replay_gate": None,
        "legacy_result_summary": None,
        "result_path": None,
        "schema_validation": None,
        "device_stop": None,
        "cleanup": None,
        "errors": [],
    }
    _write_json(run_dir / "summary.json", summary)
    manifest: Dict[str, Any] = {
        "schema": "llm-tr-lt12b-manifest-1",
        "task": TASK,
        "run_id": run_id,
        "attempt": args.attempt,
        "attempt_note": args.attempt_note,
        "created_at": started_at,
        "updated_at": started_at,
        "mock_candidate": None,
        "no_real_llm": True,
        "authorization": "Pixel_9/emulator-5554 only; no -wipe-data; max 2 v8.1 attempts; max 1 reset this attempt; no Replayer/VC/candidate modifications.",
    }
    _write_json(run_dir / "manifest.json", manifest)

    candidate_info: Optional[Dict[str, Any]] = None
    contract: Optional[Dict[str, Any]] = None
    contract_copy: Optional[Path] = None
    baseline_profile: Optional[Dict[str, Any]] = None
    replayer_info: Optional[Dict[str, Any]] = None
    session = None
    ime_env: Optional[Dict[str, Any]] = None
    ime_restore: Optional[Dict[str, Any]] = None
    cleanup: Optional[Dict[str, Any]] = None
    stop_record: Optional[Dict[str, Any]] = None
    reset_record: Optional[Dict[str, Any]] = None
    reset_before_state: Optional[Dict[str, Any]] = None
    reset_after_state: Optional[Dict[str, Any]] = None
    precheck: Optional[Dict[str, Any]] = None
    binding_report: Optional[Dict[str, Any]] = None
    pre_replay_gate: Optional[Dict[str, Any]] = None
    profile_gate: Optional[Dict[str, Any]] = None
    replayer_process: Optional[Dict[str, Any]] = None
    old_result_raw: Optional[Dict[str, Any]] = None
    replayer_internal: Optional[Dict[str, Any]] = None
    replayer_outcome: Optional[Dict[str, Any]] = None
    raw_oracle: Optional[Dict[str, Any]] = None
    outcome_selected: Optional[Dict[str, Any]] = None
    replay_started = False
    current_stage = "preflight"
    failure: Optional[Dict[str, Any]] = None
    result: Optional[Dict[str, Any]] = None
    validation: Optional[Dict[str, Any]] = None
    old_stdout_text = ""

    def fail(stage: str, code: str, message: str, status: str = "INFRA_ERROR", errors: Optional[List[Dict[str, Any]]] = None) -> None:
        nonlocal failure
        failure = {
            "stage": stage,
            "code": code,
            "message": message,
            "execution_status": status,
            "errors": errors or [{"code": code, "message": message}],
        }
        summary["errors"].append({"stage": stage, "code": code, "message": message})
        _log(run_dir, "FAIL [%s/%s]: %s" % (stage, code, message))

    try:
        # ---------------- offline input / contract / reference precheck ---------------- #
        for label, path in (
            ("uploaded package", uploaded_package_dir), ("steps.log", uploaded_package_dir / "steps.log"),
            ("normalized.jsonl", uploaded_package_dir.parent / "organized" / "normalized.jsonl"),
            ("APK", apk_path), ("reset script", reset_script), ("reset preset", reset_preset),
            ("baseline profile", baseline_profile_path), ("candidate keep", candidate_keep),
            ("clean reset contract", contract_source), ("reference reset-after XML", reference_reset_source),
            ("Replayer_Mode1 v8.1", REPLAYER_PATH), ("platform package VC", PLATFORM_VC_PATH),
        ):
            if not path.exists():
                raise StageError("preflight", "%s missing: %s" % (label, path), "INPUT_MISSING")
        if sha256_file(contract_source) != CLEAN_CONTRACT_EXPECTED_SHA256:
            raise StageError("preflight", "clean-reset contract SHA-256 mismatch", "CLEAN_CONTRACT_HASH_MISMATCH")
        if sha256_file(ORIGINAL_CONTRACT_PATH) != ORIGINAL_CONTRACT_SHA256:
            raise StageError("preflight", "original LT-12 contract was unexpectedly modified", "ORIGINAL_CONTRACT_MODIFIED")
        if sha256_file(apk_path) != APK_SHA256:
            raise StageError("preflight", "APK SHA-256 mismatch", "APK_HASH_MISMATCH")
        if sha256_file(baseline_profile_path) != dr.BASELINE_PROFILE_FILE_SHA256:
            raise StageError("preflight", "baseline profile file SHA-256 mismatch", "BASELINE_FILE_HASH_MISMATCH")
        baseline_profile = json.loads(baseline_profile_path.read_text(encoding="utf-8"))
        if baseline_profile.get("profile_hash") != dr.BASELINE_PROFILE_HASH:
            raise StageError("preflight", "baseline profile_hash mismatch", "BASELINE_PROFILE_HASH_MISMATCH")
        reset_inputs = verify_reset_inputs(script_path=reset_script, preset_path=reset_preset)
        if reset_inputs["preset_sha256"] != PRESET_SHA256 or reset_inputs["script_sha256"] != RESET_SCRIPT_SHA256:
            raise StageError("preflight", "reset package hashes mismatch", "RESET_INPUT_HASH_MISMATCH")
        replayer_info = ra.verify_replayer_pair(REPLAYER_PATH, PLATFORM_VC_PATH, version="8.1")
        if replayer_info["vc_sha256"] != "c03da2cc69158913d18469a97d7cf9cf25b5800d682d1e4aa93b7603c4323be4":
            raise StageError("preflight", "v8.1 baseline must use platform-package VC c03da2cc...", "VC_MIX_FORBIDDEN")
        candidate_info = dr.build_candidate_trace(
            uploaded_package_dir=uploaded_package_dir, candidate_keep_path=candidate_keep, out_path=run_dir / "candidate.jsonl"
        )
        shutil.copy2(candidate_keep, run_dir / "candidate_keep.json")
        shutil.copy2(baseline_profile_path, run_dir / "device_profile_baseline.json")
        contract_copy = run_dir / "oracle" / "input_contract_clean_reset.json"
        shutil.copy2(contract_source, contract_copy)
        contract = crb.load_clean_reset_contract(contract_copy)
        shutil.copy2(reference_reset_source, run_dir / "reference" / "lt10_v81_reset_after_reference.xml")
        record_evidence = _copy_extra_record_evidence(run_dir, candidate_info, uploaded_package_dir)

        # Offline contract validation against the recorded clean-reset reference XML (authoritative actual reset XML is re-validated after reset).
        precheck = crb.validate_clean_reset_binding(
            contract, run_dir / "reference" / "lt10_v81_reset_after_reference.xml",
            run_dir=run_dir, evidence_path="reference/lt10_v81_reset_after_reference.xml",
        )
        _write_json(run_dir / "clean_reset_contract_precheck.json", precheck)
        summary["clean_reset_precheck"] = precheck
        if not precheck["valid"]:
            raise StageError("preflight", "clean-reset contract does not match reference reset-after XML: %s" % precheck["failure_codes"], "CLEAN_RESET_PRECHECK_FAILED")

        request_obj = {
            "schema": "llm-tr-lt12b-request-1",
            "task": TASK,
            "run_id": run_id,
            "attempt": args.attempt,
            "attempt_note": args.attempt_note,
            "mock_candidate": candidate_info["mock_candidate"],
            "candidate_keep_path": str(candidate_keep),
            "candidate_keep_sha256": candidate_info["candidate_keep_sha256"],
            "candidate_trace": "candidate.jsonl",
            "candidate_trace_sha256": candidate_info["sha256"],
            "candidate_lines": candidate_info["source_lines"],
            "candidate_unchanged": True,
            "clean_reset_contract": {"path": "oracle/input_contract_clean_reset.json", "source_path": str(contract_source), "sha256": sha256_file(contract_copy), "contract_id": contract["contract_id"], "old_target_name": contract["old_target_name"], "context_rows": contract["context_rows"], "expected_new_name": contract["expected_new_name"]},
            "original_contract_unchanged_sha256": ORIGINAL_CONTRACT_SHA256,
            "reference_reset_after_xml": {"source_path": _rel(reference_reset_source), "copy_path": "reference/lt10_v81_reset_after_reference.xml", "sha256": sha256_file(reference_reset_source)},
            "replayer": replayer_info,
            "replayer_legacy_vc_sha256": replayer_info["vc_sha256"],
            "vc_role_note": "Replayer subprocess uses frozen v8.1 + platform-package VC c03da2cc...; independent Oracle uses clean_reset contract sha256 as hashes.vc_sha256 (Oracle rule file), never the old VC.",
            "reset": {"script_path": str(reset_script), "script_sha256": reset_inputs["script_sha256"], "preset_path": str(reset_preset), "preset_sha256": reset_inputs["preset_sha256"], "max_resets_this_attempt": 1},
            "device": {"avd_name": TARGET_AVD, "serial": TARGET_SERIAL, "emulator_flags": list(EMULATOR_ARGS), "apk_path": str(apk_path), "apk_sha256": APK_SHA256, "expected_version_name": "2.7.50550-alpha-2025-11-17", "expected_version_code": "50550"},
            "baseline_profile": {"path": str(baseline_profile_path), "sha256": sha256_file(baseline_profile_path), "profile_hash": dr.BASELINE_PROFILE_HASH},
            "ime_plan": {
                "mode": args.ime_mode,
                "desired_ime": args.desired_ime if args.ime_mode != "none" else None,
                "keyboard_setting": IME_SHOW_SETTING,
                "desired_value": "1" if args.ime_mode != "none" else None,
                "record_before_after": True,
                "restore_after_replay": True,
                "note": "Run-specific environment sanitation; recorded here + ime/ime_environment.json + summary; not a device_profile stable field.",
            },
            "preflight": {"precheck_valid": True, "mock_candidate": candidate_info["mock_candidate"], "record_evidence": record_evidence},
            "authorization": "LT-WO-12B: Pixel_9/emulator-5554 only; no -wipe-data; max 2 v8.1 attempts; max 1 reset this attempt; no real LLM; frozen Replayer/VC/candidate/contracts unchanged.",
            "started_at": started_at,
        }
        _write_json(run_dir / "request.json", request_obj)
        manifest.update({
            "mock_candidate": candidate_info["mock_candidate"],
            "candidate_keep_sha256": candidate_info["candidate_keep_sha256"],
            "candidate_trace_sha256": candidate_info["sha256"],
            "candidate_lines": candidate_info["source_lines"],
            "clean_reset_contract": {"path": "oracle/input_contract_clean_reset.json", "sha256": sha256_file(contract_copy), "contract_id": contract["contract_id"], "old_target_name": contract["old_target_name"], "expected_new_name": contract["expected_new_name"]},
            "original_contract_sha256": ORIGINAL_CONTRACT_SHA256,
            "reference_reset_after_xml_sha256": sha256_file(reference_reset_source),
            "replayer": replayer_info,
            "replayer_legacy_vc_sha256": replayer_info["vc_sha256"],
            "reset": {"script_sha256": reset_inputs["script_sha256"], "preset_sha256": reset_inputs["preset_sha256"], "script_path": str(reset_script), "preset_path": str(reset_preset)},
            "clean_reset_contract_precheck": precheck,
        })
        _write_json(run_dir / "manifest.json", manifest)
        summary["mock_candidate"] = candidate_info["mock_candidate"]
        summary["stages"]["preflight"] = {"status": "PASS", "candidate_trace_sha256": candidate_info["sha256"], "candidate_bytes": candidate_info["bytes"], "contract_sha256": sha256_file(contract_copy), "clean_reset_precheck_valid": True, "replayer": replayer_info}
        _write_json(run_dir / "summary.json", summary)
        _log(run_dir, "preflight PASS: candidate 6 lines sha=%s clean_contract=%s old_target=beta context=alpha/gamma" % (candidate_info["sha256"], sha256_file(contract_copy)))

        # ---------------- device preflight, launch, boot, install, profile ---------------- #
        current_stage = "device_preflight"
        adb_proc, serials = adb_devices(ADB_PATH)
        if adb_proc.returncode != 0:
            raise StageError("preflight", "adb devices failed", "ADB_FAILED")
        if TARGET_SERIAL in serials:
            raise StageError("preflight", "%s already online; refusing to start a second device" % TARGET_SERIAL, "DEVICE_BUSY")
        if port_in_use(5554):
            raise StageError("preflight", "port 5554 already in use", "PORT_BUSY")
        try:
            import uiautomator2  # noqa: F401
        except Exception as exc:  # noqa: BLE001
            raise StageError("preflight", "uiautomator2 not importable: %r" % (exc,), "UIAUTOMATOR2_MISSING") from exc
        _write_json(run_dir / "preflight.json", {
            "checked_at": now_iso(), "python": {"executable": sys.executable, "version": sys.version},
            "target": {"avd": TARGET_AVD, "serial": TARGET_SERIAL, "emulator_args": list(EMULATOR_ARGS)},
            "adb_devices_before": serials, "port_5554_in_use": False,
            "contract": {"path": "oracle/input_contract_clean_reset.json", "sha256": sha256_file(contract_copy)},
            "reference_reset_after_xml": {"source": _rel(reference_reset_source), "sha256": sha256_file(reference_reset_source)},
            "candidate": {k: candidate_info[k] for k in ("sha256", "bytes", "line_count", "source_lines", "event_ids", "mock_candidate")},
            "ime_plan": request_obj["ime_plan"],
        })

        current_stage = "launch"
        summary["stages"]["launch"] = {"status": "RUNNING"}
        _write_json(run_dir / "summary.json", summary)
        session = launch_emulator(ADB_PATH, EMULATOR_PATH, run_dir)
        _log(run_dir, "emulator launched pid=%s args=%s" % (session.pid, session.args))
        boot = wait_for_boot(session, adb_path=ADB_PATH, timeout_seconds=360, poll_seconds=2.0, boot_log_path=run_dir / "boot_wait.log")
        avd_check = verify_avd_name(ADB_PATH, TARGET_SERIAL, TARGET_AVD, raw_path=run_dir / "raw" / "emu_avd_name_boot_verify.txt")
        summary["stages"]["launch"] = {"status": "PASS", "pid": session.pid, "args": session.args, "boot": boot, "avd_name_verified": avd_check["avd_name"], "evidence": ["launch.json", "boot_wait.log", "emulator_stdout.log", "emulator_stderr.log"]}
        _write_json(run_dir / "summary.json", summary)
        _log(run_dir, "boot completed in %.1fs; AVD=%s" % (boot["elapsed_seconds"], avd_check["avd_name"]))

        current_stage = "install"
        summary["stages"]["install"] = {"status": "RUNNING"}
        _write_json(run_dir / "summary.json", summary)
        install_record = install_apk(ADB_PATH, TARGET_SERIAL, run_dir, apk_path=apk_path)
        summary["stages"]["install"] = {"status": "PASS", "returncode": install_record["returncode"], "version_check": install_record["version_check"], "evidence": ["install_result.json", "raw/install_stdout.txt", "raw/install_stderr.txt", "raw/dumpsys_package_after_install.txt"]}
        _write_json(run_dir / "summary.json", summary)
        _log(run_dir, "install PASS: %s" % install_record["version_check"])

        current_stage = "profile"
        summary["stages"]["profile"] = {"status": "RUNNING"}
        _write_json(run_dir / "summary.json", summary)
        live_profile, profile_meta = collect_profile(ADB_PATH, TARGET_SERIAL, run_dir, raw_dir=run_dir / "raw", emulator_flags=list(EMULATOR_ARGS), avd_name=TARGET_AVD)
        profile_gate = dr.evaluate_profile_gate(baseline_profile, live_profile, baseline_source=str(baseline_profile_path), live_source=str(run_dir / "device_profile.json"))
        _write_json(run_dir / "profile_comparison.json", profile_gate)
        summary["stages"]["profile"] = {
            "status": "PASS" if profile_gate["match"] else "DEVICE_MISMATCH",
            "baseline_profile_hash": dr.BASELINE_PROFILE_HASH,
            "live_profile_own_hash": profile_gate["live_profile_own_hash"],
            "stable_fields_hash_live": profile_gate["stable_fields_hash_live"],
            "comparison": profile_gate["comparison"],
            "capture_meta": profile_meta,
            "note": "Profile gate collected BEFORE IME temporary setting; IME setting is recorded separately and is not part of device_profile stable fields.",
        }
        _write_json(run_dir / "summary.json", summary)
        _log(run_dir, "profile gate: match=%s stable_live=%s" % (profile_gate["match"], profile_gate["stable_fields_hash_live"]))
        if not profile_gate["match"]:
            fail("profile", "DEVICE_MISMATCH", "live device profile does not match frozen baseline; no reset/replay executed", status="DEVICE_MISMATCH", errors=[{"code": "DEVICE_MISMATCH", "message": "profile mismatch", "diff_fields": profile_gate["comparison"].get("diff_fields") or []}])
            raise StageError("profile", "DEVICE_MISMATCH", "DEVICE_MISMATCH")

        # ---------------- IME environment sanitation ---------------- #
        current_stage = "ime_environment"
        ime_env = _apply_ime_environment(run_dir, mode=args.ime_mode, desired_ime=args.desired_ime)
        summary["ime_environment"] = ime_env
        manifest["ime_environment"] = ime_env
        _write_json(run_dir / "manifest.json", manifest)
        _write_json(run_dir / "summary.json", summary)
        _log(run_dir, "IME environment: mode=%s before(show_ime=%s,default_ime=%s) after(show_ime=%s,default_ime=%s,cur=%s) ready=%s failures=%s" % (
            args.ime_mode,
            (ime_env.get("before") or {}).get("show_ime_with_hard_keyboard"),
            (ime_env.get("before") or {}).get("default_input_method"),
            (ime_env.get("after_apply") or {}).get("show_ime_with_hard_keyboard"),
            (ime_env.get("after_apply") or {}).get("default_input_method"),
            ((ime_env.get("after_apply") or {}).get("dumpsys") or {}).get("cur_ime"),
            ime_env.get("ready"), ime_env.get("ready_failures"),
        ))
        if args.ime_mode != "none" and not ime_env.get("ready"):
            fail("ime_environment", "IME_ENVIRONMENT_NOT_READY", "IME environment sanitation did not reach ready state: %s" % (ime_env.get("ready_failures") or []), status="PRECONDITION_MISSING")
            raise StageError("ime_environment", "IME_ENVIRONMENT_NOT_READY", "IME_ENVIRONMENT_NOT_READY")

        # ---------------- reset once + clean-reset binding gate ---------------- #
        current_stage = "reset"
        summary["stages"]["reset"] = {"status": "RUNNING"}
        _write_json(run_dir / "summary.json", summary)
        reset_before_state = dr.capture_device_state(run_dir, label="before", screenshot_path=run_dir / "reset" / "before.png", xml_path=run_dir / "reset" / "before.xml", state_path=run_dir / "reset_before_state.json")
        _write_json(run_dir / "reset_before_state.json", reset_before_state)
        _log(run_dir, "pre-reset state: top=%s lists=%s" % (reset_before_state.get("top_activity"), reset_before_state.get("list_titles")))
        reset_record = dr.run_reset_child(run_dir, reset_script=reset_script, preset_path=reset_preset)
        if not reset_record["success"]:
            raise StageError("reset", "reset wrapper failed rc=%s marker=%s timed_out=%s" % (reset_record["returncode"], reset_record["marker_restart_wiki_rename_ok"], reset_record["timed_out"]), "RESET_FAILED")
        reset_after_state = dr.capture_device_state(run_dir, label="after", screenshot_path=run_dir / "reset" / "after.png", xml_path=run_dir / "reset" / "after.xml", state_path=run_dir / "reset_after_state.json")
        _write_json(run_dir / "reset_after_state.json", reset_after_state)
        reset_record["before_state"] = "reset_before_state.json"
        reset_record["after_state"] = "reset_after_state.json"
        reset_record["post_state_lists"] = reset_after_state.get("list_titles") or []
        _write_json(run_dir / "reset" / "reset_result.json", reset_record)
        summary["stages"]["reset"] = {
            "status": "PASS", "returncode": reset_record["returncode"], "marker_restart_wiki_rename_ok": reset_record["marker_restart_wiki_rename_ok"],
            "marker_verify_3_lists": reset_record["marker_verify_3_lists"], "preset_sha256": reset_record["preset_sha256_before"],
            "preset_path": reset_record["preset_path"], "post_state_lists": reset_after_state.get("list_titles") or [],
            "before_state": "reset_before_state.json", "after_state": "reset_after_state.json", "duration_seconds": reset_record["duration_seconds"],
        }
        _write_json(run_dir / "summary.json", summary)
        _log(run_dir, "reset PASS rc=0 lists=%s; validating clean_reset contract against actual reset/after.xml" % (reset_after_state.get("list_titles") or []))

        current_stage = "clean_reset_binding"
        binding_report = crb.validate_clean_reset_binding(contract, run_dir / "reset" / "after.xml", run_dir=run_dir, evidence_path="reset/after.xml")
        _write_json(run_dir / "clean_reset_binding_validation.json", binding_report)
        summary["clean_reset_binding"] = binding_report
        manifest["clean_reset_binding_validation"] = {"path": "clean_reset_binding_validation.json", "valid": binding_report["valid"], "observed_titles": binding_report["observed_titles"], "target_row": binding_report["target_row"], "failure_codes": binding_report["failure_codes"]}
        _write_json(run_dir / "manifest.json", manifest)
        _write_json(run_dir / "summary.json", summary)
        _log(run_dir, "clean_reset binding valid=%s rows=%s target_row=%s failures=%s" % (
            binding_report["valid"], binding_report["observed_titles"], (binding_report.get("target_row") or {}).get("title"), binding_report["failure_codes"]))
        if not binding_report["valid"]:
            fail("clean_reset_binding", "CLEAN_RESET_BINDING_FAILED", "actual reset-after XML does not match clean-reset contract: %s" % binding_report["failure_codes"], status="PRECONDITION_MISSING", errors=[{"code": "CLEAN_RESET_BINDING_FAILED", "message": "reset-after XML binding validation failed", "failure_codes": binding_report["failure_codes"]}])
            raise StageError("clean_reset_binding", "CLEAN_RESET_BINDING_FAILED", "CLEAN_RESET_BINDING_FAILED")

        # Re-check IME after reset (reset must not have changed the keyboard setup).
        ime_after_reset = _read_ime_state(run_dir, "after_reset")
        ime_ready_after_reset, ime_failures_after_reset = _ime_ready(ime_after_reset, args.desired_ime) if args.ime_mode != "none" else (True, [])
        pre_replay_gate = {
            "schema": "llm-tr-lt12b-pre-replay-gate-1",
            "checked_at": now_iso(),
            "stage": "before_replayer_launch",
            "clean_reset_binding_valid": binding_report["valid"],
            "clean_reset_rows": binding_report["observed_titles"],
            "clean_reset_target_row": binding_report["target_row"],
            "ime_ready_after_reset": bool(ime_ready_after_reset),
            "ime_failures_after_reset": ime_failures_after_reset,
            "ime_after_reset": {"show_ime_with_hard_keyboard": ime_after_reset.get("show_ime_with_hard_keyboard"), "default_input_method": ime_after_reset.get("default_input_method"), "cur_ime": (ime_after_reset.get("dumpsys") or {}).get("cur_ime")},
            "ok_click_target": {"point": [842.0, 1060.0], "expected_resource_id": "android:id/button1", "expected_text": "OK"},
            "ok_bounds_precheck": {
                "available": False,
                "reason": "The rename dialog/OK button only exists after the candidate long-press + menu click inside the frozen Replayer. Pre-replay read-only checks cannot observe OK bounds without adding non-candidate UI actions (forbidden); this run does not perform any extra click. Gate conditions are clean target row beta + context alpha/gamma + IME ready; if replay_after later shows dialog-open/OK miss, the run is marked EXECUTION_UNRESOLVED/NOT_EVALUABLE and never blindly retried.",
            },
            "gate_passed": bool(binding_report["valid"] and (args.ime_mode == "none" or ime_ready_after_reset)),
            "no_extra_ui_actions_before_replayer": True,
        }
        _write_json(run_dir / "pre_replay_gate.json", pre_replay_gate)
        summary["pre_replay_gate"] = pre_replay_gate
        _log(run_dir, "pre-replay gate: binding_valid=%s ime_after_reset=%s failures=%s gate=%s" % (binding_report["valid"], ime_ready_after_reset, ime_failures_after_reset, pre_replay_gate["gate_passed"]))
        if not pre_replay_gate["gate_passed"]:
            fail("pre_replay_gate", "IME_CHANGED_AFTER_RESET", "IME environment no longer ready after reset: %s" % ime_failures_after_reset, status="PRECONDITION_MISSING")
            raise StageError("pre_replay_gate", "IME_CHANGED_AFTER_RESET", "IME_CHANGED_AFTER_RESET")

        # update request with actual gate/IME before replay
        request_obj["ime_environment_before_replay"] = {
            "mode": args.ime_mode,
            "desired_ime": args.desired_ime if args.ime_mode != "none" else None,
            "before": (ime_env.get("before") or {}),
            "after_apply": (ime_env.get("after_apply") or {}),
            "after_reset": ime_after_reset,
            "ready": pre_replay_gate["ime_ready_after_reset"],
        }
        request_obj["clean_reset_binding_validation"] = {"path": "clean_reset_binding_validation.json", "valid": binding_report["valid"], "observed_titles": binding_report["observed_titles"]}
        request_obj["pre_replay_gate"] = pre_replay_gate
        _write_json(run_dir / "request.json", request_obj)
        _write_json(run_dir / "summary.json", summary)
        _write_json(run_dir / "manifest.json", manifest)

        # ---------------- Replayer_Mode1 v8.1 ---------------- #
        current_stage = "replay"
        replay_started = True
        summary["stages"]["replay"] = {"status": "RUNNING"}
        _write_json(run_dir / "summary.json", summary)
        mismatch_log = run_dir / "raw" / "replay_mismatch.jsonl"
        replayer_process = dr.run_replayer_child(
            run_dir,
            version="8.1",
            candidate_path=run_dir / "candidate.jsonl",
            xml_dir=uploaded_package_dir / "xml",
            replayer_path=REPLAYER_PATH,
            vc_path=PLATFORM_VC_PATH,
            mismatch_log=mismatch_log,
        )
        summary["stages"]["replay"]["process"] = {k: replayer_process.get(k) for k in ("returncode", "timed_out", "duration_seconds", "stdout_file", "stderr_file", "legacy_result_path", "legacy_result_exists")}
        _write_json(run_dir / "summary.json", summary)

        # Capture post-replay state immediately.
        after_replay_state = dr.capture_device_state(
            run_dir, label="replay_after", screenshot_path=run_dir / "screenshots" / "replay_after.png",
            xml_path=run_dir / "xml" / "replay_after.xml", state_path=run_dir / "replay_after_state.json", settle_seconds=1.5,
        )
        _write_json(run_dir / "replay_after_state.json", after_replay_state)

        old_result_path = run_dir / replayer_process["legacy_result_path"]
        internal_path = run_dir / "raw" / "replayer_internal.json"
        runner_error = None
        if replayer_process.get("timed_out"):
            runner_error = "Replayer subprocess timed out"
        elif replayer_process.get("returncode") != 0:
            runner_error = "Replayer subprocess exited with rc=%s" % replayer_process.get("returncode")
        if old_result_path.is_file():
            try:
                old_result_raw = ra.parse_old_result(old_result_path)
            except Exception as exc:  # noqa: BLE001
                runner_error = runner_error or "legacy result parse failed: %r" % (exc,)
        elif not runner_error:
            runner_error = "legacy Replayer result missing"
        if internal_path.is_file():
            try:
                replayer_internal = json.loads(internal_path.read_text(encoding="utf-8"))
            except Exception as exc:  # noqa: BLE001
                runner_error = runner_error or "replayer internal evidence unreadable: %r" % (exc,)
        else:
            runner_error = runner_error or "replayer internal evidence missing"

        replay_after_xml = run_dir / "xml" / "replay_after.xml"
        replay_after_png = run_dir / "screenshots" / "replay_after.png"
        if not replay_after_xml.is_file():
            runner_error = runner_error or "replay_after.xml not captured"
        if old_result_raw is not None:
            summary["legacy_result_summary"] = ra.legacy_result_summary(old_result_raw)
            manifest["legacy_replayer_result"] = {
                "path": replayer_process.get("legacy_result_path"),
                "sha256": replayer_process.get("legacy_result_sha256"),
                "bytes": replayer_process.get("legacy_result_bytes"),
                "summary": summary["legacy_result_summary"],
                "bug_reproduced": old_result_raw.get("bug_reproduced"),
                "verdict_kind": old_result_raw.get("verdict_kind"),
                "legacy_only": True,
                "note": "Legacy Replayer_Mode1 v8.1 raw result kept verbatim; bug_reproduced/verdict_kind are NOT Oracle verdicts and are never copied into oracle_status/target_reproduced/violation_details.",
            }

        if runner_error or old_result_raw is None or replayer_internal is None or not replay_after_xml.is_file():
            errs = [{"code": "REPLAYER_RUNNER_FAILED", "message": runner_error or "Replayer did not produce complete evidence"}]
            raw_oracle = oracle.evaluate_wiki_rename(
                replay_after_xml if replay_after_xml.is_file() else run_dir / "reference" / "lt10_v81_reset_after_reference.xml",
                contract,
                "xml/replay_after.xml" if replay_after_xml.is_file() else "reference/lt10_v81_reset_after_reference.xml",
                run_dir=run_dir, screenshot_path="screenshots/replay_after.png" if replay_after_png.is_file() else None,
                execution_status="INFRA_ERROR", execution_context_note=runner_error or "Replayer evidence incomplete",
            )
            outcome_selected = dr.build_failure_outcome(candidate_info["events"], "INFRA_ERROR", "NOT_EXECUTED_INFRA_ERROR", errs)
            fail("replay", "REPLAYER_RUNNER_FAILED", runner_error or "Replayer evidence incomplete", status="INFRA_ERROR", errors=errs)
        else:
            replayer_outcome = ra.evaluate_replayer_outcome(candidate_info["events"], replayer_internal, old_result_raw)
            summary["stages"]["replay"]["replayer_outcome"] = {"execution_status": replayer_outcome["execution_status"], "events": len(replayer_outcome["events"]), "unresolved": len(replayer_outcome["unresolved_events"]), "skipped": len(replayer_outcome["skipped_events"]), "actual_action_count": replayer_outcome.get("actual_action_count")}
            raw_completed = oracle.evaluate_wiki_rename(
                replay_after_xml, contract, "xml/replay_after.xml", run_dir=run_dir,
                screenshot_path="screenshots/replay_after.png" if replay_after_png.is_file() else None,
                execution_status="COMPLETED",
            )
            binding = raw_completed.get("target_binding") or {}
            action_mismatch = bool(binding.get("dialog_open") and binding.get("action_target_mismatch"))
            if replayer_outcome["execution_status"] != "COMPLETED":
                raw_oracle = oracle.evaluate_wiki_rename(
                    replay_after_xml, contract, "xml/replay_after.xml", run_dir=run_dir,
                    screenshot_path="screenshots/replay_after.png" if replay_after_png.is_file() else None,
                    execution_status=replayer_outcome["execution_status"],
                    unresolved_events=replayer_outcome.get("unresolved_events") or [],
                    execution_context_note="Replayer outcome: %s" % replayer_outcome["execution_status"],
                )
                outcome_selected = {
                    "execution_status": replayer_outcome["execution_status"],
                    "events": replayer_outcome["events"],
                    "unresolved_events": replayer_outcome.get("unresolved_events") or [],
                    "skipped_events": replayer_outcome.get("skipped_events") or [],
                    "errors": replayer_outcome.get("errors") or [],
                    "input_event_count": replayer_outcome.get("input_event_count", 6),
                    "input_action_count": replayer_outcome.get("input_action_count", 4),
                    "actual_action_count": replayer_outcome.get("actual_action_count"),
                }
                fail("replay", "REPLAYER_EXECUTION_NOT_COMPLETED", "Replayer execution status: %s" % replayer_outcome["execution_status"], status=replayer_outcome["execution_status"])
            elif action_mismatch:
                raw_audit, unresolved_event = oracle.evaluate_lt10_audit_post_state(
                    replay_after_xml, contract, "xml/replay_after.xml", run_dir=run_dir,
                    screenshot_path="screenshots/replay_after.png" if replay_after_png.is_file() else None,
                )
                if unresolved_event is None:
                    raise StageError("replay", "action target mismatch observed but audit produced no unresolved event", "AUDIT_UNRESOLVED_MISSING")
                audit_events = _override_line37(replayer_outcome["events"], unresolved_event, contract)
                raw_oracle = raw_audit
                outcome_selected = {
                    "execution_status": "EXECUTION_UNRESOLVED",
                    "events": audit_events,
                    "unresolved_events": [unresolved_event],
                    "skipped_events": replayer_outcome.get("skipped_events") or [],
                    "errors": [],
                    "input_event_count": replayer_outcome.get("input_event_count", 6),
                    "input_action_count": replayer_outcome.get("input_action_count", 4),
                    "actual_action_count": None,
                }
                fail("replay", "ACTION_TARGET_MISMATCH", "line 37 expected OK but observed hit object is not OK; dialog remains open; marked EXECUTION_UNRESOLVED", status="EXECUTION_UNRESOLVED", errors=[{"code": "ACTION_TARGET_MISMATCH", "message": "line 37 click did not hit OK; see unresolved_events and oracle_result.json", "event_id": contract["target_action"]["event_id"]}])
            else:
                raw_oracle = raw_completed
                outcome_selected = {
                    "execution_status": "COMPLETED",
                    "events": replayer_outcome["events"],
                    "unresolved_events": [],
                    "skipped_events": replayer_outcome.get("skipped_events") or [],
                    "errors": replayer_outcome.get("errors") or [],
                    "input_event_count": replayer_outcome.get("input_event_count", 6),
                    "input_action_count": replayer_outcome.get("input_action_count", 4),
                    "actual_action_count": replayer_outcome.get("actual_action_count"),
                }
                _log(run_dir, "Replayer completed; independent Oracle classification: %s (target=%s, binding=%s)" % (raw_oracle.get("oracle_status"), raw_oracle.get("target_reproduced"), binding.get("status")))
        summary["stages"]["replay"]["status"] = "COMPLETED" if outcome_selected and outcome_selected["execution_status"] == "COMPLETED" else "FAILED_" + str(outcome_selected["execution_status"] if outcome_selected else "UNKNOWN")
        summary["stages"]["replay"]["execution_status"] = outcome_selected["execution_status"] if outcome_selected else None
        summary["execution_status"] = outcome_selected["execution_status"] if outcome_selected else None
        summary["oracle_status"] = raw_oracle.get("oracle_status") if raw_oracle else None
        summary["target_reproduced"] = raw_oracle.get("target_reproduced") if raw_oracle else None
        summary["violation_details"] = raw_oracle.get("violation_details") if raw_oracle else []
        summary["stages"]["replay"]["post_replay_state"] = {"top_activity": after_replay_state.get("top_activity"), "list_titles": after_replay_state.get("list_titles"), "errors": after_replay_state.get("errors")}
        write_json(run_dir / "summary.json", summary)
        _write_json(run_dir / "manifest.json", manifest)

    except StageError as exc:
        if failure is None:
            fail(exc.stage, exc.code, str(exc), status="PRECONDITION_MISSING" if exc.stage in ("ime_environment", "clean_reset_binding", "pre_replay_gate") else "INFRA_ERROR")
        write_text(run_dir / "failure_traceback.txt", traceback.format_exc())
    except Exception as exc:  # noqa: BLE001
        if failure is None:
            fail(current_stage, type(exc).__name__, str(exc), status="INFRA_ERROR")
        write_text(run_dir / "failure_traceback.txt", traceback.format_exc())
    finally:
        # Restore IME environment BEFORE stopping the emulator; always capture evidence.
        if session is not None:
            if ime_env is not None and ime_env.get("applied"):
                try:
                    ime_restore = _restore_ime_environment(run_dir, ime_env)
                    ime_env.update({"after_restore": ime_restore.get("after_restore"), "restored": ime_restore.get("restored"), "restore": ime_restore})
                except Exception as exc:  # noqa: BLE001
                    ime_restore = {"needed": True, "restored": False, "errors": [repr(exc)]}
                    ime_env["restored"] = False
                    ime_env["restore"] = ime_restore
                _log(run_dir, "IME restore: restored=%s errors=%s" % (ime_restore.get("restored"), ime_restore.get("errors")))
            elif ime_env is not None:
                ime_restore = {"needed": False, "restored": True, "reason": "IME settings were not changed"}
                ime_env["restored"] = True
                env_path = run_dir / "ime" / "ime_environment.json"
                if env_path.is_file():
                    try:
                        env_obj = json.loads(env_path.read_text(encoding="utf-8"))
                        env_obj["restored"] = True
                        env_obj["restore"] = ime_restore
                        _write_json(env_path, env_obj)
                    except Exception:
                        pass
            # Stop emulator and verify cleanup.
            try:
                stop_record = stop_emulator(session, ADB_PATH)
            except Exception as exc:  # noqa: BLE001
                stop_record = {"status": "failed_to_stop", "error": repr(exc)}
            time.sleep(2.0)
            initial_processes: List[str] = []
            serials_after: List[str] = []
            processes_after: List[str] = []
            deadline = time.monotonic() + 35.0
            while True:
                adb_proc_after, serials_after = adb_devices(ADB_PATH)
                processes_after = []
                try:
                    tasklist = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    for line in (tasklist.stdout or "").splitlines():
                        lower = line.lower()
                        if "qemu-system" in lower or "emulator" in lower:
                            processes_after.append(line.strip())
                except Exception as exc:  # noqa: BLE001
                    processes_after.append("tasklist-error: %r" % (exc,))
                if not initial_processes and processes_after:
                    initial_processes = list(processes_after)
                if not serials_after and not processes_after:
                    break
                if time.monotonic() >= deadline:
                    break
                time.sleep(1.0)
            stop_record.update({
                "adb_serials_after": serials_after,
                "initial_emulator_qemu_processes_after": initial_processes,
                "emulator_qemu_processes_after": processes_after,
                "clean": bool(stop_record.get("status") == "stopped" and not serials_after and not processes_after),
            })
            _write_json(run_dir / "emulator_stop.json", stop_record)
            cleanup = {
                "schema": "llm-tr-lt12b-cleanup-verification-1",
                "checked_at": now_iso(),
                "adb_devices_returncode": adb_proc_after.returncode,
                "adb_serials": serials_after,
                "port_5554_in_use": port_in_use(5554),
                "initial_emulator_qemu_processes_after": initial_processes,
                "emulator_qemu_processes_after": processes_after,
                "emulator_stop": {"status": stop_record.get("status"), "pid": stop_record.get("pid"), "adb_emu_kill": stop_record.get("adb_emu_kill")},
                "clean": bool(stop_record.get("status") == "stopped" and not serials_after and not port_in_use(5554) and not processes_after),
                "ime_restored": bool(ime_env.get("restored")) if ime_env else None,
            }
            _write_json(run_dir / "cleanup_verification.json", cleanup)
            summary["device_stop"] = stop_record
            summary["cleanup"] = cleanup
            summary["ime_environment"] = ime_env
            _log(run_dir, "emulator stop status=%s clean=%s serials=%s processes=%d ime_restored=%s" % (stop_record.get("status"), cleanup["clean"], serials_after, len(processes_after), cleanup.get("ime_restored")))
        # Update request/manifest/summary with IME restore + cleanup before final result.
        if ime_env is not None:
            manifest["ime_environment"] = ime_env
            summary["ime_environment"] = ime_env
        try:
            req_path = run_dir / "request.json"
            if req_path.is_file():
                req_obj = json.loads(req_path.read_text(encoding="utf-8"))
                req_obj["ime_environment_final"] = ime_env
                req_obj["ime_restore"] = ime_restore
                req_obj["cleanup"] = cleanup
                req_obj["device_stop"] = {"status": (stop_record or {}).get("status"), "pid": (stop_record or {}).get("pid")}
                req_obj["pre_replay_gate"] = pre_replay_gate
                req_obj["clean_reset_binding_validation_summary"] = {
                    "path": "clean_reset_binding_validation.json" if (run_dir / "clean_reset_binding_validation.json").is_file() else None,
                    "valid": bool(binding_report and binding_report.get("valid")),
                    "observed_titles": (binding_report or {}).get("observed_titles"),
                }
                write_json(req_path, req_obj)
        except Exception:
            pass
        if cleanup is not None:
            manifest["cleanup"] = cleanup
            manifest["emulator_stop"] = {"path": "emulator_stop.json", "sha256": sha256_file(run_dir / "emulator_stop.json"), "clean": stop_record.get("clean") if stop_record else None}
        if failure is not None:
            manifest["failure"] = failure
            summary["failure"] = failure
        write_json(run_dir / "manifest.json", manifest)
        write_json(run_dir / "summary.json", summary)

    # ---------------- final outcome/result assembly (device already stopped) ---------------- #
    try:
        if candidate_info is not None and contract is not None and contract_copy is not None:
            if outcome_selected is None:
                status = (failure or {}).get("execution_status") or "INFRA_ERROR"
                code = (failure or {}).get("code") or "UNKNOWN_FAILURE"
                msg = (failure or {}).get("message") or "attempt failed before replay outcome"
                errs = (failure or {}).get("errors") or [{"code": code, "message": msg}]
                # If IME failed before reset, no reset evidence exists; build failure ledger.
                outcome_selected = dr.build_failure_outcome(candidate_info["events"], status, "NOT_EXECUTED_%s" % status if status != "DEVICE_MISMATCH" else "DEVICE_MISMATCH", errs)
                raw_oracle = {
                    "schema": oracle.ORACLE_SCHEMA,
                    "oracle_version": oracle.ORACLE_VERSION,
                    "evaluated_at": now_iso(),
                    "trace_id": contract["trace_id"],
                    "contract": oracle.contract_identity(contract),
                    "evaluation_mode": "lt12b_pre_replay_failure",
                    "execution_status_context": status,
                    "oracle_status": "NOT_EVALUABLE",
                    "target_reproduced": None,
                    "violation_details": [],
                    "precondition_missing_events": [],
                    "unresolved_events": [],
                    "evidence": {},
                    "notes": [msg, "No target assertion is made for a pre-replay / execution failure."],
                }
            # Ensure replay log file exists.
            if not (run_dir / "replayer_stdout.log").is_file():
                write_text(run_dir / "replayer_stdout.log", "replayer was not executed in this attempt\n")
            # Ensure legacy summary key exists for tests/manifest even if replay did not run.
            if "legacy_replayer_result" not in manifest:
                manifest["legacy_replayer_result"] = {"present": False, "note": "No legacy Replayer raw result in this attempt; not an Oracle verdict."}
                manifest["legacy_replayer_result"].setdefault("bug_reproduced", None)
            manifest["ime_environment"] = ime_env or {"recorded": False, "restored": False, "applied": False}
            manifest["cleanup"] = cleanup or {"clean": False, "note": "emulator session not started or cleanup unavailable"}
            manifest["clean_reset_binding_validation"] = {
                "path": "clean_reset_binding_validation.json" if (run_dir / "clean_reset_binding_validation.json").is_file() else None,
                "valid": bool(binding_report and binding_report.get("valid")),
                "observed_titles": (binding_report or {}).get("observed_titles"),
                "target_row": (binding_report or {}).get("target_row"),
                "failure_codes": (binding_report or {}).get("failure_codes"),
            }
            manifest["pre_replay_gate"] = pre_replay_gate
            manifest["clean_reset_contract"] = {"path": "oracle/input_contract_clean_reset.json", "source_path": str(contract_source), "sha256": sha256_file(contract_copy), "contract_id": contract["contract_id"], "old_target_name": contract["old_target_name"], "expected_new_name": contract["expected_new_name"]}
            manifest["candidate_keep_sha256"] = candidate_info["candidate_keep_sha256"]
            manifest["candidate_trace_sha256"] = candidate_info["sha256"]
            manifest["mock_candidate"] = candidate_info["mock_candidate"]
            manifest["replayer"] = replayer_info
            manifest["replayer_legacy_vc_sha256"] = replayer_info["vc_sha256"] if replayer_info else None
            manifest["contract_hash"] = sha256_file(contract_copy)
            manifest["updated_at"] = now_iso()
            write_json(run_dir / "manifest.json", manifest)
            write_json(run_dir / "summary.json", summary)

            result, validation = finalize_result_bundle(
                run_dir=run_dir,
                run_id=run_id,
                outcome=outcome_selected,
                raw_oracle=raw_oracle or {},
                candidate_info=candidate_info,
                contract=contract,
                contract_path=contract_copy,
                baseline_profile_hash=dr.BASELINE_PROFILE_HASH,
                reset_preset_path=reset_preset,
                replayer_info=replayer_info or replayer_info_default(),
            )
            result_path = run_dir / "replay-result-1.json"
            summary["execution_status"] = result.get("execution_status")
            summary["oracle_status"] = result.get("oracle_status")
            summary["target_reproduced"] = result.get("target_reproduced")
            summary["violation_details"] = result.get("violation_details")
            summary["result_path"] = "replay-result-1.json"
            summary["schema_validation"] = validation
            manifest["replay_result"] = {"path": "replay-result-1.json", "sha256": sha256_file(result_path), "bytes": result_path.stat().st_size}
            manifest["schema_validation"] = {"path": "replay-result-1.schema_validation.json", "result": (validation or {}).get("result"), "schema_valid": (validation or {}).get("schema_valid"), "evidence_paths_valid": (validation or {}).get("evidence_paths_valid")}
            manifest["execution_status"] = result.get("execution_status")
            manifest["oracle_status"] = result.get("oracle_status")
            manifest["target_reproduced"] = result.get("target_reproduced")
            manifest["violation_details_count"] = len(result.get("violation_details") or [])
            manifest["unresolved_events"] = [e.get("event_id") for e in result.get("unresolved_events") or []]
            manifest["updated_at"] = now_iso()
            write_json(run_dir / "manifest.json", manifest)
    except Exception as exc:  # noqa: BLE001
        failure = failure or {"stage": "finalize", "code": type(exc).__name__, "message": str(exc), "execution_status": "INFRA_ERROR", "errors": [{"code": type(exc).__name__, "message": str(exc)}]}
        summary["errors"].append({"stage": "finalize", "code": type(exc).__name__, "message": str(exc)})
        write_text(run_dir / "failure_traceback.txt", traceback.format_exc())
        _log(run_dir, "FINALIZE ERROR: %r" % (exc,))

    # Final summary and return code.
    result_file = run_dir / "replay-result-1.json"
    if result_file.is_file():
        try:
            result_obj = json.loads(result_file.read_text(encoding="utf-8"))
            summary["execution_status"] = result_obj.get("execution_status")
            summary["oracle_status"] = result_obj.get("oracle_status")
            summary["target_reproduced"] = result_obj.get("target_reproduced")
            summary["violation_details"] = result_obj.get("violation_details")
            summary["result_path"] = "replay-result-1.json"
            if summary.get("status") == "RUNNING":
                if result_obj.get("execution_status") == "COMPLETED" and result_obj.get("oracle_status") in ("TARGET_VIOLATION", "NOT_REPRODUCED"):
                    summary["status"] = str(result_obj.get("oracle_status"))
                elif result_obj.get("execution_status") == "COMPLETED" and result_obj.get("oracle_status") == "PRECONDITION_MISSING":
                    summary["status"] = "PRECONDITION_MISSING"
                elif result_obj.get("execution_status") == "COMPLETED":
                    summary["status"] = "COMPLETED_" + str(result_obj.get("oracle_status"))
                else:
                    summary["status"] = "FAILED_" + str(result_obj.get("execution_status"))
        except Exception:
            pass
    elif summary.get("status") == "RUNNING":
        summary["status"] = "FAILED"
        summary.setdefault("failed_stage", current_stage)
    if summary.get("ime_environment") is not None and summary["ime_environment"].get("restored") is True:
        pass
    summary["finished_at"] = now_iso()
    summary["files"] = sorted(p.relative_to(run_dir).as_posix() for p in run_dir.rglob("*") if p.is_file())
    write_json(run_dir / "summary.json", summary)
    write_json(run_dir / "manifest.json", manifest)
    _log(run_dir, "LT-WO-12B attempt %s finished: status=%s execution_status=%s oracle_status=%s target=%s" % (args.attempt, summary.get("status"), summary.get("execution_status"), summary.get("oracle_status"), summary.get("target_reproduced")))
    print(json.dumps({
        "run_id": run_id,
        "attempt": args.attempt,
        "run_dir": str(run_dir),
        "status": summary.get("status"),
        "execution_status": summary.get("execution_status"),
        "oracle_status": summary.get("oracle_status"),
        "target_reproduced": summary.get("target_reproduced"),
        "violation_details_count": len(summary.get("violation_details") or []),
        "ime_before": (ime_env or {}).get("before", {}).get("show_ime_with_hard_keyboard") if ime_env else None,
        "ime_before_default": (ime_env or {}).get("before", {}).get("default_input_method") if ime_env else None,
        "ime_ready": (ime_env or {}).get("ready") if ime_env else None,
        "ime_restored": (ime_env or {}).get("restored") if ime_env else None,
        "clean_reset_binding_valid": (binding_report or {}).get("valid"),
        "cleanup_clean": (cleanup or {}).get("clean"),
        "schema_validation": (summary.get("schema_validation") or {}).get("result"),
        "failure": failure,
    }, ensure_ascii=False, indent=2))
    if result_file.is_file():
        try:
            result_obj = json.loads(result_file.read_text(encoding="utf-8"))
            return 0 if result_obj.get("oracle_status") == "TARGET_VIOLATION" and result_obj.get("execution_status") == "COMPLETED" else 1
        except Exception:
            return 1
    return 1


def replayer_adapter_run_id_ok(run_id: str) -> bool:
    return bool(re.fullmatch(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$", run_id or ""))


def replayer_info_default() -> Dict[str, Any]:
    try:
        return ra.verify_replayer_pair(REPLAYER_PATH, PLATFORM_VC_PATH, version="8.1")
    except Exception:
        return {"replayer_path": str(REPLAYER_PATH), "replayer_sha256": "eb226d009e52246fddbe06ea5362b9dca6b8d62e0362b912c0eac4321e7ae39b", "vc_path": str(PLATFORM_VC_PATH), "vc_sha256": "c03da2cc69158913d18469a97d7cf9cf25b5800d682d1e4aa93b7603c4323be4", "known_pair": True}


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        sys.exit(130)
