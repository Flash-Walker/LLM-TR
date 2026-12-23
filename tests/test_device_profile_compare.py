# -*- coding: utf-8 -*-
"""Tests for LT-WO-07B frozen baseline and device-profile comparison."""
import copy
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

import device_profile  # noqa: E402
import profile_compare  # noqa: E402
from device_common import DeviceSmokeError  # noqa: E402

BASELINE = profile_compare.BASELINE_PATH
LIVE = profile_compare.DEFAULT_SOURCE_PROFILE
STABLE_OPTIONAL_FIELDS = (
    "device_serial",
    "emulator_flags",
    "timezone",
    "rotation",
    "snapshot_name",
)


def load_baseline():
    return json.loads(BASELINE.read_text(encoding="utf-8"))


def load_live():
    return json.loads(LIVE.read_text(encoding="utf-8"))


class FrozenBaseline(unittest.TestCase):
    def test_frozen_baseline_exists(self):
        self.assertTrue(BASELINE.is_file(), "frozen baseline missing: %s" % BASELINE)
        self.assertTrue(LIVE.is_file(), "smoke profile missing: %s" % LIVE)

    def test_baseline_equals_live_minus_volatile_fields_with_new_hash(self):
        live = load_live()
        baseline = load_baseline()
        self.assertNotIn("captured_at", baseline)
        self.assertNotIn("notes", baseline)
        expected = {
            key: copy.deepcopy(value)
            for key, value in live.items()
            if key not in ("captured_at", "notes", "profile_hash")
        }
        expected["profile_hash"] = device_profile.compute_profile_hash(expected)
        self.assertEqual(baseline, expected)
        self.assertEqual(baseline["profile_hash"], "1b1411be39aee33e6004deae5dc5d90221c57a61b23b9caa2d70cdc5bd618402")
        self.assertEqual(device_profile.compute_profile_hash(baseline), baseline["profile_hash"])

    def test_baseline_validates_manually(self):
        self.assertTrue(device_profile.validate_profile_manual(load_baseline()))

    @unittest.skipUnless(importlib.util.find_spec("jsonschema") is not None,
                         "jsonschema not installed in this interpreter")
    def test_baseline_passes_frozen_schema_if_jsonschema_available(self):
        import jsonschema
        schema = json.loads(
            (REPO_ROOT / "contracts" / "device-profile-1.schema.json").read_text(encoding="utf-8")
        )
        jsonschema.Draft202012Validator(schema).validate(load_baseline())

    def test_source_profile_is_not_changed_by_freezing(self):
        raw = LIVE.read_bytes()
        before = hashlib.sha256(raw).hexdigest()
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "baseline.json"
            profile_compare.freeze_baseline(LIVE, out)
            self.assertEqual(hashlib.sha256(LIVE.read_bytes()).hexdigest(), before)
            self.assertTrue(out.is_file())
            frozen = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(frozen, load_baseline())


class ProfileComparison(unittest.TestCase):
    def setUp(self):
        self.baseline = load_baseline()
        self.live = load_live()

    def test_actual_live_matches_frozen_baseline(self):
        result = profile_compare.compare_live_to_baseline(self.live)
        self.assertTrue(result["match"])
        self.assertEqual(result["status"], "MATCH")
        self.assertIsNone(result["execution_status"])
        self.assertEqual(result["oracle_status"], "NOT_EVALUABLE")
        self.assertIsNone(result["target_reproduced"])
        self.assertEqual(result["diff_fields"], [])
        self.assertEqual(result["diffs"], [])
        self.assertEqual(result["ignored_fields"], ["captured_at", "notes", "profile_hash"])
        for field in STABLE_OPTIONAL_FIELDS:
            self.assertIn(field, result["checked_fields"])
        self.assertEqual(result["stable_fields_hash_baseline"], self.baseline["profile_hash"])
        self.assertEqual(result["stable_fields_hash_live"], self.baseline["profile_hash"])
        self.assertNotEqual(result["profile_hash_live"], result["profile_hash_baseline"])

    def test_volatile_fields_do_not_affect_match(self):
        live = copy.deepcopy(self.live)
        live["captured_at"] = "2099-01-01T00:00:00+00:00"
        live["notes"] = "completely different volatile notes"
        live["profile_hash"] = device_profile.compute_profile_hash(live)
        result = profile_compare.compare_profiles(self.baseline, live)
        self.assertTrue(result["match"], result)
        self.assertEqual(result["diff_fields"], [])
        self.assertEqual(result["profile_hash_live"], live["profile_hash"])
        self.assertNotEqual(result["profile_hash_live"], result["profile_hash_baseline"])
        self.assertEqual(
            result["stable_fields_hash_baseline"], result["stable_fields_hash_live"]
        )

    def test_removing_volatile_fields_from_live_still_matches(self):
        live = {
            key: value
            for key, value in self.live.items()
            if key not in ("captured_at", "notes")
        }
        live["profile_hash"] = device_profile.compute_profile_hash(live)
        result = profile_compare.compare_profiles(self.baseline, live)
        self.assertTrue(result["match"])
        self.assertEqual(result["diff_fields"], [])

    def test_single_stable_field_mismatches(self):
        cases = (
            ("model", "other_model"),
            ("density", 440),
            ("timezone", "UTC"),
            ("rotation", 1),
            ("device_serial", "emulator-5556"),
            ("snapshot_name", "default_boot"),
            ("emulator_flags", ["-avd", "Pixel_9", "-no-audio"]),
            ("sdk_int", 35),
            ("locale", "zh-CN"),
        )
        for field, replacement in cases:
            with self.subTest(field=field):
                live = copy.deepcopy(self.live)
                live[field] = replacement
                result = profile_compare.compare_profiles(self.baseline, live)
                self.assertFalse(result["match"])
                self.assertEqual(result["status"], "DEVICE_MISMATCH")
                self.assertEqual(result["execution_status"], "DEVICE_MISMATCH")
                self.assertEqual(result["oracle_status"], "NOT_EVALUABLE")
                self.assertIsNone(result["target_reproduced"])
                self.assertEqual(result["diff_fields"], [field])
                self.assertEqual(result["diff_count"], 1)
                diff = result["diffs"][0]
                self.assertEqual(diff["field"], field)
                self.assertEqual(diff["reason"], "value_mismatch")
                self.assertTrue(diff["expected_present"])
                self.assertTrue(diff["actual_present"])
                self.assertEqual(diff["expected"], self.baseline[field])
                self.assertEqual(diff["actual"], replacement)

    def test_multiple_field_differences_sorted_and_listed(self):
        live = copy.deepcopy(self.live)
        live["width"] = 720
        live["model"] = "wrong_model"
        live["timezone"] = "UTC"
        result = profile_compare.compare_profiles(self.baseline, live)
        self.assertEqual(result["status"], "DEVICE_MISMATCH")
        self.assertEqual(result["diff_fields"], ["model", "timezone", "width"])
        self.assertEqual([d["field"] for d in result["diffs"]], ["model", "timezone", "width"])
        self.assertEqual(result["diff_count"], 3)

    def test_missing_field_in_live_is_reported(self):
        live = copy.deepcopy(self.live)
        del live["density"]
        del live["timezone"]
        del live["snapshot_name"]
        result = profile_compare.compare_profiles(self.baseline, live)
        self.assertFalse(result["match"])
        self.assertEqual(
            result["diff_fields"], ["density", "snapshot_name", "timezone"]
        )
        by_field = {item["field"]: item for item in result["diffs"]}
        for field in ("density", "timezone", "snapshot_name"):
            self.assertEqual(by_field[field]["reason"], "missing_in_live")
            self.assertTrue(by_field[field]["expected_present"])
            self.assertFalse(by_field[field]["actual_present"])
            self.assertIsNone(by_field[field]["actual"])
        self.assertEqual(by_field["density"]["expected"], self.baseline["density"])
        self.assertIsNone(by_field["snapshot_name"]["expected"])

    def test_missing_field_in_baseline_is_reported(self):
        baseline = copy.deepcopy(self.baseline)
        del baseline["timezone"]
        result = profile_compare.compare_profiles(baseline, self.live)
        self.assertFalse(result["match"])
        self.assertEqual(result["diff_fields"], ["timezone"])
        diff = result["diffs"][0]
        self.assertEqual(diff["reason"], "missing_in_baseline")
        self.assertFalse(diff["expected_present"])
        self.assertTrue(diff["actual_present"])
        self.assertEqual(diff["actual"], "GMT")

    def test_optional_field_missing_from_both_is_not_a_diff(self):
        baseline = copy.deepcopy(self.baseline)
        live = copy.deepcopy(self.live)
        del baseline["timezone"]
        del live["timezone"]
        result = profile_compare.compare_profiles(baseline, live)
        self.assertTrue(result["match"])
        self.assertEqual(result["diff_fields"], [])
        self.assertNotIn("timezone", result["checked_fields"])

    def test_extra_field_in_live_is_a_diff(self):
        live = copy.deepcopy(self.live)
        live["unexpected_extra"] = "not in device-profile-1"
        result = profile_compare.compare_profiles(self.baseline, live)
        self.assertFalse(result["match"])
        self.assertEqual(result["diff_fields"], ["unexpected_extra"])
        self.assertEqual(result["diffs"][0]["reason"], "missing_in_baseline")
        self.assertFalse(result["diffs"][0]["expected_present"])
        self.assertTrue(result["diffs"][0]["actual_present"])

    def test_compare_by_file_paths_and_source_metadata(self):
        result = profile_compare.compare_profiles(
            BASELINE, LIVE, baseline_source=str(BASELINE), live_source=str(LIVE)
        )
        self.assertTrue(result["match"])
        self.assertEqual(result["baseline_source"], str(BASELINE))
        self.assertEqual(result["live_source"], str(LIVE))

    def test_bad_input_is_an_error_not_a_mismatch(self):
        with self.assertRaises(profile_compare.DeviceProfileCompareError):
            profile_compare.compare_profiles({"model": "x"}, "not-a-valid-json-file")
        with self.assertRaises(profile_compare.DeviceProfileCompareError):
            profile_compare.compare_profiles(["not", "a", "profile"], self.live)


if __name__ == "__main__":
    unittest.main()
