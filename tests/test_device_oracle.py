# -*- coding: utf-8 -*-
"""Offline tests for LT-WO-12 independent Oracle, invariants and LT-10 audit.

No device/AVD/Replayer/LLM action is performed.  Tests run under Python 3.9
(jsonschema checks skipped) and Anaconda (full schema checks).
"""
import ast
import copy
import hashlib
import importlib.util
import json
import shutil
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEVICE_DIR = REPO_ROOT / "platform" / "device"
if str(DEVICE_DIR) not in __import__("sys").path:
    __import__("sys").path.insert(0, str(DEVICE_DIR))

import independent_oracle as oracle  # noqa: E402
import oracle_result  # noqa: E402
import run_oracle  # noqa: E402

CONTRACT_PATH = DEVICE_DIR / "oracle_inputs" / "wiki_rename102_v2.json"
FIXTURES_DIR = DEVICE_DIR / "oracle_fixtures"
SCHEMA_PATH = REPO_ROOT / "contracts" / "replay-result-1.schema.json"
UPLOADED_XML = REPO_ROOT / "uploads" / "pkg_cfde57d5823e9a96" / "extracted" / "xml"
UPLOADED_SHOTS = REPO_ROOT / "uploads" / "pkg_cfde57d5823e9a96" / "extracted" / "screenshots"
LT10_V81 = REPO_ROOT / "runs" / "lt10_replay_v81_v1"
LT10_V90 = REPO_ROOT / "runs" / "lt10_replay_v90_v1"
AUDIT_V81 = REPO_ROOT / "runs" / "lt12_oracle_audit_v81_v1"
AUDIT_V90 = REPO_ROOT / "runs" / "lt12_oracle_audit_v90_v1"
SELFTEST_DIR = REPO_ROOT / "runs" / "lt12_oracle_selftest_v1"
BASELINE_PROFILE_HASH = "1b1411be39aee33e6004deae5dc5d90221c57a61b23b9caa2d70cdc5bd618402"
HAS_JSONSCHEMA = importlib.util.find_spec("jsonschema") is not None

CONTRACT = oracle.load_contract(CONTRACT_PATH)


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _load_fixture(name):
    return FIXTURES_DIR / name


def _eval_fixture(name, *, execution_status="COMPLETED", screenshot=None, run_dir=None, evidence_path=None):
    fixture = _load_fixture(name)
    if screenshot is None:
        candidate_shot = FIXTURES_DIR / (Path(name).stem + ".png")
        screenshot = candidate_shot.name if candidate_shot.is_file() else None
    return oracle.evaluate_wiki_rename(
        fixture,
        CONTRACT,
        evidence_path or name,
        run_dir=run_dir if run_dir is not None else FIXTURES_DIR,
        screenshot_path=screenshot,
        execution_status=execution_status,
    )


def _candidate_bytes():
    candidate = LT10_V81 / "candidate.jsonl"
    if candidate.is_file():
        return candidate.read_bytes()
    return b'{"candidate": "offline-test"}\n'


def _prepare_case_run(run_dir: Path, fixture_name: str, screenshot_name=None):
    """Copy fixture/contract/evidence stubs into a temp run dir and evaluate it."""
    run_dir = Path(run_dir)
    (run_dir / "xml").mkdir(parents=True, exist_ok=True)
    (run_dir / "oracle").mkdir(parents=True, exist_ok=True)
    fixture_src = _load_fixture(fixture_name)
    fixture_rel = "xml/" + fixture_name
    shutil.copy2(fixture_src, run_dir / fixture_rel)
    contract_copy = run_dir / "oracle" / "input_contract.json"
    shutil.copy2(CONTRACT_PATH, contract_copy)
    screenshot_rel = None
    if screenshot_name:
        (run_dir / "screenshots").mkdir(parents=True, exist_ok=True)
        screenshot_rel = "screenshots/" + screenshot_name
        shutil.copy2(_load_fixture(screenshot_name), run_dir / screenshot_rel)
    raw = oracle.evaluate_wiki_rename(
        run_dir / fixture_rel,
        oracle.load_contract(contract_copy),
        fixture_rel,
        run_dir=run_dir,
        screenshot_path=screenshot_rel,
        execution_status="COMPLETED",
    )
    raw_path = run_dir / "oracle_result.json"
    run_oracle._write_json(raw_path, raw)
    run_oracle._write_text(run_dir / "replay_log.txt", "offline Oracle test fixture; no replay executed\n")
    run_oracle._write_text(run_dir / "events.jsonl", '{"event_id":"wiki_rename102_v2-line-000033","status":"SKIPPED","skip_reason":"PBT_BOUNDARY_ONLY"}\n')
    (run_dir / "candidate.jsonl").write_bytes(_candidate_bytes())
    run_oracle._write_json(run_dir / "request.json", {"schema": "llm-tr-oracle-test-request-1", "offline_fixture": True})
    (run_dir / "device_profile.json").write_text(json.dumps({"profile_hash": BASELINE_PROFILE_HASH}) + "\n", encoding="utf-8")
    run_oracle._write_json(run_dir / "manifest.json", {"schema": "llm-tr-oracle-test-manifest-1", "offline_fixture": True, "fixture": fixture_name})
    return run_dir, raw, screenshot_rel, contract_copy


def build_case_result(run_dir: Path, fixture_name: str, screenshot_name=None, *, execution_status="COMPLETED"):
    run_dir, raw, screenshot_rel, contract_copy = _prepare_case_run(run_dir, fixture_name, screenshot_name)
    files = [
        ("xml/" + fixture_name, "fixture_xml"),
        ("oracle_result.json", "fixture_oracle_result"),
        ("oracle/input_contract.json", "oracle_input_contract"),
    ]
    if screenshot_rel:
        files.append((screenshot_rel, "fixture_screenshot"))
    evidence = run_oracle._evidence_block(
        run_dir,
        oracle_result_rel="oracle_result.json",
        replay_log_rel="replay_log.txt",
        events_rel="events.jsonl",
        candidate_rel="candidate.jsonl",
        request_rel="request.json",
        device_profile_rel="device_profile.json",
        files=files,
    )
    candidate_hash = _sha256(run_dir / "candidate.jsonl")
    contract_hash = _sha256(contract_copy)
    hashes = {
        "candidate_trace_sha256": candidate_hash,
        "device_profile_hash": BASELINE_PROFILE_HASH,
        "request_sha256": _sha256(run_dir / "request.json"),
        "vc_sha256": contract_hash,
    }
    versions = {
        "replayer_version": "not-applicable (offline Oracle fixture test; no replay executed)",
        "oracle_version": oracle.ORACLE_VERSION,
        "platform_version": run_oracle.PLATFORM_VERSION,
        "adapter_version": oracle_result.ASSEMBLER_VERSION,
        "oracle_policy": "independent-wiki-rename-oracle; offline fixture test",
        "reset_policy": "not-applicable-offline-test",
        "agent_policy": "no-agent",
        "agent_model": None,
        "agent_prompt_version": None,
    }
    skipped = [
        {"event_id": "wiki_rename102_v2-line-000033", "reason": "PBT_BOUNDARY_ONLY", "after_event_id": None},
        {"event_id": "wiki_rename102_v2-line-000038", "reason": "PBT_BOUNDARY_ONLY", "after_event_id": None},
    ]
    result = oracle_result.result_from_oracle(
        run_id=run_dir.name if run_oracle.SAFE_REL_RE.fullmatch(run_dir.name) else "offline-oracle-test",
        execution_status=execution_status,
        oracle_evaluation=raw,
        evidence=evidence,
        versions=versions,
        hashes=hashes,
        skipped_events=skipped,
        input_event_count=6,
        input_action_count=4,
        run_dir=run_dir,
        verify_evidence=True,
    )
    return raw, result, run_dir


def _assert_schema(testcase, result):
    if not HAS_JSONSCHEMA:
        return
    import jsonschema
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator(schema).validate(result)


class OracleIndependenceTests(unittest.TestCase):
    def test_oracle_modules_do_not_import_or_call_legacy_stack(self):
        forbidden_roots = {
            "violation_checks", "Replayer_Mode1", "agentic_replayer", "replayer_adapter",
            "device_replay", "device_smoke", "uiautomator2", "subprocess",
        }
        forbidden_names = {"validated_target_reproduced", "bug_reproduced", "verdict_kind"}
        for name in ("independent_oracle.py", "oracle_result.py"):
            source = (DEVICE_DIR / name).read_text(encoding="utf-8")
            tree = ast.parse(source)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertNotIn(alias.name.split(".")[0], forbidden_roots, name)
                elif isinstance(node, ast.ImportFrom):
                    self.assertNotIn((node.module or "").split(".")[0], forbidden_roots, name)
                elif isinstance(node, ast.Name) and node.id in forbidden_names:
                    self.fail("%s references forbidden name %s" % (name, node.id))
                elif isinstance(node, ast.Attribute) and node.attr in forbidden_names:
                    self.fail("%s references forbidden attribute %s" % (name, node.attr))
        oracle_source = (DEVICE_DIR / "independent_oracle.py").read_text(encoding="utf-8")
        self.assertNotIn("Replayer_Mode1", oracle_source.replace("``Replayer_Mode1.py``", ""))
        self.assertNotIn("raw/replayer_result", oracle_source)

    def test_oracle_evaluates_xml_and_contract_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            shutil.copy2(_load_fixture("negative_full_title.xml"), run_dir / "negative.xml")
            raw = oracle.evaluate_wiki_rename(
                run_dir / "negative.xml", CONTRACT, "negative.xml", run_dir=run_dir
            )
            self.assertEqual(raw["oracle_status"], "NOT_REPRODUCED")
            # No legacy result/replay_after files exist in this directory.
            self.assertEqual(sorted(p.name for p in run_dir.iterdir()), ["negative.xml"])

    def test_contract_validation_rejects_malformed_inputs(self):
        bad = json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))
        bad["expected_new_name"] = "no-angle-bracket"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.json"
            path.write_text(json.dumps(bad), encoding="utf-8")
            with self.assertRaises(oracle.OracleContractError):
                oracle.load_contract(path)
        bad2 = json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))
        bad2["schema"] = "wrong"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad2.json"
            path.write_text(json.dumps(bad2), encoding="utf-8")
            with self.assertRaises(oracle.OracleContractError):
                oracle.load_contract(path)


class OracleClassificationTests(unittest.TestCase):
    @unittest.skipUnless((UPLOADED_XML / "18-150218899-00022.xml").is_file(), "recorded fail-boundary XML not present")
    def test_positive_recorded_fail_boundary_is_target_violation(self):
        evidence_rel = "uploads/pkg_cfde57d5823e9a96/extracted/xml/18-150218899-00022.xml"
        screenshot_rel = "uploads/pkg_cfde57d5823e9a96/extracted/screenshots/screenshot-18-070216027.png"
        raw = oracle.evaluate_wiki_rename(
            REPO_ROOT / evidence_rel,
            CONTRACT,
            evidence_rel,
            run_dir=REPO_ROOT,
            screenshot_path=screenshot_rel,
        )
        self.assertEqual(raw["oracle_status"], "TARGET_VIOLATION")
        self.assertIs(raw["target_reproduced"], True)
        self.assertEqual(len(raw["violation_details"]), 1)
        detail = raw["violation_details"][0]
        self.assertEqual(detail["observed"], "f}&(")
        self.assertEqual(detail["expected"], "f}&(<%xW")
        self.assertEqual(detail["step"], 38)
        self.assertEqual(detail["code"], "TITLE_TRUNCATED_PREFIX")
        self.assertEqual(detail["event_id"], "wiki_rename102_v2-line-000038")
        self.assertEqual(detail["pbt_id"], "pbt-03")
        self.assertEqual(detail["evidence_path"], evidence_rel)
        self.assertTrue(detail["context"])
        self.assertTrue((REPO_ROOT / detail["evidence_path"]).is_file())
        self.assertIsNone(raw["precondition_missing_events"] or None)
        binding = raw["target_binding"]
        self.assertTrue(binding["binding_ok"])
        self.assertEqual(binding["status"], "TARGET_ROW_BOUND_TRUNCATED_PREFIX")
        self.assertEqual(binding["target_title"], "f}&(")
        self.assertFalse(binding["old_name_present"])
        self.assertEqual(binding["prefix_candidate_indices"], [1])
        self.assertEqual(raw["evidence"]["xml"]["sha256"], _sha256(UPLOADED_XML / "18-150218899-00022.xml"))
        self.assertEqual(raw["evidence"]["screenshot"]["sha256"], _sha256(UPLOADED_SHOTS / "screenshot-18-070216027.png"))

    def test_positive_fixture_truncated_prefix_and_assembled_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw, result, run_dir = build_case_result(
                Path(tmp) / "lt12-positive", "positive_recorded_fail_boundary.xml", "positive_recorded_fail_boundary.png"
            )
            self.assertEqual(raw["oracle_status"], "TARGET_VIOLATION")
            self.assertEqual(result["execution_status"], "COMPLETED")
            self.assertEqual(result["oracle_status"], "TARGET_VIOLATION")
            self.assertIs(result["target_reproduced"], True)
            self.assertEqual(len(result["violation_details"]), 1)
            v = result["violation_details"][0]
            self.assertEqual(v["observed"], "f}&(")
            self.assertEqual(v["expected"], "f}&(<%xW")
            self.assertEqual(v["step"], 38)
            self.assertTrue(v["evidence_path"].startswith("xml/"))
            self.assertTrue((run_dir / v["evidence_path"]).is_file())
            self.assertEqual(oracle_result.derive_display_conclusion(result), "TARGET_VIOLATION")
            self.assertEqual(oracle_result.validate_invariants(result, run_dir=run_dir)["display_conclusion"], "TARGET_VIOLATION")
            _assert_schema(self, result)

    def test_negative_full_title_is_not_reproduced(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw, result, run_dir = build_case_result(Path(tmp) / "lt12-negative", "negative_full_title.xml")
            self.assertEqual(raw["oracle_status"], "NOT_REPRODUCED")
            self.assertIs(raw["target_reproduced"], False)
            self.assertEqual(raw["violation_details"], [])
            self.assertTrue(raw["target_binding"]["binding_ok"])
            self.assertEqual(raw["target_binding"]["target_title"], "f}&(<%xW")
            self.assertEqual(result["execution_status"], "COMPLETED")
            self.assertEqual(result["oracle_status"], "NOT_REPRODUCED")
            self.assertIs(result["target_reproduced"], False)
            self.assertEqual(result["violation_details"], [])
            self.assertEqual(oracle_result.derive_display_conclusion(result), "NOT_REPRODUCED")
            _assert_schema(self, result)

    def test_old_name_target_missing_and_empty_are_precondition_missing(self):
        cases = [
            ("precondition_old_name_recorded.xml", "TARGET_STILL_OLD_NAME", "TARGET_STILL_OLD_NAME"),
            ("precondition_target_missing.xml", None, "TARGET_LIST_MISSING"),
            ("precondition_empty_saved_page.xml", "EMPTY_SAVED_PAGE", "TARGET_LIST_MISSING"),
            ("precondition_saved_page_not_visible.xml", "SAVED_PAGE_NOT_VISIBLE", "SAVED_PAGE_NOT_VISIBLE"),
        ]
        for fixture, expected_binding, expected_code in cases:
            with self.subTest(fixture=fixture):
                raw = _eval_fixture(fixture)
                self.assertEqual(raw["oracle_status"], "PRECONDITION_MISSING")
                self.assertIsNone(raw["target_reproduced"])
                self.assertNotEqual(raw["oracle_status"], "TARGET_VIOLATION")
                self.assertFalse(raw["target_binding"]["binding_ok"])
                if expected_binding:
                    self.assertEqual(raw["target_binding"]["status"], expected_binding)
                self.assertIn(expected_code, [v["code"] for v in raw["violation_details"]])
                self.assertGreaterEqual(len(raw["precondition_missing_events"]), 1)
                for finding in raw["violation_details"]:
                    self.assertIn("evidence_path", finding)
                    self.assertTrue((FIXTURES_DIR / finding["evidence_path"]).is_file())

    def test_actual_replay_after_dialog_open_is_never_a_violation(self):
        for label, replay_xml, replay_png in (
            ("v81", LT10_V81 / "xml" / "replay_after.xml", LT10_V81 / "screenshots" / "replay_after.png"),
            ("v90", LT10_V90 / "xml" / "replay_after.xml", LT10_V90 / "screenshots" / "replay_after.png"),
        ):
            if not replay_xml.is_file() or not replay_png.is_file():
                continue
            with self.subTest(run=label):
                rel = replay_xml.relative_to(REPO_ROOT).as_posix()
                shot_rel = replay_png.relative_to(REPO_ROOT).as_posix()
                raw = oracle.evaluate_wiki_rename(
                    replay_xml, CONTRACT, rel, run_dir=REPO_ROOT, screenshot_path=shot_rel, execution_status="COMPLETED"
                )
                self.assertEqual(raw["oracle_status"], "PRECONDITION_MISSING")
                self.assertIsNone(raw["target_reproduced"])
                self.assertNotEqual(raw["oracle_status"], "TARGET_VIOLATION")
                binding = raw["target_binding"]
                self.assertFalse(binding["binding_ok"])
                self.assertEqual(binding["status"], "ACTION_TARGET_MISMATCH")
                self.assertTrue(binding["action_target_mismatch"])
                self.assertIn("RENAME_DIALOG_OPEN", binding["codes"])
                self.assertIn("ACTION_TARGET_MISMATCH", binding["codes"])
                self.assertIn("CLICK_HIT_NAME_INPUT", binding["codes"])
                evidence = binding["action_target_mismatch_evidence"]
                self.assertEqual(evidence["observed_hit_object"]["resource_id"], "org.wikipedia.alpha:id/text_input")
                self.assertEqual(evidence["observed_hit_object"]["bounds"], [133, 974, 947, 1120])
                self.assertEqual(evidence["confirm_button_bounds"], [758, 1407, 926, 1533])
                self.assertEqual(evidence["description_input_bounds"], [133, 1182, 947, 1328])
                self.assertFalse(evidence["expected_target_contains_point"])
                self.assertFalse(evidence["hit_matches_expected_target"])
                self.assertEqual(raw["post_state_observation"]["item_title_count"], 0)
                self.assertFalse(raw["post_state_observation"]["saved_page_visible"])
                # Dialog-open and empty-title evidence must not become TARGET_VIOLATION.
                self.assertTrue(all(v["code"] in ("ACTION_TARGET_MISMATCH", "RENAME_DIALOG_OPEN") for v in raw["violation_details"]))
                self.assertEqual(len(raw["precondition_missing_events"]), 1)

    def test_audit_post_state_marks_line37_unresolved_and_not_evaluable(self):
        for label, replay_xml, replay_png in (
            ("v81", LT10_V81 / "xml" / "replay_after.xml", LT10_V81 / "screenshots" / "replay_after.png"),
            ("v90", LT10_V90 / "xml" / "replay_after.xml", LT10_V90 / "screenshots" / "replay_after.png"),
        ):
            if not replay_xml.is_file() or not replay_png.is_file():
                continue
            with self.subTest(run=label):
                raw, unresolved = oracle.evaluate_lt10_audit_post_state(
                    replay_xml,
                    CONTRACT,
                    replay_xml.relative_to(REPO_ROOT).as_posix(),
                    run_dir=REPO_ROOT,
                    screenshot_path=replay_png.relative_to(REPO_ROOT).as_posix(),
                )
                self.assertEqual(raw["oracle_status"], "NOT_EVALUABLE")
                self.assertIsNone(raw["target_reproduced"])
                self.assertEqual(raw["violation_details"], [])
                self.assertIsNotNone(unresolved)
                self.assertEqual(unresolved["event_id"], "wiki_rename102_v2-line-000037")
                reason = unresolved["reason"]
                self.assertEqual(reason["code"], "ACTION_TARGET_MISMATCH")
                self.assertEqual(reason["observed_hit_object"]["resource_id"], "org.wikipedia.alpha:id/text_input")
                self.assertEqual(reason["expected_target"]["resource_id"], "android:id/button1")
                self.assertFalse(reason["hit_matches_expected_target"])
                self.assertTrue(reason["dialog_open"])
                self.assertEqual(reason["confirm_button_bounds"], [758, 1407, 926, 1533])
                self.assertEqual(reason["description_input_bounds"], [133, 1182, 947, 1328])
                self.assertEqual(raw["evaluation_mode"], "lt10_false_positive_audit")
                if_completed = raw.get("if_execution_had_completed") or {}
                self.assertEqual(if_completed.get("oracle_status"), "PRECONDITION_MISSING")
                self.assertIsNone(if_completed.get("target_reproduced"))
                self.assertNotEqual(if_completed.get("oracle_status"), "TARGET_VIOLATION")

    def test_row_order_and_geometry_perturbations_fail_closed(self):
        expectations = {
            "perturb_row_order_prefix_moved.xml": ["CONTEXT_ROWS_MISMATCH", "PREFIX_OUTSIDE_TARGET_SLOT"],
            "perturb_context_rows_swapped.xml": ["CONTEXT_ROWS_MISMATCH"],
            "perturb_target_row_shifted.xml": ["TARGET_ROW_GEOMETRY_MISMATCH", "LONG_PRESS_POINT_NOT_IN_TARGET_ROW"],
            "perturb_duplicate_prefix.xml": ["AMBIGUOUS_PREFIX"],
        }
        for fixture, expected_codes in expectations.items():
            with self.subTest(fixture=fixture):
                raw = _eval_fixture(fixture)
                self.assertEqual(raw["oracle_status"], "PRECONDITION_MISSING")
                self.assertIsNone(raw["target_reproduced"])
                self.assertNotEqual(raw["oracle_status"], "TARGET_VIOLATION")
                binding = raw["target_binding"]
                self.assertFalse(binding["binding_ok"])
                self.assertEqual(binding["status"], "ROW_ORDER_OR_GEOMETRY_MISMATCH")
                for code in expected_codes:
                    self.assertIn(code, binding["codes"])
                self.assertNotIn("TARGET_VIOLATION", [v["code"] for v in raw["violation_details"]])
                self.assertTrue(any(v["code"] == "TARGET_BINDING_MISMATCH" for v in raw["violation_details"]))

    def test_dialog_shift_and_same_coordinate_other_widget_fail_closed(self):
        cases = [
            ("perturb_dialog_shifted_click_hits_description.xml", "org.wikipedia.alpha:id/secondary_text_input"),
            ("perturb_dialog_click_hits_description_below_name.xml", "org.wikipedia.alpha:id/secondary_text_input"),
            ("perturb_same_coord_hits_other_widget.xml", "org.wikipedia.alpha:id/unrelated_overlay_button"),
        ]
        for fixture, expected_hit in cases:
            with self.subTest(fixture=fixture):
                raw = _eval_fixture(fixture)
                self.assertEqual(raw["oracle_status"], "PRECONDITION_MISSING")
                self.assertIsNone(raw["target_reproduced"])
                binding = raw["target_binding"]
                self.assertEqual(binding["status"], "ACTION_TARGET_MISMATCH")
                self.assertIn("RENAME_DIALOG_OPEN", binding["codes"])
                self.assertIn("ACTION_TARGET_MISMATCH", binding["codes"])
                evidence = binding["action_target_mismatch_evidence"]
                self.assertEqual(evidence["observed_hit_object"]["resource_id"], expected_hit)
                self.assertFalse(evidence["expected_target_contains_point"])
                self.assertFalse(evidence["hit_matches_expected_target"])
                self.assertNotIn("TARGET_VIOLATION", [v["code"] for v in raw["violation_details"]])
                if expected_hit.endswith("secondary_text_input"):
                    self.assertIn("CLICK_HIT_DESCRIPTION_INPUT", binding["codes"])

    def test_empty_list_and_dialog_open_are_rejected_as_violation_evidence(self):
        # Explicit LT-10 premise: dialog-open / empty item_title list must never be TARGET_VIOLATION.
        for fixture in (
            "precondition_dialog_open_replay_after.xml",
            "precondition_empty_saved_page.xml",
            "precondition_target_missing.xml",
            "perturb_row_order_prefix_moved.xml",
        ):
            raw = _eval_fixture(fixture)
            self.assertNotEqual(raw["oracle_status"], "TARGET_VIOLATION")
            self.assertIsNone(raw["target_reproduced"])
            self.assertEqual(raw["oracle_status"], "PRECONDITION_MISSING")


class InvariantAndAssemblyTests(unittest.TestCase):
    def test_completed_precondition_missing_d8_extension_is_supported(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw, result, run_dir = build_case_result(Path(tmp) / "lt12-old-name", "precondition_old_name_recorded.xml")
            self.assertEqual(raw["oracle_status"], "PRECONDITION_MISSING")
            self.assertEqual(result["execution_status"], "COMPLETED")
            self.assertEqual(result["oracle_status"], "PRECONDITION_MISSING")
            self.assertIsNone(result["target_reproduced"])
            self.assertGreaterEqual(len(result["violation_details"]), 1)
            self.assertEqual(result["violation_details"][0]["code"], "TARGET_STILL_OLD_NAME")
            self.assertEqual(result["precondition_missing_events"][0]["event_id"], "wiki_rename102_v2-line-000038")
            report = oracle_result.validate_invariants(result, run_dir=run_dir)
            self.assertTrue(report["d8_completed_precondition_missing"])
            self.assertEqual(report["display_conclusion"], "PRECONDITION_MISSING")
            self.assertEqual(oracle_result.derive_display_conclusion(result), "PRECONDITION_MISSING")
            _assert_schema(self, result)

    def test_completed_precondition_missing_row_order_result_is_schema_valid(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw, result, run_dir = build_case_result(Path(tmp) / "lt12-perturb", "perturb_row_order_prefix_moved.xml")
            self.assertEqual(result["execution_status"], "COMPLETED")
            self.assertEqual(result["oracle_status"], "PRECONDITION_MISSING")
            self.assertIsNone(result["target_reproduced"])
            self.assertGreaterEqual(len(result["violation_details"]), 1)
            self.assertTrue(oracle_result.validate_invariants(result, run_dir=run_dir)["d8_completed_precondition_missing"])
            _assert_schema(self, result)

    def test_non_completed_invariants(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw, base, run_dir = build_case_result(Path(tmp) / "lt12-invariants", "positive_recorded_fail_boundary.xml")
            # A valid COMPLETED+TARGET_VIOLATION base.
            self.assertEqual(base["oracle_status"], "TARGET_VIOLATION")
            self.assertTrue(oracle_result.validate_invariants(base, run_dir=run_dir)["valid"])

            def mutated(**changes):
                value = copy.deepcopy(base)
                value.update(changes)
                return value

            # Non-COMPLETED cannot carry TARGET_VIOLATION / NOT_REPRODUCED / PRECONDITION_MISSING.
            with self.assertRaises(oracle_result.OracleResultInvariantError):
                oracle_result.validate_invariants(mutated(execution_status="EXECUTION_UNRESOLVED", unresolved_events=[{"event_id": "e", "reason": "x"}]), run_dir=run_dir)
            with self.assertRaises(oracle_result.OracleResultInvariantError):
                oracle_result.validate_invariants(mutated(execution_status="EXECUTION_UNRESOLVED", oracle_status="NOT_REPRODUCED", target_reproduced=False, violation_details=[]), run_dir=run_dir)
            with self.assertRaises(oracle_result.OracleResultInvariantError):
                oracle_result.validate_invariants(mutated(execution_status="EXECUTION_UNRESOLVED", oracle_status="PRECONDITION_MISSING", target_reproduced=None), run_dir=run_dir)
            # Non-COMPLETED must have target null.
            with self.assertRaises(oracle_result.OracleResultInvariantError):
                oracle_result.validate_invariants(mutated(execution_status="EXECUTION_UNRESOLVED", oracle_status="NOT_EVALUABLE", target_reproduced=True), run_dir=run_dir)
            # NOT_EVALUABLE must have empty violation_details.
            with self.assertRaises(oracle_result.OracleResultInvariantError):
                oracle_result.validate_invariants(mutated(oracle_status="NOT_EVALUABLE", target_reproduced=None, execution_status="COMPLETED"), run_dir=run_dir)
            # COMPLETED cannot contain unresolved events.
            with self.assertRaises(oracle_result.OracleResultInvariantError):
                oracle_result.validate_invariants(mutated(unresolved_events=[{"event_id": "wiki_rename102_v2-line-000037", "reason": "x"}]), run_dir=run_dir)
            # TARGET_VIOLATION needs non-empty violation_details.
            with self.assertRaises(oracle_result.OracleResultInvariantError):
                oracle_result.validate_invariants(mutated(violation_details=[]), run_dir=run_dir)
            # NOT_REPRODUCED requires target false + empty violation_details.
            with self.assertRaises(oracle_result.OracleResultInvariantError):
                oracle_result.validate_invariants(mutated(oracle_status="NOT_REPRODUCED", target_reproduced=True, violation_details=[]), run_dir=run_dir)
            with self.assertRaises(oracle_result.OracleResultInvariantError):
                oracle_result.validate_invariants(mutated(oracle_status="NOT_REPRODUCED", target_reproduced=False), run_dir=run_dir)
            # target true/false must agree with oracle_status.
            with self.assertRaises(oracle_result.OracleResultInvariantError):
                oracle_result.validate_invariants(mutated(execution_status="COMPLETED", oracle_status="NOT_REPRODUCED", target_reproduced=True, violation_details=[]), run_dir=run_dir)
            with self.assertRaises(oracle_result.OracleResultInvariantError):
                oracle_result.validate_invariants(mutated(execution_status="COMPLETED", oracle_status="TARGET_VIOLATION", target_reproduced=False), run_dir=run_dir)
            # COMPLETED+PRECONDITION_MISSING target must be null.
            with self.assertRaises(oracle_result.OracleResultInvariantError):
                oracle_result.validate_invariants(mutated(oracle_status="PRECONDITION_MISSING", target_reproduced=False, violation_details=[]), run_dir=run_dir)

            # Valid non-COMPLETED+NOT_EVALUABLE+unresolved result.
            valid_unresolved = oracle_result.assemble_replay_result_1(
                run_id="offline-unresolved-test",
                execution_status="EXECUTION_UNRESOLVED",
                oracle_status="NOT_EVALUABLE",
                target_reproduced=None,
                violation_details=[],
                extra_violations=[],
                unresolved_events=[{"event_id": "wiki_rename102_v2-line-000037", "reason": {"code": "ACTION_TARGET_MISMATCH"}}],
                skipped_events=base["skipped_events"],
                evidence=base["evidence"],
                versions=base["versions"],
                hashes=base["hashes"],
                run_dir=run_dir,
            )
            report = oracle_result.validate_invariants(valid_unresolved, run_dir=run_dir)
            self.assertEqual(report["display_conclusion"], "EXECUTION_UNRESOLVED")
            _assert_schema(self, valid_unresolved)

            # Valid execution PRECONDITION_MISSING + oracle NOT_EVALUABLE (display inference).
            valid_stopped = oracle_result.assemble_replay_result_1(
                run_id="offline-precondition-stopped-test",
                execution_status="PRECONDITION_MISSING",
                oracle_status="NOT_EVALUABLE",
                target_reproduced=None,
                violation_details=[],
                extra_violations=[],
                unresolved_events=[],
                skipped_events=base["skipped_events"],
                evidence=base["evidence"],
                versions=base["versions"],
                hashes=base["hashes"],
                run_dir=run_dir,
            )
            self.assertEqual(oracle_result.validate_invariants(valid_stopped, run_dir=run_dir)["display_conclusion"], "PRECONDITION_MISSING")
            _assert_schema(self, valid_stopped)

    def test_evidence_path_escape_missing_and_bad_hash_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw, base, run_dir = build_case_result(Path(tmp) / "lt12-evidence", "positive_recorded_fail_boundary.xml")
            self.assertTrue(oracle_result.validate_invariants(base, run_dir=run_dir)["valid"])

            def bad(mutator):
                value = copy.deepcopy(base)
                mutator(value)
                with self.assertRaises(oracle_result.OracleResultInvariantError):
                    oracle_result.validate_invariants(value, run_dir=run_dir)

            bad(lambda r: r["evidence"].__setitem__("manifest", "../escape.json"))
            bad(lambda r: r["evidence"].__setitem__("events", "/absolute/events.jsonl"))
            bad(lambda r: r["evidence"].__setitem__("oracle_result", "a\\b.json"))
            bad(lambda r: r["evidence"].__setitem__("replay_log", "missing.log"))
            bad(lambda r: r["evidence"]["files"][0].__setitem__("sha256", "0" * 64))
            bad(lambda r: r["evidence"]["files"][0].__setitem__("path", "../outside.xml"))
            bad(lambda r: r["violation_details"][0].__setitem__("evidence_path", "../outside.xml"))
            bad(lambda r: r["violation_details"][0].__setitem__("step", 0))
            bad(lambda r: r["violation_details"][0].__setitem__("context", ""))
            bad(lambda r: r.__setitem__("unexpected_top_level", 1))

        # Oracle-level evidence path validation.
        for unsafe in ("../x.xml", "/abs/x.xml", "a\\b.xml", "C:/x.xml", "a\r\nb.xml", "a/../b.xml"):
            with self.assertRaises(oracle.OracleInputError):
                oracle.validate_relative_evidence_path(unsafe)
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            shutil.copy2(_load_fixture("negative_full_title.xml"), run_dir / "negative.xml")
            with self.assertRaises(oracle.OracleInputError):
                oracle.evaluate_wiki_rename(run_dir / "negative.xml", CONTRACT, "../negative.xml", run_dir=run_dir)
            with self.assertRaises(oracle.OracleInputError):
                oracle.evaluate_wiki_rename(run_dir / "negative.xml", CONTRACT, "missing.xml", run_dir=run_dir)

    @unittest.skipUnless(HAS_JSONSCHEMA, "jsonschema not installed")
    def test_all_fixture_assembled_results_validate_against_schema(self):
        cases = [
            ("positive_recorded_fail_boundary.xml", "COMPLETED", "TARGET_VIOLATION"),
            ("negative_full_title.xml", "COMPLETED", "NOT_REPRODUCED"),
            ("precondition_old_name_recorded.xml", "COMPLETED", "PRECONDITION_MISSING"),
            ("perturb_row_order_prefix_moved.xml", "COMPLETED", "PRECONDITION_MISSING"),
            ("perturb_dialog_shifted_click_hits_description.xml", "COMPLETED", "PRECONDITION_MISSING"),
        ]
        for fixture, execution, expected_oracle in cases:
            with self.subTest(fixture=fixture):
                with tempfile.TemporaryDirectory() as tmp:
                    _, result, run_dir = build_case_result(Path(tmp) / ("case-" + fixture.replace(".xml", "")), fixture)
                    self.assertEqual(result["execution_status"], execution)
                    self.assertEqual(result["oracle_status"], expected_oracle)
                    oracle_result.validate_invariants(result, run_dir=run_dir)
                    _assert_schema(self, result)


class AuditAndSelftestArtifactTests(unittest.TestCase):
    @unittest.skipUnless(AUDIT_V81.is_dir() and AUDIT_V90.is_dir(), "LT-WO-12 audit artifacts not generated yet")
    def test_audit_artifacts_are_consistent_and_sources_unchanged(self):
        for audit_dir in (AUDIT_V81, AUDIT_V90):
            with self.subTest(audit=audit_dir.name):
                result = json.loads((audit_dir / "replay-result-1.json").read_text(encoding="utf-8"))
                report = json.loads((audit_dir / "audit_report.json").read_text(encoding="utf-8"))
                manifest = json.loads((audit_dir / "manifest.json").read_text(encoding="utf-8"))
                self.assertEqual(result["execution_status"], "EXECUTION_UNRESOLVED")
                self.assertEqual(result["oracle_status"], "NOT_EVALUABLE")
                self.assertIsNone(result["target_reproduced"])
                self.assertEqual(result["violation_details"], [])
                self.assertEqual([e["event_id"] for e in result["unresolved_events"]], ["wiki_rename102_v2-line-000037"])
                self.assertEqual(result["unresolved_events"][0]["reason"]["code"], "ACTION_TARGET_MISMATCH")
                self.assertEqual(report["audit_conclusion"], "FALSE_POSITIVE_CONFIRMED")
                self.assertTrue(report["legacy_analysis"]["legacy_false_positive"])
                self.assertTrue(report["no_target_violation_emitted"])
                self.assertEqual(report["line37_analysis"]["observed_hit_object"]["resource_id"], "org.wikipedia.alpha:id/text_input")
                self.assertIn("text_input", report["line37_analysis"]["correction_to_initial_premise"])
                self.assertIn("Name field", report["line37_analysis"]["correction_to_initial_premise"])
                combined = json.dumps(result, ensure_ascii=False)
                self.assertNotIn("TARGET_VIOLATION", combined)
                self.assertNotIn("bug_reproduced", combined)
                self.assertNotIn("\"target_reproduced\": true", combined)
                self.assertNotIn("TARGET_VIOLATION", json.dumps(report, ensure_ascii=False))
                self.assertNotIn("TARGET_VIOLATION", json.dumps(manifest, ensure_ascii=False))
                internal = oracle_result.validate_invariants(result, run_dir=audit_dir)
                self.assertEqual(internal["display_conclusion"], "EXECUTION_UNRESOLVED")
                self.assertEqual(oracle_result.derive_display_conclusion(result), "EXECUTION_UNRESOLVED")
                # Recompute every copied file and verify the source files are unchanged.
                for copy_record in manifest["copied_files"]:
                    copy_path = audit_dir / copy_record["path"]
                    source_path = REPO_ROOT / copy_record["source_path"]
                    self.assertTrue(copy_path.is_file(), copy_record["path"])
                    self.assertTrue(source_path.is_file(), copy_record["source_path"])
                    self.assertEqual(_sha256(copy_path), copy_record["sha256"])
                    self.assertEqual(_sha256(copy_path), copy_record["source_sha256"])
                    self.assertEqual(_sha256(source_path), copy_record["source_sha256"])
                # Legacy raw copy remains untouched and retains bug_reproduced=true as legacy evidence.
                legacy_copy = audit_dir / "raw" / ("legacy_replayer_result_v%s.json" % manifest["source_hashes"].get("version", "81"))
                raw_candidates = list((audit_dir / "raw").glob("legacy_replayer_result_v*.json"))
                self.assertEqual(len(raw_candidates), 1)
                legacy = json.loads(raw_candidates[0].read_text(encoding="utf-8"))
                self.assertIs(legacy.get("bug_reproduced"), True)
                self.assertNotIn("bug_reproduced", result)
                if HAS_JSONSCHEMA:
                    _assert_schema(self, result)

    @unittest.skipUnless(SELFTEST_DIR.is_dir(), "LT-WO-12 selftest artifacts not generated yet")
    def test_selftest_artifacts_cover_all_statuses_and_d8_extension(self):
        report = json.loads((SELFTEST_DIR / "selftest_report.json").read_text(encoding="utf-8"))
        manifest = json.loads((SELFTEST_DIR / "manifest.json").read_text(encoding="utf-8"))
        self.assertTrue(report["all_cases_pass"])
        self.assertTrue(manifest["offline_fixture_selftest"])
        summary = report["summary"]
        self.assertEqual(summary["TARGET_VIOLATION"], ["positive_recorded_fail_boundary"])
        self.assertEqual(summary["NOT_REPRODUCED"], ["negative_full_title"])
        self.assertGreaterEqual(len(summary["PRECONDITION_MISSING"]), 10)
        self.assertGreaterEqual(len(summary["perturbation_fail_closed_cases"]), 6)
        statuses = {}
        for case in report["cases"]:
            result_path = SELFTEST_DIR / case["replay_result_path"]
            result = json.loads(result_path.read_text(encoding="utf-8"))
            internal = oracle_result.validate_invariants(result, run_dir=SELFTEST_DIR)
            statuses[case["name"]] = result["oracle_status"]
            self.assertEqual(result["oracle_status"], case["actual_oracle_status"])
            self.assertEqual(internal["display_conclusion"], case["display_conclusion"])
            if result["oracle_status"] == "TARGET_VIOLATION":
                self.assertIs(result["target_reproduced"], True)
                self.assertGreaterEqual(len(result["violation_details"]), 1)
                self.assertEqual(result["execution_status"], "COMPLETED")
            elif result["oracle_status"] == "NOT_REPRODUCED":
                self.assertIs(result["target_reproduced"], False)
                self.assertEqual(result["violation_details"], [])
            elif result["oracle_status"] == "PRECONDITION_MISSING":
                self.assertEqual(result["execution_status"], "COMPLETED")
                self.assertIsNone(result["target_reproduced"])
                self.assertGreaterEqual(len(result["precondition_missing_events"]), 1)
                self.assertNotEqual(result["oracle_status"], "TARGET_VIOLATION")
            if HAS_JSONSCHEMA:
                _assert_schema(self, result)
        self.assertEqual(statuses["positive_recorded_fail_boundary"], "TARGET_VIOLATION")
        self.assertEqual(statuses["negative_full_title"], "NOT_REPRODUCED")
        self.assertEqual(statuses["precondition_old_name"], "PRECONDITION_MISSING")
        for name in summary["perturbation_fail_closed_cases"]:
            self.assertEqual(statuses[name], "PRECONDITION_MISSING")
        self.assertIn("COMPLETED", {json.loads((SELFTEST_DIR / c["replay_result_path"]).read_text(encoding="utf-8"))["execution_status"] for c in report["cases"] if c["actual_oracle_status"] == "PRECONDITION_MISSING"})

    def test_evaluate_cli_smoke(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "oracle.json"
            rc = run_oracle.main([
                "evaluate",
                "--xml", str(_load_fixture("negative_full_title.xml")),
                "--evidence-path", "negative_full_title.xml",
                "--run-dir", str(FIXTURES_DIR),
                "--out", str(out),
            ])
            self.assertEqual(rc, 0)
            raw = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(raw["oracle_status"], "NOT_REPRODUCED")
            self.assertEqual(raw["oracle_version"], oracle.ORACLE_VERSION)


if __name__ == "__main__":
    unittest.main()
