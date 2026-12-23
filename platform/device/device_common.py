# -*- coding: utf-8 -*-
"""Shared constants and small helpers for the LT-WO-07 device smoke prototype.

This module is imported by the other platform/device scripts.  The repository's
``platform/`` directory deliberately has no top-level ``__init__.py`` because
the standard library already owns the top-level module name ``platform``.
Run scripts directly (``python -B platform/device/device_smoke.py``) or add
``platform/device`` to sys.path from tests; do not rely on ``import
platform.device``.
"""
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import time
from datetime import datetime
from pathlib import Path

from device_targets import get_target

# ---------------------------------------------------------------------------
# Active local device target (default remains frozen Pixel_9 / emulator-5554).
# Select Pixel_9_b / emulator-5556 with LLM_TR_DEVICE_TARGET=pixel9_b.
# ---------------------------------------------------------------------------
ACTIVE_TARGET = get_target()
TARGET_NAME = ACTIVE_TARGET["name"]
TARGET_AVD = ACTIVE_TARGET["avd"]
TARGET_SERIAL = ACTIVE_TARGET["serial"]
TARGET_PORT = ACTIVE_TARGET["port"]
TARGET_IMAGE_ID = ACTIVE_TARGET["image_id"]

ADB_PATH = Path(r"D:\AndroidStudio\sdk\platform-tools\adb.exe")
EMULATOR_PATH = Path(r"D:\AndroidStudio\sdk\emulator\emulator.exe")
AVD_HOME = Path(os.environ.get("ANDROID_AVD_HOME", str(Path.home() / ".android" / "avd")))

SOURCE_PACKAGE = Path(ACTIVE_TARGET["source_package"])
APK_REL = ACTIVE_TARGET.get("apk_rel", "app/org.wikipedia.alpha-2.12.0-vc149.apk")
APK_PATH = SOURCE_PACKAGE / APK_REL
APK_SHA256 = ACTIVE_TARGET["apk_sha256"]
APP_PACKAGE = ACTIVE_TARGET.get("app_package", "org.wikipedia.alpha")
EXPECTED_VERSION_NAME = ACTIVE_TARGET.get("expected_version_name", "2.7.50550-alpha-2025-11-17")
EXPECTED_VERSION_CODE = str(ACTIVE_TARGET.get("expected_version_code", "50550"))
TARGET_ORACLE_KIND = ACTIVE_TARGET.get("oracle_kind", "wiki_rename_prefix")

RESET_SCRIPT_PATH = Path(ACTIVE_TARGET["reset_script_path"])
PRESET_REL = ACTIVE_TARGET.get("preset_rel", "restart/preset_3lists.db")
PRESET_DB_PATH = SOURCE_PACKAGE / PRESET_REL
RESET_SCRIPT_SHA256 = ACTIVE_TARGET["reset_script_sha256"]
PRESET_SHA256 = ACTIVE_TARGET["preset_sha256"]
RESET_OK_MARKERS = tuple(ACTIVE_TARGET.get("reset_markers", ("RESTART-WIKI-RENAME OK",)))
RESET_VERIFY_PREFIX = ACTIVE_TARGET.get("reset_verify_prefix", "verify:")

TARGET_PROFILE_PATH = Path(ACTIVE_TARGET["profile_path"])
TARGET_PROFILE_HASH = ACTIVE_TARGET["profile_hash"]
TARGET_ORACLE_CONTRACT_PATH = Path(ACTIVE_TARGET["oracle_contract_path"])
TARGET_REFERENCE_RESET_XML = Path(ACTIVE_TARGET["reference_reset_xml"])

# Exact effective emulator args used by LT-WO-07.  The profile's
# emulator_flags is this list, so another launch with different flags will
# produce a different profile_hash (as intended by device-profile-1).
EMULATOR_ARGS = (
    "-avd", TARGET_AVD,
    "-port", str(TARGET_PORT),
    "-no-window",
    "-no-audio",
    "-no-snapshot",
    "-no-boot-anim",
    "-gpu", "swiftshader_indirect",
)

REPO_ROOT = Path(__file__).resolve().parents[2]
SMOKE_RUN_DIR = REPO_ROOT / "runs" / "device_smoke_v1"
SCHEMA_PATH = REPO_ROOT / "contracts" / "device-profile-1.schema.json"

TARGET_SERIAL_RE = re.compile(r"^%s$" % re.escape(TARGET_SERIAL))
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class DeviceSmokeError(RuntimeError):
    """Raised for any guardrail, device, parsing, or evidence failure."""


# ---------------------------------------------------------------------------
# Integrity / time
# ---------------------------------------------------------------------------
def sha256_file(path):
    """Return lowercase SHA-256 of a file, streaming in 1 MiB chunks."""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def now_iso():
    """Local time with the actual UTC offset, ISO-8601 seconds precision."""
    return datetime.now().astimezone().isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# Process helpers
# ---------------------------------------------------------------------------
def _no_window_flags():
    # CREATE_NO_WINDOW exists only on Windows.  All production paths here are
    # Windows, but keeping the getattr makes the helpers importable elsewhere.
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def run_command(cmd, timeout=30, cwd=None, env=None):
    """Run a command, capture UTF-8 text output, and never invoke a shell."""
    argv = [str(part) for part in cmd]
    run_env = os.environ.copy()
    if env:
        run_env.update(env)
    return subprocess.run(
        argv,
        cwd=str(cwd) if cwd else None,
        env=run_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=_no_window_flags(),
    )


def assert_target_serial(serial):
    if serial != TARGET_SERIAL:
        raise DeviceSmokeError(
            "refusing serial %r: LT-WO-07 allows only %r" % (serial, TARGET_SERIAL)
        )


def run_adb(adb_path, serial, args, timeout=30):
    """Run ``adb -s <serial> <args>`` after checking the serial guardrail."""
    assert_target_serial(serial)
    return run_command([adb_path, "-s", serial] + list(args), timeout=timeout)


def adb_devices(adb_path, timeout=15):
    """Return (CompletedProcess, [device serials]) for ``adb devices``."""
    proc = run_command([adb_path, "devices"], timeout=timeout)
    serials = []
    for line in (proc.stdout or "").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("List of devices") or stripped.startswith("*"):
            continue
        serials.append(stripped.split()[0])
    return proc, serials


def port_in_use(port=TARGET_PORT, host="127.0.0.1"):
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(0.5)
    try:
        return sock.connect_ex((host, int(port))) == 0
    except OSError:
        return False
    finally:
        sock.close()


# ---------------------------------------------------------------------------
# Evidence writing
# ---------------------------------------------------------------------------
def write_text(path, text):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text if text is not None else "")
    return p


def write_json(path, obj):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    return p


def read_json(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def relative_to_repo(path):
    """Best-effort POSIX-ish display path for evidence summaries."""
    try:
        return str(Path(path).resolve().relative_to(REPO_ROOT)).replace("\\", "/")
    except Exception:
        return str(path)


def ensure_parent_dir(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)


def remove_stale_pycache(path):
    """No-op marker: we never delete files under the source package."""
    return Path(path)


def python_env():
    """Environment for child Python processes: never write .pyc files."""
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def tail_text(path, max_chars=4000):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            data = fh.read()
        return data[-max_chars:]
    except Exception as exc:
        return "<unavailable: %s>" % exc
