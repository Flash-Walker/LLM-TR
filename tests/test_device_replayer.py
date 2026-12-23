# -*- coding: utf-8 -*-
"""Offline tests for LT-WO-10 Replayer wrapper, outcome mapping and evidence.

No device/ADB/emulator action is performed here.  Tests run under both the
Python 3.9 device interpreter and the Anaconda interpreter (jsonschema tests
are skipped where jsonschema is unavailable).
"""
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

import device_replay  # noqa: E402
import replayer_adapter as ra  # noqa: E402
from device_common import APP_PACKAGE, TARGET_SERIAL  # noqa: E402
from device_reset import verify_reset_inputs  # noqa: E402

BASELINE_PATH = REPO_ROOT / "platform" / "device" / "profiles" / "wiki_rename102_v2_device_profile_v1.json"
SCHEMA_PATH = REPO_ROOT / "contracts" / "replay-result-1.schema.json"
UPLOADED_DIR = REPO_ROOT / "uploads" / "pkg_cfde57d5823e9a96" / "extracted"
M3_KEEP = REPO_ROOT / "runs" / "m3_upload_ui_v1" / "candidate_keep.json"


def candidate_events():
    """Synthetic six-event candidate (2 PBT boundaries + 4 Script actions)."""
    rows = [
        ("wiki_rename102_v2-line-000033", 33, "ScriptInfo", "script_info", "pbt_start", None, "pbt-03"),
        ("wiki_rename102_v2-line-000034", 34, "Script", "script", "action", "click", "pbt-03"),
        ("wiki_rename102_v2-line-000035", 35, "Script", "script", "action", "click", "pbt-03"),
        ("wiki_rename102_v2-line-000036", 36, "Script", "script", "action", "setText", "pbt-03"),
        ("wiki_rename102_v2-line-000037", 37, "Script", "script", "action", "click", "pbt-03"),
        ("wiki_rename102_v2-line-000038", 38, "ScriptInfo", "script_info", "pbt_fail", None, "pbt-03"),
    ]
    events = []
    for index, (event_id, line, etype, rtype, boundary, action, pbt_id) in enumerate(rows):
        events.append({
            "event_id": event_id,
            "candidate_index": index,
            "source_line_1based": line,
            "event_type": etype,
            "replayer_type": rtype,
            "boundary": boundary,
            "action": action,
            "pbt_id": pbt_id,
            "monkey_steps_count": 18,
            "raw_line_sha256": ("%064x" % (index + 1)),
            "raw_line_bytes": 100 + index,
            "record_evidence_refs": {"pre_xml": None, "post_xml": None, "screenshot": "screenshots/shot-%d.png" % index},
        })
    return events


def internal_completed(events=None):
    events = events or candidate_events()
    parsed = []
    exec_log = []
    for event in events:
        if event["replayer_type"] == "script_info":
            parsed.append({"type": "script_info", "step_count": 18, "prop_name": "test_rename_list", "state": "start"})
            exec_log.append({"type": "script_info", "method": "", "status": "SI", "step": 18})
        else:
            parsed.append({"type": "script", "method": event["action"], "step_count": 18})
            exec_log.append({"type": "script", "method": event["action"], "status": "OK", "step": 18})
    return {
        "schema": "llm-tr-replayer-internal-1",
        "events": parsed,
        "exec_log": exec_log,
        "skipped": [],
        "c_unresolved": [],
        "exempted_events": [],
        "unknown_actions": [],
        "stuck": False,
        "stuck_detail": None,
        "violations": [],
        "failed_events": [],
        "parse_ok": True,
        "exception": None,
    }


def legacy_result(**overrides):
    base = {
        "bug_reproduced": False,
        "protocol": "STRONG",
        "total_events": 6,
        "ok": 4,
        "fail": 0,
        "scriptinfo_fail": 0,
        "original_fails": ["test_rename_list"],
        "reproduced_fails": [],
        "missing_fails": ["test_rename_list"],
        "extra_violations": [],
        "checked_fails": ["test_rename_list"],
        "stuck": False,
        "stuck_detail": "",
        "c_unresolved": [],
        "c_unresolved_count": 0,
        "verdict_kind": "",
        "exempted_events": [],
        "skipped": [],
        "skip_accounting": {},
        "unknown_action_count": 0,
        "unknown_actions": [],
        "violation_details": [],
    }
    base.update(overrides)
    return base


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def make_evidence_run(run_dir, version="8.1", outcome=None, candidate_events_list=None, old_result=None):
    """Create a minimal valid evidence tree and return (run_dir, evidence)."""
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "raw").mkdir(parents=True, exist_ok=True)
    (run_dir / "reset").mkdir(parents=True, exist_ok=True)
    (run_dir / "xml").mkdir(parents=True, exist_ok=True)
    (run_dir / "screenshots").mkdir(parents=True, exist_ok=True)
    def write(rel, text):
        target = run_dir / rel
        with target.open("w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
    write("manifest.json", json.dumps({"schema": "llm-tr-replay-evidence-manifest-1", "run_id": run_dir.name}, indent=2) + "\n")
    write("request.json", json.dumps({"schema": "llm-tr-replay-request-1"}, indent=2) + "\n")
    write("candidate.jsonl", '{"Type":"ScriptInfo"}\n')
    write("candidate_keep.json", '{"mock_run": true}\n')
    write("events.jsonl", "")
    write("oracle_result.json", json.dumps({"oracle_status": "NOT_EVALUABLE"}) + "\n")
    write("replayer_stdout.log", "replayer stdout\n")
    write("replayer_stderr.log", "")
    write("raw/replayer_result_v%s.json" % version.replace(".", ""), json.dumps(old_result or legacy_result(), ensure_ascii=False) + "\n")
    write("raw/replayer_internal.json", json.dumps({"schema": "llm-tr-replayer-internal-1"}) + "\n")
    write("reset/after.xml", "<hierarchy />\n")
    write("reset/before.xml", "<hierarchy />\n")
    write("xml/18-150152542-00021.xml", "<hierarchy />\n")
    write("xml/replay_after.xml", "<hierarchy />\n")
    write("screenshots/replay_after.png", "not-a-real-png")
    write("device_profile.json", json.dumps({"profile_hash": device_replay.BASELINE_PROFILE_HASH}) + "\n")
    write("device_profile_baseline.json", json.dumps({"profile_hash": device_replay.BASELINE_PROFILE_HASH}) + "\n")
    write("profile_comparison.json", json.dumps({"match": True}) + "\n")
    files = [
        ("events.jsonl", "events"),
        ("oracle_result.json", "oracle_placeholder"),
        ("raw/replayer_result_v%s.json" % version.replace(".", ""), "legacy_replayer_result"),
        ("replayer_stdout.log", "replay_log"),
        ("reset/after.xml", "reset_after_xml"),
        ("xml/replay_after.xml", "replay_after_xml"),
        ("screenshots/replay_after.png", "replay_after_screenshot"),
    ]
    evidence = ra.build_evidence_block(
        run_dir,
        manifest="manifest.json",
        events="events.jsonl",
        oracle_result="oracle_result.json",
        replay_log="replayer_stdout.log",
        candidate_trace="candidate.jsonl",
        request="request.json",
        device_profile="device_profile.json",
        reset_xml="reset/after.xml",
        xml_dir="xml",
        screenshots_dir="screenshots",
        files=files,
    )
    return run_dir, evidence


def versions_for(version="8.1"):
    return {
        "replayer_version": "Replayer_Mode1 v%s (synthetic)" % version,
        "oracle_version": ra.ORACLE_VERSION,
        "platform_version": ra.PLATFORM_VERSION,
        "adapter_version": ra.ADAPTER_VERSION,
        "oracle_policy": "independent-oracle-not-implemented; legacy bug_reproduced not promoted",
        "reset_policy": "synthetic-test",
        "agent_policy": "no-agent",
    }


def hashes_for(events=None, **overrides):
    base = {
        "candidate_trace_sha256": "1" * 64,
        "device_profile_hash": device_replay.BASELINE_PROFILE_HASH,
        "source_trace_sha256": device_replay.SOURCE_STEPS_SHA256,
        "normalized_trace_sha256": device_replay.NORMALIZED_TRACE_SHA256,
        "app_apk_sha256": "fa74af46178fd7b5b113580741413b5dd8e74bd79afed8548716a25bd60cd9e1",
        "reset_preset_sha256": "7c559f66c30906e9208637e2bb797be4088d15dbaed97082e378b456f6140367",
        "vc_sha256": "c03da2cc69158913d18469a97d7cf9cf25b5800d682d1e4aa93b7603c4323be4",
    }
    base.update(overrides)
    return base


class ReplayerPairAndArgsTests(unittest.TestCase):
    @unittest.skipUnless(ra.KNOWN_REPLAYERS["8.1"]["replayer_path"].is_file(), "v8.1 Replayer not present")
    def test_v81_pair_hashes_are_exact(self):
        info = ra.verify_replayer_pair(
            ra.KNOWN_REPLAYERS["8.1"]["replayer_path"],
            ra.KNOWN_REPLAYERS["8.1"]["vc_path"],
            version="8.1",
        )
        self.assertEqual(info["replayer_sha256"], "124b44082545d717081158f1871b9cf0001e33394913ca4a3ab92fbea40a375f")
        self.assertEqual(info["vc_sha256"], "c03da2cc69158913d18469a97d7cf9cf25b5800d682d1e4aa93b7603c4323be4")
        self.assertTrue(info["known_pair"])

    @unittest.skipUnless(ra.KNOWN_REPLAYERS["9.0"]["replayer_path"].is_file(), "v9.0 Replayer not present")
    def test_v90_pair_hashes_are_exact(self):
        info = ra.verify_replayer_pair(
            ra.KNOWN_REPLAYERS["9.0"]["replayer_path"],
            ra.KNOWN_REPLAYERS["9.0"]["vc_path"],
            version="9.0",
        )
        self.assertEqual(info["replayer_sha256"], "56dd66b23d51e6fc93d6e00d5287455228d47db6d516ce500bd6f94723a5e36b")
        self.assertEqual(info["vc_sha256"], "51530fc37a7f11ca48d8eb709bab9812bf8ebbde0b5587941ff6843e3a6d66f6")

    @unittest.skipUnless(
        ra.KNOWN_REPLAYERS["8.1"]["replayer_path"].is_file() and ra.KNOWN_REPLAYERS["9.0"]["vc_path"].is_file(),
        "Replayer/VC files not present",
    )
    def test_mixed_v81_replayer_with_v90_vc_is_rejected(self):
        with self.assertRaises(ra.ReplayerAdapterError) as ctx:
            ra.verify_replayer_pair(
                ra.KNOWN_REPLAYERS["8.1"]["replayer_path"],
                ra.KNOWN_REPLAYERS["9.0"]["vc_path"],
                version="8.1",
            )
        self.assertIn("mixing", str(ctx.exception).lower())

    @unittest.skipUnless(UPLOADED_DIR.is_dir(), "uploaded platform package not present")
    def test_platform_package_vc_matches_v81_vc(self):
        platform_vc = UPLOADED_DIR / "vc" / "violation_checks.py"
        self.assertTrue(platform_vc.is_file())
        self.assertEqual(ra.sha256_file(platform_vc), "c03da2cc69158913d18469a97d7cf9cf25b5800d682d1e4aa93b7603c4323be4")

    def test_build_kwargs_explicit_for_v81(self):
        kwargs = ra.build_replayer_kwargs(
            replayer_version="8.1",
            log_path=Path("runs/x/candidate.jsonl"),
            result_path=Path("runs/x/raw/old.json"),
            device_serial=TARGET_SERIAL,
            vc_path=Path("vc/violation_checks.py"),
            xml_dir=Path("xml"),
            package_name=APP_PACKAGE,
            allow_empty_vc=False,
        )
        self.assertEqual(kwargs["log_path"], str(Path("runs/x/candidate.jsonl")))
        self.assertEqual(kwargs["result_path"], str(Path("runs/x/raw/old.json")))
        self.assertEqual(kwargs["device_serial"], TARGET_SERIAL)
        self.assertEqual(kwargs["vc_path"], str(Path("vc/violation_checks.py")))
        self.assertIs(kwargs["allow_empty_vc"], False)
        self.assertEqual(kwargs["xml_dir"], str(Path("xml")))
        self.assertEqual(kwargs["package_name"], APP_PACKAGE)
        self.assertEqual(kwargs["exempt_pairs"], [])
        self.assertEqual(kwargs["pos_click_steps"], [])
        self.assertIsNone(kwargs["baseline_skip_steps"])
        self.assertNotIn("strict_identity", kwargs)

    def test_build_kwargs_v90_adds_strict_identity(self):
        kwargs = ra.build_replayer_kwargs(
            replayer_version="9.0",
            log_path=Path("candidate.jsonl"),
            result_path=Path("old.json"),
            device_serial=TARGET_SERIAL,
            vc_path=Path("vc.py"),
            xml_dir=Path("xml"),
            package_name=APP_PACKAGE,
            strict_identity=True,
        )
        self.assertIs(kwargs["strict_identity"], True)

    def test_build_kwargs_rejects_allow_empty_vc_and_wrong_serial(self):
        common = dict(
            replayer_version="8.1",
            log_path=Path("c.jsonl"),
            result_path=Path("r.json"),
            vc_path=Path("vc.py"),
            xml_dir=Path("xml"),
            package_name=APP_PACKAGE,
        )
        with self.assertRaises(ra.ReplayerAdapterError):
            ra.build_replayer_kwargs(device_serial=TARGET_SERIAL, allow_empty_vc=True, **common)
        with self.assertRaises(ra.ReplayerAdapterError):
            ra.build_replayer_kwargs(device_serial="emulator-5556", **common)


class LegacyResultTests(unittest.TestCase):
    def test_parse_keeps_raw_and_summary_marks_it_legacy(self):
        raw = legacy_result(bug_reproduced=True, stuck=False, ok=4)
        parsed = ra.parse_old_result(raw)
        self.assertEqual(parsed, raw)
        summary = ra.legacy_result_summary(parsed)
        self.assertTrue(summary["bug_reproduced"])
        self.assertIn("NOT copied", summary["note"])

    def test_parse_from_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "old.json"
            path.write_text(json.dumps(legacy_result()), encoding="utf-8")
            self.assertTrue(ra.parse_old_result(path)["protocol"])

    def test_missing_or_bad_fields_rejected(self):
        bad = legacy_result()
        bad.pop("stuck")
        with self.assertRaises(ra.ReplayerAdapterError):
            ra.parse_old_result(bad)
        bad = legacy_result()
        bad["bug_reproduced"] = "yes"
        with self.assertRaises(ra.ReplayerAdapterError):
            ra.parse_old_result(bad)
        bad = legacy_result()
        bad["skipped"] = {}
        with self.assertRaises(ra.ReplayerAdapterError):
            ra.parse_old_result(bad)


class StatusMappingTests(unittest.TestCase):
    def test_completed_mapping(self):
        events = candidate_events()
        internal = internal_completed(events)
        old = legacy_result(bug_reproduced=True)
        outcome = ra.evaluate_replayer_outcome(events, internal, old)
        self.assertEqual(outcome["execution_status"], "COMPLETED")
        self.assertEqual(outcome["unresolved_events"], [])
        self.assertEqual(outcome["input_event_count"], 6)
        self.assertEqual(outcome["input_action_count"], 4)
        self.assertEqual(outcome["actual_action_count"], 4)
        self.assertEqual([e["status"] for e in outcome["events"]], ["SKIPPED", "EXECUTED", "EXECUTED", "EXECUTED", "EXECUTED", "SKIPPED"])
        # Boundary ScriptInfo events are explicit PBT_BOUNDARY_ONLY skips.
        skip_ids = {item["event_id"]: item["reason"] for item in outcome["skipped_events"]}
        self.assertEqual(skip_ids, {
            "wiki_rename102_v2-line-000033": "PBT_BOUNDARY_ONLY",
            "wiki_rename102_v2-line-000038": "PBT_BOUNDARY_ONLY",
        })
        self.assertEqual(outcome["events"][0]["confirmation"], "confirmed")

    def test_stuck_maps_to_execution_unresolved_without_silent_events(self):
        events = candidate_events()
        internal = internal_completed(events)
        internal["exec_log"] = internal["exec_log"][:2]
        internal["exec_log"][1]["status"] = "FAIL"
        internal["stuck"] = True
        old = legacy_result(
            stuck=True,
            stuck_detail="Event 1 (step=18), method=click -> STUCK",
            fail=1,
            ok=0,
            total_events=2,
            bug_reproduced=True,
        )
        outcome = ra.evaluate_replayer_outcome(events, internal, old)
        self.assertEqual(outcome["execution_status"], "EXECUTION_UNRESOLVED")
        statuses = [e["status"] for e in outcome["events"]]
        self.assertEqual(statuses, ["SKIPPED", "UNRESOLVED", "NOT_EXECUTED", "NOT_EXECUTED", "NOT_EXECUTED", "SKIPPED"])
        self.assertEqual(len(outcome["unresolved_events"]), 1)
        self.assertEqual(outcome["unresolved_events"][0]["event_id"], "wiki_rename102_v2-line-000034")
        self.assertEqual(outcome["unresolved_events"][0]["reason"]["code"], "STUCK")
        # Actions after the stopped event are explicitly reported as skipped,
        # with after_event_id pointing at the stopped action.
        stopped_actions = [e for e in outcome["events"] if e["status"] == "NOT_EXECUTED"]
        self.assertEqual(len(stopped_actions), 3)
        for event in stopped_actions:
            self.assertEqual(event["after_event_id"], "wiki_rename102_v2-line-000034")
            self.assertEqual(event["confirmation"], "inferred_from_stop")
        skipped_reasons = {item["event_id"]: item["reason"] for item in outcome["skipped_events"]}
        self.assertEqual(skipped_reasons["wiki_rename102_v2-line-000035"], "STOPPED_AFTER_EXECUTION_UNRESOLVED")
        self.assertEqual(skipped_reasons["wiki_rename102_v2-line-000036"], "STOPPED_AFTER_EXECUTION_UNRESOLVED")
        self.assertEqual(skipped_reasons["wiki_rename102_v2-line-000037"], "STOPPED_AFTER_EXECUTION_UNRESOLVED")
        self.assertEqual(skipped_reasons["wiki_rename102_v2-line-000033"], "PBT_BOUNDARY_ONLY")
        self.assertEqual(skipped_reasons["wiki_rename102_v2-line-000038"], "PBT_BOUNDARY_ONLY")

    def test_c_class_unresolved_maps_to_execution_unresolved(self):
        events = candidate_events()
        internal = internal_completed(events)
        internal["exec_log"] = internal["exec_log"][:2]
        internal["exec_log"][1]["status"] = "FAIL"
        old = legacy_result(
            c_unresolved=[{"event_idx": 1, "step": 18, "method": "click", "reason": "candidate present but unbindable", "account": "replayer"}],
            c_unresolved_count=1,
            fail=1,
            ok=0,
            total_events=2,
        )
        outcome = ra.evaluate_replayer_outcome(events, internal, old)
        self.assertEqual(outcome["execution_status"], "EXECUTION_UNRESOLVED")
        unresolved = outcome["unresolved_events"]
        self.assertEqual(len(unresolved), 1)
        self.assertEqual(unresolved[0]["event_id"], "wiki_rename102_v2-line-000034")
        self.assertEqual(unresolved[0]["reason"]["code"], "C_CLASS_UNRESOLVED")

    def test_audited_action_skip_is_not_swallowed(self):
        events = candidate_events()
        internal = internal_completed(events)
        internal["exec_log"][2]["status"] = "SKIP"
        internal["skipped"] = [{"idx": 2, "step": 18, "reason": "widget-absent", "account": "replayer"}]
        old = legacy_result(
            skipped=[{"idx": 2, "step": 18, "reason": "widget-absent", "account": "replayer"}],
            fail=0,
            ok=3,
            total_events=6,
        )
        outcome = ra.evaluate_replayer_outcome(events, internal, old)
        self.assertEqual(outcome["execution_status"], "EXECUTION_UNRESOLVED")
        skipped = {item["event_id"]: item["reason"] for item in outcome["skipped_events"]}
        self.assertEqual(skipped["wiki_rename102_v2-line-000035"], "widget-absent")
        self.assertNotIn("wiki_rename102_v2-line-000035", {item["event_id"] for item in outcome["unresolved_events"]})
        self.assertEqual(outcome["events"][2]["status"], "SKIPPED")
        self.assertEqual(outcome["events"][2]["skip_reason"], "widget-absent")

    def test_unknown_action_count_prevents_completed(self):
        events = candidate_events()
        internal = internal_completed(events)
        old = legacy_result(unknown_action_count=1, unknown_actions=[{"kind": "script", "name": "unknown"}])
        outcome = ra.evaluate_replayer_outcome(events, internal, old)
        self.assertEqual(outcome["execution_status"], "EXECUTION_UNRESOLVED")

    def test_invalid_trace_when_parsed_event_count_differs(self):
        events = candidate_events()
        internal = internal_completed(events)
        internal["events"] = internal["events"][:5]
        outcome = ra.evaluate_replayer_outcome(events, internal, legacy_result())
        self.assertEqual(outcome["execution_status"], "INVALID_TRACE")
        self.assertTrue(any(error["code"] == "INVALID_TRACE" for error in outcome["errors"]))

    def test_runner_exception_is_infra_error(self):
        events = candidate_events()
        internal = internal_completed(events)
        internal["exception"] = "RuntimeError: boom"
        outcome = ra.evaluate_replayer_outcome(events, internal, None)
        self.assertEqual(outcome["execution_status"], "INFRA_ERROR")
        self.assertTrue(any(error["code"] == "INFRA_ERROR" for error in outcome["errors"]))

    def test_old_bug_reproduced_is_not_promoted_to_oracle(self):
        events = candidate_events()
        outcome = ra.evaluate_replayer_outcome(events, internal_completed(events), legacy_result(bug_reproduced=True))
        self.assertEqual(outcome["execution_status"], "COMPLETED")
        with tempfile.TemporaryDirectory() as tmp:
            run_dir, evidence = make_evidence_run(tmp, outcome=outcome, old_result=legacy_result(bug_reproduced=True))
            result = ra.build_replay_result_1(
                run_id=Path(tmp).name,
                execution_status=outcome["execution_status"],
                evidence=evidence,
                versions=versions_for(),
                hashes=hashes_for(),
                unresolved_events=outcome["unresolved_events"],
                skipped_events=outcome["skipped_events"],
                errors=outcome["errors"],
                input_event_count=outcome["input_event_count"],
                input_action_count=outcome["input_action_count"],
                actual_action_count=outcome["actual_action_count"],
            )
            self.assertEqual(result["oracle_status"], "NOT_EVALUABLE")
            self.assertIsNone(result["target_reproduced"])
            self.assertEqual(result["violation_details"], [])
            self.assertNotIn("bug_reproduced", result)
            ra.validate_evidence_paths(result, run_dir)


class EvidenceAndResultTests(unittest.TestCase):
    def test_builder_fixes_oracle_fields_and_rejects_completed_with_unresolved(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir, evidence = make_evidence_run(tmp)
            result = ra.build_replay_result_1(
                run_id="synthetic-run",
                execution_status="COMPLETED",
                evidence=evidence,
                versions=versions_for(),
                hashes=hashes_for(),
                skipped_events=[{"event_id": "e0", "reason": "PBT_BOUNDARY_ONLY"}],
            )
            self.assertEqual(result["schema_version"], "replay-result-1")
            self.assertEqual(result["oracle_status"], "NOT_EVALUABLE")
            self.assertIsNone(result["target_reproduced"])
            self.assertEqual(result["violation_details"], [])
            self.assertEqual(result["extra_violations"], [])
            with self.assertRaises(ra.ReplayerAdapterError):
                ra.build_replay_result_1(
                    run_id="synthetic-run",
                    execution_status="COMPLETED",
                    evidence=evidence,
                    versions=versions_for(),
                    hashes=hashes_for(),
                    unresolved_events=[{"event_id": "e1", "reason": {"code": "STUCK"}}],
                )

    def test_evidence_path_validation_rejects_escape_missing_and_hash_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir, evidence = make_evidence_run(tmp)
            result = ra.build_replay_result_1(
                run_id="synthetic-run",
                execution_status="COMPLETED",
                evidence=evidence,
                versions=versions_for(),
                hashes=hashes_for(),
            )
            self.assertTrue(ra.validate_evidence_paths(result, run_dir)["valid"])
            for bad in ("../outside", "/etc/passwd", "a\\b", "a/../b", "C:/x", "a\rb"):
                bad_result = copy.deepcopy(result)
                bad_result["evidence"]["manifest"] = bad
                with self.assertRaises(ra.ReplayerAdapterError):
                    ra.validate_evidence_paths(bad_result, run_dir)
            missing = copy.deepcopy(result)
            missing["evidence"]["events"] = "missing.jsonl"
            with self.assertRaises(ra.ReplayerAdapterError):
                ra.validate_evidence_paths(missing, run_dir)
            tampered = copy.deepcopy(result)
            tampered["evidence"]["files"][0]["sha256"] = "0" * 64
            with self.assertRaises(ra.ReplayerAdapterError):
                ra.validate_evidence_paths(tampered, run_dir)
            outside = copy.deepcopy(result)
            outside["evidence"]["files"][0]["path"] = "../outside.txt"
            with self.assertRaises(ra.ReplayerAdapterError):
                ra.validate_evidence_paths(outside, run_dir)

    def test_failure_outcome_and_device_mismatch_result(self):
        events = candidate_events()
        outcome = device_replay.build_failure_outcome(
            events,
            "DEVICE_MISMATCH",
            "DEVICE_MISMATCH",
            [{"code": "DEVICE_MISMATCH", "message": "profile differs", "diff_fields": ["timezone"]}],
        )
        self.assertEqual(outcome["execution_status"], "DEVICE_MISMATCH")
        self.assertEqual(outcome["actual_action_count"], 0)
        self.assertTrue(all(e["status"] == "SKIPPED" for e in outcome["events"]))
        self.assertEqual(len(outcome["skipped_events"]), 6)
        self.assertEqual(outcome["unresolved_events"], [])
        with tempfile.TemporaryDirectory() as tmp:
            run_dir, evidence = make_evidence_run(tmp)
            result = ra.build_replay_result_1(
                run_id=Path(tmp).name,
                execution_status="DEVICE_MISMATCH",
                evidence=evidence,
                versions=versions_for(),
                hashes=hashes_for(),
                skipped_events=outcome["skipped_events"],
                errors=outcome["errors"],
                input_event_count=outcome["input_event_count"],
                input_action_count=outcome["input_action_count"],
                actual_action_count=0,
            )
            self.assertEqual(result["execution_status"], "DEVICE_MISMATCH")
            self.assertEqual(result["oracle_status"], "NOT_EVALUABLE")
            self.assertIsNone(result["target_reproduced"])
            self.assertEqual(result["violation_details"], [])
            self.assertEqual(result["unresolved_events"], [])
            ra.validate_evidence_paths(result, run_dir)

    @unittest.skipUnless(importlib.util.find_spec("jsonschema") is not None, "jsonschema not installed")
    def test_replay_result_validates_against_frozen_schema(self):
        import jsonschema

        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as tmp:
            run_dir, evidence = make_evidence_run(tmp)
            result = ra.build_replay_result_1(
                run_id="schema-check",
                execution_status="COMPLETED",
                evidence=evidence,
                versions=versions_for(),
                hashes=hashes_for(),
                skipped_events=[{"event_id": "e0", "reason": "PBT_BOUNDARY_ONLY"}],
            )
            jsonschema.Draft202012Validator(schema).validate(result)


class ProfileGateTests(unittest.TestCase):
    @unittest.skipUnless(BASELINE_PATH.is_file(), "frozen baseline profile not present")
    def test_volatile_fields_do_not_fail_gate_and_real_mismatch_stops_before_reset_or_replay(self):
        baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
        live = copy.deepcopy(baseline)
        live["captured_at"] = "2026-12-17T14:00:00+08:00"
        live["notes"] = "live capture for unit test"
        live["profile_hash"] = "0" * 64
        gate = device_replay.evaluate_profile_gate(baseline, live)
        self.assertTrue(gate["match"], gate["comparison"].get("diff_fields"))
        self.assertEqual(gate["action"], "CONTINUE")
        self.assertEqual(gate["stable_fields_hash_live"], device_replay.BASELINE_PROFILE_HASH)

        calls = []
        matched = device_replay.run_stages_after_profile_gate(
            gate,
            reset_once=lambda: calls.append("reset"),
            replay_once=lambda: calls.append("replay"),
        )
        self.assertEqual(calls, ["reset", "replay"])
        self.assertTrue(matched["reset_executed"])

        bad_live = copy.deepcopy(baseline)
        bad_live["timezone"] = "UTC"
        bad_live["captured_at"] = "2026-12-17T14:00:00+08:00"
        bad_live["profile_hash"] = "0" * 64
        bad_gate = device_replay.evaluate_profile_gate(baseline, bad_live)
        self.assertFalse(bad_gate["match"])
        self.assertEqual(bad_gate["action"], "DEVICE_MISMATCH_STOP")
        self.assertIn("timezone", bad_gate["comparison"]["diff_fields"])
        calls = []
        stopped = device_replay.run_stages_after_profile_gate(
            bad_gate,
            reset_once=lambda: calls.append("reset"),
            replay_once=lambda: calls.append("replay"),
        )
        self.assertEqual(calls, [])
        self.assertFalse(stopped["reset_executed"])
        self.assertFalse(stopped["replay_executed"])
        self.assertEqual(stopped["stopped_at"], "profile_gate")
        self.assertEqual(stopped["execution_status"], "DEVICE_MISMATCH")


class CandidateAndResetInputTests(unittest.TestCase):
    @unittest.skipUnless(
        (UPLOADED_DIR / "steps.log").is_file() and M3_KEEP.is_file(),
        "uploaded package / M3 candidate keep not present",
    )
    def test_candidate_trace_is_raw_lines_33_to_38_and_mock_marked(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "candidate.jsonl"
            info = device_replay.build_candidate_trace(
                uploaded_package_dir=UPLOADED_DIR,
                candidate_keep_path=M3_KEEP,
                out_path=out,
            )
            self.assertTrue(info["mock_candidate"])
            self.assertEqual(info["source_lines"], [33, 34, 35, 36, 37, 38])
            self.assertEqual(info["line_count"], 6)
            self.assertEqual(info["sha256"], device_replay.CANDIDATE_TRACE_SHA256)
            self.assertEqual(info["bytes"], device_replay.CANDIDATE_TRACE_BYTES)
            self.assertEqual(len(info["candidate_keep"]), 6)
            raw_steps = (UPLOADED_DIR / "steps.log").read_bytes().splitlines(keepends=True)
            expected = b"".join(raw_steps[line - 1] for line in (33, 34, 35, 36, 37, 38))
            self.assertEqual(out.read_bytes(), expected)
            self.assertEqual(out.read_bytes(), b"".join(raw_steps[line - 1] for line in info["source_lines"]))
            self.assertEqual([e["boundary"] for e in info["events"]], ["pbt_start", "action", "action", "action", "action", "pbt_fail"])
            self.assertEqual([e["action"] for e in info["events"]], [None, "click", "click", "setText", "click", None])

    @unittest.skipUnless(
        (UPLOADED_DIR / "restart" / "RestartWiki_rename.py").is_file()
        and (UPLOADED_DIR / "restart" / "preset_3lists.db").is_file(),
        "uploaded package reset inputs not present",
    )
    def test_package_reset_inputs_match_frozen_hashes(self):
        evidence = verify_reset_inputs(
            script_path=UPLOADED_DIR / "restart" / "RestartWiki_rename.py",
            preset_path=UPLOADED_DIR / "restart" / "preset_3lists.db",
        )
        self.assertEqual(evidence["preset_sha256"], "7c559f66c30906e9208637e2bb797be4088d15dbaed97082e378b456f6140367")
        self.assertEqual(evidence["script_sha256"], "0c472b325e1e4294410c7e8ac4a08d21fec399ca17ebb93c81c80d47568743eb")


if __name__ == "__main__":
    unittest.main()

