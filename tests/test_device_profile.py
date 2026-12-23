# -*- coding: utf-8 -*-
"""Offline tests for LT-WO-07 device-profile parsing, hashing, and validation."""
import hashlib
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEVICE_DIR = REPO_ROOT / "platform" / "device"
if str(DEVICE_DIR) not in sys.path:
    sys.path.insert(0, str(DEVICE_DIR))

import device_app  # noqa: E402
import device_profile  # noqa: E402
from device_common import DeviceSmokeError  # noqa: E402


def synthetic_profile():
    """A test-only profile; clearly not the live Pixel_9 profile."""
    profile = {
        "schema_version": "device-profile-1",
        "device_type": "avd",
        "avd_name": "Test_AVD",
        "image_id": "system-images;android-00;google_apis;x86_64",
        "manufacturer": "TestMaker",
        "model": "TestModel",
        "build_fingerprint": "test/fingerprint/unit",
        "android_release": "9",
        "sdk_int": 28,
        "abi": "x86_64",
        "width": 1080,
        "height": 2424,
        "density": 420,
        "locale": "en-US",
        "font_scale": 1.0,
        "snapshot_name": None,
        "timezone": "UTC",
        "rotation": 0,
        "emulator_flags": ["-no-window"],
        "device_serial": "emulator-5554",
        "captured_at": "2026-12-17T00:00:00+08:00",
        "notes": "unit-test fixture, not a live device profile",
    }
    payload = dict(profile)
    canonical = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    profile["profile_hash"] = hashlib.sha256(canonical).hexdigest()
    return profile


class GetpropAndDisplayParsers(unittest.TestCase):
    def test_parse_getprop(self):
        text = "[ro.product.model]: [sdk_gphone64_x86_64]\n[ro.build.version.sdk]: [36]\n"
        props = device_profile.parse_getprop(text)
        self.assertEqual(props["ro.product.model"], "sdk_gphone64_x86_64")
        self.assertEqual(props["ro.build.version.sdk"], "36")

    def test_wm_size_physical(self):
        self.assertEqual(device_profile.parse_wm_size("Physical size: 1080x2424\n"), (1080, 2424))

    def test_wm_size_override_is_rejected(self):
        text = "Physical size: 1080x2424\nOverride size: 720x1600\n"
        with self.assertRaises(DeviceSmokeError):
            device_profile.parse_wm_size(text)

    def test_wm_density_physical_and_override(self):
        self.assertEqual(device_profile.parse_wm_density("Physical density: 420\n"), 420)
        with self.assertRaises(DeviceSmokeError):
            device_profile.parse_wm_density("Physical density: 420\nOverride density: 320\n")

    def test_font_scale(self):
        self.assertEqual(device_profile.parse_font_scale("1.0\n"), 1.0)
        with self.assertRaises(DeviceSmokeError):
            device_profile.parse_font_scale("null\n")
        with self.assertRaises(DeviceSmokeError):
            device_profile.parse_font_scale("0\n")

    def test_rotation_prefers_window_current_rotation(self):
        rotation, source, candidates = device_profile.parse_rotation(
            "mCurrentRotation=ROTATION_0\n", "", "2\n"
        )
        self.assertEqual(rotation, 0)
        self.assertEqual(source, "window_displays:mCurrentRotation")
        self.assertTrue(candidates)

    def test_rotation_from_input_surface_orientation(self):
        rotation, source, _ = device_profile.parse_rotation(
            "rotation=3\n", "SurfaceOrientation: 1\n", "null\n"
        )
        self.assertEqual(rotation, 1)
        self.assertEqual(source, "input:SurfaceOrientation")

    def test_rotation_falls_back_to_settings_user_rotation(self):
        rotation, source, _ = device_profile.parse_rotation("", "", "2\n")
        self.assertEqual(rotation, 2)
        self.assertEqual(source, "settings:user_rotation")

    def test_rotation_missing_everywhere_raises(self):
        with self.assertRaises(DeviceSmokeError):
            device_profile.parse_rotation("rotation=n/a\n", "", "null\n")

    def test_image_id_from_config(self):
        config = {
            "image.sysdir.1": "system-images\\android-36\\google_apis_playstore\\x86_64\\",
            "tag.id": "google_apis_playstore",
        }
        self.assertEqual(
            device_profile.image_id_from_avd_config(config),
            "system-images;android-36;google_apis_playstore;x86_64",
        )
        with self.assertRaises(DeviceSmokeError):
            device_profile.image_id_from_avd_config({"image.sysdir.1": "weird\\path"})


class ProfileHashAndValidation(unittest.TestCase):
    def test_hash_matches_canonical_formula_and_validates(self):
        profile = synthetic_profile()
        self.assertTrue(device_profile.validate_profile_manual(profile))
        self.assertEqual(profile["profile_hash"], device_profile.compute_profile_hash(profile))
        self.assertRegex(profile["profile_hash"], r"^[0-9a-f]{64}$")

    def test_optional_field_changes_hash(self):
        profile = synthetic_profile()
        before = profile["profile_hash"]
        profile["notes"] = profile["notes"] + " changed"
        self.assertNotEqual(device_profile.compute_profile_hash(profile), before)

    def test_required_missing_is_rejected(self):
        profile = synthetic_profile()
        del profile["width"]
        profile["profile_hash"] = device_profile.compute_profile_hash(profile)
        with self.assertRaises(DeviceSmokeError):
            device_profile.validate_profile_manual(profile)

    def test_extra_field_is_rejected(self):
        profile = synthetic_profile()
        profile["raw_getprop"] = "not allowed by additionalProperties=false"
        profile["profile_hash"] = device_profile.compute_profile_hash(profile)
        with self.assertRaises(DeviceSmokeError):
            device_profile.validate_profile_manual(profile)

    def test_avd_requires_both_identity_strings(self):
        profile = synthetic_profile()
        profile["image_id"] = None
        profile["profile_hash"] = device_profile.compute_profile_hash(profile)
        with self.assertRaises(DeviceSmokeError):
            device_profile.validate_profile_manual(profile)

    def test_bad_font_scale_rotation_and_hash(self):
        for field, value in (("font_scale", 0), ("rotation", 4)):
            profile = synthetic_profile()
            profile[field] = value
            profile["profile_hash"] = device_profile.compute_profile_hash(profile)
            with self.subTest(field=field):
                with self.assertRaises(DeviceSmokeError):
                    device_profile.validate_profile_manual(profile)
        profile = synthetic_profile()
        profile["profile_hash"] = "0" * 64
        with self.assertRaises(DeviceSmokeError):
            device_profile.validate_profile_manual(profile)

    def test_validate_file_recomputes_hash(self):
        profile = synthetic_profile()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "device_profile.json"
            path.write_text(json.dumps(profile, ensure_ascii=False, indent=2), encoding="utf-8")
            report = device_profile.validate_profile_file(path)
            self.assertEqual(report["manual_contract_checks"], "PASS")
            self.assertTrue(report["hash_match"])

    @unittest.skipUnless(importlib.util.find_spec("jsonschema") is not None,
                         "jsonschema not installed in this interpreter")
    def test_synthetic_profile_passes_frozen_schema_if_jsonschema_available(self):
        import jsonschema
        schema = json.loads(
            (REPO_ROOT / "contracts" / "device-profile-1.schema.json").read_text(encoding="utf-8")
        )
        jsonschema.Draft202012Validator(schema).validate(synthetic_profile())


class PackageVersionParsing(unittest.TestCase):
    def test_parse_actual_50550_identity(self):
        dump = (
            "Packages:\n"
            "  Package [org.wikipedia.alpha] (abc):\n"
            "    versionCode=50550 minSdk=23 targetSdk=36\n"
            "    versionName=2.7.50550-alpha-2025-11-17\n"
        )
        self.assertEqual(
            device_app.parse_package_version(dump),
            {"version_code": "50550", "version_name": "2.7.50550-alpha-2025-11-17"},
        )

    def test_manifest_error_versions_are_not_the_live_baseline(self):
        # Regression guard for the ruled decision: never expect 2.12.0/149.
        self.assertNotEqual(device_app.EXPECTED_VERSION_CODE, "149")
        self.assertNotEqual(device_app.EXPECTED_VERSION_NAME, "2.12.0")

    def test_parse_missing_version_raises(self):
        with self.assertRaises(DeviceSmokeError):
            device_app.parse_package_version("Package [x] no version fields")


if __name__ == "__main__":
    unittest.main()
