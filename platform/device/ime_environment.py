# -*- coding: utf-8 -*-
"""Run-specific IME sanitation for real device replay.

The Pixel_9 AVD used for LT-WO-10/12 had ``show_ime_with_hard_keyboard=0`` and
its default/current IME set to uiautomator2's invisible ``AdbKeyboard``.  As a
result no soft keyboard was visible during the rename dialog, the dialog stayed
low, and the recorded line-37 click point hit the Name input instead of OK.

The formal replay entry therefore records and temporarily sets:

    default_input_method = com.google.android.inputmethod.latin/com.android.inputmethod.latin.LatinIME
    settings secure show_ime_with_hard_keyboard = 1

and restores both original values (settings readback, default IME and current
IME) after replay, before stopping the emulator.  This is run-specific
sanitation recorded in request/manifest/summary/ime/; it is deliberately NOT
part of the frozen device_profile stable fields.

The helpers accept an injectable ``shell_runner`` so readiness/restore logic can
be unit-tested without a device.  A shell runner receives the ADB *shell*
argument list (without ``shell``) and returns an object with ``returncode`` /
``stdout`` / ``stderr`` (or a mapping with those keys).
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from device_common import ADB_PATH, TARGET_SERIAL, now_iso, run_adb

DESIRED_IME = "com.google.android.inputmethod.latin/com.android.inputmethod.latin.LatinIME"
IME_SHOW_SETTING = "show_ime_with_hard_keyboard"
DEFAULT_IME_MODE = "gboard-show-ime"
IME_MODES = ("gboard-show-ime", "none")
IME_ENV_SCHEMA = "llm-tr-lt12c-ime-environment-1"

ShellRunner = Callable[[Sequence[str]], Any]

_DUMPSYS_KEYS = (
    "mCurId", "mShowImeWithHardKeyboard", "ShowImeWithHardKeyboard", "showImeWithHardKeyboard",
    "SettingsObserver", "mInputShown", "mImeWindowVis", "mIsInputViewShown", "mWindowVisible",
    "mDecorViewVisible", "mCurMethodId",
)


def _write_json(path: Path, value: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def _proc_fields(proc: Any) -> Tuple[int, str, str]:
    if isinstance(proc, Mapping):
        return int(proc.get("returncode") or 0), str(proc.get("stdout") or ""), str(proc.get("stderr") or "")
    return int(getattr(proc, "returncode", 0) or 0), str(getattr(proc, "stdout", "") or ""), str(getattr(proc, "stderr", "") or "")


def _shell(shell_runner: Optional[ShellRunner], args: Sequence[str], *, timeout: int = 40) -> Tuple[int, str, str]:
    argv = [str(item) for item in args]
    if shell_runner is None:
        proc = run_adb(ADB_PATH, TARGET_SERIAL, ["shell", *argv], timeout=timeout)
    else:
        proc = shell_runner(argv)
    return _proc_fields(proc)


def _strip_value(stdout: str) -> str:
    value = (stdout or "").strip()
    return value if value else "null"


def read_ime_state(
    run_dir: Path,
    label: str,
    *,
    shell_runner: Optional[ShellRunner] = None,
    write_files: bool = True,
) -> Dict[str, Any]:
    """Capture settings + dumpsys IME state into ``ime/<label>.json``."""
    run_dir = Path(run_dir)
    ime_dir = run_dir / "ime"
    ime_dir.mkdir(parents=True, exist_ok=True)
    commands: List[Dict[str, Any]] = []

    def sh(args: Sequence[str], *, timeout: int = 40, echo: bool = True) -> Tuple[int, str, str]:
        rc, out, err = _shell(shell_runner, args, timeout=timeout)
        if echo:
            commands.append({
                "args": list(args),
                "returncode": rc,
                "stdout": (out or "").strip()[:4000],
                "stderr": (err or "").strip()[:1000],
            })
        else:
            commands.append({
                "args": list(args),
                "returncode": rc,
                "stdout_bytes": len((out or "").encode("utf-8")),
                "stderr": (err or "").strip()[:1000],
            })
        return rc, out, err

    rc_show, out_show, _ = sh(["settings", "get", "secure", IME_SHOW_SETTING])
    rc_default, out_default, _ = sh(["settings", "get", "secure", "default_input_method"])
    rc_list, out_list, _ = sh(["ime", "list", "-s"])
    rc_all, out_all, _ = sh(["ime", "list", "-s", "-a"])
    rc_enabled, out_enabled, _ = sh(["settings", "get", "secure", "enabled_input_methods"])
    rc_dump, out_dump, _ = sh(["dumpsys", "input_method"], timeout=60, echo=False)

    show_value = _strip_value(out_show)
    default_ime = _strip_value(out_default)
    enabled_imes = [line.strip() for line in (out_list or "").splitlines() if line.strip()]
    all_imes = [line.strip() for line in (out_all or "").splitlines() if line.strip()]
    dumpsys_lines = [line.strip() for line in (out_dump or "").splitlines() if any(key in line for key in _DUMPSYS_KEYS)]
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

    state: Dict[str, Any] = {
        "label": label,
        "captured_at": now_iso(),
        "show_ime_with_hard_keyboard": show_value,
        "default_input_method": default_ime,
        "enabled_imes": enabled_imes,
        "all_imes": all_imes,
        "enabled_input_methods_setting": _strip_value(out_enabled),
        "dumpsys": {
            "cur_ime": cur_ime,
            "show_ime_observer": show_observer,
            "input_shown": input_shown,
            "lines": dumpsys_lines,
            "raw_file": "ime/%s_dumpsys_input_method.txt" % label,
        },
        "commands_file": "ime/%s_commands.json" % label,
        "command_returncodes": {
            "show_ime": rc_show,
            "default_input_method": rc_default,
            "ime_list": rc_list,
            "ime_list_all": rc_all,
            "enabled_input_methods": rc_enabled,
            "dumpsys": rc_dump,
        },
    }
    if write_files:
        with (ime_dir / ("%s_dumpsys_input_method.txt" % label)).open("w", encoding="utf-8", newline="\n") as stream:
            stream.write(out_dump or "")
        with (ime_dir / ("%s_commands.json" % label)).open("w", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(commands, ensure_ascii=False, indent=2) + "\n")
        _write_json(ime_dir / ("%s.json" % label), state)
    return state


def ime_ready(state: Mapping[str, Any], desired_ime: str = DESIRED_IME) -> Tuple[bool, List[str]]:
    """Return ``(ready, failures)`` for effective settings + current IME.

    NOTE: after reset the AOSP dumpsys field
    ``mSettingsObserver=SettingsObserver{mShowImeWithHardKeyboard=2}`` can be
    observed while settings readback is still ``1`` and ``mCurId`` is LatinIME.
    That observer integer is **not** the effective setting value and is never a
    readiness failure; it is recorded for audit only.  Readiness is decided by
    settings readback, default IME, enabled IME list and (when present) mCurId.
    """
    failures: List[str] = []
    if not isinstance(state, Mapping) or not state:
        return False, ["IME state missing"]
    if state.get("show_ime_with_hard_keyboard") != "1":
        failures.append("show_ime_with_hard_keyboard=%r (want '1')" % state.get("show_ime_with_hard_keyboard"))
    if state.get("default_input_method") != desired_ime:
        failures.append("default_input_method=%r (want %r)" % (state.get("default_input_method"), desired_ime))
    enabled = state.get("enabled_imes") or []
    if desired_ime not in enabled:
        failures.append("desired IME %r not in enabled ime list" % desired_ime)
    cur = (state.get("dumpsys") or {}).get("cur_ime")
    if cur is not None and cur != desired_ime:
        failures.append("dumpsys mCurId=%r (want %r)" % (cur, desired_ime))
    return len(failures) == 0, failures


def build_restore_commands(before: Mapping[str, Any]) -> List[List[str]]:
    """Commands that restore the original default IME and show-IME setting."""
    commands: List[List[str]] = []
    orig_ime = before.get("default_input_method")
    orig_show = before.get("show_ime_with_hard_keyboard")
    if orig_ime and orig_ime != "null":
        commands.append(["ime", "enable", str(orig_ime)])
        commands.append(["ime", "set", str(orig_ime)])
        commands.append(["settings", "put", "secure", "default_input_method", str(orig_ime)])
    if orig_show in ("0", "1"):
        commands.append(["settings", "put", "secure", IME_SHOW_SETTING, str(orig_show)])
    elif orig_show in (None, "", "null"):
        commands.append(["settings", "delete", "secure", IME_SHOW_SETTING])
    else:
        commands.append(["settings", "put", "secure", IME_SHOW_SETTING, str(orig_show)])
    return commands


def _restore_ok(before: Mapping[str, Any], after: Mapping[str, Any]) -> Tuple[bool, List[str]]:
    errors: List[str] = []
    orig_ime = before.get("default_input_method")
    orig_show = before.get("show_ime_with_hard_keyboard")
    if orig_ime and orig_ime != "null" and after.get("default_input_method") != orig_ime:
        errors.append("default_input_method not restored: %r != %r" % (after.get("default_input_method"), orig_ime))
    if orig_show in ("0", "1") and after.get("show_ime_with_hard_keyboard") != orig_show:
        errors.append("show_ime_with_hard_keyboard not restored: %r != %r" % (after.get("show_ime_with_hard_keyboard"), orig_show))
    if orig_show in (None, "", "null") and after.get("show_ime_with_hard_keyboard") not in ("null", "", None):
        errors.append("show_ime_with_hard_keyboard not deleted: %r" % (after.get("show_ime_with_hard_keyboard"),))
    return len(errors) == 0, errors


def apply_ime_environment(
    run_dir: Path,
    *,
    mode: str = DEFAULT_IME_MODE,
    desired_ime: str = DESIRED_IME,
    shell_runner: Optional[ShellRunner] = None,
    write_files: bool = True,
    settle_seconds: float = 1.0,
) -> Dict[str, Any]:
    """Capture original state and apply Gboard + show_ime_with_hard_keyboard=1."""
    if mode not in IME_MODES:
        raise ValueError("unsupported IME mode: %r" % (mode,))
    run_dir = Path(run_dir)
    before = read_ime_state(run_dir, "before_apply", shell_runner=shell_runner, write_files=write_files)
    env: Dict[str, Any] = {
        "schema": IME_ENV_SCHEMA,
        "mode": mode,
        "keyboard_setting": IME_SHOW_SETTING,
        "desired_value": "1" if mode != "none" else None,
        "desired_ime": desired_ime if mode != "none" else None,
        "recorded": True,
        "applied": False,
        "ready": False,
        "restored": False,
        "before": before,
        "after_apply": None,
        "after_restore": None,
        "commands": [],
        "notes": [
            "Run-specific IME sanitation; recorded in request.json/manifest.json/summary.json + ime/ime_environment.json; not a device_profile stable field.",
            "Original default_input_method and show_ime_with_hard_keyboard are captured before applying and restored after replay before stopping the emulator.",
        ],
    }
    if mode == "none":
        env["notes"].append("IME mode=none: no keyboard/show-ime sanitation applied.")
        if write_files:
            _write_json(run_dir / "ime" / "ime_environment.json", env)
        return env

    commands: List[Dict[str, Any]] = []

    def run(args: Sequence[str]) -> None:
        rc, out, err = _shell(shell_runner, args)
        commands.append({
            "args": list(args),
            "returncode": rc,
            "stdout": (out or "").strip()[:1000],
            "stderr": (err or "").strip()[:500],
        })

    run(["ime", "enable", desired_ime])
    run(["ime", "set", desired_ime])
    run(["settings", "put", "secure", "default_input_method", desired_ime])
    run(["settings", "put", "secure", IME_SHOW_SETTING, "1"])
    if settle_seconds:
        time.sleep(settle_seconds)
    after = read_ime_state(run_dir, "after_apply", shell_runner=shell_runner, write_files=write_files)
    ready, failures = ime_ready(after, desired_ime)
    env.update({
        "applied": True,
        "after_apply": after,
        "commands": commands,
        "ready": ready,
        "ready_failures": failures,
    })
    if write_files:
        _write_json(run_dir / "ime" / "ime_environment.json", env)
    return env


def restore_ime_environment(
    run_dir: Path,
    env: Optional[Dict[str, Any]],
    *,
    shell_runner: Optional[ShellRunner] = None,
    write_files: bool = True,
    settle_seconds: float = 0.8,
) -> Dict[str, Any]:
    """Restore original IME/show-IME settings; mutate ``env`` and write report."""
    run_dir = Path(run_dir)
    if env is None:
        return {"needed": False, "restored": True, "reason": "no IME environment recorded"}
    if not env.get("applied"):
        env["restored"] = True
        env["restore"] = {"needed": False, "restored": True, "reason": "IME settings were not changed"}
        if write_files:
            _write_json(run_dir / "ime" / "ime_environment.json", env)
        return dict(env["restore"])
    before = env.get("before") or {}
    commands: List[Dict[str, Any]] = []
    errors: List[str] = []
    after_restore: Optional[Dict[str, Any]] = None
    try:
        for args in build_restore_commands(before):
            rc, out, err = _shell(shell_runner, args)
            commands.append({
                "args": list(args),
                "returncode": rc,
                "stdout": (out or "").strip()[:1000],
                "stderr": (err or "").strip()[:500],
            })
        if settle_seconds:
            time.sleep(settle_seconds)
        after_restore = read_ime_state(run_dir, "after_restore", shell_runner=shell_runner, write_files=write_files)
        ok, problems = _restore_ok(before, after_restore)
        errors.extend(problems)
    except Exception as exc:  # noqa: BLE001
        ok = False
        errors.append(repr(exc))
    restore = {
        "needed": True,
        "restored": bool(ok),
        "errors": errors,
        "commands": commands,
        "original": {
            "default_input_method": before.get("default_input_method"),
            "show_ime_with_hard_keyboard": before.get("show_ime_with_hard_keyboard"),
        },
        "after_restore": after_restore,
    }
    env["after_restore"] = after_restore
    env["restored"] = bool(ok)
    env["restore"] = restore
    if write_files:
        _write_json(run_dir / "ime" / "ime_environment.json", env)
    return restore
