# -*- coding: utf-8 -*-
"""Offline LT-WO-12B tests for the clean-reset contract, binding, Oracle and real-run artifacts.

No device/AVD/Replayer/LLM action is performed.  Tests run under both Python
3.9 (jsonschema checks skipped) and Anaconda.
"""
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

import clean_reset_binding as crb  # noqa: E402
import independent_oracle as oracle  # noqa: E402
import oracle_result  # noqa: E402
import run_oracle  # noqa: E402

CLEAN_CONTRACT_PATH = DEVICE_DIR / "oracle_inputs" / "wiki_rename102_v2_clean_reset.json"
ORIGINAL_CONTRACT_PATH = DEVICE_DIR / "oracle_inputs" / "wiki_rename102_v2.json"
FIXTURES_DIR = DEVICE_DIR / "oracle_fixtures" / "clean_reset"
SCHEMA_PATH = REPO_ROOT / "contracts" / "replay-result-1.schema.json"
BASELINE_PROFILE_HASH = "1b1411be39aee33e6004deae5dc5d90221c57a61b23b9caa2d70cdc5bd618402"
REAL_RUN_V1 = REPO_ROOT / "runs" / "lt12b_replay_v81_positive_v1"
REAL_RUN_V2 = REPO_ROOT / "runs" / "lt12b_replay_v81_positive_v2"
HAS_JSONSCHEMA = importlib.util.find_spec("jsonschema") is not None


def _positive_real_run():
    for candidate in (REAL_RUN_V2, REAL_RUN_V1):
        result_path = candidate / "replay-result-1.json"
        if not result_path.is_file():
            continue
        try:
            result = json.loads(result_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if result.get("execution_status") == "COMPLETED" and result.get("oracle_status") == "TARGET_VIOLATION":
            return candidate
    return None

CLEAN_CONTRACT = crb.load_clean_reset_contract(CLEAN_CONTRACT_PATH)


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _candidate_bytes():
    for candidate in (REAL_RUN_V1 / "candidate.jsonl", REPO_ROOT / "runs" / "lt10_replay_v81_v1" / "candidate.jsonl"):
        if candidate.is_file():
            return candidate.read_bytes()
    return b'{"candidate": "offline-clean-reset-test"}\n'


def _eval_fixture(name, *, execution_status="COMPLETED", screenshot=None, run_dir=None, evidence_path=None):
    path = FIXTURES_DIR / name
    return oracle.evaluate_wiki_rename(
        path,
        CLEAN_CONTRACT,
        evidence_path or name,
        run_dir=run_dir if run_dir is not None else FIXTURES_DIR,
        screenshot_path=screenshot,
        execution_status=execution_status,
    )


def build_clean_case(run_dir: Path, fixture: str, screenshot: str = None):
    run_dir = Path(run_dir)
    (run_dir / "xml").mkdir(parents=True, exist_ok=True)
    (run_dir / "oracle").mkdir(parents=True, exist_ok=True)
    fixture_rel = "xml/" + fixture
    shutil.copy2(FIXTURES_DIR / fixture, run_dir / fixture_rel)
    contract_copy = run_dir / "oracle" / "input_contract_clean_reset.json"
    shutil.copy2(CLEAN_CONTRACT_PATH, contract_copy)
    screenshot_rel = None
    if screenshot:
        (run_dir / "screenshots").mkdir(parents=True, exist_ok=True)
        screenshot_rel = "screenshots/" + screenshot
        shutil.copy2(FIXTURES_DIR / screenshot, run_dir / screenshot_rel)
    raw = oracle.evaluate_wiki_rename(
        run_dir / fixture_rel,
        crb.load_clean_reset_contract(contract_copy),
        fixture_rel,
        run_dir=run_dir,
        screenshot_path=screenshot_rel,
        execution_status="COMPLETED",
    )
    run_oracle._write_json(run_dir / "oracle_result.json", raw)
    run_oracle._write_text(run_dir / "replay_log.txt", "offline clean-reset Oracle fixture; no replay executed\n")
    run_oracle._write_text(run_dir / "events.jsonl", '{"event_id":"wiki_rename102_v2-line-000033","status":"SKIPPED","skip_reason":"PBT_BOUNDARY_ONLY"}\n')
    (run_dir / "candidate.jsonl").write_bytes(_candidate_bytes())
    run_oracle._write_json(run_dir / "request.json", {"schema": "llm-tr-clean-reset-test-request-1", "offline_fixture": True})
    (run_dir / "device_profile.json").write_text(json.dumps({"profile_hash": BASELINE_PROFILE_HASH}) + "\n", encoding="utf-8")
    run_oracle._write_json(run_dir / "manifest.json", {"schema": "llm-tr-clean-reset-test-manifest-1", "offline_fixture": True, "fixture": fixture})
    files = [
        (fixture_rel, "fixture_xml"),
        ("oracle_result.json", "fixture_oracle_result"),
        ("oracle/input_contract_clean_reset.json", "clean_reset_input_contract"),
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
    versions = {
        "replayer_version": "not-applicable (offline clean-reset Oracle fixture test; no replay executed)",
        "oracle_version": oracle.ORACLE_VERSION,
        "platform_version": run_oracle.PLATFORM_VERSION,
        "adapter_version": oracle_result.ASSEMBLER_VERSION,
        "oracle_policy": "independent-wiki-rename-oracle; clean-reset contract; offline fixture",
        "reset_policy": "not-applicable-offline-test",
        "agent_policy": "no-agent",
        "agent_model": None,
        "agent_prompt_version": None,
    }
    hashes = {
        "candidate_trace_sha256": _sha256(run_dir / "candidate.jsonl"),
        "device_profile_hash": BASELINE_PROFILE_HASH,
        "request_sha256": _sha256(run_dir / "request.json"),
        "vc_sha256": _sha256(contract_copy),
    }
    skipped = [
        {"event_id": "wiki_rename102_v2-line-000033", "reason": "PBT_BOUNDARY_ONLY", "after_event_id": None},
        {"event_id": "wiki_rename102_v2-line-000038", "reason": "PBT_BOUNDARY_ONLY", "after_event_id": None},
    ]
    result = oracle_result.result_from_oracle(
        run_id=run_dir.name,
        execution_status="COMPLETED",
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
    jsonschema.Draft202012Validator(json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))).validate(result)


class CleanResetContractBindingTests(unittest.TestCase):
    def test_clean_reset_contract_fields_and_original_contract_unchanged(self):
        self.assertEqual(_sha256(ORIGINAL_CONTRACT_PATH), "102b684267c83860aa957d86bc3085fee02704c372e22913d14b36e9fe52a620")
        original = json.loads(ORIGINAL_CONTRACT_PATH.read_text(encoding="utf-8"))
        self.assertEqual(original["old_target_name"], "gamma")
        self.assertEqual([c["title"] for c in original["context_rows"]], [":xXL", "s];Tv)|["])
        self.assertEqual(CLEAN_CONTRACT["contract_id"], "wiki_rename102_v2_clean_reset")
        self.assertEqual(CLEAN_CONTRACT["binding_profile"], "clean_reset_alpha_beta_gamma")
        self.assertEqual(CLEAN_CONTRACT["old_target_name"], "beta")
        self.assertEqual(CLEAN_CONTRACT["expected_new_name"], "f}&(<%xW")
        context = {c["relative_position"]: c["title"] for c in CLEAN_CONTRACT["context_rows"]}
        self.assertEqual(context, {"before": "alpha", "after": "gamma"})
        self.assertEqual(CLEAN_CONTRACT["target_row"]["row_index"], 1)
        self.assertEqual(CLEAN_CONTRACT["target_row"]["recorded_old_container_bounds"], [42, 1255, 804, 1312])
        self.assertEqual(CLEAN_CONTRACT["target_row"]["recorded_old_title_bounds"], [42, 1255, 125, 1312])
        self.assertEqual(CLEAN_CONTRACT["target_row"]["long_press_point"], [112.0, 1283.5])
        self.assertEqual(_sha256(CLEAN_CONTRACT_PATH), CLEAN_CONTRACT["_file_sha256"])

    def test_clean_reset_contract_validates_reference_reset_after_xml(self):
        reference = FIXTURES_DIR / "clean_reset_reset_after_reference.xml"
        report = crb.validate_clean_reset_binding(
            CLEAN_CONTRACT, reference, run_dir=FIXTURES_DIR, evidence_path="clean_reset_reset_after_reference.xml"
        )
        self.assertTrue(report["valid"], report["failure_codes"])
        self.assertEqual(report["observed_titles"], ["alpha", "beta", "gamma"])
        self.assertEqual(report["target_row"]["title"], "beta")
        self.assertEqual(report["target_row"]["container_bounds"], [42, 1255, 804, 1312])
        self.assertEqual(report["target_row"]["title_bounds"], [42, 1255, 125, 1312])
        self.assertEqual(report["long_press_point"], [112.0, 1283.5])
        self.assertEqual(report["contract"]["contract_id"], "wiki_rename102_v2_clean_reset")
        self.assertEqual(report["reset_xml"]["sha256"], _sha256(reference))
        checks = {item["check"]: item for item in report["checks"]}
        for name in (
            "rename_dialog_closed", "saved_page_visible", "saved_page_markers", "row_count",
            "target_row_old_title", "target_row_container_geometry", "target_row_old_title_bounds",
            "long_press_point_in_target_row", "context_before", "context_after",
            "expected_new_name_absent_in_reset", "prefix_absent_in_reset",
        ):
            self.assertTrue(checks[name]["ok"], name)

    @unittest.skipUnless((REPO_ROOT / "runs" / "lt10_replay_v81_v1" / "reset" / "after.xml").is_file(), "LT-10 reset-after XML not present")
    def test_clean_reset_contract_validates_actual_lt10_v81_reset_after(self):
        reset_xml = REPO_ROOT / "runs" / "lt10_replay_v81_v1" / "reset" / "after.xml"
        report = crb.validate_clean_reset_binding(
            CLEAN_CONTRACT, reset_xml, run_dir=REPO_ROOT,
            evidence_path="runs/lt10_replay_v81_v1/reset/after.xml",
        )
        self.assertTrue(report["valid"], report["failure_codes"])
        self.assertEqual(report["observed_titles"], ["alpha", "beta", "gamma"])
        self.assertEqual(report["target_row"]["title"], "beta")
        self.assertEqual(report["reset_xml"]["sha256"], _sha256(reset_xml))

    def test_clean_reset_binding_rejects_wrong_reset_states(self):
        expectations = {
            "clean_reset_positive_truncated_prefix.xml": ["target_row_old_title", "prefix_absent_in_reset"],
            "clean_reset_precondition_old_name_beta.xml": [],  # valid reset-state binding (old beta present)
            "clean_reset_perturb_row_order_prefix_moved.xml": ["target_row_old_title", "context_before", "prefix_absent_in_reset"],
            "clean_reset_perturb_target_row_shifted.xml": ["target_row_container_geometry", "long_press_point_in_target_row"],
            "clean_reset_precondition_target_missing.xml": ["row_count", "target_row_old_title", "context_after"],
            "clean_reset_precondition_dialog_open.xml": ["rename_dialog_closed", "saved_page_visible", "row_count", "target_row_old_title"],
            "clean_reset_precondition_saved_page_not_visible.xml": ["saved_page_visible", "row_count", "target_row_old_title"],
        }
        for fixture, expected_failures in expectations.items():
            with self.subTest(fixture=fixture):
                report = crb.validate_clean_reset_binding(
                    CLEAN_CONTRACT, FIXTURES_DIR / fixture, run_dir=FIXTURES_DIR, evidence_path=fixture
                )
                if fixture == "clean_reset_precondition_old_name_beta.xml":
                    self.assertTrue(report["valid"], report["failure_codes"])
                else:
                    self.assertFalse(report["valid"], fixture)
                    for name in expected_failures:
                        self.assertIn(name, report["failure_codes"])

    def test_clean_reset_binding_evidence_path_escape_rejected(self):
        reference = FIXTURES_DIR / "clean_reset_reset_after_reference.xml"
        for bad in ("../clean_reset_reset_after_reference.xml", "/abs/reset.xml", "a\\b.xml", "C:/reset.xml", "a\r\nb.xml"):
            with self.assertRaises(oracle.OracleInputError):
                crb.validate_clean_reset_binding(CLEAN_CONTRACT, reference, run_dir=FIXTURES_DIR, evidence_path=bad)
        with self.assertRaises(oracle.OracleInputError):
            crb.validate_clean_reset_binding(CLEAN_CONTRACT, reference, run_dir=FIXTURES_DIR, evidence_path="missing.xml")


class CleanResetOracleClassificationTests(unittest.TestCase):
    def test_positive_clean_reset_truncated_prefix_is_target_violation(self):
        raw = _eval_fixture("clean_reset_positive_truncated_prefix.xml")
        self.assertEqual(raw["oracle_status"], "TARGET_VIOLATION")
        self.assertIs(raw["target_reproduced"], True)
        binding = raw["target_binding"]
        self.assertTrue(binding["binding_ok"])
        self.assertEqual(binding["status"], "TARGET_ROW_BOUND_TRUNCATED_PREFIX")
        self.assertEqual(binding["old_target_name"], "beta")
        self.assertEqual(binding["observed_titles"], ["alpha", "f}&(", "gamma"])
        self.assertEqual(binding["target_row_index"], 1)
        self.assertEqual(binding["target_title"], "f}&(")
        self.assertFalse(binding["old_name_present"])
        self.assertEqual(len(raw["violation_details"]), 1)
        detail = raw["violation_details"][0]
        self.assertEqual(detail["observed"], "f}&(")
        self.assertEqual(detail["expected"], "f}&(<%xW")
        self.assertEqual(detail["step"], 38)
        self.assertEqual(detail["event_id"], "wiki_rename102_v2-line-000038")
        self.assertEqual(detail["pbt_id"], "pbt-03")
        self.assertEqual(detail["code"], "TITLE_TRUNCATED_PREFIX")
        self.assertEqual(detail["evidence_path"], "clean_reset_positive_truncated_prefix.xml")
        self.assertTrue((FIXTURES_DIR / detail["evidence_path"]).is_file())
        with tempfile.TemporaryDirectory() as tmp:
            _, result, run_dir = build_clean_case(Path(tmp) / "clean-positive", "clean_reset_positive_truncated_prefix.xml")
            self.assertEqual(result["execution_status"], "COMPLETED")
            self.assertEqual(result["oracle_status"], "TARGET_VIOLATION")
            self.assertIs(result["target_reproduced"], True)
            self.assertEqual(result["unresolved_events"], [])
            self.assertEqual(result["violation_details"][0]["observed"], "f}&(")
            self.assertEqual(result["violation_details"][0]["expected"], "f}&(<%xW")
            self.assertTrue(oracle_result.validate_invariants(result, run_dir=run_dir)["valid"])
            _assert_schema(self, result)

    def test_negative_clean_reset_full_title_is_not_reproduced(self):
        raw = _eval_fixture("clean_reset_negative_full_title.xml")
        self.assertEqual(raw["oracle_status"], "NOT_REPRODUCED")
        self.assertIs(raw["target_reproduced"], False)
        self.assertEqual(raw["violation_details"], [])
        self.assertTrue(raw["target_binding"]["binding_ok"])
        self.assertEqual(raw["target_binding"]["target_title"], "f}&(<%xW")
        with tempfile.TemporaryDirectory() as tmp:
            _, result, run_dir = build_clean_case(Path(tmp) / "clean-negative", "clean_reset_negative_full_title.xml")
            self.assertEqual(result["execution_status"], "COMPLETED")
            self.assertEqual(result["oracle_status"], "NOT_REPRODUCED")
            self.assertIs(result["target_reproduced"], False)
            self.assertEqual(result["violation_details"], [])
            self.assertTrue(oracle_result.validate_invariants(result, run_dir=run_dir)["valid"])
            _assert_schema(self, result)

    def test_clean_reset_precondition_missing_cases_never_target_violation(self):
        cases = [
            ("clean_reset_precondition_old_name_beta.xml", "TARGET_STILL_OLD_NAME", "TARGET_STILL_OLD_NAME"),
            ("clean_reset_precondition_target_missing.xml", None, "TARGET_LIST_MISSING"),
            ("clean_reset_precondition_empty_saved_page.xml", "EMPTY_SAVED_PAGE", "TARGET_LIST_MISSING"),
            ("clean_reset_precondition_saved_page_not_visible.xml", "SAVED_PAGE_NOT_VISIBLE", "SAVED_PAGE_NOT_VISIBLE"),
            ("clean_reset_precondition_dialog_open.xml", "ACTION_TARGET_MISMATCH", "ACTION_TARGET_MISMATCH"),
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
                with tempfile.TemporaryDirectory() as tmp:
                    _, result, run_dir = build_clean_case(Path(tmp) / ("case-" + fixture.replace(".xml", "")), fixture)
                    self.assertEqual(result["execution_status"], "COMPLETED")
                    self.assertEqual(result["oracle_status"], "PRECONDITION_MISSING")
                    self.assertIsNone(result["target_reproduced"])
                    self.assertGreaterEqual(len(result["violation_details"]), 1)
                    self.assertEqual(result["unresolved_events"], [])
                    self.assertTrue(oracle_result.validate_invariants(result, run_dir=run_dir)["d8_completed_precondition_missing"])
                    _assert_schema(self, result)

    def test_clean_reset_row_order_and_geometry_perturbations_fail_closed(self):
        cases = {
            "clean_reset_perturb_row_order_prefix_moved.xml": ["CONTEXT_ROWS_MISMATCH", "PREFIX_OUTSIDE_TARGET_SLOT"],
            "clean_reset_perturb_context_rows_swapped.xml": ["CONTEXT_ROWS_MISMATCH"],
            "clean_reset_perturb_target_row_shifted.xml": ["TARGET_ROW_GEOMETRY_MISMATCH", "LONG_PRESS_POINT_NOT_IN_TARGET_ROW"],
            "clean_reset_perturb_duplicate_prefix.xml": ["CONTEXT_ROWS_MISMATCH", "AMBIGUOUS_PREFIX"],
        }
        for fixture, expected_codes in cases.items():
            with self.subTest(fixture=fixture):
                raw = _eval_fixture(fixture)
                self.assertEqual(raw["oracle_status"], "PRECONDITION_MISSING")
                self.assertIsNone(raw["target_reproduced"])
                binding = raw["target_binding"]
                self.assertEqual(binding["status"], "ROW_ORDER_OR_GEOMETRY_MISMATCH")
                self.assertFalse(binding["binding_ok"])
                for code in expected_codes:
                    self.assertIn(code, binding["codes"])
                self.assertNotIn("TARGET_VIOLATION", [v["code"] for v in raw["violation_details"]])
                self.assertTrue(any(v["code"] == "TARGET_BINDING_MISMATCH" for v in raw["violation_details"]))

    def test_clean_reset_dialog_shift_and_same_coord_other_widget_fail_closed(self):
        cases = [
            ("clean_reset_perturb_dialog_shifted_click_hits_description.xml", "org.wikipedia.alpha:id/secondary_text_input", "CLICK_HIT_DESCRIPTION_INPUT"),
            ("clean_reset_perturb_same_coord_hits_other_widget.xml", "org.wikipedia.alpha:id/unrelated_overlay_button", None),
        ]
        for fixture, expected_hit, expected_code in cases:
            with self.subTest(fixture=fixture):
                raw = _eval_fixture(fixture)
                self.assertEqual(raw["oracle_status"], "PRECONDITION_MISSING")
                self.assertIsNone(raw["target_reproduced"])
                binding = raw["target_binding"]
                self.assertEqual(binding["status"], "ACTION_TARGET_MISMATCH")
                evidence = binding["action_target_mismatch_evidence"]
                self.assertEqual(evidence["observed_hit_object"]["resource_id"], expected_hit)
                self.assertFalse(evidence["expected_target_contains_point"])
                if expected_code:
                    self.assertIn(expected_code, binding["codes"])
                self.assertIn("ACTION_TARGET_MISMATCH", binding["codes"])
                self.assertNotIn("TARGET_VIOLATION", [v["code"] for v in raw["violation_details"]])

    def test_clean_reset_evidence_escape_and_bad_hash_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            raw, result, run_dir = build_clean_case(Path(tmp) / "clean-evidence", "clean_reset_positive_truncated_prefix.xml")
            self.assertTrue(oracle_result.validate_invariants(result, run_dir=run_dir)["valid"])

            def bad(mutator):
                value = copy.deepcopy(result)
                mutator(value)
                with self.assertRaises(oracle_result.OracleResultInvariantError):
                    oracle_result.validate_invariants(value, run_dir=run_dir)

            bad(lambda r: r["evidence"].__setitem__("manifest", "../escape.json"))
            bad(lambda r: r["evidence"].__setitem__("events", "/abs/events.jsonl"))
            bad(lambda r: r["evidence"]["files"][0].__setitem__("sha256", "0" * 64))
            bad(lambda r: r["evidence"]["files"][0].__setitem__("path", "../outside.xml"))
            bad(lambda r: r["violation_details"][0].__setitem__("evidence_path", "../outside.xml"))
            for unsafe in ("../x.xml", "/abs/x.xml", "a\\b.xml", "C:/x.xml", "a\r\nb.xml", "a/../b.xml"):
                with self.assertRaises(oracle.OracleInputError):
                    oracle.validate_relative_evidence_path(unsafe)


class CleanResetRealRunArtifactTests(unittest.TestCase):
    @unittest.skipUnless(_positive_real_run() is not None, "successful LT-WO-12B real positive run artifacts not generated yet")
    def test_lt12b_real_positive_run_oracle_matches_recorded_result(self):
        run_dir = _positive_real_run()
        self.assertIsNotNone(run_dir)
        result = json.loads((run_dir / "replay-result-1.json").read_text(encoding="utf-8"))
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        raw_recorded = json.loads((run_dir / "oracle_result.json").read_text(encoding="utf-8"))
        schema_report = json.loads((run_dir / "replay-result-1.schema_validation.json").read_text(encoding="utf-8"))
        request = json.loads((run_dir / "request.json").read_text(encoding="utf-8"))
        self.assertEqual(schema_report["result"], "PASS")
        self.assertTrue(schema_report["schema_valid"])
        self.assertTrue(schema_report["evidence_paths_valid"])
        self.assertEqual(result["execution_status"], "COMPLETED")
        self.assertEqual(result["oracle_status"], "TARGET_VIOLATION")
        self.assertIs(result["target_reproduced"], True)
        self.assertEqual(result["unresolved_events"], [])
        self.assertEqual(len(result["violation_details"]), 1)
        v = result["violation_details"][0]
        self.assertEqual(v["observed"], "f}&(")
        self.assertEqual(v["expected"], "f}&(<%xW")
        self.assertEqual(v["step"], 38)
        self.assertEqual(v["event_id"], "wiki_rename102_v2-line-000038")
        self.assertEqual(v["pbt_id"], "pbt-03")
        self.assertEqual(v["code"], "TITLE_TRUNCATED_PREFIX")
        self.assertTrue(v["context"])
        self.assertEqual(v["evidence_path"], "xml/replay_after.xml")
        self.assertTrue((run_dir / v["evidence_path"]).is_file())
        self.assertEqual(oracle_result.validate_invariants(result, run_dir=run_dir)["display_conclusion"], "TARGET_VIOLATION")
        # Recompute the independent Oracle from the actual post-replay XML with the clean-reset contract.
        contract = crb.load_clean_reset_contract(run_dir / "oracle" / "input_contract_clean_reset.json")
        raw = oracle.evaluate_wiki_rename(
            run_dir / v["evidence_path"],
            contract,
            v["evidence_path"],
            run_dir=run_dir,
            screenshot_path="screenshots/replay_after.png",
        )
        self.assertEqual(raw["oracle_status"], "TARGET_VIOLATION")
        self.assertEqual(raw["violation_details"][0]["observed"], "f}&(")
        self.assertEqual(raw["violation_details"][0]["expected"], "f}&(<%xW")
        self.assertEqual(raw["violation_details"][0]["step"], 38)
        self.assertEqual(raw["evidence"]["xml"]["sha256"], _sha256(run_dir / v["evidence_path"]))
        self.assertEqual(raw["evidence"]["screenshot"]["sha256"], _sha256(run_dir / "screenshots" / "replay_after.png"))
        self.assertTrue(raw["target_binding"]["binding_ok"])
        self.assertEqual(raw["target_binding"]["status"], "TARGET_ROW_BOUND_TRUNCATED_PREFIX")
        self.assertEqual(raw["target_binding"]["target_row_index"], 1)
        self.assertEqual(raw["target_binding"]["observed_titles"], ["alpha", "f}&(", "gamma"])
        self.assertFalse(raw["target_binding"]["old_name_present"])
        self.assertTrue(raw["target_binding"]["context_rows_ok"])
        self.assertEqual(raw["target_binding"]["target_row"]["container_bounds"], [42, 1255, 804, 1312])
        # Actual replay_after state: dialog closed, target row1 truncated prefix, old beta gone, context alpha/gamma.
        after_state = json.loads((run_dir / "replay_after_state.json").read_text(encoding="utf-8"))
        self.assertEqual(after_state["top_activity"], "org.wikipedia.alpha/org.wikipedia.main.MainActivity")
        self.assertEqual(after_state["ui_xml"], "xml/replay_after.xml")
        self.assertIn("f}&", " ".join(after_state["list_titles"]))
        self.assertIn("alpha", after_state["list_titles"])
        self.assertIn("gamma", after_state["list_titles"])
        binding_report = json.loads((run_dir / "clean_reset_binding_validation.json").read_text(encoding="utf-8"))
        self.assertTrue(binding_report["valid"])
        self.assertEqual(binding_report["observed_titles"], ["alpha", "beta", "gamma"])
        self.assertEqual(binding_report["target_row"]["title"], "beta")
        self.assertEqual(binding_report["target_row"]["title_bounds"], [42, 1255, 125, 1312])
        self.assertEqual(binding_report["target_row"]["container_bounds"], [42, 1255, 804, 1312])
        self.assertEqual(binding_report["long_press_point"], [112.0, 1283.5])
        # IME sanitation recorded, applied and restored.
        self.assertEqual(request["ime_plan"]["mode"], "gboard-show-ime")
        ime_env = manifest["ime_environment"]
        self.assertTrue(ime_env["recorded"])
        self.assertTrue(ime_env["applied"])
        self.assertTrue(ime_env["ready"])
        self.assertTrue(ime_env["restored"])
        self.assertEqual(ime_env["before"]["show_ime_with_hard_keyboard"], "0")
        self.assertEqual(ime_env["before"]["default_input_method"], "com.github.uiautomator/.AdbKeyboard")
        self.assertEqual(ime_env["after_apply"]["show_ime_with_hard_keyboard"], "1")
        self.assertEqual(ime_env["after_apply"]["default_input_method"], "com.google.android.inputmethod.latin/com.android.inputmethod.latin.LatinIME")
        self.assertEqual(ime_env["after_restore"]["show_ime_with_hard_keyboard"], "0")
        self.assertEqual(ime_env["after_restore"]["default_input_method"], "com.github.uiautomator/.AdbKeyboard")
        self.assertEqual(request["ime_environment_final"]["restored"], True)
        self.assertEqual(request["ime_restore"]["after_restore"]["default_input_method"], "com.github.uiautomator/.AdbKeyboard")
        # Cleanup and provenance.
        self.assertTrue(manifest["cleanup"]["clean"])
        self.assertFalse(manifest["cleanup"]["port_5554_in_use"])
        self.assertEqual(manifest["cleanup"]["adb_serials"], [])
        self.assertEqual(manifest["cleanup"]["emulator_qemu_processes_after"], [])
        self.assertTrue(manifest["ime_environment"]["restored"])
        self.assertEqual(manifest["mock_candidate"], True)
        self.assertEqual(manifest["candidate_trace_sha256"], "7feb842305af8ea7b82190a40e15236c1ea10d8f10151f60660cea39f4bd9188")
        self.assertEqual(manifest["clean_reset_contract"]["old_target_name"], "beta")
        self.assertEqual(manifest["clean_reset_contract"]["sha256"], "220f198062ae9eaf0eada2a77f11d2d541935725c82fb59d6fb44ff19a9e05f0")
        self.assertEqual(manifest["replayer_legacy_vc_sha256"], "c03da2cc69158913d18469a97d7cf9cf25b5800d682d1e4aa93b7603c4323be4")
        self.assertEqual(manifest["legacy_replayer_result"]["bug_reproduced"], True)
        self.assertTrue(manifest["legacy_replayer_result"]["legacy_only"])
        self.assertFalse(manifest["legacy_replayer_result"]["oracle_authority"])
        self.assertNotIn("bug_reproduced", result)
        old_raw = json.loads((run_dir / "raw" / "replayer_result_v81.json").read_text(encoding="utf-8"))
        self.assertIs(old_raw.get("bug_reproduced"), True)
        self.assertIn("TRUNCATED on Saved page", json.dumps(old_raw.get("violation_details"), ensure_ascii=False))
        self.assertEqual(raw_recorded["oracle_status"], "TARGET_VIOLATION")
        self.assertEqual(raw_recorded["violation_details"][0]["observed"], "f}&(")
        if HAS_JSONSCHEMA:
            _assert_schema(self, result)

    @unittest.skipUnless((REAL_RUN_V1 / "replay-result-1.json").is_file(), "LT-WO-12B attempt 1 artifacts not present")
    def test_lt12b_attempt1_failed_safely_before_replayer(self):
        run_dir = REAL_RUN_V1
        result = json.loads((run_dir / "replay-result-1.json").read_text(encoding="utf-8"))
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        gate = json.loads((run_dir / "pre_replay_gate.json").read_text(encoding="utf-8"))
        binding_report = json.loads((run_dir / "clean_reset_binding_validation.json").read_text(encoding="utf-8"))
        schema_report = json.loads((run_dir / "replay-result-1.schema_validation.json").read_text(encoding="utf-8"))
        self.assertEqual(schema_report["result"], "PASS")
        self.assertEqual(result["execution_status"], "PRECONDITION_MISSING")
        self.assertEqual(result["oracle_status"], "NOT_EVALUABLE")
        self.assertIsNone(result["target_reproduced"])
        self.assertEqual(result["violation_details"], [])
        self.assertNotIn("TARGET_VIOLATION", json.dumps(result, ensure_ascii=False))
        self.assertTrue(binding_report["valid"])
        self.assertEqual(binding_report["observed_titles"], ["alpha", "beta", "gamma"])
        self.assertEqual(binding_report["target_row"]["title"], "beta")
        self.assertFalse(gate["gate_passed"])
        self.assertIn("mShowImeWithHardKeyboard=2", " ".join(gate["ime_failures_after_reset"]))
        self.assertEqual(gate["ime_after_reset"]["show_ime_with_hard_keyboard"], "1")
        self.assertEqual(gate["ime_after_reset"]["default_input_method"], "com.google.android.inputmethod.latin/com.android.inputmethod.latin.LatinIME")
        self.assertTrue(manifest["ime_environment"]["recorded"])
        self.assertTrue(manifest["ime_environment"]["restored"])
        self.assertTrue(manifest["cleanup"]["clean"])
        self.assertEqual(manifest["legacy_replayer_result"].get("present"), False)
        self.assertIn("not executed", (run_dir / "replayer_stdout.log").read_text(encoding="utf-8"))
        self.assertFalse((run_dir / "raw" / "replayer_result_v81.json").exists())
        self.assertFalse((run_dir / "xml" / "replay_after.xml").exists())


if __name__ == "__main__":
    unittest.main()
