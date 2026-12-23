# -*- coding: utf-8 -*-
"""Read-only-in-source reset wrapper for the historical RestartWiki_rename.py.

LT-WO-07 requirements:
- do not modify the historical script;
- verify the packaged preset_3lists.db SHA-256;
- load the script, override ADB/SERIAL/PRESET, then call main();
- only serial emulator-5554 is allowed.

Run as:
    python -B platform/device/device_reset.py --execute

The orchestrator captures stdout/stderr and the process exit code.  The child
process never writes bytecode (``-B`` + sys.dont_write_bytecode), so the source
package is not modified by import.
"""
import argparse
import importlib.util
import sys
from pathlib import Path

sys.dont_write_bytecode = True

# When run directly, Python puts platform/device on sys.path.  This explicit
# guard also makes the module importable when loaded from tests.
_THIS_DIR = str(Path(__file__).resolve().parent)
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

from device_common import (  # noqa: E402
    ADB_PATH,
    PRESET_DB_PATH,
    PRESET_SHA256,
    RESET_SCRIPT_PATH,
    RESET_SCRIPT_SHA256,
    TARGET_SERIAL,
    DeviceSmokeError,
    assert_target_serial,
    sha256_file,
)


def verify_reset_inputs(script_path=RESET_SCRIPT_PATH, preset_path=PRESET_DB_PATH,
                        expected_script_sha256=RESET_SCRIPT_SHA256,
                        expected_preset_sha256=PRESET_SHA256):
    """Verify the preset (required) and historical script (fail-closed guard)."""
    script_path = Path(script_path)
    preset_path = Path(preset_path)
    if not script_path.is_file():
        raise DeviceSmokeError("historical reset script not found: %s" % script_path)
    if not preset_path.is_file():
        raise DeviceSmokeError("packaged preset DB not found: %s" % preset_path)
    preset_sha = sha256_file(preset_path)
    script_sha = sha256_file(script_path)
    if preset_sha.lower() != expected_preset_sha256.lower():
        raise DeviceSmokeError(
            "preset SHA-256 mismatch: actual=%s expected=%s"
            % (preset_sha, expected_preset_sha256)
        )
    if expected_script_sha256 and script_sha.lower() != expected_script_sha256.lower():
        raise DeviceSmokeError(
            "historical reset script SHA-256 mismatch: actual=%s expected=%s"
            % (script_sha, expected_script_sha256)
        )
    return {
        "script_path": str(script_path),
        "script_sha256": script_sha,
        "preset_path": str(preset_path),
        "preset_sha256": preset_sha,
        "preset_bytes": preset_path.stat().st_size,
    }


def configure_historical_module(module, adb_path, serial, preset_path):
    """Override module-level constants used by the historical script."""
    assert_target_serial(serial)
    module.ADB = str(adb_path)
    module.SERIAL = serial
    module.PRESET = str(preset_path)
    return module


def load_historical_reset_script(script_path, adb_path, serial, preset_path):
    """Load the historical script without running it, then apply overrides."""
    # Extra belt-and-braces: no __pycache__ in the source package.
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location(
        "llmtr_historical_restart_wiki_rename", str(script_path)
    )
    if spec is None or spec.loader is None:
        raise DeviceSmokeError("cannot create import spec for %s" % script_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    configure_historical_module(module, adb_path, serial, preset_path)
    if getattr(module, "ADB", None) != str(adb_path):
        raise DeviceSmokeError("ADB override did not stick")
    if getattr(module, "SERIAL", None) != serial:
        raise DeviceSmokeError("SERIAL override did not stick")
    if getattr(module, "PRESET", None) != str(preset_path):
        raise DeviceSmokeError("PRESET override did not stick")
    return module


def build_arg_parser():
    parser = argparse.ArgumentParser(
        description="LT-WO-07/LT-WO-10 reset wrapper (does not modify the historical script)"
    )
    parser.add_argument(
        "--execute", action="store_true",
        help="actually run restart.main(); without this flag no device action occurs",
    )
    parser.add_argument(
        "--script-path", default=str(RESET_SCRIPT_PATH),
        help="historical RestartWiki_rename.py path (default: source package copy)",
    )
    parser.add_argument(
        "--preset-path", default=str(PRESET_DB_PATH),
        help="packaged preset_3lists.db path (default: source package copy)",
    )
    return parser


def run_wrapper(argv=None):
    """CLI entry: validate, load/override, call main(), return its exit code."""
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    if not args.execute:
        print("refusing to run without --execute", file=sys.stderr)
        return 2
    script_path = Path(args.script_path)
    preset_path = Path(args.preset_path)
    evidence = verify_reset_inputs(script_path=script_path, preset_path=preset_path)
    print(
        "[LT-WO-07/10 reset wrapper] serial=%s preset_sha256=%s script_sha256=%s preset_path=%s"
        % (
            TARGET_SERIAL,
            evidence["preset_sha256"],
            evidence["script_sha256"],
            evidence["preset_path"],
        ),
        file=sys.stderr,
        flush=True,
    )
    module = load_historical_reset_script(
        script_path, ADB_PATH, TARGET_SERIAL, preset_path
    )
    exit_code = module.main()
    return 0 if exit_code == 0 else 1


if __name__ == "__main__":
    try:
        sys.exit(run_wrapper())
    except DeviceSmokeError as exc:
        print("reset wrapper refused: %s" % exc, file=sys.stderr)
        sys.exit(1)
    except Exception as exc:
        import traceback
        traceback.print_exc()
        print("reset wrapper failed: %r" % exc, file=sys.stderr)
        sys.exit(1)
