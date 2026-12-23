# -*- coding: utf-8 -*-
"""Formal real device replay entry (CLI-compatible with LocalReplayAdapter).

This module used to be the LT-WO-10 D6-D7 orchestrator whose independent Oracle
fields were fixed to NOT_EVALUABLE.  It is now the formal v8.1 replay entry used
by ``platform/backend/local_replay_adapter.py``:

    device_replay.py --version 8.1 --execute --run-id <id> \
        --package-cache-dir <pkg> --candidate-keep <json> \
        --baseline-profile <profile.json> --run-dir <runs/<id>>

All existing LocalReplayAdapter flags remain accepted unchanged.  New flags are
optional: ``--oracle-contract`` (default clean-reset contract),
``--reference-reset-xml``, ``--ime-mode`` and ``--desired-ime``.

Flow
----
1. Verify frozen APK / Replayer / VC / reset inputs and the baseline profile's
   LT-WO-07B stable-fields hash.  Generate ``candidate.jsonl`` dynamically from
   ``--candidate-keep`` + the uploaded package events: events must exist, be
   non-empty, ordered, duplicate-free and come from the uploaded package.  No
   hardcoded 6-event hash, line numbers or MonkeyStepsCount==18 (the earlier
   M3 6-event candidate still yields the same bytes/hash).
2. Offline clean-reset contract precheck against the reference reset-after XML.
3. Launch the selected target (default Pixel_9; Pixel_9_b via target auto-detection) / boot / install APK / verify version / collect live profile
   / compare to the frozen baseline.  Mismatch => DEVICE_MISMATCH fail-closed.
4. Temporarily set Gboard LatinIME + show_ime_with_hard_keyboard=1 (recorded,
   with original state restored after replay before emulator stop).
5. ONE reset via device_reset.py; validate actual reset/after.xml against the
   clean-reset contract (alpha/beta/gamma, target row, context, geometry),
   re-check IME readiness, write pre_replay_gate and fail closed before the
   Replayer on any gate failure.
6. Run Replayer_Mode1 v8.1 as a subprocess (legacy raw result kept verbatim).
   Capture replay_after XML/PNG and evaluate the INDEPENDENT Oracle on that XML
   using the contract; legacy ``bug_reproduced`` is never an Oracle input or
   output.  Action-target mismatch inside the candidate is EXECUTION_UNRESOLVED;
   completed dialog-open/binding failures are COMPLETED+PRECONDITION_MISSING.
7. Build events/oracle_result/evidence/replay-result-1, validate with Anaconda +
   jsonschema, record IME restore + cleanup verification, stop emulator and
   verify target serial/port/process cleanliness (never touching other AVDs).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

sys.dont_write_bytecode = True

DEVICE_DIR = Path(__file__).resolve().parent
REPO_ROOT = Path(__file__).resolve().parents[2]
if str(DEVICE_DIR) not in sys.path:
    sys.path.insert(0, str(DEVICE_DIR))


def _bootstrap_target_from_argv():
    """Select the named device target from --baseline-profile before imports.

    The platform backend invokes this script as a fresh process and already
    passes the uploaded package's profile.  Selecting the target here keeps
    existing LocalReplayAdapter invocations unchanged while making Pixel_9_b /
    emulator-5556 packages dispatch to the correct target automatically.
    """
    if __name__ != "__main__":
        return
    if os.environ.get("LLM_TR_DEVICE_TARGET"):
        return
    baseline = None
    argv = list(sys.argv[1:])
    for index, token in enumerate(argv):
        if token == "--baseline-profile" and index + 1 < len(argv):
            baseline = argv[index + 1]
            break
        if token.startswith("--baseline-profile="):
            baseline = token.split("=", 1)[1]
            break
    if not baseline:
        return
    try:
        from device_targets import detect_target_name_from_profile_path
        detected = detect_target_name_from_profile_path(baseline)
        if detected:
            os.environ["LLM_TR_DEVICE_TARGET"] = detected
    except Exception:
        return


_bootstrap_target_from_argv()

from device_common import (  # noqa: E402
    ADB_PATH,
    APK_REL,
    APK_SHA256,
    APP_PACKAGE,
    EMULATOR_ARGS,
    EMULATOR_PATH,
    EXPECTED_VERSION_CODE,
    EXPECTED_VERSION_NAME,
    PRESET_DB_PATH,
    PRESET_REL,
    PRESET_SHA256,
    RESET_OK_MARKERS,
    RESET_SCRIPT_PATH,
    RESET_SCRIPT_SHA256,
    RESET_VERIFY_PREFIX,
    TARGET_AVD,
    TARGET_NAME,
    TARGET_ORACLE_CONTRACT_PATH,
    TARGET_ORACLE_KIND,
    TARGET_PORT,
    TARGET_PROFILE_HASH,
    TARGET_PROFILE_PATH,
    TARGET_REFERENCE_RESET_XML,
    TARGET_SERIAL,
    DeviceSmokeError,
    adb_devices,
    now_iso,
    port_in_use,
    python_env,
    run_adb,
    run_command,
    sha256_file,
    write_json,
    write_text,
)
from device_app import install_apk  # noqa: E402
from device_lifecycle import (  # noqa: E402
    launch_emulator,
    preflight_target_environment,
    stop_emulator,
    verify_avd_name,
    wait_for_boot,
)
from device_profile import collect_profile, compute_profile_hash  # noqa: E402
from device_reset import verify_reset_inputs  # noqa: E402
from profile_compare import compare_profiles, stable_fields_hash  # noqa: E402
import replayer_adapter  # noqa: E402
import clean_reset_binding as clean_reset_binding  # noqa: E402
import independent_oracle as independent_oracle  # noqa: E402
import oracle_result as oracle_result  # noqa: E402
import ime_environment  # noqa: E402
from ime_environment import (  # noqa: E402,F401
    DEFAULT_IME_MODE,
    DESIRED_IME,
    IME_SHOW_SETTING,
    apply_ime_environment,
    build_restore_commands,
    ime_ready,
    read_ime_state,
    restore_ime_environment,
)

# ---------------------------------------------------------------------------
# Frozen inputs / reference values
# ---------------------------------------------------------------------------
DEFAULT_PACKAGE_CACHE = REPO_ROOT / "uploads" / "pkg_cfde57d5823e9a96"
DEFAULT_UPLOADED_PACKAGE_DIR = DEFAULT_PACKAGE_CACHE / "extracted"
DEFAULT_CANDIDATE_KEEP = REPO_ROOT / "runs" / "m3_upload_ui_v1" / "candidate_keep.json"
BASELINE_PROFILE_PATH = TARGET_PROFILE_PATH
REPLAY_SCHEMA_PATH = REPO_ROOT / "contracts" / "replay-result-1.schema.json"
ANACONDA_PYTHON = Path(r"D:\Anaconda\python.exe")
DEVICE_VALIDATOR = DEVICE_DIR / "validate_replay_result.py"
DEFAULT_ORACLE_CONTRACT_PATH = TARGET_ORACLE_CONTRACT_PATH
DEFAULT_REFERENCE_RESET_XML = TARGET_REFERENCE_RESET_XML

# Historical LT-WO-10 reference constants.  They are kept for backwards
# compatibility with existing tests/readers, but the formal candidate builder
# below does NOT enforce them: candidate content is derived dynamically from
# --candidate-keep + the uploaded package.
BASELINE_PROFILE_HASH = TARGET_PROFILE_HASH
BASELINE_PROFILE_FILE_SHA256 = "405773f6eb77f55a7a181c1d018a04d694ec2080098d499b2b82b9344df048e3"
SOURCE_STEPS_SHA256 = "7bc19cafc4656f84b32206fe6c2c93640b18a6fe5a96aa2384428984e3476e2a"
NORMALIZED_TRACE_SHA256 = "21bf1d6d5677ac414a436b7392014d14162c9dea3e40fa70fec01d274a1f8390"
SOURCE_MAP_SHA256 = "6964e2261ea37ccb44a102bd9e48f87880223981871bb6a339c98a94440a25a1"
CANDIDATE_TRACE_SHA256 = "7feb842305af8ea7b82190a40e15236c1ea10d8f10151f60660cea39f4bd9188"
CANDIDATE_TRACE_BYTES = 1467
CANDIDATE_TRACE_LINES = (33, 34, 35, 36, 37, 38)
EXPECTED_EVENT_COUNT = 6
EXPECTED_ACTION_COUNT = 4
DEFAULT_TASK = "LLM-TR"
# Backwards-compatible alias; runtime task comes from args.task / DEFAULT_TASK.
TASK = DEFAULT_TASK
FORMAL_ENTRY_VERSION = "llm-tr-formal-device-replay-1"

DEFAULT_RUN_IDS = {
    "8.1": "lt10_replay_v81_v1",
    "9.0": "lt10_replay_v90_v1",
}
FORMAL_DEFAULT_RUN_ID = "lt12c_device_replay_v81_v1"


class StageError(RuntimeError):
    def __init__(self, stage: str, message: str, code: str = "STAGE_ERROR") -> None:
        super().__init__(message)
        self.stage = stage
        self.code = code


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _utc_now_iso() -> str:
    return datetime.utcnow().isoformat(timespec="milliseconds") + "Z"


def _log(run_dir: Path, message: str) -> None:
    line = "[%s] %s" % (now_iso(), message)
    print(line, flush=True)
    try:
        with (Path(run_dir) / "run.log").open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(line + "\n")
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Candidate trace (dynamic from candidate_keep + uploaded package events)
# ---------------------------------------------------------------------------
from candidate_preparation import CandidatePreparationError  # noqa: E402
from candidate_preparation import build_candidate_trace as _build_candidate_trace_generic  # noqa: E402


def build_candidate_trace(
    *,
    uploaded_package_dir: Path,
    candidate_keep_path: Path,
    out_path: Path,
) -> Dict[str, Any]:
    """Build candidate.jsonl dynamically from --candidate-keep + upload events.

    Generic formal-entry rules: non-empty, existing events, source order, no
    duplicates, from uploaded package.  No fixed 6-event hash / lines 33-38 /
    MonkeyStepsCount==18 checks; the M3 6-event candidate still produces the
    same bytes and SHA-256.  See candidate_preparation.py for details.
    """
    try:
        return _build_candidate_trace_generic(
            uploaded_package_dir=uploaded_package_dir,
            candidate_keep_path=candidate_keep_path,
            out_path=out_path,
        )
    except CandidatePreparationError as exc:
        raise StageError("candidate", str(exc), exc.code) from exc


# ---------------------------------------------------------------------------
# Profile gate / stage gating
# ---------------------------------------------------------------------------
def evaluate_profile_gate(
    baseline_profile: Mapping[str, Any],
    live_profile: Mapping[str, Any],
    *,
    baseline_source: Optional[str] = None,
    live_source: Optional[str] = None,
) -> Dict[str, Any]:
    """Compare live profile with the frozen baseline; mismatch is fail-closed."""
    comparison = compare_profiles(
        baseline_profile,
        live_profile,
        baseline_source=baseline_source,
        live_source=live_source,
    )
    expected_hash = baseline_profile.get("profile_hash")
    live_own_hash = live_profile.get("profile_hash")
    stable_live = comparison.get("stable_fields_hash_live")
    stable_baseline = comparison.get("stable_fields_hash_baseline")
    # A frozen baseline may be either already stable-only (stored profile_hash ==
    # stable-fields hash, e.g. the old Pixel_9 profile) or the uploaded package's
    # original recorded profile (stored profile_hash includes captured_at/notes).
    # In the latter case the stored hash must still equal the recomputed full
    # profile hash; volatile metadata never weakens stable-field comparison.
    baseline_hash_valid = False
    if isinstance(expected_hash, str) and expected_hash:
        if expected_hash == stable_baseline:
            baseline_hash_valid = True
        else:
            try:
                baseline_hash_valid = expected_hash == compute_profile_hash(baseline_profile)
            except Exception:
                baseline_hash_valid = False
    matched = bool(
        comparison.get("match")
        and comparison.get("status") == "MATCH"
        and not comparison.get("diff_fields")
        and baseline_hash_valid
        and stable_baseline
        and stable_live == stable_baseline
    )
    return {
        "match": matched,
        "action": "CONTINUE" if matched else "DEVICE_MISMATCH_STOP",
        "baseline_profile_hash": expected_hash,
        "live_profile_own_hash": live_own_hash,
        "stable_fields_hash_baseline": stable_baseline,
        "stable_fields_hash_live": stable_live,
        "comparison": comparison,
        "ignored_fields": comparison.get("ignored_fields"),
        "checked_field_count": comparison.get("checked_field_count"),
    }


def run_stages_after_profile_gate(gate: Mapping[str, Any], *, reset_once, replay_once) -> Dict[str, Any]:
    """Only run reset/replay when the profile gate matched.

    Kept as a small pure orchestration helper so offline tests can prove that a
    DEVICE_MISMATCH never calls the reset or Replayer callbacks.
    """
    if not gate.get("match"):
        return {
            "stopped_at": "profile_gate",
            "execution_status": "DEVICE_MISMATCH",
            "reset_executed": False,
            "replay_executed": False,
            "reset_result": None,
            "replay_result": None,
        }
    reset_result = reset_once()
    replay_result = replay_once()
    return {
        "stopped_at": None,
        "execution_status": None,
        "reset_executed": True,
        "replay_executed": True,
        "reset_result": reset_result,
        "replay_result": replay_result,
    }


# ---------------------------------------------------------------------------
# Device state capture / reset / Replayer process helpers
# ---------------------------------------------------------------------------
def _extract_top_activity(dumpsys_text: str) -> str:
    candidates: List[str] = []
    for line in (dumpsys_text or "").splitlines():
        if "topResumedActivity" in line or "mResumedActivity" in line:
            match = re.search(r"u0\s+([^\s]+)", line)
            if match:
                candidates.append(match.group(1))
    return candidates[0] if candidates else ""


def _capture_ui_xml(xml_path: Path, label: str) -> List[str]:
    """Capture live UI hierarchy XML (ADB uiautomator dump, uiautomator2 fallback)."""
    errors: List[str] = []
    xml_path.parent.mkdir(parents=True, exist_ok=True)
    remote = "/sdcard/llmtr_%s.xml" % re.sub(r"[^A-Za-z0-9_.-]", "_", label)
    captured = False
    for attempt in range(1, 3):
        try:
            dump = run_adb(ADB_PATH, TARGET_SERIAL, ["shell", "uiautomator", "dump", remote], timeout=45)
            out = (dump.stdout or "") + (dump.stderr or "")
            if dump.returncode == 0 and ("dumped" in out.lower() or "UI hierchary" in out or "UI hierarchy" in out):
                pull = run_adb(ADB_PATH, TARGET_SERIAL, ["pull", remote, str(xml_path)], timeout=30)
                if pull.returncode == 0 and xml_path.is_file() and xml_path.stat().st_size > 0:
                    captured = True
                    break
                errors.append("uiautomator dump pulled failed: %s" % ((pull.stderr or pull.stdout or "").strip()[:200],))
            else:
                errors.append("uiautomator dump attempt %d: rc=%s %s" % (attempt, dump.returncode, out.strip()[:200]))
        except Exception as exc:  # noqa: BLE001
            errors.append("uiautomator dump attempt %d exception: %r" % (attempt, exc))
        time.sleep(1.0)
    try:
        run_adb(ADB_PATH, TARGET_SERIAL, ["shell", "rm", "-f", remote], timeout=15)
    except Exception:
        pass
    if not captured:
        try:
            import uiautomator2 as u2  # lazy import; only on device path

            device = u2.connect(TARGET_SERIAL)
            xml = device.dump_hierarchy()
            if xml:
                write_text(xml_path, xml)
                captured = True
                errors.append("captured via uiautomator2 fallback")
        except Exception as exc:  # noqa: BLE001
            errors.append("uiautomator2 fallback failed: %r" % (exc,))
    if not captured:
        errors.append("UI XML not captured")
    return errors


def capture_device_state(
    run_dir: Path,
    *,
    label: str,
    screenshot_path: Path,
    xml_path: Path,
    state_path: Path,
    settle_seconds: float = 1.0,
) -> Dict[str, Any]:
    """Capture top activity, screenshot, UI XML and list titles (best effort)."""
    run_dir = Path(run_dir).resolve()
    if settle_seconds:
        time.sleep(settle_seconds)
    errors: List[str] = []
    screenshot_path.parent.mkdir(parents=True, exist_ok=True)
    xml_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    activity_file = state_path.with_name(label + "_activity.txt")
    try:
        proc = run_adb(ADB_PATH, TARGET_SERIAL, ["shell", "dumpsys", "activity", "activities"], timeout=40)
        dumpsys_text = proc.stdout or ""
        write_text(activity_file, dumpsys_text)
        if proc.returncode != 0:
            errors.append("dumpsys activity rc=%s" % proc.returncode)
    except Exception as exc:  # noqa: BLE001
        dumpsys_text = ""
        errors.append("dumpsys activity failed: %r" % (exc,))
    top_activity = _extract_top_activity(dumpsys_text)

    try:
        screenshot = subprocess.run(
            [str(ADB_PATH), "-s", TARGET_SERIAL, "exec-out", "screencap", "-p"],
            capture_output=True,
            timeout=40,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if screenshot.returncode == 0 and screenshot.stdout[:4] == b"\x89PNG":
            screenshot_path.write_bytes(screenshot.stdout)
        else:
            errors.append("screencap failed rc=%s bytes=%d" % (screenshot.returncode, len(screenshot.stdout or b"")))
    except Exception as exc:  # noqa: BLE001
        errors.append("screencap exception: %r" % (exc,))

    errors.extend(_capture_ui_xml(xml_path, label))
    list_titles: List[str] = []
    if xml_path.is_file():
        try:
            xml_text = xml_path.read_text(encoding="utf-8", errors="replace")
            list_titles = re.findall(r'text="([^"]+)"[^>]*resource-id="[^"]*item_title[^"]*"', xml_text)
        except Exception as exc:  # noqa: BLE001
            errors.append("parse UI XML titles failed: %r" % (exc,))
    state = {
        "label": label,
        "captured_at": now_iso(),
        "top_activity": top_activity,
        "screenshot": screenshot_path.relative_to(run_dir).as_posix() if screenshot_path.is_file() else None,
        "ui_xml": xml_path.relative_to(run_dir).as_posix() if xml_path.is_file() else None,
        "activity_raw": activity_file.relative_to(run_dir).as_posix() if activity_file.is_file() else None,
        "list_titles": list_titles,
        "errors": errors,
    }
    write_json(state_path, state)
    return state


def run_reset_child(run_dir: Path, *, reset_script: Path, preset_path: Path, timeout_seconds: int = 600) -> Dict[str, Any]:
    """Run ``device_reset.py --execute`` once using package paths; record all output."""
    run_dir = Path(run_dir)
    reset_dir = run_dir / "reset"
    reset_dir.mkdir(parents=True, exist_ok=True)
    stdout_path = reset_dir / "reset_stdout.log"
    stderr_path = reset_dir / "reset_stderr.log"
    before = verify_reset_inputs(script_path=reset_script, preset_path=preset_path)
    wrapper = DEVICE_DIR / "device_reset.py"
    command = [
        sys.executable, "-B", str(wrapper), "--execute",
        "--script-path", str(reset_script),
        "--preset-path", str(preset_path),
    ]
    env = python_env()
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    started_at = now_iso()
    started = time.monotonic()
    timed_out = False
    with stdout_path.open("w", encoding="utf-8", errors="replace") as out_fh, \
            stderr_path.open("w", encoding="utf-8", errors="replace") as err_fh:
        proc = subprocess.Popen(
            command,
            cwd=str(REPO_ROOT),
            env=env,
            stdout=out_fh,
            stderr=err_fh,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            returncode = proc.wait(timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            timed_out = True
            proc.kill()
            returncode = proc.wait()
    stdout = stdout_path.read_text(encoding="utf-8", errors="replace")
    stderr = stderr_path.read_text(encoding="utf-8", errors="replace")
    after = verify_reset_inputs(script_path=reset_script, preset_path=preset_path)
    marker = any(item in stdout for item in RESET_OK_MARKERS)
    lists_marker = any(
        RESET_VERIFY_PREFIX in line for line in stdout.splitlines()
    ) if RESET_VERIFY_PREFIX else False
    record = {
        "started_at": started_at,
        "finished_at": now_iso(),
        "duration_seconds": round(time.monotonic() - started, 2),
        "command": command,
        "returncode": returncode,
        "timed_out": timed_out,
        "marker_restart_wiki_rename_ok": marker,
        "marker_verify_3_lists": lists_marker,
        "success": bool(returncode == 0 and marker and not timed_out),
        "stdout_file": "reset/reset_stdout.log",
        "stderr_file": "reset/reset_stderr.log",
        "stdout_summary": {
            "line_count": len(stdout.splitlines()),
            "first_lines": stdout.splitlines()[:8],
            "last_lines": stdout.splitlines()[-15:],
        },
        "stderr_lines": stderr.splitlines()[-30:],
        "script_path": str(reset_script),
        "script_sha256_before": before["script_sha256"],
        "script_sha256_after": after["script_sha256"],
        "script_sha256_expected": RESET_SCRIPT_SHA256,
        "preset_path": str(preset_path),
        "preset_sha256_before": before["preset_sha256"],
        "preset_sha256_after": after["preset_sha256"],
        "preset_sha256_expected": PRESET_SHA256,
        "preset_path_source_default": str(PRESET_DB_PATH),
    }
    write_json(reset_dir / "reset_result.json", record)
    _log(run_dir, "reset finished rc=%s marker=%s lists=%s timed_out=%s duration=%.1fs"
         % (returncode, marker, lists_marker, timed_out, record["duration_seconds"]))
    return record


def run_replayer_child(
    run_dir: Path,
    *,
    version: str,
    candidate_path: Path,
    xml_dir: Path,
    replayer_path: Path,
    vc_path: Path,
    mismatch_log: Path,
    timeout_seconds: int = 900,
) -> Dict[str, Any]:
    """Run replayer_adapter.py as a child; capture stdout/stderr/exit/times."""
    run_dir = Path(run_dir)
    raw_dir = run_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    version_key = version.replace(".", "")
    old_result_path = raw_dir / ("replayer_result_v%s.json" % version_key)
    stdout_path = run_dir / "replayer_stdout.log"
    stderr_path = run_dir / "replayer_stderr.log"
    runner_meta_path = run_dir / "replayer_runner.json"
    internal_path = raw_dir / "replayer_internal.json"
    process_path = run_dir / "replayer_process.json"
    runner_script = DEVICE_DIR / "replayer_adapter.py"
    command = [
        sys.executable, "-B", str(runner_script),
        "--version", version,
        "--replayer-path", str(replayer_path),
        "--vc-path", str(vc_path),
        "--log-path", str(candidate_path),
        "--result-path", str(old_result_path),
        "--device-serial", TARGET_SERIAL,
        "--xml-dir", str(xml_dir),
        "--package-name", APP_PACKAGE,
        "--run-dir", str(run_dir),
        "--mismatch-log", str(mismatch_log),
        "--runner-meta-out", str(runner_meta_path),
        "--internal-out", str(internal_path),
        "--exempt-pairs-json", "[]",
        "--pos-click-steps-json", "[]",
        "--baseline-skip-steps-json", "null",
    ]
    if version == "9.0":
        # strict_identity stays default False; explicit in adapter kwargs.
        pass
    env = python_env()
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["KEA_REPLAY_MISMATCH_LOG"] = str(mismatch_log)
    env["KEA_ADB_PATH"] = str(ADB_PATH)
    env["KEA_DEVICE_SERIAL"] = TARGET_SERIAL
    env["KEA_TARGET_APP"] = APP_PACKAGE
    if TARGET_ORACLE_KIND == "markor_file_type_suffix":
        # LT-28: Markor's new-file dialog reopens with the soft IME only when
        # the fab tap follows the back press promptly; use pure recorded-
        # coordinate taps (with raw adb input tap) and a 1.0s inter-action
        # settle so the replay matches the record-time script timing.
        env["LLM_TR_SCRIPT_SETTLE_S"] = "1.0"
        env["LLM_TR_SCRIPT_PURE_COORD"] = "1"
        env["LLM_TR_REBASE_SPINNER_RID"] = "net.gsantner.markor:id/new_file_dialog__type"
    started_at = now_iso()
    started = time.monotonic()
    timed_out = False
    with stdout_path.open("w", encoding="utf-8", errors="replace") as out_fh, \
            stderr_path.open("w", encoding="utf-8", errors="replace") as err_fh:
        proc = subprocess.Popen(
            command,
            cwd=str(REPO_ROOT),
            env=env,
            stdout=out_fh,
            stderr=err_fh,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            returncode = proc.wait(timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            timed_out = True
            proc.kill()
            returncode = proc.wait()
    process = {
        "schema": "llm-tr-replayer-process-1",
        "started_at": started_at,
        "finished_at": now_iso(),
        "duration_seconds": round(time.monotonic() - started, 2),
        "command": command,
        "cwd": str(REPO_ROOT),
        "returncode": returncode,
        "timed_out": timed_out,
        "python": {"executable": sys.executable, "version": sys.version},
        "environment": {
            key: env.get(key)
            for key in (
                "PYTHONDONTWRITEBYTECODE", "PYTHONUNBUFFERED", "PYTHONIOENCODING",
                "KEA_REPLAY_MISMATCH_LOG", "KEA_ADB_PATH", "KEA_DEVICE_SERIAL", "KEA_TARGET_APP",
            )
        },
        "stdout_file": stdout_path.name,
        "stderr_file": stderr_path.name,
        "stdout_bytes": stdout_path.stat().st_size if stdout_path.is_file() else 0,
        "stderr_bytes": stderr_path.stat().st_size if stderr_path.is_file() else 0,
        "legacy_result_path": "raw/" + old_result_path.name,
        "legacy_result_exists": old_result_path.is_file(),
        "legacy_result_sha256": sha256_file(old_result_path) if old_result_path.is_file() else None,
        "legacy_result_bytes": old_result_path.stat().st_size if old_result_path.is_file() else None,
        "runner_meta_path": runner_meta_path.name,
        "runner_meta_exists": runner_meta_path.is_file(),
        "internal_path": "raw/" + internal_path.name,
        "internal_exists": internal_path.is_file(),
        "mismatch_log_path": "raw/" + mismatch_log.name,
        "mismatch_log_exists": mismatch_log.is_file(),
        "mismatch_log_sha256": sha256_file(mismatch_log) if mismatch_log.is_file() else None,
    }
    write_json(process_path, process)
    _log(run_dir, "replayer subprocess finished rc=%s timed_out=%s duration=%.1fs old_result=%s"
         % (returncode, timed_out, process["duration_seconds"], old_result_path.is_file()))
    return process


# ---------------------------------------------------------------------------
# Failure / result evidence helpers
# ---------------------------------------------------------------------------
def build_failure_outcome(
    candidate_events: Sequence[Mapping[str, Any]],
    execution_status: str,
    reason: str,
    errors: Sequence[Mapping[str, Any]],
) -> Dict[str, Any]:
    """Outcome ledger for a run that never reached Replayer execution."""
    events: List[Dict[str, Any]] = []
    skipped_events: List[Dict[str, Any]] = []
    for index, candidate in enumerate(candidate_events):
        boundary = candidate.get("boundary")
        is_action = boundary == "action"
        skip_reason = "PBT_BOUNDARY_ONLY" if not is_action else reason
        record = {
            "schema_version": "llm-tr-replay-event-ledger-1",
            "event_id": candidate.get("event_id"),
            "candidate_index": index,
            "source_line_1based": candidate.get("source_line_1based"),
            "event_type": candidate.get("event_type"),
            "replayer_type": candidate.get("replayer_type"),
            "boundary": boundary,
            "action": candidate.get("action"),
            "pbt_id": candidate.get("pbt_id"),
            "monkey_steps_count": candidate.get("monkey_steps_count"),
            "raw_line_sha256": candidate.get("raw_line_sha256"),
            "record_evidence_refs": candidate.get("record_evidence_refs") or {},
            "status": "SKIPPED",
            "replayer_exec_status": None,
            "reached": False,
            "confirmation": "not_reached",
            "confirmed_from": ["orchestrator_stage_gate"],
            "skip_reason": skip_reason,
            "unresolved_reason": None,
            "after_event_id": None,
            "actual_action": None,
            "locator": None,
            "live_evidence": None,
            "notes": ["replay was not executed; %s" % reason],
        }
        events.append(record)
        skipped_events.append({"event_id": candidate.get("event_id"), "reason": skip_reason, "after_event_id": None})
    return {
        "execution_status": execution_status,
        "events": events,
        "skipped_events": skipped_events,
        "unresolved_events": [],
        "errors": [dict(item) for item in errors],
        "input_event_count": len(candidate_events),
        "input_action_count": sum(1 for item in candidate_events if item.get("boundary") == "action"),
        "actual_action_count": 0,
    }


# ---------------------------------------------------------------------------
# Formal-entry gates / independent Oracle selection (pure helpers; re-exported)
# ---------------------------------------------------------------------------
from replay_gates import (  # noqa: E402,F401
    OracleSelectionError,
    build_pre_replay_oracle,
    evaluate_pre_replay_gate,
    resolve_oracle_selection,
)


def _write_events_jsonl(path: Path, events: Sequence[Mapping[str, Any]]) -> None:
    with Path(path).open("w", encoding="utf-8", newline="\n") as stream:
        for event in events:
            stream.write(json.dumps(replayer_adapter._safe_json(event), ensure_ascii=False, separators=(",", ":")) + "\n")


def _audit_replay_mismatch_log(path: Path) -> Optional[Dict[str, Any]]:
    """Count Replayer evidence verdicts (locator parity audit, not Oracle)."""
    path = Path(path)
    if not path.is_file():
        return None
    counts: Dict[str, int] = {}
    records = 0
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            records += 1
            verdict = str(record.get("verdict") or "UNKNOWN")
            counts[verdict] = counts.get(verdict, 0) + 1
    except Exception:
        return None
    return {
        "path": "raw/replay_mismatch.jsonl",
        "records": records,
        "verdict_counts": counts,
        "note": (
            "Replayer locator/parity evidence counts. STUCK_ABSENT/PARITY_UNVERIFIED/RELOCATED "
            "lines can be intermediate locator attempts for coordinate Script actions (v8.1/v9.0 "
            "recorded-coordinate fallback); they are retained as evidence and are not Oracle verdicts. "
            "Execution status is derived from Replayer events/exec_log and legacy result, not from these counts."
        ),
    }


def _copy_record_evidence(uploaded_package_dir: Path, candidate_events: Sequence[Mapping[str, Any]], run_dir: Path) -> Dict[str, Any]:
    """Copy record-time XML/screenshots referenced by the 6 candidate events."""
    run_dir = Path(run_dir)
    xml_dir = run_dir / "xml"
    shots_dir = run_dir / "screenshots"
    xml_dir.mkdir(parents=True, exist_ok=True)
    shots_dir.mkdir(parents=True, exist_ok=True)
    copied_xml: List[str] = []
    copied_shots: List[str] = []
    missing: List[str] = []
    for event in candidate_events:
        refs = event.get("record_evidence_refs") or {}
        for key in ("pre_xml", "post_xml", "pbt_start_xml", "pbt_end_xml"):
            rel = refs.get(key)
            if not rel:
                continue
            src = Path(uploaded_package_dir) / rel
            dst = xml_dir / Path(rel).name
            if src.is_file():
                if not dst.exists():
                    shutil.copy2(src, dst)
                rel_dst = dst.relative_to(run_dir).as_posix()
                if rel_dst not in copied_xml:
                    copied_xml.append(rel_dst)
            else:
                missing.append(rel)
        screenshot = refs.get("screenshot")
        if screenshot:
            rel = str(screenshot)
            if rel.startswith("screenshots/"):
                rel = rel[len("screenshots/"):]
            src = Path(uploaded_package_dir) / "screenshots" / Path(rel).name
            dst = shots_dir / Path(rel).name
            if src.is_file():
                if not dst.exists():
                    shutil.copy2(src, dst)
                rel_dst = dst.relative_to(run_dir).as_posix()
                if rel_dst not in copied_shots:
                    copied_shots.append(rel_dst)
            else:
                missing.append("screenshots/" + Path(rel).name)
    return {"xml_files": sorted(copied_xml), "screenshots": sorted(copied_shots), "missing": sorted(set(missing))}


def _ensure_file(path: Path, content: str = "") -> None:
    if not Path(path).is_file():
        write_text(path, content)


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
    ("preflight.json", "preflight"),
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
    ("raw/replayer_internal.json", "replayer_internal"),
    ("raw/replay_mismatch.jsonl", "replay_mismatch"),
    ("replayer_runner.json", "replayer_runner"),
    ("replayer_process.json", "replayer_process"),
    ("emulator_stop.json", "emulator_stop"),
    ("cleanup_verification.json", "cleanup_verification"),
    ("raw/replayer_result_v81.json", "legacy_replayer_result_v81"),
    ("raw/replayer_result_v90.json", "legacy_replayer_result_v90"),
]


def _available_evidence_files(run_dir: Path, version: str = "8.1") -> List[Tuple[str, str]]:
    """All stable evidence files present at result-build time.

    manifest.json / summary.json / replay-result-1* / schema reports are
    deliberately excluded: manifest+summary are rewritten after result assembly
    and must not have a stale hash in evidence.files.
    """
    files: List[Tuple[str, str]] = []
    for rel, kind in EVIDENCE_CANDIDATES:
        if (Path(run_dir) / rel).is_file():
            files.append((rel, kind))
    return files


def _build_evidence_block(run_dir: Path, version: str = "8.1") -> Dict[str, Any]:
    run_dir = Path(run_dir).resolve()
    device_profile = None
    if (run_dir / "device_profile_baseline.json").is_file():
        device_profile = "device_profile_baseline.json"
    elif (run_dir / "device_profile.json").is_file():
        device_profile = "device_profile.json"
    return replayer_adapter.build_evidence_block(
        run_dir,
        manifest="manifest.json",
        events="events.jsonl",
        oracle_result="oracle_result.json",
        replay_log="replayer_stdout.log",
        candidate_trace="candidate.jsonl" if (run_dir / "candidate.jsonl").is_file() else None,
        request="request.json" if (run_dir / "request.json").is_file() else None,
        device_profile=device_profile,
        reset_xml="reset/after.xml" if (run_dir / "reset" / "after.xml").is_file() else None,
        xml_dir="xml" if (run_dir / "xml").is_dir() else None,
        screenshots_dir="screenshots" if (run_dir / "screenshots").is_dir() else None,
        files=_available_evidence_files(run_dir, version=version),
    )


def finalize_result_bundle(
    *,
    run_dir: Path,
    run_id: str,
    version: str,
    outcome: Mapping[str, Any],
    raw_oracle: Mapping[str, Any],
    contract: Mapping[str, Any],
    contract_path: Path,
    candidate_info: Mapping[str, Any],
    hashes: Mapping[str, Any],
    versions: Mapping[str, Any],
    precondition_missing_events: Optional[Sequence[Mapping[str, Any]]] = None,
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    """Write raw Oracle/events/evidence and assemble replay-result-1.

    The raw Oracle is the independent Oracle output for the actual replay_after
    XML (or a NOT_EVALUABLE fail-closed record when replay never completed).
    Legacy Replayer bug_reproduced is never consulted here.
    """
    run_dir = Path(run_dir).resolve()
    write_json(run_dir / "oracle_result.json", raw_oracle)
    _write_events_jsonl(run_dir / "events.jsonl", outcome.get("events") or [])
    _ensure_file(run_dir / "replayer_stdout.log", "replayer was not executed in this attempt\n")
    if not (run_dir / "candidate.jsonl").is_file():
        (run_dir / "candidate.jsonl").write_bytes(Path(candidate_info["path"]).read_bytes())
    if not (run_dir / "request.json").is_file():
        write_json(run_dir / "request.json", {"schema": "llm-tr-replay-request-1", "run_id": run_id, "note": "placeholder"})
    if not (run_dir / "manifest.json").is_file():
        write_json(run_dir / "manifest.json", {"schema": "llm-tr-replay-evidence-manifest-1", "run_id": run_id, "version": version})
    evidence = _build_evidence_block(run_dir, version=version)
    result = oracle_result.result_from_oracle(
        run_id=run_id,
        execution_status=str(outcome["execution_status"]),
        oracle_evaluation=raw_oracle,
        evidence=evidence,
        versions=versions,
        hashes=hashes,
        unresolved_events=outcome.get("unresolved_events") or [],
        skipped_events=outcome.get("skipped_events") or [],
        errors=outcome.get("errors") or None,
        precondition_missing_events=precondition_missing_events,
        input_event_count=outcome.get("input_event_count"),
        input_action_count=outcome.get("input_action_count"),
        actual_action_count=outcome.get("actual_action_count"),
        run_dir=run_dir,
        verify_evidence=True,
    )
    replayer_adapter.validate_evidence_paths(result, run_dir)
    result_path = run_dir / "replay-result-1.json"
    write_json(result_path, result)
    validation = run_schema_validator(run_dir, result_path, REPLAY_SCHEMA_PATH)
    return result, validation


def run_schema_validator(run_dir: Path, result_path: Path, schema_path: Path) -> Optional[Dict[str, Any]]:
    """Validate replay-result-1 with Anaconda+jsonschema when available."""
    if not ANACONDA_PYTHON.is_file() or not DEVICE_VALIDATOR.is_file():
        return None
    report_path = run_dir / "replay-result-1.schema_validation.json"
    command = [
        str(ANACONDA_PYTHON), "-B", str(DEVICE_VALIDATOR),
        "--result", str(result_path),
        "--schema", str(schema_path),
        "--run-dir", str(run_dir),
        "--out", str(report_path),
    ]
    proc = run_command(command, timeout=120, cwd=REPO_ROOT)
    if proc.returncode != 0:
        print("[LT-WO-10] schema validator stderr: %s" % (proc.stderr or "").strip()[:1000], flush=True)
    if report_path.is_file():
        try:
            return json.loads(report_path.read_text(encoding="utf-8"))
        except Exception:
            return None
    return {"result": "FAILED", "error": (proc.stderr or proc.stdout or "").strip()[:1000]}


# ---------------------------------------------------------------------------
# CLI / main
# ---------------------------------------------------------------------------
def _discover_apk(uploaded_package_dir: Path) -> Path:
    """Locate the single uploaded APK (preferred frozen filename first)."""
    app_dir = Path(uploaded_package_dir) / "app"
    preferred = app_dir / "org.wikipedia.alpha-2.12.0-vc149.apk"
    if preferred.is_file():
        return preferred
    candidates = sorted(app_dir.glob("*.apk")) if app_dir.is_dir() else []
    if len(candidates) == 1:
        return candidates[0]
    if not candidates:
        raise StageError("preflight", "APK missing under %s" % app_dir, "APK_MISSING")
    raise StageError("preflight", "multiple APKs under %s: %s" % (app_dir, [p.name for p in candidates]), "APK_AMBIGUOUS")


def _discover_reset_script(uploaded_package_dir: Path) -> Path:
    """Resolve the reset script named by the package, with target-name fallback.

    The legacy package names it RestartWiki_rename.py; the 5556 tutorial
    package names it RestartWikiRename_bl291.py and declares that relative
    path in canonical.json.  Only files inside the uploaded package are
    accepted, and the selected file still has to match the active target's
    expected SHA-256 in preflight.
    """
    pkg = Path(uploaded_package_dir).resolve()
    restart_dir = pkg / "restart"
    ordered: List[Path] = []
    canonical_path = pkg / "canonical.json"
    if canonical_path.is_file():
        try:
            canonical = json.loads(canonical_path.read_text(encoding="utf-8"))
            rel = ((canonical.get("preconditions_and_reset") or {}).get("restart_script")
                   if isinstance(canonical, Mapping) else None)
            if rel:
                candidate = (pkg / str(rel)).resolve()
                candidate.relative_to(pkg)
                if candidate.is_file():
                    ordered.append(candidate)
        except Exception:
            pass
    for name in (
        RESET_SCRIPT_PATH.name,
        "RestartWiki_rename.py",
        "RestartWikiRename_bl291.py",
    ):
        candidate = (restart_dir / name).resolve()
        if candidate.is_file() and candidate not in ordered:
            ordered.append(candidate)
    if not ordered and restart_dir.is_dir():
        for candidate in sorted(restart_dir.glob("Restart*.py")):
            resolved = candidate.resolve()
            if resolved.is_file() and resolved not in ordered:
                ordered.append(resolved)
    if not ordered:
        raise StageError("preflight", "reset script missing under %s" % restart_dir, "RESET_SCRIPT_MISSING")
    return ordered[0]


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Formal real device replay entry (v8.1; LocalReplayAdapter-compatible CLI)"
    )
    # Existing LocalReplayAdapter arguments - names/meanings unchanged.
    parser.add_argument("--version", choices=sorted(DEFAULT_RUN_IDS), default="8.1")
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--execute", action="store_true", help="perform real device operations")
    parser.add_argument("--package-cache-dir", default=str(DEFAULT_PACKAGE_CACHE))
    parser.add_argument("--candidate-keep", default=str(DEFAULT_CANDIDATE_KEEP))
    parser.add_argument("--baseline-profile", default=str(BASELINE_PROFILE_PATH))
    parser.add_argument("--run-dir", default=None)
    # Existing optional LT-WO-10 flags retained.
    parser.add_argument("--replayer-path", default=None)
    parser.add_argument("--vc-path", default=None, help="defaults: uploaded/package VC for 8.1; v9.0 VC for 9.0")
    # Optional flags (never required by LocalReplayAdapter; existing CLI remains compatible).
    parser.add_argument("--task", default=None, help="task label propagated to request/manifest/summary/clean-reset validation; optional (default: neutral LLM-TR; no stale ticket ids)")
    parser.add_argument("--oracle-contract", default=None, help="independent Oracle input contract (default: active target's clean-reset contract)")
    parser.add_argument("--reference-reset-xml", default=None, help="offline reference reset-after XML for clean-reset contract precheck (default: active target's reference)")
    parser.add_argument("--ime-mode", choices=tuple(ime_environment.IME_MODES), default=DEFAULT_IME_MODE, help="run-specific IME sanitation mode (default: gboard-show-ime)")
    parser.add_argument("--desired-ime", default=DESIRED_IME, help="desired default/current IME for gboard-show-ime mode")
    parser.add_argument("--attempt-note", default="", help="free-form note recorded in request/summary")
    return parser


def _build_versions(version: str, replayer_info: Mapping[str, Any], contract: Mapping[str, Any]) -> Dict[str, Any]:
    known = replayer_adapter.KNOWN_REPLAYERS[version]
    return {
        "replayer_version": "%s (sha256=%s) [formal device replay entry]" % (known["label"], replayer_info["replayer_sha256"]),
        "oracle_version": (
            "independent-markor2199-file-type-suffix-oracle-1"
            if contract.get("oracle_kind") == "markor_file_type_suffix"
            else independent_oracle.ORACLE_VERSION
        ),
        "platform_version": replayer_adapter.PLATFORM_VERSION,
        "adapter_version": FORMAL_ENTRY_VERSION,
        "oracle_policy": "independent clean-reset Oracle on actual replay_after XML + contract; legacy Replayer bug_reproduced/verdict_kind never used",
        "reset_policy": "one reset per run via uploaded package %s + %s; no -wipe-data" % (RESET_SCRIPT_PATH.name, PRESET_DB_PATH.name),
        "agent_policy": "no-agent",
        "agent_model": None,
        "agent_prompt_version": None,
    }


def _build_hashes(
    *,
    candidate_info: Mapping[str, Any],
    baseline_profile_path: Path,
    baseline_file_sha256: str,
    uploaded_package_dir: Path,
    replayer_path: Path,
    vc_path: Path,
    preset_path: Path,
    contract_path: Path,
    request_path: Path,
) -> Dict[str, Any]:
    hashes: Dict[str, Any] = {
        "candidate_trace_sha256": candidate_info["sha256"],
        "device_profile_hash": BASELINE_PROFILE_HASH,
        "source_trace_sha256": candidate_info["steps_log_sha256"],
        "request_sha256": sha256_file(request_path),
        "app_apk_sha256": APK_SHA256,
        "reset_preset_sha256": sha256_file(preset_path),
        # Independent Oracle contract/rule file (not the legacy Replayer VC).
        "vc_sha256": sha256_file(contract_path),
    }
    if candidate_info.get("normalized_sha256"):
        hashes["normalized_trace_sha256"] = candidate_info["normalized_sha256"]
    return hashes


def _stop_and_verify_cleanup(
    run_dir: Path,
    session: Any,
    *,
    ime_restored: Optional[bool] = None,
    wait_seconds: float = 35.0,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Stop only the emulator launched by this invocation and verify cleanup."""
    run_dir = Path(run_dir)
    try:
        stop_record = stop_emulator(session, ADB_PATH)
    except Exception as exc:  # noqa: BLE001
        stop_record = {"status": "failed_to_stop", "error": repr(exc)}
    time.sleep(2.0)
    initial_processes: List[str] = []
    serials_after: List[str] = []
    processes_after: List[str] = []
    adb_rc: Optional[int] = None
    deadline = time.monotonic() + max(1.0, float(wait_seconds))
    while True:
        adb_proc, serials_after = adb_devices(ADB_PATH)
        adb_rc = adb_proc.returncode
        processes_after = []
        try:
            tasklist = subprocess.run(
                ["tasklist", "/FO", "CSV", "/NH"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            for line in (tasklist.stdout or "").splitlines():
                lower = line.lower()
                if "qemu-system" in lower or "emulator" in lower:
                    processes_after.append(line.strip())
        except Exception as exc:  # noqa: BLE001
            processes_after.append("tasklist-error: %r" % (exc,))
        if not initial_processes and processes_after:
            initial_processes = list(processes_after)
        target_serial_present = TARGET_SERIAL in serials_after
        our_process_alive = bool(
            session is not None
            and getattr(session, "proc", None) is not None
            and session.proc.poll() is None
        )
        target_port_busy = port_in_use(TARGET_PORT)
        if not target_serial_present and not our_process_alive and not target_port_busy:
            break
        if time.monotonic() >= deadline:
            break
        time.sleep(1.0)
    target_serial_present_after = TARGET_SERIAL in serials_after
    our_process_alive = bool(
        session is not None
        and getattr(session, "proc", None) is not None
        and session.proc.poll() is None
    )
    port_busy = port_in_use(TARGET_PORT)
    legacy_5554_busy = port_busy if TARGET_PORT == 5554 else port_in_use(5554)
    clean = bool(
        stop_record.get("status") == "stopped"
        and not target_serial_present_after
        and not port_busy
        and not our_process_alive
    )
    stop_record.update({
        "target_serial": TARGET_SERIAL,
        "target_port": TARGET_PORT,
        "adb_serials_after": serials_after,
        "target_serial_present_after": target_serial_present_after,
        "adb_devices_after_returncode": adb_rc,
        "initial_emulator_qemu_processes_after": initial_processes,
        "emulator_qemu_processes_after": processes_after,
        "target_port_in_use_after": port_busy,
        "port_5554_in_use_after": legacy_5554_busy,
        "cleanup_wait_seconds": wait_seconds,
        "clean": clean,
    })
    write_json(run_dir / "emulator_stop.json", stop_record)
    cleanup = {
        "schema": "llm-tr-lt12c-cleanup-verification-1",
        "checked_at": now_iso(),
        "target_serial": TARGET_SERIAL,
        "target_port": TARGET_PORT,
        "adb_devices_returncode": adb_rc,
        "adb_serials": serials_after,
        "target_serial_present_after": target_serial_present_after,
        "target_port_in_use": port_busy,
        "port_5554_in_use": legacy_5554_busy,
        "initial_emulator_qemu_processes_after": initial_processes,
        "emulator_qemu_processes_after": processes_after,
        "unrelated_emulator_processes_present": bool(processes_after),
        "emulator_stop": {
            "status": stop_record.get("status"),
            "pid": stop_record.get("pid"),
            "adb_emu_kill": stop_record.get("adb_emu_kill"),
        },
        "clean": clean,
        "ime_restored": ime_restored,
    }
    write_json(run_dir / "cleanup_verification.json", cleanup)
    return stop_record, cleanup


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _build_parser().parse_args(argv)
    task = clean_reset_binding.resolve_task(args.task)
    version = args.version
    run_id = args.run_id or {
        "8.1": FORMAL_DEFAULT_RUN_ID,
        "9.0": "lt12c_device_replay_v90_v1",
    }.get(version, DEFAULT_RUN_IDS.get(version))
    run_dir = Path(args.run_dir).resolve() if args.run_dir else (REPO_ROOT / "runs" / run_id)
    if not args.execute:
        print("refusing to touch the device without --execute (formal device replay entry)")
        return 2
    if not replayer_adapter.RUN_ID_RE.fullmatch(run_id or ""):
        print("ERROR: invalid run_id %r" % run_id)
        return 2
    if run_dir.exists():
        print("ERROR: run directory already exists; refusing to overwrite: %s" % run_dir)
        return 2
    if run_dir != (REPO_ROOT / "runs" / run_id):
        print("ERROR: run_dir must be runs/<run_id> under repository root")
        return 2

    run_dir.mkdir(parents=True, exist_ok=False)
    for sub in ("raw", "xml", "screenshots", "reset", "ime", "oracle", "reference"):
        (run_dir / sub).mkdir(parents=True, exist_ok=True)
    started_at = now_iso()
    _log(run_dir, "%s formal replay start: run_id=%s version=%s ime_mode=%s" % (task, run_id, version, args.ime_mode))

    summary: Dict[str, Any] = {
        "schema": "llm-tr-lt12c-replay-summary-1",
        "task": task,
        "entry": FORMAL_ENTRY_VERSION,
        "run_id": run_id,
        "version": version,
        "status": "RUNNING",
        "started_at": started_at,
        "run_dir": str(run_dir),
        "attempt_note": args.attempt_note,
        "mock_candidate": None,
        "candidate_trace_sha256": None,
        "candidate_lines": [],
        "candidate_events": None,
        "candidate_actions": None,
        "execution_status": None,
        "oracle_status": "NOT_EVALUABLE",
        "target_reproduced": None,
        "violation_details": [],
        "unresolved_events": [],
        "stages": {},
        "ime_environment": None,
        "clean_reset_contract_precheck": None,
        "clean_reset_binding": None,
        "pre_replay_gate": None,
        "legacy_result_summary": None,
        "result_path": None,
        "schema_validation": None,
        "device_stop": None,
        "cleanup": None,
        "errors": [],
    }
    manifest: Dict[str, Any] = {
        "schema": "llm-tr-replay-evidence-manifest-1",
        "task": task,
        "entry": FORMAL_ENTRY_VERSION,
        "run_id": run_id,
        "version": version,
        "created_at": started_at,
        "updated_at": started_at,
        "attempt_note": args.attempt_note,
        "mock_candidate": None,
        "no_real_llm": True,
        "target": {
            "name": TARGET_NAME,
            "avd": TARGET_AVD,
            "serial": TARGET_SERIAL,
            "port": TARGET_PORT,
        },
        "authorization": "%s: %s/%s (port %d) only; no -wipe-data; max 1 v8.1 attempt / 1 reset; no frozen Replayer/VC/candidate rewrite; existing runs untouched." % (task, TARGET_AVD, TARGET_SERIAL, TARGET_PORT),
        "notes": [
            "Candidate is derived dynamically from --candidate-keep + uploaded package events; mock_candidate reflects the keep document.",
            "Independent Oracle classifies the actual replay_after XML with the clean-reset contract; legacy Replayer bug_reproduced is kept only in raw/manifest legacy summary.",
            "IME sanitation is run-specific (Gboard LatinIME + show_ime_with_hard_keyboard=1) and restored before emulator stop; original values are recorded.",
        ],
    }
    write_json(run_dir / "summary.json", summary)
    write_json(run_dir / "manifest.json", manifest)

    package_cache = Path(args.package_cache_dir).resolve()
    uploaded_package_dir = package_cache / "extracted"
    candidate_keep = Path(args.candidate_keep).resolve()
    baseline_profile_path = Path(args.baseline_profile).resolve()
    contract_source = Path(args.oracle_contract).resolve() if args.oracle_contract else DEFAULT_ORACLE_CONTRACT_PATH.resolve()
    reference_reset_source = Path(args.reference_reset_xml).resolve() if args.reference_reset_xml else DEFAULT_REFERENCE_RESET_XML.resolve()
    contract_copy = run_dir / "oracle" / "input_contract_clean_reset.json"
    reference_copy = run_dir / "reference" / "lt10_v81_reset_after_reference.xml"
    reset_script = _discover_reset_script(uploaded_package_dir)
    preset_path = uploaded_package_dir / PRESET_REL
    known = replayer_adapter.KNOWN_REPLAYERS[version]
    replayer_path = Path(args.replayer_path).resolve() if args.replayer_path else known["replayer_path"]
    if args.vc_path:
        vc_path = Path(args.vc_path).resolve()
    elif version == "8.1":
        vc_path = uploaded_package_dir / "vc" / "violation_checks.py"
    else:
        vc_path = known["vc_path"]
    apk_path = uploaded_package_dir / APK_REL

    candidate_info: Optional[Dict[str, Any]] = None
    contract: Optional[Dict[str, Any]] = None
    baseline_obj: Optional[Dict[str, Any]] = None
    baseline_file_sha: Optional[str] = None
    replayer_info: Optional[Dict[str, Any]] = None
    reset_inputs: Optional[Dict[str, Any]] = None
    precheck: Optional[Dict[str, Any]] = None
    binding_report: Optional[Dict[str, Any]] = None
    pre_replay_gate: Optional[Dict[str, Any]] = None
    record_evidence: Optional[Dict[str, Any]] = None
    session = None
    ime_env: Optional[Dict[str, Any]] = None
    ime_restore: Optional[Dict[str, Any]] = None
    cleanup: Optional[Dict[str, Any]] = None
    stop_record: Optional[Dict[str, Any]] = None
    reset_record: Optional[Dict[str, Any]] = None
    replay_process: Optional[Dict[str, Any]] = None
    old_result_raw: Optional[Dict[str, Any]] = None
    replayer_outcome: Optional[Dict[str, Any]] = None
    selection: Optional[Dict[str, Any]] = None
    outcome_selected: Optional[Dict[str, Any]] = None
    raw_oracle: Optional[Dict[str, Any]] = None
    precondition_missing_events: Optional[List[Dict[str, Any]]] = None
    legacy_summary: Optional[Dict[str, Any]] = None
    failure: Optional[Dict[str, Any]] = None
    result: Optional[Dict[str, Any]] = None
    validation: Optional[Dict[str, Any]] = None
    replay_started = False
    current_stage = "preflight"

    def fail(stage: str, code: str, message: str, *, status: str = "INFRA_ERROR", errors: Optional[List[Dict[str, Any]]] = None) -> None:
        nonlocal failure
        failure = {
            "stage": stage,
            "code": code,
            "message": message,
            "execution_status": status,
            "errors": errors or [{"code": code, "message": message}],
        }
        summary["errors"].append({"stage": stage, "code": code, "message": message})
        _log(run_dir, "FAIL [%s/%s] status=%s: %s" % (stage, code, status, message))

    def _saved_page_state_snapshot() -> Dict[str, Any]:
        """Evidence about Saved-page rows vs. dialog-open replay_after state.

        When the rename dialog remains open, Android accessibility XML exposes
        the dialog window only; the Saved page underneath is not in that XML.
        The underlying Saved-page rows are therefore taken from reset/after.xml
        (no confirm/OK action was executed in the candidate) and are visually
        present behind the dialog in screenshots/replay_after.png.
        """
        reset_rows = None
        replay_rows = None
        try:
            p = run_dir / "reset_after_state.json"
            if p.is_file():
                reset_rows = json.loads(p.read_text(encoding="utf-8")).get("list_titles")
        except Exception:
            reset_rows = None
        try:
            p = run_dir / "replay_after_state.json"
            if p.is_file():
                replay_rows = json.loads(p.read_text(encoding="utf-8")).get("list_titles")
        except Exception:
            replay_rows = None
        obs = (raw_oracle or {}).get("post_state_observation") if isinstance(raw_oracle, Mapping) else None
        binding = (raw_oracle or {}).get("target_binding") if isinstance(raw_oracle, Mapping) else None
        obs_titles = obs.get("titles") if isinstance(obs, Mapping) else None
        dialog_open = obs.get("dialog_open") if isinstance(obs, Mapping) else None
        if dialog_open is None and isinstance(binding, Mapping):
            dialog_open = binding.get("dialog_open")
        target_action_id = None
        if isinstance(contract, Mapping):
            target_action_id = (contract.get("target_action") or {}).get("event_id")
        return {
            "reset_after_rows": reset_rows,
            "replay_after_xml_rows": obs_titles,
            "replay_after_state_list_titles": replay_rows,
            "replay_after_dialog_open": dialog_open,
            "expected_underlying_rows": reset_rows,
            "expected_underlying_rows_source": "reset/after.xml (Saved page before/after reset; no target confirm action executed)" if reset_rows is not None else None,
            "underlying_rows_note": (
                "If replay_after shows the rename dialog still open, accessibility XML exposes the dialog window only; "
                "the underlying Saved-page rows remain at reset-after state (reset/after.xml) and are visible dimmed behind "
                "the dialog in screenshots/replay_after.png. No OK/confirm action in the candidate means no rename commit."
            ),
            "reset_after_xml": "reset/after.xml" if (run_dir / "reset" / "after.xml").is_file() else None,
            "reset_after_screenshot": "reset/after.png" if (run_dir / "reset" / "after.png").is_file() else None,
            "replay_after_xml": "xml/replay_after.xml" if (run_dir / "xml" / "replay_after.xml").is_file() else None,
            "replay_after_screenshot": "screenshots/replay_after.png" if (run_dir / "screenshots" / "replay_after.png").is_file() else None,
            "target_action_present_in_candidate": (
                (target_action_id in {e.get("event_id") for e in (candidate_info.get("events") or [])})
                if (target_action_id and candidate_info) else None
            ),
        }

    def write_request_state() -> None:
        target_action_id = None
        target_action_present = None
        if isinstance(contract, Mapping):
            target_action_id = (contract.get("target_action") or {}).get("event_id")
            if candidate_info is not None:
                target_action_present = target_action_id in {e.get("event_id") for e in (candidate_info.get("events") or [])}
        request_obj = {
            "schema": "llm-tr-replay-request-1",
            "task": task,
            "entry": FORMAL_ENTRY_VERSION,
            "run_id": run_id,
            "version": version,
            "attempt_note": args.attempt_note,
            "mock_candidate": candidate_info["mock_candidate"] if candidate_info else None,
            "candidate_keep_path": str(candidate_keep),
            "candidate_keep_sha256": candidate_info["candidate_keep_sha256"] if candidate_info else None,
            "candidate_keep": candidate_info["candidate_keep"] if candidate_info else None,
            "candidate_trace": "candidate.jsonl",
            "candidate_trace_sha256": candidate_info["sha256"] if candidate_info else None,
            "candidate_trace_bytes": candidate_info["bytes"] if candidate_info else None,
            "candidate_lines": candidate_info["source_lines"] if candidate_info else [],
            "candidate_event_count": candidate_info["line_count"] if candidate_info else None,
            "candidate_action_count": candidate_info["action_count"] if candidate_info else None,
            "candidate_mock": candidate_info["mock_candidate"] if candidate_info else None,
            "candidate_source": candidate_info["candidate_keep_path"] if candidate_info else None,
            "candidate_derivation": candidate_info.get("derivation_policy") if candidate_info else None,
            "target_action_id": target_action_id,
            "target_action_present_in_candidate": target_action_present,
            "source_package": str(uploaded_package_dir),
            "source_steps_sha256": candidate_info["steps_log_sha256"] if candidate_info else None,
            "normalized_trace_sha256": candidate_info.get("normalized_sha256") if candidate_info else None,
            "source_map_sha256": candidate_info.get("source_map_sha256") if candidate_info else None,
            "replayer": replayer_info,
            "replayer_legacy_vc_sha256": replayer_info["vc_sha256"] if replayer_info else None,
            "vc_note": "Replayer subprocess uses frozen Replayer + package VC; independent Oracle uses the contract SHA-256 as hashes.vc_sha256.",
            "oracle_contract": {
                "source_path": str(contract_source),
                "copy_path": "oracle/input_contract_clean_reset.json",
                "sha256": sha256_file(contract_copy) if contract_copy.is_file() else None,
                "contract_id": contract.get("contract_id") if contract else None,
                "binding_profile": contract.get("binding_profile") if contract else None,
                "old_target_name": contract.get("old_target_name") if contract else None,
                "expected_new_name": contract.get("expected_new_name") if contract else None,
                "trace_id": contract.get("trace_id") if contract else None,
            },
            "reference_reset_xml": {
                "source_path": str(reference_reset_source),
                "copy_path": "reference/lt10_v81_reset_after_reference.xml",
                "sha256": sha256_file(reference_copy) if reference_copy.is_file() else None,
            },
            "reset": {
                "script_path": str(reset_script),
                "script_sha256": reset_inputs["script_sha256"] if reset_inputs else None,
                "preset_path": str(preset_path),
                "preset_sha256": reset_inputs["preset_sha256"] if reset_inputs else None,
                "max_resets_authorized": 1,
            },
            "device": {
                "avd_name": TARGET_AVD,
                "serial": TARGET_SERIAL,
                "emulator_flags": list(EMULATOR_ARGS),
                "apk_path": str(apk_path),
                "apk_sha256": APK_SHA256,
                "expected_version_name": EXPECTED_VERSION_NAME,
                "expected_version_code": EXPECTED_VERSION_CODE,
            },
            "baseline_profile": {
                "path": str(baseline_profile_path),
                "copy_path": "device_profile_baseline.json",
                "file_sha256": baseline_file_sha,
                "stable_fields_hash": BASELINE_PROFILE_HASH,
                "rule": "LT-WO-07B stable fields (captured_at/notes/profile_hash ignored); baseline file SHA is recorded but not required to equal a fixed file hash.",
            },
            "ime_plan": {
                "mode": args.ime_mode,
                "desired_ime": args.desired_ime if args.ime_mode != "none" else None,
                "keyboard_setting": IME_SHOW_SETTING,
                "desired_value": "1" if args.ime_mode != "none" else None,
                "record_before_after": True,
                "restore_after_replay": True,
                "note": "Run-specific environment sanitation; recorded here + ime/ime_environment.json + summary/manifest; not a device_profile stable field.",
            },
            "record_evidence": record_evidence,
            "clean_reset_contract_precheck": precheck,
            "clean_reset_binding_validation": {
                "path": "clean_reset_binding_validation.json" if binding_report is not None else None,
                "valid": binding_report.get("valid") if binding_report else None,
                "observed_titles": binding_report.get("observed_titles") if binding_report else None,
            },
            "pre_replay_gate": pre_replay_gate,
            "oracle_selection_mode": selection.get("mode") if selection else None,
            "oracle_selection_notes": selection.get("notes") if selection else None,
            "precondition_missing_events": selection.get("precondition_missing_events") if selection else None,
            "saved_page_state": _saved_page_state_snapshot(),
            "ime_environment_before_replay": ime_env if ime_env is not None else None,
            "ime_environment_final": ime_env,
            "ime_restore": ime_restore,
            "cleanup": cleanup,
            "device_stop": {"status": (stop_record or {}).get("status"), "pid": (stop_record or {}).get("pid")},
            "legacy_replayer_result": {
                "present": old_result_raw is not None,
                "summary": legacy_summary,
                "legacy_only": True,
                "oracle_authority": False,
            },
            "authorization": "%s: %s/%s (port %d) only; no -wipe-data; max 1 v8.1 attempt / 1 reset; no real LLM; frozen Replayer/VC/candidate bytes/contracts/existing runs unchanged." % (task, TARGET_AVD, TARGET_SERIAL, TARGET_PORT),
            "started_at": started_at,
        }
        write_json(run_dir / "request.json", request_obj)

    try:
        # ---------------- candidate preparation (dynamic; no hardcoded shape) ---------------- #
        current_stage = "candidate"
        summary["stages"]["candidate"] = {"status": "RUNNING"}
        try:
            candidate_info = build_candidate_trace(
                uploaded_package_dir=uploaded_package_dir,
                candidate_keep_path=candidate_keep,
                out_path=run_dir / "candidate.jsonl",
            )
        except StageError as exc:
            fail("candidate", exc.code, str(exc), status="PRECONDITION_MISSING", errors=[{"code": exc.code, "message": str(exc)}])
            summary["stages"]["candidate"] = {"status": "REJECTED", "code": exc.code}
            summary["status"] = "CANDIDATE_REJECTED"
            manifest["failure"] = failure
            write_json(run_dir / "summary.json", summary)
            write_json(run_dir / "manifest.json", manifest)
            _log(run_dir, "candidate rejected before any device operation: %s" % exc)
            print(json.dumps({"run_id": run_id, "status": "CANDIDATE_REJECTED", "code": exc.code, "message": str(exc)}, ensure_ascii=False, indent=2))
            return 2
        summary["mock_candidate"] = candidate_info["mock_candidate"]
        summary["candidate_trace_sha256"] = candidate_info["sha256"]
        summary["candidate_lines"] = candidate_info["source_lines"]
        summary["candidate_events"] = candidate_info["line_count"]
        summary["candidate_actions"] = candidate_info["action_count"]
        summary["stages"]["candidate"] = {
            "status": "PASS",
            "sha256": candidate_info["sha256"],
            "bytes": candidate_info["bytes"],
            "events": candidate_info["line_count"],
            "actions": candidate_info["action_count"],
            "source_lines": candidate_info["source_lines"],
            "mock_candidate": candidate_info["mock_candidate"],
            "derivation_policy": candidate_info.get("derivation_policy"),
        }
        manifest["candidate_trace_sha256"] = candidate_info["sha256"]
        manifest["candidate_keep_sha256"] = candidate_info["candidate_keep_sha256"]
        manifest["candidate_lines"] = candidate_info["source_lines"]
        manifest["candidate_line_count"] = candidate_info["line_count"]
        manifest["candidate_action_count"] = candidate_info["action_count"]
        manifest["mock_candidate"] = candidate_info["mock_candidate"]
        manifest["candidate_source"] = candidate_info["candidate_keep_path"]
        _log(run_dir, "candidate PASS: %d events (%d actions), lines=%s sha=%s mock=%s" % (
            candidate_info["line_count"], candidate_info["action_count"], candidate_info["source_lines"], candidate_info["sha256"], candidate_info["mock_candidate"]))
        write_json(run_dir / "summary.json", summary)
        write_json(run_dir / "manifest.json", manifest)

        # ---------------- preflight inputs / frozen hashes / offline contract precheck ---------------- #
        current_stage = "preflight"
        summary["stages"]["preflight"] = {"status": "RUNNING"}
        apk_path = _discover_apk(uploaded_package_dir)
        for label, path in (
            ("uploaded package dir", uploaded_package_dir),
            ("steps.log", uploaded_package_dir / "steps.log"),
            ("APK", apk_path),
            ("reset script", reset_script),
            ("preset db", preset_path),
            ("baseline profile", baseline_profile_path),
            ("candidate keep", candidate_keep),
            ("Replayer_Mode1", replayer_path),
            ("VC", vc_path),
            ("oracle contract", contract_source),
            ("reference reset-after XML", reference_reset_source),
        ):
            if not path.exists():
                raise StageError("preflight", "%s missing: %s" % (label, path), "INPUT_MISSING")
        if sha256_file(apk_path).lower() != APK_SHA256:
            raise StageError("preflight", "APK SHA-256 mismatch", "APK_HASH_MISMATCH")
        baseline_obj = json.loads(baseline_profile_path.read_text(encoding="utf-8"))
        if not isinstance(baseline_obj, dict):
            raise StageError("preflight", "baseline profile is not a JSON object", "BASELINE_PROFILE_INVALID")
        baseline_stable = stable_fields_hash(baseline_obj)
        if baseline_stable != BASELINE_PROFILE_HASH:
            raise StageError("preflight", "baseline stable-fields hash mismatch: %s" % baseline_stable, "BASELINE_PROFILE_HASH_MISMATCH")
        baseline_file_sha = sha256_file(baseline_profile_path)
        reset_inputs = verify_reset_inputs(script_path=reset_script, preset_path=preset_path)
        if reset_inputs["preset_sha256"] != PRESET_SHA256 or reset_inputs["script_sha256"] != RESET_SCRIPT_SHA256:
            raise StageError("preflight", "reset package hashes mismatch", "RESET_INPUT_HASH_MISMATCH")
        replayer_info = replayer_adapter.verify_replayer_pair(replayer_path, vc_path, version=version)
        if version == "8.1" and replayer_info["vc_sha256"] != "c03da2cc69158913d18469a97d7cf9cf25b5800d682d1e4aa93b7603c4323be4":
            raise StageError("preflight", "v8.1 baseline must use package/platform VC c03da2cc...", "VC_MIX_FORBIDDEN")
        shutil.copy2(candidate_keep, run_dir / "candidate_keep.json")
        shutil.copy2(baseline_profile_path, run_dir / "device_profile_baseline.json")
        shutil.copy2(contract_source, contract_copy)
        shutil.copy2(reference_reset_source, reference_copy)
        try:
            if TARGET_ORACLE_KIND == "markor_file_type_suffix":
                import markor_oracle
                contract = markor_oracle.load_contract(contract_copy)
            else:
                contract = independent_oracle.load_contract(contract_copy)
        except Exception as exc:  # noqa: BLE001
            raise StageError("preflight", "oracle contract invalid: %r" % (exc,), "ORACLE_CONTRACT_INVALID") from exc
        record_evidence = _copy_record_evidence(uploaded_package_dir, candidate_info["events"], run_dir)
        precheck = clean_reset_binding.validate_clean_reset_binding(
            contract, reference_copy, run_dir=run_dir, evidence_path="reference/lt10_v81_reset_after_reference.xml", task=task
        )
        write_json(run_dir / "clean_reset_contract_precheck.json", precheck)
        summary["clean_reset_contract_precheck"] = precheck
        manifest["clean_reset_contract"] = {
            "path": "oracle/input_contract_clean_reset.json",
            "source_path": str(contract_source),
            "sha256": sha256_file(contract_copy),
            "contract_id": contract.get("contract_id"),
            "binding_profile": contract.get("binding_profile"),
            "old_target_name": contract.get("old_target_name"),
            "expected_new_name": contract.get("expected_new_name"),
            "trace_id": contract.get("trace_id"),
        }
        manifest["reference_reset_after_xml_sha256"] = sha256_file(reference_copy)
        manifest["oracle_contract_precheck"] = precheck
        if not precheck.get("valid"):
            raise StageError("preflight", "clean-reset contract does not match reference reset-after XML: %s" % precheck.get("failure_codes"), "CLEAN_RESET_PRECHECK_FAILED")

        preflight_obj = {
            "checked_at": now_iso(),
            "task": task,
            "entry": FORMAL_ENTRY_VERSION,
            "python": {"executable": sys.executable, "version": sys.version},
            "argv": list(argv) if argv is not None else sys.argv[1:],
            "paths": {
                "package_cache": str(package_cache),
                "uploaded_package": str(uploaded_package_dir),
                "candidate_keep": str(candidate_keep),
                "baseline_profile": str(baseline_profile_path),
                "oracle_contract": str(contract_source),
                "reference_reset_xml": str(reference_reset_source),
                "replayer": str(replayer_path),
                "vc": str(vc_path),
                "reset_script": str(reset_script),
                "preset": str(preset_path),
            },
            "target": {"name": TARGET_NAME, "avd": TARGET_AVD, "serial": TARGET_SERIAL, "port": TARGET_PORT, "emulator_args": list(EMULATOR_ARGS)},
            "adb_devices_before": [],
            "target_port": TARGET_PORT,
            "target_port_in_use": False,
            "port_5554_in_use": False,
            "apk": {"path": str(apk_path), "sha256": sha256_file(apk_path), "expected_sha256": APK_SHA256, "version": "%s / %s" % (EXPECTED_VERSION_NAME, EXPECTED_VERSION_CODE)},
            "baseline_profile": {"path": str(baseline_profile_path), "file_sha256": baseline_file_sha, "stable_fields_hash": baseline_stable, "expected_stable_fields_hash": BASELINE_PROFILE_HASH},
            "candidate": {k: candidate_info[k] for k in ("sha256", "bytes", "line_count", "action_count", "source_lines", "event_ids", "mock_candidate", "candidate_keep_sha256")},
            "oracle_contract": {"path": str(contract_source), "sha256": sha256_file(contract_copy), "contract_id": contract.get("contract_id"), "binding_profile": contract.get("binding_profile")},
            "reference_reset_xml": {"path": str(reference_reset_source), "sha256": sha256_file(reference_copy)},
            "reference_precheck_valid": precheck.get("valid"),
            "replayer": replayer_info,
            "reset": reset_inputs,
            "ime_plan": {"mode": args.ime_mode, "desired_ime": args.desired_ime if args.ime_mode != "none" else None},
            "record_evidence": record_evidence,
        }
        write_json(run_dir / "preflight.json", preflight_obj)

        adb_proc, serials = adb_devices(ADB_PATH)
        if adb_proc.returncode != 0:
            raise StageError("preflight", "adb devices failed: %s" % (adb_proc.stderr or adb_proc.stdout), "ADB_FAILED")
        if TARGET_SERIAL in serials:
            raise StageError("preflight", "%s already online; refusing to start a second device" % TARGET_SERIAL, "DEVICE_BUSY")
        if port_in_use(TARGET_PORT):
            raise StageError("preflight", "port %d already in use; refusing to start %s" % (TARGET_PORT, TARGET_AVD), "PORT_BUSY")
        try:
            import uiautomator2  # noqa: F401
        except Exception as exc:  # noqa: BLE001
            raise StageError("preflight", "uiautomator2 not importable by this Python: %r" % (exc,), "UIAUTOMATOR2_MISSING") from exc
        if not ADB_PATH.is_file() or not EMULATOR_PATH.is_file():
            raise StageError("preflight", "adb/emulator binary missing", "TOOL_MISSING")

        write_request_state()
        manifest.update({
            "updated_at": now_iso(),
            "oracle_contract": manifest["clean_reset_contract"],
            "reference_reset_after_xml": {"path": "reference/lt10_v81_reset_after_reference.xml", "sha256": sha256_file(reference_copy)},
            "baseline_profile": {"path": "device_profile_baseline.json", "file_sha256": baseline_file_sha, "stable_fields_hash": BASELINE_PROFILE_HASH},
            "replayer": replayer_info,
            "replayer_legacy_vc_sha256": replayer_info["vc_sha256"],
            "reset": {"script_sha256": reset_inputs["script_sha256"], "preset_sha256": reset_inputs["preset_sha256"], "script_path": str(reset_script), "preset_path": str(preset_path)},
            "device_profile_hash": BASELINE_PROFILE_HASH,
            "device_profile_baseline_file": "device_profile_baseline.json",
            "record_evidence": record_evidence,
            "clean_reset_contract_precheck": precheck,
            "legacy_replayer_result": {"present": False, "note": "No legacy Replayer raw result yet; it is never an Oracle input."},
        })
        write_json(run_dir / "manifest.json", manifest)
        summary["stages"]["preflight"] = {
            "status": "PASS",
            "candidate_trace_sha256": candidate_info["sha256"],
            "candidate_trace_bytes": candidate_info["bytes"],
            "candidate_events": candidate_info["line_count"],
            "candidate_actions": candidate_info["action_count"],
            "candidate_source_lines": candidate_info["source_lines"],
            "mock_candidate": candidate_info["mock_candidate"],
            "apk_sha256": APK_SHA256,
            "baseline_profile_file_sha256": baseline_file_sha,
            "baseline_stable_fields_hash": BASELINE_PROFILE_HASH,
            "oracle_contract_sha256": sha256_file(contract_copy),
            "reference_precheck_valid": True,
            "replayer": replayer_info,
            "reset": reset_inputs,
            "record_evidence": record_evidence,
        }
        write_json(run_dir / "summary.json", summary)

        # ---------------- launch / boot / install / profile ---------------- #
        current_stage = "launch"
        summary["stages"]["launch"] = {"status": "RUNNING"}
        write_json(run_dir / "summary.json", summary)
        session = launch_emulator(ADB_PATH, EMULATOR_PATH, run_dir)
        _log(run_dir, "emulator launched pid=%s args=%s" % (session.pid, session.args))
        boot = wait_for_boot(session, adb_path=ADB_PATH, timeout_seconds=360, poll_seconds=2.0, boot_log_path=run_dir / "boot_wait.log")
        avd_check = verify_avd_name(ADB_PATH, TARGET_SERIAL, TARGET_AVD, raw_path=run_dir / "raw" / "emu_avd_name_boot_verify.txt")
        summary["stages"]["launch"] = {
            "status": "PASS", "pid": session.pid, "args": session.args, "boot": boot,
            "avd_name_verified": avd_check["avd_name"],
            "evidence": ["launch.json", "boot_wait.log", "emulator_stdout.log", "emulator_stderr.log"],
        }
        write_json(run_dir / "summary.json", summary)
        _log(run_dir, "boot completed in %.1fs; AVD=%s" % (boot["elapsed_seconds"], avd_check["avd_name"]))

        current_stage = "install"
        summary["stages"]["install"] = {"status": "RUNNING"}
        write_json(run_dir / "summary.json", summary)
        install_record = install_apk(ADB_PATH, TARGET_SERIAL, run_dir, apk_path=apk_path)
        summary["stages"]["install"] = {
            "status": "PASS", "returncode": install_record["returncode"], "version_check": install_record["version_check"],
            "evidence": ["install_result.json", "raw/install_stdout.txt", "raw/install_stderr.txt", "raw/dumpsys_package_after_install.txt"],
        }
        write_json(run_dir / "summary.json", summary)
        _log(run_dir, "install PASS: %s" % install_record["version_check"])

        current_stage = "profile"
        summary["stages"]["profile"] = {"status": "RUNNING"}
        write_json(run_dir / "summary.json", summary)
        live_profile, profile_meta = collect_profile(
            ADB_PATH, TARGET_SERIAL, run_dir,
            raw_dir=run_dir / "raw", emulator_flags=list(EMULATOR_ARGS), avd_name=TARGET_AVD,
        )
        gate = evaluate_profile_gate(
            baseline_obj, live_profile,
            baseline_source=str(baseline_profile_path), live_source=str(run_dir / "device_profile.json"),
        )
        write_json(run_dir / "profile_comparison.json", gate)
        summary["stages"]["profile"] = {
            "status": "PASS" if gate["match"] else "DEVICE_MISMATCH",
            "baseline_profile_hash": BASELINE_PROFILE_HASH,
            "baseline_file_sha256": baseline_file_sha,
            "live_profile_own_hash": gate["live_profile_own_hash"],
            "stable_fields_hash_live": gate["stable_fields_hash_live"],
            "comparison": gate["comparison"],
            "live_profile": "device_profile.json",
            "capture_meta": profile_meta,
            "note": "Profile collected BEFORE temporary IME sanitation; IME setting is run-specific and not a device_profile stable field.",
        }
        manifest["device"] = {
            "avd_name": TARGET_AVD, "serial": TARGET_SERIAL, "emulator_flags": list(EMULATOR_ARGS),
            "apk_path": str(apk_path), "apk_sha256": APK_SHA256,
            "installed_version": install_record["version_check"],
            "live_profile_own_hash": live_profile.get("profile_hash"),
            "profile_comparison": "profile_comparison.json",
            "profile_gate": "MATCH" if gate["match"] else "DEVICE_MISMATCH",
        }
        write_json(run_dir / "summary.json", summary)
        _log(run_dir, "profile gate: match=%s stable_live=%s" % (gate["match"], gate["stable_fields_hash_live"]))
        if not gate["match"]:
            diff_fields = gate["comparison"].get("diff_fields") or []
            fail(
                "profile", "DEVICE_MISMATCH",
                "live device profile does not match the frozen baseline; replay aborted before reset",
                status="DEVICE_MISMATCH",
                errors=[{
                    "code": "DEVICE_MISMATCH",
                    "message": "live device profile does not match frozen baseline; reset and replay were not executed",
                    "diff_fields": diff_fields,
                    "diffs": gate["comparison"].get("diffs") or [],
                }],
            )
            raise StageError("profile", "DEVICE_MISMATCH", "DEVICE_MISMATCH")

        # ---------------- IME sanitation (recorded; restored in finally) ---------------- #
        current_stage = "ime_environment"
        summary["stages"]["ime_environment"] = {"status": "RUNNING"}
        write_json(run_dir / "summary.json", summary)
        ime_env = apply_ime_environment(run_dir, mode=args.ime_mode, desired_ime=args.desired_ime)
        summary["ime_environment"] = ime_env
        manifest["ime_environment"] = ime_env
        write_json(run_dir / "manifest.json", manifest)
        write_json(run_dir / "summary.json", summary)
        _log(run_dir, "IME environment: mode=%s before(show_ime=%s,default_ime=%s,cur=%s) after(show_ime=%s,default_ime=%s,cur=%s) ready=%s failures=%s" % (
            args.ime_mode,
            (ime_env.get("before") or {}).get("show_ime_with_hard_keyboard"), (ime_env.get("before") or {}).get("default_input_method"), ((ime_env.get("before") or {}).get("dumpsys") or {}).get("cur_ime"),
            (ime_env.get("after_apply") or {}).get("show_ime_with_hard_keyboard"), (ime_env.get("after_apply") or {}).get("default_input_method"), ((ime_env.get("after_apply") or {}).get("dumpsys") or {}).get("cur_ime"),
            ime_env.get("ready"), ime_env.get("ready_failures"),
        ))
        if args.ime_mode != "none" and not ime_env.get("ready"):
            fail("ime_environment", "IME_ENVIRONMENT_NOT_READY", "IME environment sanitation did not reach ready state: %s" % (ime_env.get("ready_failures") or []), status="PRECONDITION_MISSING")
            raise StageError("ime_environment", "IME_ENVIRONMENT_NOT_READY", "IME_ENVIRONMENT_NOT_READY")
        summary["stages"]["ime_environment"] = {
            "status": "PASS" if (args.ime_mode == "none" or ime_env.get("ready")) else "FAILED",
            "mode": args.ime_mode,
            "ready": ime_env.get("ready"),
            "ready_failures": ime_env.get("ready_failures"),
            "before": {"show_ime_with_hard_keyboard": (ime_env.get("before") or {}).get("show_ime_with_hard_keyboard"), "default_input_method": (ime_env.get("before") or {}).get("default_input_method")},
            "after_apply": {"show_ime_with_hard_keyboard": (ime_env.get("after_apply") or {}).get("show_ime_with_hard_keyboard"), "default_input_method": (ime_env.get("after_apply") or {}).get("default_input_method"), "cur_ime": ((ime_env.get("after_apply") or {}).get("dumpsys") or {}).get("cur_ime")},
        }
        write_request_state()
        write_json(run_dir / "summary.json", summary)

        # ---------------- ONE reset + clean-reset binding + pre-replay gate ---------------- #
        current_stage = "reset"
        summary["stages"]["reset"] = {"status": "RUNNING"}
        write_json(run_dir / "summary.json", summary)
        before_state = capture_device_state(
            run_dir, label="before",
            screenshot_path=run_dir / "reset" / "before.png", xml_path=run_dir / "reset" / "before.xml",
            state_path=run_dir / "reset_before_state.json",
        )
        write_json(run_dir / "reset_before_state.json", before_state)
        _log(run_dir, "pre-reset state: top=%s lists=%s" % (before_state.get("top_activity"), before_state.get("list_titles")))
        reset_record = run_reset_child(run_dir, reset_script=reset_script, preset_path=preset_path)
        if not reset_record["success"]:
            fail("reset", "RESET_FAILED", "reset wrapper failed rc=%s marker=%s timed_out=%s" % (reset_record["returncode"], reset_record["marker_restart_wiki_rename_ok"], reset_record["timed_out"]), status="INFRA_ERROR")
            raise StageError("reset", "RESET_FAILED", "RESET_FAILED")
        after_state = capture_device_state(
            run_dir, label="after",
            screenshot_path=run_dir / "reset" / "after.png", xml_path=run_dir / "reset" / "after.xml",
            state_path=run_dir / "reset_after_state.json",
        )
        write_json(run_dir / "reset_after_state.json", after_state)
        reset_record["before_state"] = "reset_before_state.json"
        reset_record["after_state"] = "reset_after_state.json"
        reset_record["post_state_lists"] = after_state.get("list_titles") or []
        write_json(run_dir / "reset" / "reset_result.json", reset_record)
        summary["stages"]["reset"] = {
            "status": "PASS", "returncode": reset_record["returncode"],
            "marker_restart_wiki_rename_ok": reset_record["marker_restart_wiki_rename_ok"],
            "marker_verify_3_lists": reset_record["marker_verify_3_lists"],
            "preset_sha256": reset_record["preset_sha256_before"],
            "preset_path": reset_record["preset_path"],
            "before_state": "reset_before_state.json", "after_state": "reset_after_state.json",
            "post_state_lists": after_state.get("list_titles") or [],
            "evidence": ["reset/reset_result.json", "reset/reset_stdout.log", "reset/reset_stderr.log", "reset/before.xml", "reset/before.png", "reset/after.xml", "reset/after.png"],
        }
        _log(run_dir, "reset PASS rc=0 lists=%s" % (after_state.get("list_titles") or []))

        current_stage = "clean_reset_binding"
        binding_report = clean_reset_binding.validate_clean_reset_binding(
            contract, run_dir / "reset" / "after.xml", run_dir=run_dir, evidence_path="reset/after.xml", task=task
        )
        write_json(run_dir / "clean_reset_binding_validation.json", binding_report)
        summary["clean_reset_binding"] = binding_report
        manifest["clean_reset_binding_validation"] = {
            "path": "clean_reset_binding_validation.json",
            "valid": binding_report.get("valid"),
            "observed_titles": binding_report.get("observed_titles"),
            "target_row": binding_report.get("target_row"),
            "failure_codes": binding_report.get("failure_codes"),
        }
        _log(run_dir, "clean-reset binding valid=%s rows=%s target_row=%s failures=%s" % (
            binding_report.get("valid"), binding_report.get("observed_titles"), (binding_report.get("target_row") or {}).get("title"), binding_report.get("failure_codes")))

        current_stage = "pre_replay_gate"
        ime_after_reset = read_ime_state(run_dir, "after_reset")
        pre_replay_gate = evaluate_pre_replay_gate(
            binding_report=binding_report, ime_state=ime_after_reset,
            ime_mode=args.ime_mode, desired_ime=args.desired_ime, contract=contract,
        )
        write_json(run_dir / "pre_replay_gate.json", pre_replay_gate)
        summary["pre_replay_gate"] = pre_replay_gate
        manifest["pre_replay_gate"] = pre_replay_gate
        _log(run_dir, "pre-replay gate: binding_valid=%s ime_after_reset=%s failures=%s gate_passed=%s" % (
            pre_replay_gate.get("clean_reset_binding_valid"), pre_replay_gate.get("ime_ready_after_reset"), pre_replay_gate.get("ime_failures_after_reset"), pre_replay_gate.get("gate_passed")))
        if not pre_replay_gate.get("gate_passed"):
            if not binding_report.get("valid"):
                code, msg = "CLEAN_RESET_BINDING_FAILED", "actual reset-after XML does not match clean-reset contract: %s" % binding_report.get("failure_codes")
            else:
                code, msg = "PRE_REPLAY_GATE_FAILED", "pre-replay gate failed (IME/focus readiness): %s" % pre_replay_gate.get("failures")
            fail("pre_replay_gate", code, msg, status="PRECONDITION_MISSING", errors=[{"code": code, "message": msg, "failures": pre_replay_gate.get("failures") or [], "binding_failure_codes": binding_report.get("failure_codes") or [], "ime_failures": pre_replay_gate.get("ime_failures_after_reset") or []}])
            raise StageError("pre_replay_gate", code, code)

        summary["stages"]["clean_reset_binding"] = {"status": "PASS", "valid": True, "observed_titles": binding_report.get("observed_titles"), "target_row_title": (binding_report.get("target_row") or {}).get("title")}
        summary["stages"]["pre_replay_gate"] = {
            "status": "PASS", "gate_passed": True,
            "clean_reset_binding_valid": pre_replay_gate.get("clean_reset_binding_valid"),
            "ime_ready_after_reset": pre_replay_gate.get("ime_ready_after_reset"),
            "ime_failures_after_reset": pre_replay_gate.get("ime_failures_after_reset"),
            "ok_bounds_precheck_available": False,
        }
        write_request_state()
        write_json(run_dir / "manifest.json", manifest)
        write_json(run_dir / "summary.json", summary)

        # ---------------- Replayer subprocess (frozen) ---------------- #
        current_stage = "replay"
        replay_started = True
        summary["stages"]["replay"] = {"status": "RUNNING"}
        write_json(run_dir / "summary.json", summary)
        candidate_path = run_dir / "candidate.jsonl"
        xml_source_dir = uploaded_package_dir / "xml"
        mismatch_log = run_dir / "raw" / "replay_mismatch.jsonl"
        replay_process = run_replayer_child(
            run_dir, version=version, candidate_path=candidate_path, xml_dir=xml_source_dir,
            replayer_path=replayer_path, vc_path=vc_path, mismatch_log=mismatch_log,
        )
        summary["stages"]["replay"]["process"] = {
            k: replay_process.get(k)
            for k in ("returncode", "timed_out", "duration_seconds", "stdout_file", "stderr_file", "legacy_result_path", "legacy_result_exists")
        }
        write_json(run_dir / "summary.json", summary)

        after_replay_state = capture_device_state(
            run_dir, label="replay_after",
            screenshot_path=run_dir / "screenshots" / "replay_after.png",
            xml_path=run_dir / "xml" / "replay_after.xml",
            state_path=run_dir / "replay_after_state.json",
            settle_seconds=1.5,
        )
        write_json(run_dir / "replay_after_state.json", after_replay_state)

        old_result_path = run_dir / replay_process["legacy_result_path"]
        internal_path = run_dir / "raw" / "replayer_internal.json"
        runner_error = None
        if replay_process.get("timed_out"):
            runner_error = "Replayer subprocess timed out"
        elif replay_process.get("returncode") != 0:
            runner_error = "Replayer subprocess exited with rc=%s" % replay_process.get("returncode")
        if old_result_path.is_file():
            try:
                old_result_raw = replayer_adapter.parse_old_result(old_result_path)
            except Exception as exc:  # noqa: BLE001
                runner_error = runner_error or "legacy result parse failed: %r" % (exc,)
        elif not runner_error:
            runner_error = "legacy Replayer result missing"
        internal = None
        if internal_path.is_file():
            try:
                internal = json.loads(internal_path.read_text(encoding="utf-8"))
            except Exception as exc:  # noqa: BLE001
                internal = None
                runner_error = runner_error or "replayer internal evidence unreadable: %r" % (exc,)
        else:
            runner_error = runner_error or "replayer internal evidence missing"
        if old_result_raw is not None:
            legacy_summary = replayer_adapter.legacy_result_summary(old_result_raw)
            summary["legacy_result_summary"] = legacy_summary
            manifest["legacy_replayer_result"] = {
                "present": True,
                "path": replay_process.get("legacy_result_path"),
                "sha256": replay_process.get("legacy_result_sha256"),
                "bytes": replay_process.get("legacy_result_bytes"),
                "summary": legacy_summary,
                "bug_reproduced": old_result_raw.get("bug_reproduced"),
                "verdict_kind": old_result_raw.get("verdict_kind"),
                "legacy_only": True,
                "oracle_authority": False,
                "note": "Legacy Replayer_Mode1 result kept verbatim; bug_reproduced/verdict_kind are legacy only and are NOT copied into oracle_status/target_reproduced/violation_details. Independent Oracle uses only replay_after XML + contract.",
            }
        else:
            manifest["legacy_replayer_result"] = {"present": False, "bug_reproduced": None, "legacy_only": True, "oracle_authority": False, "note": "No legacy Replayer raw result; never an Oracle input."}
        manifest["replay_process"] = "replayer_process.json"
        manifest["replayer_runner"] = "replayer_runner.json"
        manifest["replayer_internal"] = "raw/replayer_internal.json"
        manifest["events"] = "events.jsonl"
        manifest["oracle_result"] = "oracle_result.json"
        manifest["post_replay_state"] = "replay_after_state.json"

        replay_after_xml = run_dir / "xml" / "replay_after.xml"
        if runner_error or old_result_raw is None or internal is None or not replay_after_xml.is_file():
            errs = [{"code": "REPLAYER_RUNNER_FAILED", "message": runner_error or "Replayer did not produce complete evidence"}]
            raw_oracle = build_pre_replay_oracle(contract, execution_status="INFRA_ERROR", reason=runner_error or "Replayer evidence incomplete", stage="replay")
            outcome_selected = build_failure_outcome(candidate_info["events"], "INFRA_ERROR", "NOT_EXECUTED_INFRA_ERROR", errs)
            selection = {
                "execution_status": "INFRA_ERROR", "mode": "replayer_runner_failed",
                "outcome": outcome_selected, "raw_oracle": raw_oracle,
                "precondition_missing_events": None, "notes": [runner_error or "Replayer evidence incomplete"],
            }
            fail("replay", "REPLAYER_RUNNER_FAILED", runner_error or "Replayer evidence incomplete", status="INFRA_ERROR", errors=errs)
        else:
            replayer_outcome = replayer_adapter.evaluate_replayer_outcome(candidate_info["events"], internal, old_result_raw)
            summary["stages"]["replay"]["replayer_outcome"] = {
                "execution_status": replayer_outcome["execution_status"],
                "events": len(replayer_outcome["events"]),
                "unresolved": len(replayer_outcome["unresolved_events"]),
                "skipped": len(replayer_outcome["skipped_events"]),
                "actual_action_count": replayer_outcome.get("actual_action_count"),
                "input_event_count": replayer_outcome.get("input_event_count"),
                "input_action_count": replayer_outcome.get("input_action_count"),
            }
            try:
                selection = resolve_oracle_selection(
                    replayer_outcome=replayer_outcome,
                    candidate_events=candidate_info["events"],
                    contract=contract,
                    run_dir=run_dir,
                    replay_after_xml="xml/replay_after.xml",
                    replay_after_png="screenshots/replay_after.png",
                )
            except Exception as exc:  # noqa: BLE001
                errs = [{"code": "ORACLE_SELECTION_FAILED", "message": repr(exc)}]
                raw_oracle = build_pre_replay_oracle(contract, execution_status="INFRA_ERROR", reason="independent Oracle selection failed: %r" % (exc,), stage="replay")
                outcome_selected = build_failure_outcome(candidate_info["events"], "INFRA_ERROR", "NOT_EXECUTED_INFRA_ERROR", errs)
                selection = {"execution_status": "INFRA_ERROR", "mode": "oracle_selection_failed", "outcome": outcome_selected, "raw_oracle": raw_oracle, "precondition_missing_events": None, "notes": [repr(exc)]}
                fail("replay", "ORACLE_SELECTION_FAILED", "independent Oracle selection failed: %r" % (exc,), status="INFRA_ERROR", errors=errs)
            else:
                raw_oracle = selection["raw_oracle"]
                outcome_selected = selection["outcome"]
                precondition_missing_events = selection.get("precondition_missing_events")
                manifest["oracle_selection_mode"] = selection.get("mode")
                manifest["oracle_selection_notes"] = selection.get("notes") or []
                manifest["target_action_present_in_candidate"] = selection.get("target_action_present")
                manifest["target_action_id"] = selection.get("target_action_id")
                manifest["precondition_missing_events"] = selection.get("precondition_missing_events") or []
                manifest["saved_page_state"] = _saved_page_state_snapshot()
                summary["target_action_present_in_candidate"] = selection.get("target_action_present")
                summary["oracle_selection_mode"] = selection.get("mode")
                summary["oracle_selection_notes"] = selection.get("notes") or []
                summary["saved_page_state"] = _saved_page_state_snapshot()
                _log(run_dir, "Replayer outcome=%s; Oracle selection mode=%s status=%s target=%s" % (
                    replayer_outcome["execution_status"], selection.get("mode"), raw_oracle.get("oracle_status"), raw_oracle.get("target_reproduced")))
        summary["stages"]["replay"]["status"] = (
            "COMPLETED" if outcome_selected and outcome_selected["execution_status"] == "COMPLETED" else "FAILED_" + str(outcome_selected["execution_status"] if outcome_selected else "UNKNOWN")
        )
        summary["stages"]["replay"]["execution_status"] = outcome_selected["execution_status"] if outcome_selected else None
        summary["stages"]["replay"]["oracle_status"] = raw_oracle.get("oracle_status") if raw_oracle else None
        summary["stages"]["replay"]["target_reproduced"] = raw_oracle.get("target_reproduced") if raw_oracle else None
        summary["stages"]["replay"]["unresolved_count"] = len(outcome_selected.get("unresolved_events") or []) if outcome_selected else None
        summary["stages"]["replay"]["skipped_count"] = len(outcome_selected.get("skipped_events") or []) if outcome_selected else None
        summary["stages"]["replay"]["post_replay_state"] = {
            "top_activity": after_replay_state.get("top_activity"),
            "list_titles": after_replay_state.get("list_titles"),
            "errors": after_replay_state.get("errors"),
        }
        summary["execution_status"] = outcome_selected["execution_status"] if outcome_selected else None
        summary["oracle_status"] = raw_oracle.get("oracle_status") if raw_oracle else None
        summary["target_reproduced"] = raw_oracle.get("target_reproduced") if raw_oracle else None
        summary["violation_details"] = raw_oracle.get("violation_details") if raw_oracle else []
        summary["unresolved_events"] = outcome_selected.get("unresolved_events") if outcome_selected else []
        parity_audit = _audit_replay_mismatch_log(mismatch_log)
        summary["replay_evidence_audit"] = parity_audit
        manifest["replay_evidence_audit"] = parity_audit
        write_request_state()
        write_json(run_dir / "manifest.json", manifest)
        write_json(run_dir / "summary.json", summary)

    except StageError as exc:
        if failure is None:
            status = "PRECONDITION_MISSING" if exc.stage in ("ime_environment", "clean_reset_binding", "pre_replay_gate") else ("DEVICE_MISMATCH" if exc.stage == "profile" else "INFRA_ERROR")
            fail(exc.stage, exc.code, str(exc), status=status)
        write_text(run_dir / "failure_traceback.txt", traceback.format_exc())
        _log(run_dir, "STAGE ERROR at %s: %s" % (exc.stage, exc))
    except Exception as exc:  # noqa: BLE001
        if failure is None:
            fail(current_stage, type(exc).__name__, str(exc), status="INFRA_ERROR")
        write_text(run_dir / "failure_traceback.txt", traceback.format_exc())
        _log(run_dir, "ERROR at %s: %r" % (current_stage, exc))
    finally:
        # IME restore FIRST, then stop the emulator launched by this invocation.
        if session is not None:
            if ime_env is not None:
                try:
                    ime_restore = restore_ime_environment(run_dir, ime_env)
                    ime_env = dict(ime_env)
                except Exception as exc:  # noqa: BLE001
                    ime_restore = {"needed": True, "restored": False, "errors": [repr(exc)]}
                    ime_env = dict(ime_env or {})
                    ime_env["restored"] = False
                    ime_env["restore"] = ime_restore
                _log(run_dir, "IME restore: restored=%s errors=%s" % ((ime_restore or {}).get("restored"), (ime_restore or {}).get("errors")))
            ime_restored_flag = bool(ime_env.get("restored")) if ime_env is not None else None
            stop_record, cleanup = _stop_and_verify_cleanup(run_dir, session, ime_restored=ime_restored_flag)
            summary["device_stop"] = stop_record
            summary["cleanup"] = cleanup
            _log(run_dir, "emulator stop status=%s clean=%s serials=%s processes=%d ime_restored=%s" % (
                stop_record.get("status"), cleanup.get("clean"), cleanup.get("adb_serials"), len(cleanup.get("emulator_qemu_processes_after") or []), ime_restored_flag))
        if ime_env is not None:
            summary["ime_environment"] = ime_env
            manifest["ime_environment"] = ime_env
        if cleanup is not None:
            manifest["cleanup"] = cleanup
            manifest["emulator_stop"] = {"path": "emulator_stop.json", "sha256": sha256_file(run_dir / "emulator_stop.json") if (run_dir / "emulator_stop.json").is_file() else None, "clean": stop_record.get("clean") if stop_record else None}
        if pre_replay_gate is not None:
            summary["pre_replay_gate"] = pre_replay_gate
            manifest["pre_replay_gate"] = pre_replay_gate
        if binding_report is not None:
            manifest["clean_reset_binding_validation"] = {
                "path": "clean_reset_binding_validation.json" if (run_dir / "clean_reset_binding_validation.json").is_file() else None,
                "valid": binding_report.get("valid"), "observed_titles": binding_report.get("observed_titles"),
                "target_row": binding_report.get("target_row"), "failure_codes": binding_report.get("failure_codes"),
            }
        if failure is not None:
            manifest["failure"] = failure
            summary["failure"] = failure
        try:
            snapshot = _saved_page_state_snapshot()
            manifest["saved_page_state"] = snapshot
            summary["saved_page_state"] = snapshot
            if selection is not None:
                manifest["target_action_present_in_candidate"] = selection.get("target_action_present")
                manifest["oracle_selection_mode"] = selection.get("mode")
                manifest["oracle_selection_notes"] = selection.get("notes") or []
                manifest["precondition_missing_events"] = selection.get("precondition_missing_events") or []
                summary["target_action_present_in_candidate"] = selection.get("target_action_present")
                summary["oracle_selection_mode"] = selection.get("mode")
                summary["oracle_selection_notes"] = selection.get("notes") or []
        except Exception:
            pass
        try:
            write_request_state()
        except Exception:
            pass
        write_json(run_dir / "manifest.json", manifest)
        write_json(run_dir / "summary.json", summary)

    # ---------------- after cleanup: fail-closed result / final result ---------------- #
    if session is None:
        # Pre-device failure (inputs/frozen hash/contract precheck/candidate errors were already handled).
        if failure is None:
            fail(current_stage, "PRE_DEVICE_FAILURE", "attempt failed before device launch")
        summary["status"] = "FAILED_PREFLIGHT"
        summary["failed_stage"] = (failure or {}).get("stage") or current_stage
        summary["finished_at"] = now_iso()
        summary["files"] = sorted(p.relative_to(run_dir).as_posix() for p in run_dir.rglob("*") if p.is_file())
        write_json(run_dir / "summary.json", summary)
        write_json(run_dir / "manifest.json", manifest)
        _log(run_dir, "%s failed before device launch: stage=%s code=%s" % (task, summary["failed_stage"], (failure or {}).get("code")))
        print(json.dumps({
            "run_id": run_id, "run_dir": str(run_dir), "status": summary["status"],
            "failed_stage": summary["failed_stage"], "failure": failure,
            "readme_note": "No device was started; invalid inputs/candidate/contract are rejected before any reset or Replayer run.",
        }, ensure_ascii=False, indent=2))
        return 2

    if selection is None:
        # Gate failure after device started (profile / IME / binding / pre-replay)
        # or unexpected post-replay failure before selection.
        status = (failure or {}).get("execution_status") or ("INFRA_ERROR" if replay_started else "PRECONDITION_MISSING")
        errs = (failure or {}).get("errors") or [{"code": (failure or {}).get("code") or "PRE_REPLAY_GATE_FAILED", "message": (failure or {}).get("message") or "fail-closed before Replayer"}]
        reason = (failure or {}).get("message") or "fail-closed before Replayer"
        outcome_selected = build_failure_outcome(
            candidate_info["events"], status,
            "DEVICE_MISMATCH" if status == "DEVICE_MISMATCH" else "NOT_EXECUTED_%s" % status,
            errs,
        )
        raw_oracle = build_pre_replay_oracle(contract, execution_status=status, reason=reason, stage=(failure or {}).get("stage") or current_stage)
        precondition_missing_events = None
        selection = {"execution_status": status, "mode": "post_device_fail_closed", "outcome": outcome_selected, "raw_oracle": raw_oracle, "precondition_missing_events": None}
        summary["stages"]["replay"] = {"status": "NOT_RUN_%s" % status, "execution_status": status}
        manifest["oracle_selection_mode"] = "post_device_fail_closed"
        manifest["oracle_selection_notes"] = [reason]

    try:
        write_request_state()
        manifest["updated_at"] = now_iso()
        manifest["execution_status_pre_result"] = outcome_selected["execution_status"] if outcome_selected else None
        write_json(run_dir / "manifest.json", manifest)
        hashes = _build_hashes(
            candidate_info=candidate_info,
            baseline_profile_path=baseline_profile_path,
            baseline_file_sha256=baseline_file_sha or "",
            uploaded_package_dir=uploaded_package_dir,
            replayer_path=replayer_path,
            vc_path=vc_path,
            preset_path=preset_path,
            contract_path=contract_copy,
            request_path=run_dir / "request.json",
        )
        versions = _build_versions(version, replayer_info or replayer_adapter.verify_replayer_pair(replayer_path, vc_path, version=version), contract or {})
        result, validation = finalize_result_bundle(
            run_dir=run_dir,
            run_id=run_id,
            version=version,
            outcome=outcome_selected or {},
            raw_oracle=raw_oracle or {},
            contract=contract or {},
            contract_path=contract_copy,
            candidate_info=candidate_info,
            hashes=hashes,
            versions=versions,
            precondition_missing_events=precondition_missing_events,
        )
        result_path = run_dir / "replay-result-1.json"
        summary["execution_status"] = result.get("execution_status")
        summary["oracle_status"] = result.get("oracle_status")
        summary["target_reproduced"] = result.get("target_reproduced")
        summary["violation_details"] = result.get("violation_details")
        summary["unresolved_events"] = result.get("unresolved_events") or []
        summary["precondition_missing_events"] = result.get("precondition_missing_events") or []
        summary["result_path"] = "replay-result-1.json"
        summary["schema_validation"] = validation
        summary["hashes"] = hashes
        summary["versions"] = versions
        manifest["hashes"] = hashes
        manifest["versions"] = versions
        manifest["replay_result"] = {"path": "replay-result-1.json", "sha256": sha256_file(result_path), "bytes": result_path.stat().st_size}
        manifest["schema_validation"] = {
            "path": "replay-result-1.schema_validation.json",
            "result": (validation or {}).get("result"),
            "schema_valid": (validation or {}).get("schema_valid"),
            "evidence_paths_valid": (validation or {}).get("evidence_paths_valid"),
        }
        manifest["execution_status"] = result.get("execution_status")
        manifest["oracle_status"] = result.get("oracle_status")
        manifest["target_reproduced"] = result.get("target_reproduced")
        manifest["violation_details"] = result.get("violation_details")
        manifest["unresolved_events"] = [item.get("event_id") for item in result.get("unresolved_events") or []]
        manifest["precondition_missing_events"] = result.get("precondition_missing_events") or []
        manifest["oracle_contract"] = manifest.get("clean_reset_contract")
        manifest["updated_at"] = now_iso()
        if result.get("execution_status") == "COMPLETED" and result.get("oracle_status") == "TARGET_VIOLATION":
            summary["status"] = "TARGET_VIOLATION"
        elif result.get("execution_status") == "COMPLETED" and result.get("oracle_status") == "NOT_REPRODUCED":
            summary["status"] = "NOT_REPRODUCED"
        elif result.get("execution_status") == "COMPLETED" and result.get("oracle_status") == "PRECONDITION_MISSING":
            summary["status"] = "PRECONDITION_MISSING"
        else:
            summary["status"] = "FAILED_" + str(result.get("execution_status"))
        _log(run_dir, "replay-result-1 written: execution_status=%s oracle_status=%s target=%s violation_details=%d unresolved=%d schema=%s" % (
            result.get("execution_status"), result.get("oracle_status"), result.get("target_reproduced"), len(result.get("violation_details") or []), len(result.get("unresolved_events") or []), (validation or {}).get("result")))
    except Exception as exc:  # noqa: BLE001
        failure = failure or {"stage": "finalize", "code": type(exc).__name__, "message": str(exc), "execution_status": "INFRA_ERROR", "errors": [{"code": type(exc).__name__, "message": str(exc)}]}
        summary["errors"].append({"stage": "finalize", "code": type(exc).__name__, "message": str(exc)})
        summary["status"] = "FINALIZE_ERROR"
        write_text(run_dir / "failure_traceback.txt", traceback.format_exc())
        _log(run_dir, "FINALIZE ERROR: %r" % (exc,))

    summary["finished_at"] = now_iso()
    summary["files"] = sorted(p.relative_to(run_dir).as_posix() for p in run_dir.rglob("*") if p.is_file())
    manifest["updated_at"] = now_iso()
    write_json(run_dir / "summary.json", summary)
    write_json(run_dir / "manifest.json", manifest)
    _log(run_dir, "%s finished: status=%s execution_status=%s oracle_status=%s target=%s" % (task,
        summary.get("status"), summary.get("execution_status"), summary.get("oracle_status"), summary.get("target_reproduced")))

    result_obj = None
    result_file = run_dir / "replay-result-1.json"
    if result_file.is_file():
        try:
            result_obj = json.loads(result_file.read_text(encoding="utf-8"))
        except Exception:
            result_obj = None
    schema_ok = bool(
        summary.get("schema_validation")
        and summary["schema_validation"].get("result") == "PASS"
        and summary["schema_validation"].get("schema_valid")
        and summary["schema_validation"].get("evidence_paths_valid")
    )
    cleanup_ok = bool(cleanup and cleanup.get("clean"))
    ime_ok = bool(ime_env is None or ime_env.get("restored") is True or (args.ime_mode == "none" and not (ime_env or {}).get("applied")))
    accepted = bool(result_obj is not None and schema_ok and cleanup_ok and ime_ok)
    print(json.dumps({
        "run_id": run_id,
        "version": version,
        "run_dir": str(run_dir),
        "status": summary.get("status"),
        "execution_status": summary.get("execution_status"),
        "oracle_status": summary.get("oracle_status"),
        "target_reproduced": summary.get("target_reproduced"),
        "violation_details_count": len(summary.get("violation_details") or []),
        "mock_candidate": summary.get("mock_candidate"),
        "candidate": {"sha256": summary.get("candidate_trace_sha256"), "lines": summary.get("candidate_lines"), "events": summary.get("candidate_events"), "actions": summary.get("candidate_actions")},
        "oracle_contract": {"sha256": sha256_file(contract_copy) if contract_copy.is_file() else None, "contract_id": (contract or {}).get("contract_id")},
        "ime": {
            "mode": args.ime_mode,
            "before": {"show_ime": ((ime_env or {}).get("before") or {}).get("show_ime_with_hard_keyboard"), "default": ((ime_env or {}).get("before") or {}).get("default_input_method")},
            "after_apply": {"show_ime": ((ime_env or {}).get("after_apply") or {}).get("show_ime_with_hard_keyboard"), "default": ((ime_env or {}).get("after_apply") or {}).get("default_input_method")},
            "ready": (ime_env or {}).get("ready"),
            "restored": (ime_env or {}).get("restored"),
            "after_restore": {"show_ime": ((ime_env or {}).get("after_restore") or {}).get("show_ime_with_hard_keyboard"), "default": ((ime_env or {}).get("after_restore") or {}).get("default_input_method")},
        },
        "clean_reset_binding_valid": (binding_report or {}).get("valid"),
        "pre_replay_gate_passed": (pre_replay_gate or {}).get("gate_passed"),
        "cleanup": {"clean": cleanup_ok, "adb_serials": (cleanup or {}).get("adb_serials"), "target_port": (cleanup or {}).get("target_port"), "target_port_in_use": (cleanup or {}).get("target_port_in_use"), "port_5554_in_use": (cleanup or {}).get("port_5554_in_use"), "processes": (cleanup or {}).get("emulator_qemu_processes_after")},
        "schema_validation": {"result": (summary.get("schema_validation") or {}).get("result"), "schema_valid": (summary.get("schema_validation") or {}).get("schema_valid"), "evidence_paths_valid": (summary.get("schema_validation") or {}).get("evidence_paths_valid")},
        "failure": failure,
        "accepted_exit_zero": accepted,
    }, ensure_ascii=False, indent=2))
    return 0 if accepted else 1




if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        sys.exit(130)


