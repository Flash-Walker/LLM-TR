# -*- coding: utf-8 -*-
"""LT-WO-15E tests: A/C MATCH report, strict read-only gate, LT-14 baseline sync, preserved evidence.

No device/AVD/Replayer, no backend server and no LLM are used.  These tests read
only files on disk.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
WEB = REPO_ROOT / "web"
DOCS = WEB / "docs" / "verify"
SCRIPT = DOCS / "lt15_repeat_compare.py"
REPORT = DOCS / "lt15_repeat_compare.json"
REPORT_MD = DOCS / "lt15_repeat_compare.md"
LT14_MANIFEST = DOCS / "lt14_file_hashes.json"
LT17_MANIFEST = DOCS / "lt17_file_hashes.json"
# LT-22 revision 4: historical manifests stay immutable; the current Web baseline is lt22_file_hashes.json.
CURRENT_HASH_MANIFEST = DOCS / "lt25_file_hashes.json"
LT17B_HISTORICAL_SHA256 = "ea845a80e9791430920b732eb28de2af522841bd38f94fc2a65ff10a55857635"
LT14_HISTORICAL_SHA256 = "ab683656e52af97a931b43b4bdbc9f50bcbe064fd4f7012cf0e7d42ff5574bfa"
LT17_HISTORICAL_SHA256 = "60296d698867c98beafb397ea286367cde2eac02ff911ddcc38d31e92e9290e4"
LT15E_HISTORICAL_SHA256 = "3d8b8aa70bb012973294d4119532d1e0c58ded7278adbc48a5c8ee58feb7233b"
LT15B_MANIFEST = DOCS / "lt15b_file_hashes.json"
LT15E_MANIFEST = DOCS / "lt15e_file_hashes.json"
RUN_A = "lt11c_stage_b_real_v1"
RUN_C = "lt15_repeat_real_v3"
RUN_V2 = "lt15_repeat_real_v2"


def load_module():
    spec = importlib.util.spec_from_file_location("lt15_repeat_compare_15e", str(SCRIPT))
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


class Lt15eWebTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_module()

    def test_ac_report_is_match_and_complete(self):
        report = read_json(REPORT)
        md = REPORT_MD.read_text(encoding="utf-8")
        self.assertEqual(report["schema"], "llm-tr-lt15-repeat-compare-1")
        self.assertEqual(report["task"], "LT-WO-15E")
        self.assertEqual(report["status"], "MATCH")
        self.assertEqual(report["exit_code"], 0)
        self.assertEqual(report["run_a"], RUN_A)
        self.assertEqual(report["run_b"], RUN_C)
        self.assertEqual(report["run_c"], RUN_C)
        gate = report["read_only"]["gate"]
        self.assertIs(gate["read_only"], True)
        self.assertIs(gate["auto_recover_replay"], False)
        self.assertEqual(gate["runs_root_lock"]["mode"], "read-only-observer")
        self.assertIs(gate["runs_root_lock"]["held"], False)
        self.assertTrue(report["read_only"]["ok"])
        self.assertEqual(report["read_only"]["gate_errors"], [])
        self.assertEqual(report["read_only"]["methods_used"], ["GET"])
        self.assertEqual(set(report["read_only"]["methods_used"]), {"GET"})
        self.assertTrue(report["read_only"]["all_get"])
        self.assertTrue(all(a["method"] == "GET" for a in report["request_audit"]))
        self.assertGreater(report["read_only"]["requests_count"], 30)
        a = report["runs"]["A"]
        c = report["runs"]["B"]  # second slot is C for backward compatibility
        for label, run, run_id in (("A", a, RUN_A), ("C", c, RUN_C)):
            self.assertEqual(run["run_id"], run_id, label)
            self.assertTrue(run["present"], label)
            self.assertTrue(run["single_pass"], label)
            self.assertEqual(len(run["checks"]), 39, label)
            self.assertEqual(sum(1 for x in run["checks"] if x["ok"]), 39, label)
            self.assertEqual(run["failed_checks"], [], label)
            first = run["violation"]["first"]
            self.assertEqual(first["observed"], "f}&(", label)
            self.assertEqual(first["expected"], "f}&(<%xW", label)
            self.assertEqual(first["step"], 38, label)
            self.assertEqual(first["event_id"], "wiki_rename102_v2-line-000038", label)
            self.assertEqual(first["pbt_id"], "pbt-03", label)
            self.assertEqual(first["code"], "TITLE_TRUNCATED_PREFIX", label)
            self.assertEqual(first["evidence_path"], "replay/xml/replay_after.xml", label)
            self.assertEqual(run["counts"]["input_event_count"], 6, label)
            self.assertEqual(run["counts"]["input_action_count"], 4, label)
            self.assertEqual(run["counts"]["actual_action_count"], 4, label)
            self.assertEqual(run["counts"]["skipped_events"], 2, label)
            self.assertEqual(run["counts"]["unresolved_events"], 0, label)
            self.assertEqual(run["counts"]["extra_violations"], 0, label)
            self.assertEqual(run["counts"]["evidence_files"], 43, label)
            self.assertIs(run["flags"]["device_started"], True, label)
            self.assertIs(run["flags"]["fixture"], False, label)
            self.assertIs(run["flags"]["real_model_called"], False, label)
            self.assertIs(run["flags"]["adapter_is_mock"], False, label)
            self.assertTrue(run["binding"]["bindings_separate"], label)
            self.assertTrue(run["binding"]["root_request_matches_record"], label)
            # Historical A/C runs were generated before the LT-WO-15E device patch.
            self.assertEqual(run["task_labels"]["replay_request.task"], "LT-WO-12C", label)
            self.assertEqual(run["task_labels"]["clean_reset_binding_validation.task"], "LT-WO-12B", label)
        self.assertTrue(report["acceptance"]["A"]["accepted"])
        self.assertTrue(report["acceptance"]["B"]["accepted"])
        self.assertTrue(report["pair_comparison"]["available"])
        self.assertTrue(report["pair_comparison"]["pass"])
        self.assertEqual(len(report["pair_comparison"]["checks"]), 17)
        self.assertEqual(sum(1 for x in report["pair_comparison"]["checks"] if x["ok"]), 17)
        self.assertEqual(report["pair_comparison"]["failed_checks"], [])
        tj = report["timings_and_jobs"]
        self.assertEqual(tj["job_id_a"], "replay-97b18e494f70")
        self.assertEqual(tj["job_id_b"], "replay-41f5e8e164a8")
        self.assertEqual(tj["created_at_a_local"], "2026-12-17T20:18:25+08:00")
        self.assertEqual(tj["created_at_b_local"], "2026-12-18T11:57:49+08:00")
        self.assertNotEqual(tj["directory_a"], tj["directory_b"])
        # Request hashes and evidence counts are recorded separately per run.
        self.assertNotEqual(a["binding"]["root_request_sha256"], c["binding"]["root_request_sha256"])
        self.assertNotEqual(a["binding"]["child_request_sha256"], c["binding"]["child_request_sha256"])
        self.assertEqual(a["binding"]["root_request_sha256"], "eb8813a0122b0eb12da568b160d008ad29d9a6e72e35ff210f0caf3d33fa2fe2")
        self.assertEqual(c["binding"]["root_request_sha256"], "c0af2f06d8198575b6a353488c76a1bf66368145940f48a146fe1af3e3900de4")
        self.assertEqual(a["binding"]["child_request_sha256"], "9e291ef3c12766a6d556ccf288b634d50c46fb26127a23151f91bfac9248e92b")
        self.assertEqual(c["binding"]["child_request_sha256"], "573dc8e21a636e7fdceb1ee0fa8405f5c52bd2cab17d6dac52d92fd3c89ec041")
        dd = report["directory_diff"]
        self.assertTrue(dd["fingerprint_differs"])
        self.assertEqual(dd["artifact_count_a"], 97)
        self.assertEqual(dd["artifact_count_b"], 97)
        self.assertEqual(dd["artifact_bytes_a"], 6179830)
        self.assertEqual(dd["artifact_bytes_b"], 6669813)
        self.assertNotEqual(dd["fingerprint_a"], dd["fingerprint_b"])
        self.assertTrue(dd["evidence_files"]["set_equal"])
        self.assertEqual(dd["evidence_files"]["count_a"], 43)
        self.assertEqual(dd["evidence_files"]["count_b"], 43)
        # Markdown reflects A/C MATCH, slot mapping, and preserved 15B history.
        for fragment in ("LT-WO-15E A/C", "A=lt11c_stage_b_real_v1 vs C=lt15_repeat_real_v3", "MATCH（A/C）", "lt15b_failure_compare_20261218", "runs.B", "15B"):
            self.assertIn(fragment, md)
        self.assertNotIn("**MISMATCH**", md)
        self.assertNotIn("等待甲第二次运行", md)

    def test_gate_requires_explicit_read_only_observer_fields(self):
        mod = self.mod
        self.assertEqual(mod.REQUIRED_READ_ONLY_GATE, {"read_only": True, "auto_recover_replay": False, "runs_root_lock.mode": "read-only-observer"})
        valid = {
            "read_only": True,
            "auto_recover_replay": False,
            "runs_root_lock": {"mode": "read-only-observer", "held": False},
            "replay_adapter_configured": False,
            "replay_real_device_enabled": False,
            "oracle_verdict_capability": False,
            "launch_options": {"replay_adapter": "none", "allow_real_device": False, "allow_oracle_verdict": False},
        }
        self.assertEqual(mod.read_only_gate_errors(valid), [])
        self.assertTrue(mod.is_read_only_health(valid))
        for field, value, fragment in (
            ("read_only", None, "read_only must be explicitly true"),
            ("read_only", False, "read_only must be explicitly true"),
            ("auto_recover_replay", True, "auto_recover_replay must be explicitly false"),
            ("auto_recover_replay", None, "auto_recover_replay must be explicitly false"),
            ("runs_root_lock", {"mode": "exclusive-writer"}, "runs_root_lock.mode must be 'read-only-observer'"),
            ("runs_root_lock", None, "runs_root_lock must be an object"),
        ):
            bad = dict(valid)
            bad[field] = value
            errors = mod.read_only_gate_errors(bad)
            self.assertTrue(errors, (field, value))
            self.assertTrue(any(fragment in err for err in errors), (field, value, errors))
            self.assertFalse(mod.is_read_only_health(bad))
        old_health = {k: v for k, v in valid.items() if k not in ("read_only", "auto_recover_replay", "runs_root_lock")}
        errors = mod.read_only_gate_errors(old_health)
        self.assertEqual(len(errors), 3, errors)

    def test_lt14_manifest_historical_immutable_and_current_baseline(self):
        # Historical LT-14 and LT-17 manifests are immutable snapshots (LT-WO-17B).
        self.assertEqual(sha256_file(LT14_MANIFEST), LT14_HISTORICAL_SHA256)
        self.assertEqual(sha256_file(LT17_MANIFEST), LT17_HISTORICAL_SHA256)
        manifest = read_json(LT14_MANIFEST)
        self.assertEqual(manifest.get("revision"), 2)
        old_by_path = {entry["path"]: entry for entry in manifest["entries"]}
        self.assertEqual(old_by_path["platform/backend/api.py"]["sha256"], "f508d60e96da291b92df0b8d3fc2003f45e2b0e5795e59680800b122d1c2abfd")
        # Old manifest preserved by backup with the previous api/test baseline.
        old_backup = read_json(DOCS / "lt14_file_hashes.json.bak_lt15e_pre_20261218_lt14_hashes")
        old_bp = {entry["path"]: entry for entry in old_backup["entries"]}
        self.assertEqual(old_bp["platform/backend/api.py"]["sha256"], "474e8345ef1b17f9fb0d1fb7ba296a01ce4ba626be1aed3c4af333b068b96d8f")
        self.assertEqual(old_bp["tests/test_web_lt14.py"]["sha256"], "ed5416a1fb43e2e0f688c951eb337686615d7a02324dc768e615baf19e5d9d9d")
        self.assertEqual(sha256_file(DOCS / "lt14_file_hashes.json.bak_lt15e_pre_20261218_lt14_hashes"), "bf6571f57246152713c42841d56f781a292ab2d13092464a6e08ae6c6b5a4b19")
        self.assertEqual(old_backup.get("revision", 1), 1)
        # LT-22 revision 4 baseline: historical lt17b manifest preserved; direct entry-by-entry 0 mismatch.
        self.assertTrue(CURRENT_HASH_MANIFEST.is_file(), "current Web baseline missing")
        self.assertEqual(sha256_file(DOCS / "lt17b_file_hashes.json"), LT17B_HISTORICAL_SHA256)
        current = read_json(CURRENT_HASH_MANIFEST)
        self.assertEqual(current["schema"], "llm-tr-lt25-file-hashes-1")
        self.assertEqual(current.get("revision"), 10)
        mismatches = []
        for entry in current["entries"]:
            path = REPO_ROOT / entry["path"]
            if not path.is_file(): mismatches.append("%s missing" % entry["path"])
            elif sha256_file(path) != entry["sha256"]: mismatches.append("%s sha mismatch" % entry["path"])
            elif path.stat().st_size != entry["bytes"]: mismatches.append("%s bytes mismatch" % entry["path"])
        self.assertEqual(mismatches, [], "current baseline mismatches: %r" % mismatches)
        by_path = {entry["path"]: entry for entry in current["entries"]}
        for entry in manifest["entries"]:
            rel = entry["path"]
            if rel == ".runs.llm-tr-backend.lock":
                continue
            if rel.startswith("web/dist/") and rel not in by_path:
                bak = "web/dist.bak_lt17b_pre_20261218_dist/" + rel[len("web/dist/"):]
                self.assertIn(bak, by_path, "pre-fix dist file missing from LT-17B backup: %s" % rel)
                self.assertEqual(by_path[bak]["sha256"], entry["sha256"], "pre-fix dist backup hash mismatch: %s" % rel)
                continue
            self.assertIn(rel, by_path, "current baseline missing historical LT-14 path: %s" % rel)
        test_file = REPO_ROOT / "tests" / "test_web_lt14.py"
        self.assertEqual(by_path["tests/test_web_lt14.py"]["sha256"], sha256_file(test_file))
        # No hidden whitelist / self-exemption remains in the LT-14 guard test; the current
        # baseline check above is an unconditional direct loop (no skipTest / continue).
        guard_text = test_file.read_text(encoding="utf-8")
        for forbidden in ("LT15C_AUTHORIZED_HASH_UPDATES", "LT15C_SELF_UPDATED_PATHS", "SELF_UPDATED_PATHS"):
            self.assertNotIn(forbidden, guard_text)

    def test_lt15b_failure_evidence_and_lt14_screenshots_preserved(self):
        # 15B manifest stays a historical snapshot; old 6 failure-state screenshots are unchanged.
        m15b = read_json(LT15B_MANIFEST)
        old_screens = {e["path"]: e["sha256"] for e in m15b["entries"] if e["path"].startswith("web/docs/verify/lt15_repeat_") and e["path"].endswith(".png")}
        self.assertEqual(len(old_screens), 6)
        for rel, digest in old_screens.items():
            self.assertTrue((REPO_ROOT / rel).is_file(), rel)
            self.assertEqual(sha256_file(REPO_ROOT / rel), digest, rel)
        # Old compare JSON/MD preserved byte-identically by backup and archive.
        self.assertEqual(sha256_file(DOCS / "lt15_repeat_compare.json.bak_lt15e_pre_20261218_compare_json"), "4b609625bb7a7831015d1fd731fbd18ed7bd70f92796c5e9b1fb2b4ef08645f0")
        self.assertEqual(sha256_file(DOCS / "lt15_repeat_compare.md.bak_lt15e_pre_20261218_compare_md"), "c6e99ae5433293c0d51c6525f55498a733bdbcf1ad3cbaa5bdf06402c7bc9bd8")
        self.assertEqual(sha256_file(DOCS / "lt15b_failure_compare_20261218.json"), "4b609625bb7a7831015d1fd731fbd18ed7bd70f92796c5e9b1fb2b4ef08645f0")
        self.assertEqual(sha256_file(DOCS / "lt15b_failure_compare_20261218.md"), "c6e99ae5433293c0d51c6525f55498a733bdbcf1ad3cbaa5bdf06402c7bc9bd8")
        old_report = read_json(DOCS / "lt15b_failure_compare_20261218.json")
        self.assertEqual(old_report["status"], "MISMATCH")
        # 15B script/test incident copies preserved.
        self.assertEqual(sha256_file(DOCS / "lt15_repeat_compare.py.bak_lt15e_pre_20261218_lt15_repeat_compare"), "ebb10cd7cd41ed42009f58a10ed4b482a32667cda506ba4d15b83e8dcf1833e5")
        self.assertEqual(sha256_file(REPO_ROOT / "tests" / "test_web_lt15b.py.bak_lt15e_pre_20261218_test_web_lt15b"), "4ea95c7f5f21822ec6a534894047d2ba795ec62d55aedb7de1ff9d5add77a1ab")
        # New A/C passed screenshots + assertions (6 scenarios all true, no page/console errors).
        assertions = read_json(DOCS / "lt15_repeat_v3_e2e_assertions.json")
        self.assertEqual(len(assertions["scenarios"]), 6)
        for sc in assertions["scenarios"]:
            self.assertTrue(sc["assertions"], sc["id"])
            self.assertTrue(all(v is True for v in sc["assertions"].values()), sc["id"])
            self.assertEqual(sc["page_errors"], [], sc["id"])
            self.assertEqual(sc["console_errors"], [], sc["id"])
        self.assertEqual(len(assertions["screenshots"]), 6)
        for shot in assertions["screenshots"]:
            self.assertTrue((DOCS / shot["name"]).is_file(), shot["name"])
            self.assertEqual(sha256_file(DOCS / shot["name"]), shot["sha256"], shot["name"])
        self.assertEqual(assertions["api_state_at_capture"]["A"]["job_id"], "replay-97b18e494f70")
        self.assertEqual(assertions["api_state_at_capture"]["C"]["job_id"], "replay-41f5e8e164a8")
        self.assertEqual(assertions["api_state_at_capture"]["v2"]["status"], "replay_interrupted")
        # 16 LT-14 screenshots remain byte-identical to the LT-14 manifest.
        m14 = read_json(LT14_MANIFEST)
        lt14_screens = [e for e in m14["entries"] if e["path"].startswith("web/docs/verify/lt14-") and e["path"].endswith(".png")]
        self.assertEqual(len(lt14_screens), 16)
        for entry in lt14_screens:
            self.assertEqual(sha256_file(REPO_ROOT / entry["path"]), entry["sha256"], entry["path"])

    def test_lt15e_manifest_historical_preserved_and_current_baseline(self):
        self.assertTrue(LT15E_MANIFEST.is_file(), "LT-15E hash manifest missing")
        # LT-WO-17B: LT-15E manifest is an immutable historical snapshot; current files are checked
        # against the revision-3 baseline (lt17b_file_hashes.json), directly and without whitelists.
        self.assertEqual(sha256_file(LT15E_MANIFEST), LT15E_HISTORICAL_SHA256)
        historical = read_json(LT15E_MANIFEST)
        self.assertEqual(historical["schema"], "llm-tr-lt15e-file-hashes-1")
        self.assertTrue(CURRENT_HASH_MANIFEST.is_file(), "current Web baseline missing")
        current = read_json(CURRENT_HASH_MANIFEST)
        self.assertEqual(current["schema"], "llm-tr-lt25-file-hashes-1")
        self.assertEqual(current.get("revision"), 10)
        mismatches = []
        for entry in current["entries"]:
            path = REPO_ROOT / entry["path"]
            if not path.is_file(): mismatches.append("%s missing" % entry["path"])
            elif sha256_file(path) != entry["sha256"]: mismatches.append("%s sha mismatch" % entry["path"])
            elif path.stat().st_size != entry["bytes"]: mismatches.append("%s bytes mismatch" % entry["path"])
        self.assertEqual(mismatches, [], "current baseline mismatches: %r" % mismatches)
        # Backup record and key LT-15E artifacts are included in both historical and current baselines.
        hist_by = {e["path"]: e for e in historical["entries"]}
        by_path = {e["path"]: e for e in current["entries"]}
        # LT-22 revision 4: device_replay.py / clean_reset_binding.py were changed by the earlier
        # authorized LT-20/LT-20C 5556 adaptation; historical LT-15E hashes remain in lt15e_file_hashes.json.
        changed_by_lt17b = {"tests/test_web_lt14.py", "tests/test_web_lt15e.py", "tests/test_web_lt17b.py",
                            "platform/device/device_replay.py", "platform/device/clean_reset_binding.py"}
        for needed in (
            "web/docs/verify/lt15_repeat_compare.py",
            "web/docs/verify/lt15_repeat_compare.json",
            "web/docs/verify/lt15_repeat_compare.md",
            "web/docs/verify/lt15_repeat_v3_e2e_assertions.json",
            "web/docs/verify/lt14_file_hashes.json",
            "tests/test_web_lt14.py",
            "tests/test_web_lt15e.py",
            "platform/device/device_replay.py",
            "platform/device/clean_reset_binding.py",
            "platform/device/replay_gates.py",
            "platform/device/README.md",
            "tests/test_device_replay_lt12c.py",
            "tests/test_device_replay_lt12c_flow.py",
            "web/docs/verify/lt15e_backup_record.json",
        ):
            self.assertIn(needed, hist_by, needed)
            self.assertIn(needed, by_path, needed)
            self.assertEqual(by_path[needed]["sha256"], sha256_file(REPO_ROOT / needed), needed)
            if needed not in changed_by_lt17b:
                self.assertEqual(by_path[needed]["sha256"], hist_by[needed]["sha256"], "preserved LT-15E artifact changed: %s" % needed)
        for needed in ("tests/test_web_lt14.py", "tests/test_web_lt15e.py"):
            self.assertIn("LT-22", by_path[needed].get("role", ""), needed)


if __name__ == "__main__":
    unittest.main()
