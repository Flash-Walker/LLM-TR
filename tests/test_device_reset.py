# -*- coding: utf-8 -*-
"""Offline tests for the LT-WO-07 reset wrapper (no device calls)."""
import contextlib
import hashlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

REPO_ROOT = Path(__file__).resolve().parents[1]
DEVICE_DIR = REPO_ROOT / "platform" / "device"
if str(DEVICE_DIR) not in sys.path:
    sys.path.insert(0, str(DEVICE_DIR))

import device_reset  # noqa: E402
from device_common import (  # noqa: E402
    ADB_PATH,
    PRESET_DB_PATH,
    PRESET_SHA256,
    RESET_SCRIPT_PATH,
    RESET_SCRIPT_SHA256,
    DeviceSmokeError,
    sha256_file,
)


class PresetIntegrity(unittest.TestCase):
    def test_temp_files_hash_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = root / "RestartWiki_rename.py"
            preset = root / "preset_3lists.db"
            script.write_text("def main():\n    return 0\n", encoding="utf-8")
            preset.write_bytes(b"preset contents")
            script_sha = hashlib.sha256(script.read_bytes()).hexdigest()
            preset_sha = hashlib.sha256(preset.read_bytes()).hexdigest()
            evidence = device_reset.verify_reset_inputs(
                script_path=script, preset_path=preset,
                expected_script_sha256=script_sha,
                expected_preset_sha256=preset_sha,
            )
            self.assertEqual(evidence["preset_sha256"], preset_sha)
            self.assertEqual(evidence["script_sha256"], script_sha)
            with self.assertRaises(DeviceSmokeError):
                device_reset.verify_reset_inputs(
                    script_path=script, preset_path=preset,
                    expected_script_sha256=script_sha,
                    expected_preset_sha256="0" * 64,
                )

    @unittest.skipUnless(RESET_SCRIPT_PATH.is_file() and PRESET_DB_PATH.is_file(),
                         "source package not available")
    def test_real_packaged_inputs_match_frozen_hashes(self):
        evidence = device_reset.verify_reset_inputs()
        self.assertEqual(evidence["preset_sha256"], PRESET_SHA256)
        self.assertEqual(evidence["script_sha256"], RESET_SCRIPT_SHA256)
        self.assertEqual(sha256_file(PRESET_DB_PATH), PRESET_SHA256)
        self.assertEqual(sha256_file(RESET_SCRIPT_PATH), RESET_SCRIPT_SHA256)


class OverrideAndLoading(unittest.TestCase):
    def test_configure_historical_module_sets_three_globals(self):
        module = SimpleNamespace(ADB="old", SERIAL="old", PRESET="old")
        device_reset.configure_historical_module(
            module, ADB_PATH, "emulator-5554", PRESET_DB_PATH
        )
        self.assertEqual(module.ADB, str(ADB_PATH))
        self.assertEqual(module.SERIAL, "emulator-5554")
        self.assertEqual(module.PRESET, str(PRESET_DB_PATH))

    def test_configure_rejects_wrong_serial(self):
        module = SimpleNamespace()
        with self.assertRaises(DeviceSmokeError):
            device_reset.configure_historical_module(
                module, ADB_PATH, "emulator-5556", PRESET_DB_PATH
            )

    def test_loader_overrides_fake_historical_script(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "fake_restart.py"
            script.write_text(
                "ADB = 'old-adb'\n"
                "SERIAL = 'old-serial'\n"
                "PRESET = 'old-preset'\n"
                "def main():\n"
                "    print('RESTART-WIKI-RENAME OK')\n"
                "    return 0\n",
                encoding="utf-8",
            )
            preset = Path(tmp) / "preset.db"
            preset.write_bytes(b"fake")
            module = device_reset.load_historical_reset_script(
                script, ADB_PATH, "emulator-5554", preset
            )
            self.assertEqual(module.ADB, str(ADB_PATH))
            self.assertEqual(module.SERIAL, "emulator-5554")
            self.assertEqual(module.PRESET, str(preset))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = module.main()
            self.assertEqual(rc, 0)
            self.assertIn("RESTART-WIKI-RENAME OK", out.getvalue())

    def test_cli_refuses_without_execute(self):
        env = os.environ.copy()
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        proc = subprocess.run(
            [sys.executable, "-B", str(DEVICE_DIR / "device_reset.py")],
            cwd=str(REPO_ROOT), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=30,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("refusing to run without --execute", proc.stderr)


if __name__ == "__main__":
    unittest.main()
