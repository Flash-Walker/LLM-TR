# -*- coding: utf-8 -*-
"""Capture and freeze a device-profile-1 record from a live AVD.

Every required value comes from the live device or the running AVD's own
config.ini.  There is no fallback to historical/hand-filled values: if a field
cannot be read, collection fails and the smoke run stops.
"""
import hashlib
import json
import re
from pathlib import Path

from device_common import (
    APP_PACKAGE,
    AVD_HOME,
    TARGET_AVD,
    TARGET_IMAGE_ID,
    TARGET_SERIAL,
    DeviceSmokeError,
    now_iso,
    run_adb,
    write_json,
    write_text,
)

REQUIRED_KEYS = (
    "schema_version",
    "device_type",
    "avd_name",
    "image_id",
    "manufacturer",
    "model",
    "build_fingerprint",
    "android_release",
    "sdk_int",
    "abi",
    "width",
    "height",
    "density",
    "locale",
    "font_scale",
    "profile_hash",
)
OPTIONAL_KEYS = (
    "snapshot_name",
    "timezone",
    "rotation",
    "emulator_flags",
    "device_serial",
    "captured_at",
    "notes",
)
ALLOWED_KEYS = set(REQUIRED_KEYS) | set(OPTIONAL_KEYS)


def _text(value):
    return value.strip() if isinstance(value, str) else value


def compute_profile_hash(profile):
    """device-profile-1 section 3.2 canonical hash."""
    payload = {k: v for k, v in profile.items() if k != "profile_hash"}
    canonical = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def validate_profile_manual(profile):
    """A local, dependency-free pre-check mirroring the frozen contract.

    The authoritative check is still ``contracts/device-profile-1.schema.json``
    via JSON Schema Draft 2020-12.  This function catches omissions/typos
    before the profile is written and is also unit-testable.
    """
    if not isinstance(profile, dict):
        raise DeviceSmokeError("profile must be a JSON object")
    missing = [k for k in REQUIRED_KEYS if k not in profile]
    if missing:
        raise DeviceSmokeError("profile is missing required keys: %s" % missing)
    extra = sorted(set(profile) - ALLOWED_KEYS)
    if extra:
        raise DeviceSmokeError("profile has keys not allowed by device-profile-1: %s" % extra)
    if profile["schema_version"] != "device-profile-1":
        raise DeviceSmokeError("bad schema_version")
    if profile["device_type"] not in ("avd", "physical", "other"):
        raise DeviceSmokeError("bad device_type")
    if profile["device_type"] == "avd":
        for key in ("avd_name", "image_id"):
            if not isinstance(profile.get(key), str) or not profile[key].strip():
                raise DeviceSmokeError("device_type=avd requires non-empty %s" % key)
    if not (isinstance(profile.get("avd_name"), str) and profile["avd_name"].strip()):
        if not (isinstance(profile.get("image_id"), str) and profile["image_id"].strip()):
            raise DeviceSmokeError("avd_name or image_id must be non-empty")
    for key in ("manufacturer", "model", "build_fingerprint", "android_release", "abi", "locale"):
        if not isinstance(profile.get(key), str) or not profile[key].strip():
            raise DeviceSmokeError("%s must be a non-empty string" % key)
    for key in ("sdk_int", "width", "height", "density"):
        value = profile.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            raise DeviceSmokeError("%s must be an integer >= 1" % key)
    font_scale = profile.get("font_scale")
    if isinstance(font_scale, bool) or not isinstance(font_scale, (int, float)) or font_scale <= 0:
        raise DeviceSmokeError("font_scale must be a positive number")
    if "snapshot_name" in profile and profile["snapshot_name"] is not None:
        if not isinstance(profile["snapshot_name"], str) or not profile["snapshot_name"].strip():
            raise DeviceSmokeError("snapshot_name must be null or a non-empty string")
    if "timezone" in profile and (
        not isinstance(profile["timezone"], str) or not profile["timezone"].strip()
    ):
        raise DeviceSmokeError("timezone must be a non-empty string when present")
    if "rotation" in profile:
        if profile["rotation"] not in (0, 1, 2, 3):
            raise DeviceSmokeError("rotation must be 0..3")
    if "emulator_flags" in profile:
        flags = profile["emulator_flags"]
        if not isinstance(flags, list) or not all(
            isinstance(x, str) and x for x in flags
        ) or len(flags) != len(set(flags)):
            raise DeviceSmokeError("emulator_flags must be a list of unique non-empty strings")
    if "device_serial" in profile and (
        not isinstance(profile["device_serial"], str) or not profile["device_serial"].strip()
    ):
        raise DeviceSmokeError("device_serial must be a non-empty string when present")
    profile_hash = profile.get("profile_hash")
    if not isinstance(profile_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", profile_hash):
        raise DeviceSmokeError("profile_hash must be 64 lowercase hex characters")
    expected = compute_profile_hash(profile)
    if profile_hash != expected:
        raise DeviceSmokeError(
            "profile_hash mismatch: stored=%s recomputed=%s" % (profile_hash, expected)
        )
    return True


# ---------------------------------------------------------------------------
# Parsers for raw Android command output
# ---------------------------------------------------------------------------
def parse_getprop(text):
    """Parse ``getprop`` output into a dict.  Missing properties are omitted."""
    props = {}
    for line in (text or "").splitlines():
        match = re.match(r"^\[([^\]]+)\]: \[(.*)\]$", line)
        if match:
            props[match.group(1)] = match.group(2)
    return props


def parse_wm_size(text):
    """Return (width, height) from physical size; fail on an override size."""
    text = text or ""
    physical = re.search(r"Physical size:\s*(\d+)x(\d+)", text)
    override = re.search(r"Override size:\s*(\d+)x(\d+)", text)
    if not physical:
        raise DeviceSmokeError("wm size has no Physical size line")
    if override:
        raise DeviceSmokeError(
            "wm size has an override (%s); refusing to use non-physical size"
            % override.group(0)
        )
    return int(physical.group(1)), int(physical.group(2))


def parse_wm_density(text):
    """Return physical density; fail on an override density."""
    text = text or ""
    physical = re.search(r"Physical density:\s*(\d+)", text)
    override = re.search(r"Override density:\s*(\d+)", text)
    if not physical:
        raise DeviceSmokeError("wm density has no Physical density line")
    if override:
        raise DeviceSmokeError(
            "wm density has an override (%s); refusing to use non-physical density"
            % override.group(0)
        )
    return int(physical.group(1))


def parse_font_scale(text):
    raw = (text or "").strip()
    if not raw or raw.lower() == "null":
        raise DeviceSmokeError("font_scale setting is missing (raw=%r)" % raw)
    try:
        value = float(raw)
    except ValueError:
        raise DeviceSmokeError("font_scale is not numeric: %r" % raw)
    if value <= 0:
        raise DeviceSmokeError("font_scale must be > 0, got %r" % raw)
    return value


def parse_rotation(window_displays_text, input_text, user_rotation_text):
    """Return (rotation, source, candidates) from live display evidence.

    Preference order:
      1. WindowManager ``mCurrentRotation=ROTATION_n``
      2. InputReader ``SurfaceOrientation: n``
      3. InputReader viewport ``orientation=n``
      4. WindowManager ``rotation=n``
      5. Settings ``user_rotation`` (only when auto-rotate is off; numeric 0..3)

    All candidates are returned for evidence; rotation must be 0..3.
    """
    candidates = []
    patterns = (
        ("window_displays:mCurrentRotation", window_displays_text,
         r"mCurrentRotation=ROTATION_(\d)"),
        ("input:SurfaceOrientation", input_text,
         r"SurfaceOrientation:\s*(\d)"),
        ("input:orientation", input_text,
         r"\borientation=(\d+)\b"),
        ("window_displays:rotation", window_displays_text,
         r"(?<![A-Za-z])rotation=(\d)\b"),
    )
    for name, text, pattern in patterns:
        match = re.search(pattern, text or "")
        if match:
            candidates.append({"source": name, "value": int(match.group(1))})
    for item in candidates:
        if item["value"] in (0, 1, 2, 3):
            return item["value"], item["source"], candidates
    raw = (user_rotation_text or "").strip()
    if raw.isdigit():
        value = int(raw)
        if value in (0, 1, 2, 3):
            candidates.append({"source": "settings:user_rotation", "value": value})
            return value, "settings:user_rotation", candidates
    raise DeviceSmokeError(
        "unable to determine display rotation from dumpsys/settings; candidates=%r"
        % candidates
    )


def parse_avd_ini(path):
    """Parse the tiny avd/<name>.ini files (no INI sections)."""
    result = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        result[key.strip()] = value.strip()
    return result


def parse_avd_config(path):
    """Parse an AVD config.ini into key -> raw string."""
    result = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        result[key.strip()] = value.strip()
    return result


def resolve_avd_directory(avd_name=TARGET_AVD, avd_home=AVD_HOME):
    """Resolve the real AVD directory using the AVD .ini, not a hard-coded E: path."""
    ini_path = Path(avd_home) / (avd_name + ".ini")
    if not ini_path.is_file():
        raise DeviceSmokeError("AVD ini not found: %s" % ini_path)
    ini = parse_avd_ini(ini_path)
    raw_path = ini.get("path")
    if not raw_path:
        raise DeviceSmokeError("AVD ini has no path=: %s" % ini_path)
    avd_dir = Path(raw_path)
    if not avd_dir.is_absolute():
        avd_dir = (Path(avd_home) / raw_path).resolve()
    if not avd_dir.is_dir():
        raise DeviceSmokeError("AVD directory does not exist: %s" % avd_dir)
    return avd_dir


def image_id_from_avd_config(config):
    """Derive image id from the AVD config's image.sysdir.1 path.

    e.g. system-images\\android-36\\google_apis_playstore\\x86_64\\ becomes
    system-images;android-36;google_apis_playstore;x86_64 (the AVD manager id
    form).  This is actual host AVD metadata, not a getprop value.
    """
    raw = (config or {}).get("image.sysdir.1", "").strip()
    if not raw:
        raise DeviceSmokeError("AVD config has no image.sysdir.1")
    parts = [p for p in re.split(r"[\\/]+", raw.strip("\\/")) if p]
    if len(parts) < 4 or parts[0] != "system-images":
        raise DeviceSmokeError("unexpected AVD image.sysdir.1: %r" % raw)
    return ";".join(parts)


def _require_nonempty(props, key):
    value = _text(props.get(key))
    if not value:
        raise DeviceSmokeError("getprop %s is missing/empty" % key)
    return value


# ---------------------------------------------------------------------------
# Live collection
# ---------------------------------------------------------------------------
def capture_adb(adb_path, serial, args, raw_dir, name, timeout=30,
                command_log=None, required=True):
    """Run an adb command and persist its stdout/stderr/exit metadata."""
    proc = run_adb(adb_path, serial, args, timeout=timeout)
    raw_dir = Path(raw_dir)
    stdout_path = raw_dir / (name + ".txt")
    stderr_path = raw_dir / (name + ".stderr.txt")
    write_text(stdout_path, proc.stdout or "")
    if proc.stderr:
        write_text(stderr_path, proc.stderr)
    record = {
        "at": now_iso(),
        "argv": ["adb", "-s", serial] + list(args),
        "returncode": proc.returncode,
        "stdout_file": stdout_path.name,
        "stderr_file": stderr_path.name if proc.stderr else None,
    }
    if command_log is not None:
        command_log.append(record)
    write_json(raw_dir / "commands.json", command_log or [record])
    if required and proc.returncode != 0:
        raise DeviceSmokeError(
            "command failed rc=%s: adb %s\nstderr=%s"
            % (proc.returncode, " ".join(args), proc.stderr)
        )
    return proc


def _collect_raw(adb_path, serial, raw_dir, command_log):
    raw_dir = Path(raw_dir)
    raw_dir.mkdir(parents=True, exist_ok=True)
    captures = {}

    def run(name, args, timeout=30, required=True):
        proc = capture_adb(
            adb_path, serial, args, raw_dir, name, timeout=timeout,
            command_log=command_log, required=required,
        )
        captures[name] = proc
        return proc

    run("getprop", ["shell", "getprop"], timeout=45)
    run("wm_size", ["shell", "wm", "size"])
    run("wm_density", ["shell", "wm", "density"])
    run("settings_font_scale", ["shell", "settings", "get", "system", "font_scale"])
    run("settings_user_rotation", ["shell", "settings", "get", "system", "user_rotation"])
    run("settings_accelerometer_rotation",
        ["shell", "settings", "get", "system", "accelerometer_rotation"])
    run("settings_system_locales", ["shell", "settings", "get", "system", "system_locales"])
    run("settings_auto_time_zone", ["shell", "settings", "get", "global", "auto_time_zone"])
    run("sys_boot_completed", ["shell", "getprop", "sys.boot_completed"])
    run("emu_avd_name", ["emu", "avd", "name"])
    run("dumpsys_package", ["shell", "dumpsys", "package", APP_PACKAGE], timeout=60)
    run("dumpsys_window_displays", ["shell", "dumpsys", "window", "displays"], timeout=60)
    run("dumpsys_input", ["shell", "dumpsys", "input"], timeout=60)
    run("pm_path", ["shell", "pm", "path", APP_PACKAGE])
    return captures


def collect_profile(adb_path, serial, run_dir, raw_dir=None,
                    emulator_flags=None, avd_name=TARGET_AVD,
                    avd_home=AVD_HOME, captured_at=None):
    """Collect raw evidence, build device_profile.json, and return profile+meta.

    ``run_dir`` is where device_profile.json goes; ``raw_dir`` defaults to
    ``run_dir/raw``.  Nothing is backfilled from history: missing live fields
    raise DeviceSmokeError before a profile is written.
    """
    run_dir = Path(run_dir)
    raw_dir = Path(raw_dir) if raw_dir else (run_dir / "raw")
    raw_dir.mkdir(parents=True, exist_ok=True)
    command_log = []

    captures = _collect_raw(adb_path, serial, raw_dir, command_log)
    props = parse_getprop(captures["getprop"].stdout)

    manufacturer = _require_nonempty(props, "ro.product.manufacturer")
    model = _require_nonempty(props, "ro.product.model")
    build_fingerprint = _require_nonempty(props, "ro.build.fingerprint")
    android_release = _require_nonempty(props, "ro.build.version.release")
    sdk_raw = _require_nonempty(props, "ro.build.version.sdk")
    abi = _require_nonempty(props, "ro.product.cpu.abi")
    try:
        sdk_int = int(sdk_raw)
    except ValueError:
        raise DeviceSmokeError("ro.build.version.sdk is not an integer: %r" % sdk_raw)

    locale = _text(props.get("persist.sys.locale")) or _text(props.get("ro.product.locale"))
    locale_source = "persist.sys.locale" if _text(props.get("persist.sys.locale")) else "ro.product.locale"
    if not locale:
        raw_locales = (captures["settings_system_locales"].stdout or "").strip()
        if raw_locales and raw_locales.lower() != "null":
            locale = raw_locales.split(",")[0].strip()
            locale_source = "settings:system_locales"
    if not locale:
        raise DeviceSmokeError("unable to determine device locale from getprop/settings")

    timezone = _text(props.get("persist.sys.timezone"))
    if not timezone:
        raise DeviceSmokeError("getprop persist.sys.timezone is missing/empty")

    width, height = parse_wm_size(captures["wm_size"].stdout)
    density = parse_wm_density(captures["wm_density"].stdout)
    font_scale = parse_font_scale(captures["settings_font_scale"].stdout)

    rotation, rotation_source, rotation_candidates = parse_rotation(
        captures["dumpsys_window_displays"].stdout,
        captures["dumpsys_input"].stdout,
        captures["settings_user_rotation"].stdout,
    )

    avd_dir = resolve_avd_directory(avd_name=avd_name, avd_home=avd_home)
    avd_config = parse_avd_config(avd_dir / "config.ini")
    image_id = image_id_from_avd_config(avd_config)

    avd_name_raw = (captures["emu_avd_name"].stdout or "").splitlines()
    running_avd = avd_name_raw[0].strip() if avd_name_raw else ""
    if running_avd != avd_name:
        raise DeviceSmokeError(
            "profile collection is not on target AVD: running=%r expected=%r"
            % (running_avd, avd_name)
        )

    boot_raw = (captures["sys_boot_completed"].stdout or "").strip()
    if boot_raw != "1":
        raise DeviceSmokeError("sys.boot_completed is not 1 at profile capture")

    flags = list(emulator_flags) if emulator_flags is not None else []
    profile = {
        "schema_version": "device-profile-1",
        "device_type": "avd",
        "avd_name": avd_name,
        "image_id": image_id,
        "manufacturer": manufacturer,
        "model": model,
        "build_fingerprint": build_fingerprint,
        "android_release": android_release,
        "sdk_int": sdk_int,
        "abi": abi,
        "width": width,
        "height": height,
        "density": density,
        "locale": locale,
        "font_scale": font_scale,
        "snapshot_name": None,
        "timezone": timezone,
        "rotation": rotation,
        "emulator_flags": flags,
        "device_serial": serial,
        "captured_at": captured_at or now_iso(),
        "notes": (
            "Live device smoke on AVD %s for %s; headless launch with -no-window; "
            "values read from getprop/wm/settings/dumpsys and AVD config.ini."
            % (avd_name, APP_PACKAGE)
        ),
    }
    profile["profile_hash"] = compute_profile_hash(profile)
    validate_profile_manual(profile)

    write_json(run_dir / "device_profile.json", profile)
    write_json(
        raw_dir / "parsed_fields.json",
        {
            "captured_at": profile["captured_at"],
            "device_serial": serial,
            "manufacturer": manufacturer,
            "model": model,
            "build_fingerprint": build_fingerprint,
            "android_release": android_release,
            "sdk_int": sdk_int,
            "abi": abi,
            "width": width,
            "height": height,
            "density": density,
            "locale": locale,
            "locale_source": locale_source,
            "font_scale": font_scale,
            "timezone": timezone,
            "timezone_source": "getprop persist.sys.timezone",
            "rotation": rotation,
            "rotation_source": rotation_source,
            "rotation_candidates": rotation_candidates,
            "snapshot_name": None,
            "emulator_flags": flags,
            "avd_directory": str(avd_dir),
            "avd_config": avd_config,
            "running_avd": running_avd,
            "boot_completed": boot_raw,
            "image_id_source": "AVD config.ini image.sysdir.1",
            "expected_target_image_id": TARGET_IMAGE_ID,
        },
    )
    meta = {
        "locale_source": locale_source,
        "rotation_source": rotation_source,
        "rotation_candidates": rotation_candidates,
        "avd_directory": str(avd_dir),
        "image_id": image_id,
        "raw_dir": str(raw_dir),
    }
    return profile, meta


def validate_profile_file(profile_path, schema_path=None):
    """Re-read device_profile.json and verify key shape + profile_hash.

    If jsonschema is importable (the Anaconda interpreter has it, the Python
    3.9 runtime used for device work does not), also validate the frozen JSON
    Schema.  Returns a JSON-serialisable validation report.
    """
    profile_path = Path(profile_path)
    profile = json.loads(profile_path.read_text(encoding="utf-8"))
    validate_profile_manual(profile)
    report = {
        "profile_path": str(profile_path),
        "manual_contract_checks": "PASS",
        "profile_hash_stored": profile["profile_hash"],
        "profile_hash_recomputed": compute_profile_hash(profile),
        "hash_match": profile["profile_hash"] == compute_profile_hash(profile),
        "schema_validation": "NOT_RUN_MISSING_JSONSCHEMA",
    }
    if schema_path is not None:
        try:
            import jsonschema  # type: ignore
        except Exception:
            return report
        schema = json.loads(Path(schema_path).read_text(encoding="utf-8"))
        validator = jsonschema.Draft202012Validator(schema)
        errors = sorted(validator.iter_errors(profile), key=lambda e: list(e.path))
        report["schema_validation"] = "PASS" if not errors else "FAIL"
        report["schema_errors"] = [e.message for e in errors]
        if errors:
            raise DeviceSmokeError("device_profile failed JSON Schema: %s" % errors[0].message)
    return report
