# -*- coding: utf-8 -*-
"""Install the frozen Wikipedia APK and verify the actual package identity."""
import re
from pathlib import Path

from device_common import (
    APK_PATH,
    APK_SHA256,
    APP_PACKAGE,
    EXPECTED_VERSION_CODE,
    EXPECTED_VERSION_NAME,
    DeviceSmokeError,
    now_iso,
    run_adb,
    sha256_file,
    write_json,
    write_text,
)


def verify_apk_file(apk_path=APK_PATH):
    apk_path = Path(apk_path)
    if not apk_path.is_file():
        raise DeviceSmokeError("APK not found: %s" % apk_path)
    digest = sha256_file(apk_path)
    if digest.lower() != APK_SHA256:
        raise DeviceSmokeError(
            "APK SHA-256 mismatch: actual=%s expected=%s" % (digest, APK_SHA256)
        )
    return {"path": str(apk_path), "bytes": apk_path.stat().st_size, "sha256": digest}


def parse_package_version(dumpsys_text):
    """Extract versionCode/versionName from ``dumpsys package <pkg>``."""
    code_match = re.search(r"\bversionCode=(\d+)", dumpsys_text or "")
    name_match = re.search(r"\bversionName=([^\s]+)", dumpsys_text or "")
    if not code_match or not name_match:
        raise DeviceSmokeError(
            "could not parse versionCode/versionName from dumpsys package output"
        )
    return {"version_code": code_match.group(1), "version_name": name_match.group(1)}


def install_apk(adb_path, serial, run_dir, apk_path=APK_PATH):
    """Run ``adb install -r -d -t`` once; record raw output and verify version.

    Any install/version failure writes evidence then raises; there is no retry.
    """
    run_dir = Path(run_dir)
    raw_dir = run_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    apk_info = verify_apk_file(apk_path)

    command = [
        str(adb_path), "-s", serial,
        "install", "-r", "-d", "-t", str(apk_path),
    ]
    started_at = now_iso()
    try:
        proc = run_adb(
            adb_path, serial,
            ["install", "-r", "-d", "-t", str(apk_path)],
            timeout=300,
        )
        install_error = None
    except Exception as exc:
        proc = None
        install_error = repr(exc)

    stdout = proc.stdout if proc is not None else ""
    stderr = proc.stderr if proc is not None else install_error or ""
    returncode = proc.returncode if proc is not None else None
    stdout_path = raw_dir / "install_stdout.txt"
    stderr_path = raw_dir / "install_stderr.txt"
    write_text(stdout_path, stdout or "")
    write_text(stderr_path, stderr or "")

    record = {
        "started_at": started_at,
        "finished_at": now_iso(),
        "command": command,
        "apk": apk_info,
        "returncode": returncode,
        "install_output_has_Success": "Success" in (stdout or ""),
        "stdout_file": "raw/install_stdout.txt",
        "stderr_file": "raw/install_stderr.txt",
        "version_check": None,
    }

    if proc is None or returncode != 0 or "Success" not in (stdout or ""):
        record["status"] = "FAILED"
        record["error"] = install_error or "adb install did not report Success"
        write_json(run_dir / "install_result.json", record)
        raise DeviceSmokeError(
            "APK install failed rc=%r; see %s / %s"
            % (returncode, stdout_path, stderr_path)
        )

    # The APK version must be the ruled baseline, never the manifest's
    # erroneous 2.12.0/149 values.
    try:
        dump_proc = run_adb(
            adb_path, serial,
            ["shell", "dumpsys", "package", APP_PACKAGE],
            timeout=60,
        )
        dump_text = dump_proc.stdout or ""
        write_text(raw_dir / "dumpsys_package_after_install.txt", dump_text)
        if dump_proc.returncode != 0:
            raise DeviceSmokeError(
                "dumpsys package failed rc=%s: %s" % (dump_proc.returncode, dump_proc.stderr)
            )
        version = parse_package_version(dump_text)
        record["version_check"] = {
            "expected_version_name": EXPECTED_VERSION_NAME,
            "expected_version_code": EXPECTED_VERSION_CODE,
            "actual_version_name": version["version_name"],
            "actual_version_code": version["version_code"],
            "match": (
                version["version_name"] == EXPECTED_VERSION_NAME
                and version["version_code"] == EXPECTED_VERSION_CODE
            ),
            "evidence_file": "raw/dumpsys_package_after_install.txt",
        }
    except Exception as exc:
        record["status"] = "FAILED"
        record["error"] = "version verification failed: %r" % exc
        write_json(run_dir / "install_result.json", record)
        raise

    if not record["version_check"]["match"]:
        record["status"] = "FAILED"
        record["error"] = (
            "installed version mismatch: actual=%s/%s expected=%s/%s"
            % (
                version["version_name"], version["version_code"],
                EXPECTED_VERSION_NAME, EXPECTED_VERSION_CODE,
            )
        )
        write_json(run_dir / "install_result.json", record)
        raise DeviceSmokeError(record["error"])

    record["status"] = "OK"
    write_json(run_dir / "install_result.json", record)
    return record
