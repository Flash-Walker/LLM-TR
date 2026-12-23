# -*- coding: utf-8 -*-
"""LT-WO-07 end-to-end device smoke prototype (D2-D3).

Fixed target only: AVD Pixel_9, serial emulator-5554, -no-window.
Steps: preflight -> launch -> boot -> install APK -> device_profile.json ->
one reset -> stop this emulator.  Any failure writes evidence, stops the
emulator started by this run, and exits non-zero.  No Replayer is imported or
executed here.
"""
import importlib.util
import json
import subprocess
import sys
import time
import traceback
from pathlib import Path

sys.dont_write_bytecode = True

_THIS_DIR = str(Path(__file__).resolve().parent)
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

from device_common import (  # noqa: E402
    ADB_PATH,
    EMULATOR_ARGS,
    EMULATOR_PATH,
    PRESET_DB_PATH,
    PRESET_SHA256,
    RESET_SCRIPT_PATH,
    RESET_SCRIPT_SHA256,
    SCHEMA_PATH,
    SMOKE_RUN_DIR,
    TARGET_AVD,
    TARGET_SERIAL,
    DeviceSmokeError,
    now_iso,
    python_env,
    run_command,
    sha256_file,
    write_json,
    write_text,
)
from device_lifecycle import (  # noqa: E402
    launch_emulator,
    preflight_target_environment,
    stop_emulator,
    verify_avd_name,
    wait_for_boot,
)
from device_app import install_apk, verify_apk_file  # noqa: E402
from device_profile import (  # noqa: E402
    collect_profile,
    validate_profile_file,
)
from device_reset import verify_reset_inputs  # noqa: E402

# Short local alias; the module name starts with "test_" only in tests/.
def _log(log_path, message):
    line = "[%s] %s" % (now_iso(), message)
    print(line, flush=True)
    try:
        with open(log_path, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(line + "\n")
    except Exception:
        pass


def _preflight(run_dir, log_path):
    checks = {
        "checked_at": now_iso(),
        "python": {
            "executable": sys.executable,
            "version": sys.version,
            "dont_write_bytecode": bool(sys.dont_write_bytecode),
        },
        "paths": {
            "adb": str(ADB_PATH),
            "adb_exists": Path(ADB_PATH).is_file(),
            "emulator": str(EMULATOR_PATH),
            "emulator_exists": Path(EMULATOR_PATH).is_file(),
            "reset_script": str(RESET_SCRIPT_PATH),
            "preset_db": str(PRESET_DB_PATH),
            "apk": None,
            "schema": str(SCHEMA_PATH),
        },
    }
    for label, path in (("adb", ADB_PATH), ("emulator", EMULATOR_PATH)):
        if not Path(path).is_file():
            raise DeviceSmokeError("%s not found: %s" % (label, path))

    u2_spec = importlib.util.find_spec("uiautomator2")
    if u2_spec is None:
        raise DeviceSmokeError(
            "uiautomator2 is not importable by this Python; reset wrapper would fail"
        )
    checks["python"]["uiautomator2"] = getattr(u2_spec, "origin", "present")

    checks["apk"] = verify_apk_file()
    checks["paths"]["apk"] = checks["apk"]["path"]
    checks["reset_inputs"] = verify_reset_inputs()
    checks["target_environment"] = preflight_target_environment(ADB_PATH)
    write_json(run_dir / "preflight.json", checks)
    _log(log_path, "preflight PASS: APK hash, preset hash, script hash, no conflict")
    return checks


def _run_reset_child(run_dir, log_path, timeout_seconds=600):
    """Run the reset wrapper exactly once in a child process; record everything."""
    wrapper = Path(__file__).resolve().with_name("device_reset.py")
    stdout_path = run_dir / "reset_stdout.log"
    stderr_path = run_dir / "reset_stderr.log"
    env = python_env()
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    command = [sys.executable, "-B", str(wrapper), "--execute"]
    started_at = now_iso()
    started = time.monotonic()
    timed_out = False
    with open(stdout_path, "w", encoding="utf-8", errors="replace") as out_fh, \
            open(stderr_path, "w", encoding="utf-8", errors="replace") as err_fh:
        proc = subprocess.Popen(
            command,
            cwd=str(Path(__file__).resolve().parents[2]),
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
    marker = "RESTART-WIKI-RENAME OK" in stdout
    final_inputs = verify_reset_inputs()
    record = {
        "started_at": started_at,
        "finished_at": now_iso(),
        "duration_seconds": round(time.monotonic() - started, 2),
        "command": command,
        "returncode": returncode,
        "timed_out": timed_out,
        "marker_restart_wiki_rename_ok": marker,
        "success": (returncode == 0 and marker and not timed_out),
        "stdout_file": stdout_path.name,
        "stderr_file": stderr_path.name,
        "stdout_summary": {
            "line_count": len(stdout.splitlines()),
            "first_lines": stdout.splitlines()[:8],
            "last_lines": stdout.splitlines()[-12:],
        },
        "stderr_lines": stderr.splitlines()[-30:],
        "preset_path": str(PRESET_DB_PATH),
        "preset_sha256_before_after": final_inputs["preset_sha256"],
        "preset_sha256_expected": PRESET_SHA256,
        "script_path": str(RESET_SCRIPT_PATH),
        "script_sha256_after": final_inputs["script_sha256"],
        "script_sha256_expected": RESET_SCRIPT_SHA256,
    }
    write_json(run_dir / "reset_result.json", record)
    _log(
        log_path,
        "reset finished rc=%s marker=%s timed_out=%s duration=%.1fs"
        % (returncode, marker, timed_out, record["duration_seconds"]),
    )
    if not record["success"]:
        raise DeviceSmokeError(
            "reset failed: rc=%s marker=%s timed_out=%s; see %s / %s"
            % (returncode, marker, timed_out, stdout_path, stderr_path)
        )
    return record


def _files_snapshot(run_dir):
    return sorted(
        str(p.relative_to(run_dir)).replace("\\", "/")
        for p in Path(run_dir).rglob("*")
        if p.is_file()
    )


def main():
    run_dir = Path(SMOKE_RUN_DIR)
    if run_dir.exists() and any(run_dir.iterdir()):
        print(
            "ERROR: %s already contains evidence; refusing to overwrite or rerun"
            % run_dir,
            file=sys.stderr,
        )
        return 1
    run_dir.mkdir(parents=True, exist_ok=True)
    log_path = run_dir / "run.log"
    summary_path = run_dir / "summary.json"
    summary = {
        "task": "LT-WO-07",
        "title": "D2-D3 device smoke prototype (AVD lifecycle + install + profile + one reset)",
        "status": "RUNNING",
        "started_at": now_iso(),
        "target": {
            "avd_name": TARGET_AVD,
            "serial": TARGET_SERIAL,
            "no_window": True,
            "emulator_args": list(EMULATOR_ARGS),
            "apk": str(run_dir / "device_evidence_placeholder"),
        },
        "stages": {},
        "files": [],
    }
    # The APK path is added after the preflight check; keep target minimal now.
    summary["target"].pop("apk", None)
    write_json(summary_path, summary)

    session = None
    current_stage = "preflight"
    overall_status = "FAILED"

    def save_summary():
        summary["updated_at"] = now_iso()
        write_json(summary_path, summary)

    try:
        summary["stages"]["preflight"] = {"status": "RUNNING"}
        save_summary()
        _log(log_path, "starting LT-WO-07; run_dir=%s" % run_dir)
        preflight = _preflight(run_dir, log_path)
        summary["stages"]["preflight"] = {"status": "PASS", "evidence": "preflight.json"}
        summary["target"]["apk"] = {
            "path": preflight["apk"]["path"],
            "sha256": preflight["apk"]["sha256"],
            "version_name": "2.7.50550-alpha-2025-11-17",
            "version_code": "50550",
        }
        save_summary()

        current_stage = "launch"
        summary["stages"]["launch"] = {"status": "RUNNING"}
        save_summary()
        session = launch_emulator(ADB_PATH, EMULATOR_PATH, run_dir)
        _log(log_path, "emulator launched pid=%s args=%s" % (session.pid, session.args))
        boot = wait_for_boot(
            session,
            adb_path=ADB_PATH,
            timeout_seconds=360,
            poll_seconds=2.0,
            boot_log_path=run_dir / "boot_wait.log",
        )
        avd_check = verify_avd_name(
            ADB_PATH, TARGET_SERIAL, TARGET_AVD,
            raw_path=run_dir / "raw" / "emu_avd_name_boot_verify.txt",
        )
        summary["stages"]["launch"] = {
            "status": "PASS",
            "pid": session.pid,
            "command": session.command,
            "args": session.args,
            "boot": boot,
            "avd_name_verified": avd_check["avd_name"],
            "evidence": ["launch.json", "boot_wait.log", "emulator_stdout.log", "emulator_stderr.log"],
        }
        save_summary()
        _log(log_path, "boot completed in %.1fs; AVD=%s" % (boot["elapsed_seconds"], avd_check["avd_name"]))

        current_stage = "install"
        summary["stages"]["install"] = {"status": "RUNNING"}
        save_summary()
        install_record = install_apk(ADB_PATH, TARGET_SERIAL, run_dir)
        summary["stages"]["install"] = {
            "status": "PASS",
            "returncode": install_record["returncode"],
            "version_check": install_record["version_check"],
            "evidence": ["install_result.json", "raw/install_stdout.txt", "raw/install_stderr.txt",
                         "raw/dumpsys_package_after_install.txt"],
        }
        save_summary()
        _log(log_path, "install PASS: %s" % install_record["version_check"])

        current_stage = "profile"
        summary["stages"]["profile"] = {"status": "RUNNING"}
        save_summary()
        profile, profile_meta = collect_profile(
            ADB_PATH,
            TARGET_SERIAL,
            run_dir,
            raw_dir=run_dir / "raw",
            emulator_flags=list(EMULATOR_ARGS),
            avd_name=TARGET_AVD,
        )
        manual = validate_profile_file(
            run_dir / "device_profile.json", schema_path=SCHEMA_PATH
        )
        write_json(run_dir / "device_profile_manual_validation.json", manual)
        summary["stages"]["profile"] = {
            "status": "PASS",
            "profile_file": "device_profile.json",
            "profile_hash": profile["profile_hash"],
            "values": profile,
            "capture_meta": profile_meta,
            "manual_validation": manual,
            "evidence": [
                "device_profile.json",
                "raw/getprop.txt",
                "raw/wm_size.txt",
                "raw/wm_density.txt",
                "raw/settings_font_scale.txt",
                "raw/settings_user_rotation.txt",
                "raw/dumpsys_window_displays.txt",
                "raw/dumpsys_input.txt",
                "raw/commands.json",
            ],
        }
        save_summary()
        _log(
            log_path,
            "profile PASS: hash=%s manufacturer=%s model=%s"
            % (profile["profile_hash"], profile["manufacturer"], profile["model"]),
        )

        current_stage = "reset"
        summary["stages"]["reset"] = {"status": "RUNNING"}
        save_summary()
        reset_record = _run_reset_child(run_dir, log_path)
        summary["stages"]["reset"] = {
            "status": "PASS",
            "returncode": reset_record["returncode"],
            "marker_restart_wiki_rename_ok": reset_record["marker_restart_wiki_rename_ok"],
            "preset_sha256": reset_record["preset_sha256_before_after"],
            "evidence": ["reset_result.json", "reset_stdout.log", "reset_stderr.log"],
        }
        save_summary()
        _log(log_path, "reset PASS")

        overall_status = "PASS"
    except Exception as exc:
        overall_status = "FAILED"
        summary["status"] = "FAILED"
        summary["failed_stage"] = current_stage
        summary["error"] = str(exc)
        write_text(run_dir / "failure_traceback.txt", traceback.format_exc())
        _log(log_path, "FAILED at stage=%s: %s" % (current_stage, exc))
    finally:
        # Only stop the emulator this run started.  Never touch other devices.
        if session is not None:
            try:
                stop_record = stop_emulator(session, ADB_PATH)
            except Exception as exc:
                stop_record = {"status": "failed_to_stop", "error": repr(exc)}
            summary["stages"]["stop"] = stop_record
            write_json(run_dir / "emulator_stop.json", stop_record)
            if stop_record.get("status") != "stopped" and overall_status == "PASS":
                overall_status = "FAILED"
                summary["status"] = "FAILED"
                summary["failed_stage"] = "stop"
                summary["error"] = "emulator did not stop cleanly"
            _log(
                log_path,
                "emulator stop status=%s still_running=%s"
                % (stop_record.get("status"), stop_record.get("still_running")),
            )
        summary["status"] = overall_status
        summary["finished_at"] = now_iso()
        summary["files"] = _files_snapshot(run_dir)
        save_summary()

    _log(log_path, "SMOKE %s" % overall_status)
    if overall_status == "PASS":
        print(json.dumps({
            "status": "PASS",
            "profile": summary["stages"]["profile"]["values"],
            "profile_hash": summary["stages"]["profile"]["profile_hash"],
            "install": summary["stages"]["install"]["version_check"],
            "reset": {
                "returncode": summary["stages"]["reset"]["returncode"],
                "preset_sha256": summary["stages"]["reset"]["preset_sha256"],
            },
            "run_dir": str(run_dir),
        }, ensure_ascii=False, indent=2))
    else:
        print(json.dumps({
            "status": overall_status,
            "failed_stage": summary.get("failed_stage"),
            "error": summary.get("error"),
            "run_dir": str(run_dir),
        }, ensure_ascii=False, indent=2))
    return 0 if overall_status == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
