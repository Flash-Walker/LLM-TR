# -*- coding: utf-8 -*-
"""Integrity tests for the LT-WO-09B M3 platform sample package.

Reads only (no upload, no device, no model).  The zip is deterministic when
built by ``packages/build_package.py``; source-directory checks are skipped when
the read-only external source package is not present on this machine.
"""
import hashlib
import json
import sys
import unittest
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PACKAGES = REPO_ROOT / "packages"
ZIP_PATH = PACKAGES / "wiki_rename102_v2_platform_package.zip"
REPORT_PATH = PACKAGES / "wiki_rename102_v2_platform_package.build.json"
SOURCE_DIR = Path(r"D:\KEA\v1.0.3\Kea2\LLM_TR\wiki_rename102_v2")
SOURCE_ZIP = Path(r"D:\KEA\v1.0.3\Kea2\LLM_TR\LLM_TR_wiki_rename102_v2.zip")

EXPECTED_ZIP_BYTES = 64999523
EXPECTED_ZIP_SHA256 = "cfde57d5823e9a9630f97e79b7c3e3307cbea93cef4b4920c8566acaf5d4baa8"
EXPECTED_SOURCE_ZIP_SHA256 = "bcfa07cc98804021016aaa87799a3955df6c861100d70ca35a500b205ddab934"
EXPECTED_SOURCE_ZIP_BYTES = 64989045
EXPECTED_CANONICAL_SHA = "b3f27def403f89e1cdb06c8c30416abb3f14f3c90ea769c83d5beaa8529c1c42"
EXPECTED_PROFILE_SHA = "405773f6eb77f55a7a181c1d018a04d694ec2080098d499b2b82b9344df048e3"
EXPECTED_PROFILE_HASH = "1b1411be39aee33e6004deae5dc5d90221c57a61b23b9caa2d70cdc5bd618402"
EXPECTED_VC_SHA = "c03da2cc69158913d18469a97d7cf9cf25b5800d682d1e4aa93b7603c4323be4"
EXPECTED_APK_SHA = "fa74af46178fd7b5b113580741413b5dd8e74bd79afed8548716a25bd60cd9e1"
EXPECTED_STEPS_SHA = "7bc19cafc4656f84b32206fe6c2c93640b18a6fe5a96aa2384428984e3476e2a"
EXPECTED_MANIFEST_SHA = "9762c81a813fb4ae01df2e0c0a5e4bbb73ae548fec05110603738e65cb85a8e5"
EXPECTED_SOURCE_FILE_COUNT = 240
REQUIRED_ENTRIES = (
    "steps.log",
    "manifest.json",
    "canonical.json",
    "device_profile.json",
    "platform_package.json",
    "vc/violation_checks.py",
    "app/org.wikipedia.alpha-2.12.0-vc149.apk",
)


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class PlatformPackageIntegrityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not ZIP_PATH.is_file():
            raise unittest.SkipTest("platform package zip not built: %s" % ZIP_PATH)
        if not REPORT_PATH.is_file():
            raise unittest.SkipTest("platform package build report missing: %s" % REPORT_PATH)
        cls.report = json.loads(REPORT_PATH.read_text(encoding="utf-8"))
        cls.zip_bytes = ZIP_PATH.read_bytes()
        cls.zip = zipfile.ZipFile(ZIP_PATH)
        cls.names = cls.zip.namelist()

    @classmethod
    def tearDownClass(cls):
        cls.zip.close()

    def test_zip_bytes_and_sha256_are_frozen(self):
        self.assertEqual(len(self.zip_bytes), EXPECTED_ZIP_BYTES)
        self.assertEqual(sha256_bytes(self.zip_bytes), EXPECTED_ZIP_SHA256)
        self.assertEqual(self.report["schema"], "llm-tr-platform-package-build-1")
        self.assertEqual(self.report["zip_bytes"], EXPECTED_ZIP_BYTES)
        self.assertEqual(self.report["zip_sha256"], EXPECTED_ZIP_SHA256)
        self.assertEqual(self.report["zip_entry_count"], len(self.names))
        self.assertEqual(len(self.names), 244)
        self.assertEqual(self.report["zip_layout"], "flat")
        self.assertTrue(self.report["readback_verified"])

    def test_zip_entries_are_safe_and_unique(self):
        self.assertEqual(len(self.names), len(set(self.names)))
        for name in self.names:
            self.assertFalse(name.startswith("/"), name)
            self.assertNotIn("\\", name)
            self.assertNotIn(":", name)
            self.assertNotIn("\x00", name)
            self.assertNotIn("..", name.split("/"))
            self.assertNotIn("", name.split("/"))
            self.assertFalse(name.startswith("."), name)
        self.assertIsNone(self.zip.testzip())

    def test_required_entries_present_at_zip_root(self):
        for name in REQUIRED_ENTRIES:
            self.assertIn(name, self.names)
        self.assertTrue(any(n.startswith("xml/") and n.endswith(".xml") for n in self.names))
        self.assertTrue(any(n.startswith("screenshots/") and n.endswith(".png") for n in self.names))
        self.assertTrue(any(n.startswith("restart/") for n in self.names))
        self.assertTrue(any(n.startswith("property/") for n in self.names))
        self.assertTrue(any(n.startswith("evidence/") for n in self.names))
        self.assertEqual(sum(1 for n in self.names if n.startswith("xml/") and n.endswith(".xml")), 105)
        self.assertEqual(sum(1 for n in self.names if n.startswith("screenshots/") and n.endswith(".png")), 70)

    def test_supplemental_and_source_key_hashes(self):
        expected = {
            "canonical.json": EXPECTED_CANONICAL_SHA,
            "device_profile.json": EXPECTED_PROFILE_SHA,
            "vc/violation_checks.py": EXPECTED_VC_SHA,
            "steps.log": EXPECTED_STEPS_SHA,
            "manifest.json": EXPECTED_MANIFEST_SHA,
            "app/org.wikipedia.alpha-2.12.0-vc149.apk": EXPECTED_APK_SHA,
        }
        for name, digest in expected.items():
            self.assertEqual(sha256_bytes(self.zip.read(name)), digest, name)
        profile = json.loads(self.zip.read("device_profile.json").decode("utf-8"))
        self.assertEqual(profile["profile_hash"], EXPECTED_PROFILE_HASH)
        self.assertNotIn("captured_at", profile)
        self.assertNotIn("notes", profile)

    def test_platform_package_manifest_and_erratum(self):
        package = json.loads(self.zip.read("platform_package.json").decode("utf-8"))
        self.assertEqual(package["schema"], "llm-tr-platform-package-1")
        self.assertEqual(package["trace_id"], "wiki_rename102_v2")
        self.assertEqual(package["zip_layout"], "flat")
        source = package["source"]
        self.assertEqual(source["source_zip_sha256"], EXPECTED_SOURCE_ZIP_SHA256)
        self.assertEqual(source["source_zip_bytes"], EXPECTED_SOURCE_ZIP_BYTES)
        self.assertFalse(source["source_modified"])
        self.assertTrue(source["source_manifest_included"])
        self.assertEqual(source["copied_source_file_count"], EXPECTED_SOURCE_FILE_COUNT)
        self.assertEqual(source["copied_source_total_bytes"], 89136274)

        supplemental = package["supplemental_files"]
        self.assertEqual(supplemental["canonical.json"]["sha256"], EXPECTED_CANONICAL_SHA)
        self.assertEqual(supplemental["device_profile.json"]["sha256"], EXPECTED_PROFILE_SHA)
        self.assertEqual(supplemental["device_profile.json"]["profile_hash"], EXPECTED_PROFILE_HASH)
        self.assertEqual(supplemental["vc/violation_checks.py"]["sha256"], EXPECTED_VC_SHA)
        self.assertFalse(supplemental["vc/violation_checks.py"]["executed"])

        apk = package["apk_baseline"]
        self.assertEqual(apk["package_name"], "org.wikipedia.alpha")
        self.assertEqual(apk["actual_version_name"], "2.7.50550-alpha-2025-11-17")
        self.assertEqual(apk["actual_version_code"], 50550)
        self.assertEqual(apk["sha256"], EXPECTED_APK_SHA)

        erratum = package["known_erratum"]
        self.assertIn("2.12.0", erratum["statement"])
        self.assertIn("149", erratum["statement"])
        self.assertIn("不得用于版本验证", erratum["statement"])
        self.assertEqual(erratum["source_manifest_target"]["app_version_name"], "2.12.0")
        self.assertEqual(erratum["source_manifest_target"]["app_version_code"], 149)
        self.assertEqual(erratum["canonical_target"]["app_version_name"], "2.12.0")
        self.assertEqual(erratum["canonical_target"]["app_version_code"], "149")

        # The erroneous manifest/canonical metadata is preserved unchanged and
        # explicitly flagged; the actual APK bytes are the frozen 50550 build.
        manifest = json.loads(self.zip.read("manifest.json").decode("utf-8"))
        self.assertEqual(manifest["target"]["app_version_name"], "2.12.0")
        self.assertEqual(manifest["target"]["app_version_code"], 149)
        canonical = json.loads(self.zip.read("canonical.json").decode("utf-8"))
        self.assertEqual(canonical["target"]["app_version_name"], "2.12.0")
        self.assertEqual(canonical["target"]["app_version_code"], "149")

    def test_source_package_files_are_copied_byte_for_byte_if_available(self):
        if not SOURCE_DIR.is_dir():
            self.skipTest("read-only source package directory not present on this machine")
        source_files = sorted(p for p in SOURCE_DIR.rglob("*") if p.is_file())
        self.assertEqual(len(source_files), EXPECTED_SOURCE_FILE_COUNT)
        total_bytes = sum(p.stat().st_size for p in source_files)
        self.assertEqual(total_bytes, 89136274)
        for path in source_files:
            rel = path.relative_to(SOURCE_DIR).as_posix()
            self.assertIn(rel, self.names, "source file missing from zip: %s" % rel)
            self.assertEqual(self.zip.read(rel), path.read_bytes(), "source file bytes differ: %s" % rel)
        if SOURCE_ZIP.is_file():
            self.assertEqual(SOURCE_ZIP.stat().st_size, EXPECTED_SOURCE_ZIP_BYTES)
            self.assertEqual(sha256_file(SOURCE_ZIP), EXPECTED_SOURCE_ZIP_SHA256)

    def test_build_report_matches_zip_entries(self):
        self.assertEqual(self.report["source"]["source_zip_sha256"], EXPECTED_SOURCE_ZIP_SHA256)
        entries = self.report["entries"]
        self.assertEqual(len(entries), len(self.names))
        by_path = {entry["path"]: entry for entry in entries}
        for name in self.names:
            self.assertIn(name, by_path)
            entry = by_path[name]
            data = self.zip.read(name)
            self.assertEqual(entry["bytes"], len(data), name)
            self.assertEqual(entry["sha256"], sha256_bytes(data), name)


if __name__ == "__main__":
    unittest.main()
