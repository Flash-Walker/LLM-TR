# -*- coding: utf-8 -*-
"""Strict, single-target AVD lifecycle helpers for LT-WO-07/20.

Guardrails:
- only the configured AVD (default Pixel_9; optionally Pixel_9_b) can be launched;
- only its configured console port / serial (default 5554 / emulator-5554) is accepted;
- "-no-window" is mandatory;
- "-wipe-data" is rejected;
- an already-online target serial or a busy target port aborts before launch.

Only the process started by launch_emulator() is ever stopped.  The normal
shutdown path is ``adb -s <target-serial> emu kill``; the fallback uses
``taskkill /PID <our pid> /T /F`` for our own process tree.
"""
import os
import subprocess
import time
from pathlib import Path

from device_common import (
    ADB_PATH,
    EMULATOR_ARGS,
    EMULATOR_PATH,
    TARGET_AVD,
    TARGET_PORT,
    TARGET_SERIAL,
    DeviceSmokeError,
    adb_devices,
    assert_target_serial,
    now_iso,
    port_in_use,
    run_adb,
    run_command,
    tail_text,
    write_json,
    write_text,
)


def _option_value(args, option):
    """Return the value following an option, or None when absent."""
    try:
        index = args.index(option)
    except ValueError:
        return None
    if index + 1 >= len(args):
        raise DeviceSmokeError("option %s has no value" % option)
    return args[index + 1]


def validate_launch_args(args):
    """Enforce the LT-WO-07 launch guardrails; return a list copy."""
    args = [str(a) for a in args]
    if "-wipe-data" in args:
        raise DeviceSmokeError("-wipe-data is forbidden by LT-WO-07")
    avd = _option_value(args, "-avd")
    if avd != TARGET_AVD:
        raise DeviceSmokeError(
            "refusing AVD %r: LT-WO-07 allows only %r" % (avd, TARGET_AVD)
        )
    port = _option_value(args, "-port")
    if port != str(TARGET_PORT):
        raise DeviceSmokeError(
            "refusing port %r: serial must be %s (port %d)"
            % (port, TARGET_SERIAL, TARGET_PORT)
        )
    if "-no-window" not in args:
        raise DeviceSmokeError("-no-window is mandatory for LT-WO-07")
    return args


def build_launch_args():
    """The one frozen command line for the smoke target."""
    return validate_launch_args(list(EMULATOR_ARGS))


def preflight_target_environment(adb_path=ADB_PATH):
    """Fail unless the configured target serial and console port are both free.

    Returns a JSON-serialisable evidence dict.  Other devices on other serials
    are not touched, but any already-present target serial is a hard stop.
    ``port_5554_in_use`` is retained as a compatibility key; target-port
    checks always use ``TARGET_PORT`` via ``target_port_in_use``.
    """
    proc, serials = adb_devices(adb_path)
    port_busy = port_in_use(TARGET_PORT)
    legacy_5554_busy = port_busy if TARGET_PORT == 5554 else port_in_use(5554)
    evidence = {
        "checked_at": now_iso(),
        "adb_devices_returncode": proc.returncode,
        "adb_devices_stdout": proc.stdout,
        "adb_devices_stderr": proc.stderr,
        "serials": serials,
        "target_serial_present": TARGET_SERIAL in serials,
        "target_port": TARGET_PORT,
        "target_port_in_use": port_busy,
        "port_5554_in_use": legacy_5554_busy,
    }
    if proc.returncode != 0:
        raise DeviceSmokeError("adb devices failed: %s" % (proc.stderr or proc.stdout))
    if TARGET_SERIAL in serials:
        raise DeviceSmokeError(
            "%s is already online; refusing to start a second target" % TARGET_SERIAL
        )
    if port_busy:
        raise DeviceSmokeError(
            "port %d is already in use; refusing to start %s" % (TARGET_PORT, TARGET_AVD)
        )
    return evidence


class EmulatorSession:
    """Handle for one emulator process started by this prototype."""

    def __init__(self, proc, args, command, stdout_path, stderr_path,
                 stdout_handle, stderr_handle, preflight):
        self.proc = proc
        self.args = list(args)
        self.command = list(command)
        self.stdout_path = Path(stdout_path)
        self.stderr_path = Path(stderr_path)
        self._stdout_handle = stdout_handle
        self._stderr_handle = stderr_handle
        self.preflight = preflight
        self.started_at = now_iso()
        self.stopped = False
        self.stop_evidence = None

    @property
    def pid(self):
        return self.proc.pid if self.proc is not None else None

    def poll(self):
        return self.proc.poll() if self.proc is not None else None


def launch_emulator(adb_path=ADB_PATH, emulator_path=EMULATOR_PATH,
                    run_dir=None):
    """Preflight, launch the one allowed headless AVD, and persist launch log.

    Raises DeviceSmokeError before spawning on any guardrail/preflight failure.
    """
    if run_dir is None:
        raise DeviceSmokeError("launch_emulator requires a run_dir for launch logs")
    args = build_launch_args()
    preflight = preflight_target_environment(adb_path)
    run_dir = Path(run_dir)
    stdout_path = run_dir / "emulator_stdout.log"
    stderr_path = run_dir / "emulator_stderr.log"
    stdout_handle = open(stdout_path, "w", encoding="utf-8", errors="replace")
    stderr_handle = open(stderr_path, "w", encoding="utf-8", errors="replace")
    command = [str(emulator_path)] + args
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.Popen(
            command,
            stdout=stdout_handle,
            stderr=stderr_handle,
            creationflags=creationflags,
        )
    except Exception:
        stdout_handle.close()
        stderr_handle.close()
        raise
    session = EmulatorSession(
        proc=proc,
        args=args,
        command=command,
        stdout_path=stdout_path,
        stderr_path=stderr_path,
        stdout_handle=stdout_handle,
        stderr_handle=stderr_handle,
        preflight=preflight,
    )
    write_json(
        run_dir / "launch.json",
        {
            "started_at": session.started_at,
            "pid": session.pid,
            "command": command,
            "args": args,
            "pid_expected_at_start": proc.pid,
            "preflight": preflight,
            "stdout_path": os.path.relpath(str(stdout_path), str(run_dir)),
            "stderr_path": os.path.relpath(str(stderr_path), str(run_dir)),
        },
    )
    return session


def wait_for_boot(session, adb_path=ADB_PATH, timeout_seconds=360,
                  poll_seconds=2.0, boot_log_path=None):
    """Poll ``getprop sys.boot_completed`` until it is exactly "1".

    The emulator process exit is not automatically fatal because on Windows
    the launcher may hand off to the QEMU process; however if the launcher has
    exited and the target serial never appears within 20 seconds we fail fast
    instead of waiting the full timeout.
    """
    assert_target_serial(TARGET_SERIAL)
    started = time.monotonic()
    first_exit = None
    lines = []
    serial_seen = False
    while True:
        elapsed = time.monotonic() - started
        if elapsed > timeout_seconds:
            if boot_log_path:
                write_text(boot_log_path, "\n".join(lines) + "\n")
            raise DeviceSmokeError(
                "boot_completed timeout after %.0fs" % timeout_seconds
            )
        try:
            proc = run_adb(
                adb_path, TARGET_SERIAL,
                ["shell", "getprop", "sys.boot_completed"],
                timeout=10,
            )
            out = (proc.stdout or "").strip()
            err = (proc.stderr or "").strip()
        except subprocess.TimeoutExpired:
            out, err, proc = "", "adb shell timed out", None
        if out:
            serial_seen = True
        line = "%s elapsed=%.1fs rc=%s stdout=%r stderr=%r" % (
            now_iso(), elapsed, None if proc is None else proc.returncode, out, err
        )
        lines.append(line)
        if out == "1":
            lines.append("%s BOOT_COMPLETED=1" % now_iso())
            if boot_log_path:
                write_text(boot_log_path, "\n".join(lines) + "\n")
            return {
                "booted_at": now_iso(),
                "elapsed_seconds": round(time.monotonic() - started, 2),
                "attempts": len(lines) - 1,
            }
        if boot_log_path:
            # Keep a live-on-disk trail in case this process is interrupted.
            write_text(boot_log_path, "\n".join(lines) + "\n")
        if session.poll() is not None and first_exit is None:
            first_exit = time.monotonic()
        if first_exit is not None and not serial_seen and (time.monotonic() - first_exit) > 20:
            raise DeviceSmokeError(
                "emulator launcher exited (rc=%s) and %s never appeared; see %s"
                % (session.poll(), TARGET_SERIAL, session.stderr_path)
            )
        time.sleep(poll_seconds)


def verify_avd_name(adb_path=ADB_PATH, serial=TARGET_SERIAL,
                    expected=TARGET_AVD, raw_path=None):
    assert_target_serial(serial)
    proc = run_adb(adb_path, serial, ["emu", "avd", "name"], timeout=20)
    raw = (proc.stdout or "")
    if raw_path:
        write_text(raw_path, raw)
    if proc.returncode != 0:
        raise DeviceSmokeError(
            "adb emu avd name failed rc=%s: %s" % (proc.returncode, proc.stderr)
        )
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    name = lines[0] if lines else ""
    if name != expected:
        raise DeviceSmokeError(
            "running AVD is %r, expected %r (refusing to continue)" % (name, expected)
        )
    return {"avd_name": name, "stdout": raw}


def _close_handles(session):
    for name in ("_stdout_handle", "_stderr_handle"):
        handle = getattr(session, name, None)
        if handle is not None:
            try:
                handle.close()
            except Exception:
                pass
            setattr(session, name, None)


def stop_emulator(session, adb_path=ADB_PATH):
    """Stop only the emulator launched by this prototype.

    Primary path: gracestop via the emulator console through
    ``adb -s <target-serial> emu kill``.  Fallback: taskkill the process tree of
    our own Popen pid.  Never kills by image name.
    """
    assert_target_serial(TARGET_SERIAL)
    if session is None:
        return {"status": "skipped", "reason": "no session"}
    if session.stopped:
        return session.stop_evidence or {"status": "already_stopped"}
    evidence = {
        "started_at": now_iso(),
        "pid": session.pid,
        "adb_emu_kill": None,
        "taskkill": None,
        "process_returncode": None,
        "already_exited": session.poll() is not None,
        "status": "unknown",
    }
    devices_proc, serials = adb_devices(adb_path)
    evidence["serial_present_before_stop"] = TARGET_SERIAL in serials
    if TARGET_SERIAL in serials:
        try:
            kill_proc = run_adb(adb_path, TARGET_SERIAL, ["emu", "kill"], timeout=20)
            evidence["adb_emu_kill"] = {
                "returncode": kill_proc.returncode,
                "stdout": kill_proc.stdout,
                "stderr": kill_proc.stderr,
            }
        except Exception as exc:  # keep cleanup best-effort; record it
            evidence["adb_emu_kill"] = {"error": repr(exc)}
    if session.proc is not None:
        try:
            evidence["process_returncode"] = session.proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            token = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            try:
                tk = run_command(
                    ["taskkill", "/PID", str(session.pid), "/T", "/F"], timeout=30
                )
                evidence["taskkill"] = {
                    "returncode": tk.returncode,
                    "stdout": tk.stdout,
                    "stderr": tk.stderr,
                }
            except Exception as exc:
                evidence["taskkill"] = {"error": repr(exc)}
            try:
                evidence["process_returncode"] = session.proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                evidence["process_returncode"] = None
        except Exception as exc:
            evidence["wait_error"] = repr(exc)
    evidence["stopped_at"] = now_iso()
    evidence["still_running"] = session.poll() is None
    evidence["status"] = "stopped" if not evidence["still_running"] else "failed_to_stop"
    _close_handles(session)
    session.stopped = True
    session.stop_evidence = evidence
    return evidence
