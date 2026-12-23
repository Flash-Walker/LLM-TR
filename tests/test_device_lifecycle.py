# -*- coding: utf-8 -*-
"""Offline guardrail tests for the LT-WO-07 AVD lifecycle helpers."""
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[1]
DEVICE_DIR = REPO_ROOT / "platform" / "device"
if str(DEVICE_DIR) not in sys.path:
    sys.path.insert(0, str(DEVICE_DIR))

import device_common  # noqa: E402
import device_lifecycle  # noqa: E402
from device_common import DeviceSmokeError  # noqa: E402


class _Proc:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class LaunchGuardrails(unittest.TestCase):
    def test_build_launch_args_is_fixed_target(self):
        args = device_lifecycle.build_launch_args()
        self.assertIn("-no-window", args)
        self.assertEqual(args[args.index("-avd") + 1], "Pixel_9")
        self.assertEqual(args[args.index("-port") + 1], "5554")
        self.assertNotIn("-wipe-data", args)

    def test_reject_wrong_avd(self):
        args = device_lifecycle.build_launch_args()
        args[args.index("-avd") + 1] = "Pixel_9_b"
        with self.assertRaises(DeviceSmokeError):
            device_lifecycle.validate_launch_args(args)

    def test_reject_missing_no_window(self):
        args = [a for a in device_lifecycle.build_launch_args() if a != "-no-window"]
        with self.assertRaises(DeviceSmokeError):
            device_lifecycle.validate_launch_args(args)

    def test_reject_wrong_port(self):
        args = list(device_lifecycle.build_launch_args())
        args[args.index("-port") + 1] = "5556"
        with self.assertRaises(DeviceSmokeError):
            device_lifecycle.validate_launch_args(args)

    def test_reject_wipe_data(self):
        args = list(device_lifecycle.build_launch_args()) + ["-wipe-data"]
        with self.assertRaises(DeviceSmokeError):
            device_lifecycle.validate_launch_args(args)

    def test_run_adb_rejects_wrong_serial_before_subprocess(self):
        with patch.object(device_common, "run_command") as run_mock:
            with self.assertRaises(DeviceSmokeError):
                device_common.run_adb("adb.exe", "emulator-5556", ["shell", "getprop"])
            run_mock.assert_not_called()


class TargetPreflight(unittest.TestCase):
    def test_free_target_passes(self):
        with patch.object(device_lifecycle, "adb_devices",
                          return_value=(_Proc(0, "List of devices attached\n"), [])), \
                patch.object(device_lifecycle, "port_in_use", return_value=False):
            evidence = device_lifecycle.preflight_target_environment("adb.exe")
        self.assertFalse(evidence["target_serial_present"])
        self.assertFalse(evidence["port_5554_in_use"])

    def test_existing_target_is_rejected(self):
        with patch.object(device_lifecycle, "adb_devices",
                          return_value=(_Proc(0, "List of devices attached\nemulator-5554\tdevice\n"),
                                        ["emulator-5554"])), \
                patch.object(device_lifecycle, "port_in_use", return_value=True):
            with self.assertRaises(DeviceSmokeError):
                device_lifecycle.preflight_target_environment("adb.exe")

    def test_busy_port_is_rejected(self):
        with patch.object(device_lifecycle, "adb_devices",
                          return_value=(_Proc(0, "List of devices attached\n"), [])), \
                patch.object(device_lifecycle, "port_in_use", return_value=True):
            with self.assertRaises(DeviceSmokeError):
                device_lifecycle.preflight_target_environment("adb.exe")

    def test_stop_emulator_none_is_skipped(self):
        self.assertEqual(device_lifecycle.stop_emulator(None)["status"], "skipped")


if __name__ == "__main__":
    unittest.main()
