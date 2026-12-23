# -*- coding: utf-8 -*-
"""LT-WO-12C offline tests: generic candidate prep, IME, clean-reset gate, Oracle selection."""
from __future__ import annotations

import copy
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
DEVICE_DIR = REPO_ROOT / "platform" / "device"
if str(DEVICE_DIR) not in sys.path:
    sys.path.insert(0, str(DEVICE_DIR))

import candidate_preparation  # noqa: E402
import clean_reset_binding  # noqa: E402
import device_replay  # noqa: E402
import ime_environment  # noqa: E402
import independent_oracle  # noqa: E402
import oracle_result  # noqa: E402
import replay_gates  # noqa: E402
import replayer_adapter  # noqa: E402

UPLOADED = REPO_ROOT / "uploads" / "pkg_cfde57d5823e9a96" / "extracted"
M3_KEEP = REPO_ROOT / "runs" / "m3_upload_ui_v1" / "candidate_keep.json"
CLEAN_CONTRACT_PATH = DEVICE_DIR / "oracle_inputs" / "wiki_rename102_v2_clean_reset.json"
RESET_REFERENCE = REPO_ROOT / "runs" / "lt10_replay_v81_v1" / "reset" / "after.xml"
LT10_DIR = REPO_ROOT / "runs" / "lt10_replay_v81_v1"
LT12B_V2 = REPO_ROOT / "runs" / "lt12b_replay_v81_positive_v2"
LT13_NEGATIVE_DIR = REPO_ROOT / "runs" / "lt13_device_replay_v81_negative_v1"
LT13_NEGATIVE_XML = LT13_NEGATIVE_DIR / "xml" / "replay_after.xml"
FIXTURE_DIR = DEVICE_DIR / "oracle_fixtures" / "clean_reset"
EVENT_IDS = ["wiki_rename102_v2-line-%06d" % n for n in (33, 34, 35, 36, 37, 38)]
AVAILABLE = UPLOADED.is_dir() and (UPLOADED / "steps.log").is_file() and M3_KEEP.is_file()


def _keep_doc(keep):
    return {
        "schema": "llm-tr-candidate-keep-1",
        "mock_run": True,
        "adapter": {"kind": "mock", "mock": True},
        "keep": list(keep),
    }


def _write_keep(path, keep):
    path.write_text(json.dumps(_keep_doc(keep), ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _actual_event_records():
    """Event metadata matching the M3 candidate (used for synthetic Replayer outcomes)."""
    specs = [
        (33, "ScriptInfo", "script_info", "pbt_start", None),
        (34, "Script", "script", "action", "click"),
        (35, "Script", "script", "action", "click"),
        (36, "Script", "script", "action", "setText"),
        (37, "Script", "script", "action", "click"),
        (38, "ScriptInfo", "script_info", "pbt_fail", None),
    ]
    events = []
    for index, (line, event_type, replayer_type, boundary, action) in enumerate(specs):
        is_action = boundary == "action"
        events.append({
            "schema_version": "llm-tr-replay-event-ledger-1",
            "event_id": "wiki_rename102_v2-line-%06d" % line,
            "candidate_index": index,
            "source_line_1based": line,
            "event_type": event_type,
            "replayer_type": replayer_type,
            "boundary": boundary,
            "action": action,
            "pbt_id": "pbt-03" if line in (33, 34, 35, 36, 37, 38) else None,
            "monkey_steps_count": 18,
            "raw_line_sha256": "0" * 64,
            "record_evidence_refs": {},
            "status": "EXECUTED" if is_action else "SKIPPED",
            "replayer_exec_status": "OK" if is_action else None,
            "reached": is_action,
            "confirmation": "confirmed" if is_action else "confirmed_boundary",
            "confirmed_from": ["test"],
            "skip_reason": None if is_action else "PBT_BOUNDARY_ONLY",
            "unresolved_reason": None,
            "after_event_id": None,
            "actual_action": {"event_id": "wiki_rename102_v2-line-%06d" % line, "action": action} if is_action else None,
            "locator": None,
            "live_evidence": None,
            "notes": [],
        })
    return events


def _completed_outcome(events=None):
    events = list(events if events is not None else _actual_event_records())
    actions = [e for e in events if e.get("boundary") == "action"]
    skipped = [{"event_id": e["event_id"], "reason": "PBT_BOUNDARY_ONLY", "after_event_id": None} for e in events if e.get("boundary") != "action"]
    return {
        "execution_status": "COMPLETED",
        "events": events,
        "skipped_events": skipped,
        "unresolved_events": [],
        "errors": [],
        "input_event_count": len(events),
        "input_action_count": len(actions),
        "actual_action_count": len(actions),
    }


def _copy_replay_after(dest_run_dir: Path, src_xml: Path) -> Path:
    (dest_run_dir / "xml").mkdir(parents=True, exist_ok=True)
    (dest_run_dir / "screenshots").mkdir(parents=True, exist_ok=True)
    dst = dest_run_dir / "xml" / "replay_after.xml"
    shutil.copy2(src_xml, dst)
    return dst


def _copy_lt10_replay_after(dest_run_dir: Path) -> Path:
    return _copy_replay_after(dest_run_dir, LT10_DIR / "xml" / "replay_after.xml")


class GenericCandidatePreparationTests(unittest.TestCase):
    @unittest.skipUnless(AVAILABLE, "uploaded package / M3 candidate keep not present")
    def test_positive_6_event_candidate_dynamic(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "candidate.jsonl"
            info = device_replay.build_candidate_trace(uploaded_package_dir=UPLOADED, candidate_keep_path=M3_KEEP, out_path=out)
            self.assertEqual(info["line_count"], 6)
            self.assertEqual(info["action_count"], 4)
            self.assertEqual(info["source_lines"], [33, 34, 35, 36, 37, 38])
            self.assertTrue(info["mock_candidate"])
            self.assertEqual(info["sha256"], device_replay.CANDIDATE_TRACE_SHA256)
            self.assertEqual(info["bytes"], device_replay.CANDIDATE_TRACE_BYTES)
            self.assertEqual(len(info["candidate_keep"]), 6)
            raw_steps = (UPLOADED / "steps.log").read_bytes().splitlines(keepends=True)
            expected = b"".join(raw_steps[line - 1] for line in (33, 34, 35, 36, 37, 38))
            self.assertEqual(out.read_bytes(), expected)
            self.assertEqual([e["boundary"] for e in info["events"]], ["pbt_start", "action", "action", "action", "action", "pbt_fail"])
            self.assertEqual([e["action"] for e in info["events"]], [None, "click", "click", "setText", "click", None])

    @unittest.skipUnless(AVAILABLE, "uploaded package / M3 candidate keep not present")
    def test_negative_5_event_candidate_without_ok_click_is_accepted(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            keep = _write_keep(tmp / "keep5.json", [event for event in EVENT_IDS if not event.endswith("000037")])
            out = tmp / "candidate5.jsonl"
            info = device_replay.build_candidate_trace(uploaded_package_dir=UPLOADED, candidate_keep_path=keep, out_path=out)
            self.assertEqual(info["line_count"], 5)
            self.assertEqual(info["action_count"], 3)
            self.assertEqual(info["source_lines"], [33, 34, 35, 36, 38])
            self.assertEqual([e["boundary"] for e in info["events"]], ["pbt_start", "action", "action", "action", "pbt_fail"])
            self.assertEqual([e["action"] for e in info["events"]], [None, "click", "click", "setText", None])
            raw_steps = (UPLOADED / "steps.log").read_bytes().splitlines(keepends=True)
            expected = b"".join(raw_steps[line - 1] for line in (33, 34, 35, 36, 38))
            self.assertEqual(out.read_bytes(), expected)
            self.assertNotIn(b"842.0", out.read_bytes())
            self.assertTrue(info["sha256"])
            self.assertEqual(info["sha256"], __import__("hashlib").sha256(expected).hexdigest())

    @unittest.skipUnless(AVAILABLE, "uploaded package / M3 candidate keep not present")
    def test_generic_line_range_and_monkey_steps_count_not_hardcoded(self):
        # Lines 1/2 are Monkey events (not 33-38) and MonkeyStepsCount must not be required to equal 18.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            keep = _write_keep(tmp / "keep12.json", ["wiki_rename102_v2-line-000001", "wiki_rename102_v2-line-000002"])
            info = device_replay.build_candidate_trace(uploaded_package_dir=UPLOADED, candidate_keep_path=keep, out_path=tmp / "c12.jsonl")
            self.assertEqual(info["source_lines"], [1, 2])
            self.assertEqual(info["line_count"], 2)
            self.assertEqual(info["action_count"], 2)
            self.assertTrue(all(e["event_type"] == "Monkey" for e in info["events"]))
            # A synthetic package with MonkeyStepsCount=99 and no metadata is still accepted by the generic rules.
            pkg = tmp / "pkg"
            (pkg / "extracted").mkdir(parents=True)
            raw_steps = (UPLOADED / "steps.log").read_bytes().splitlines(keepends=True)
            line = json.loads(raw_steps[32].decode("utf-8"))
            line["MonkeyStepsCount"] = 99
            (pkg / "extracted" / "steps.log").write_bytes((json.dumps(line, ensure_ascii=False) + "\n").encode("utf-8"))
            keep2 = _write_keep(tmp / "keep99.json", ["synthetic-line-000001"])
            info2 = device_replay.build_candidate_trace(uploaded_package_dir=pkg / "extracted", candidate_keep_path=keep2, out_path=tmp / "c99.jsonl")
            self.assertEqual(info2["source_lines"], [1])
            self.assertEqual(info2["events"][0]["monkey_steps_count"], 99)
            self.assertEqual(info2["events"][0]["event_resolution"], "source_line_suffix")

    @unittest.skipUnless(AVAILABLE, "uploaded package / M3 candidate keep not present")
    def test_invalid_candidates_are_rejected_explicitly(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            cases = {
                "empty": [],
                "duplicate_event": [EVENT_IDS[0], EVENT_IDS[0]],
                "out_of_order": [EVENT_IDS[1], EVENT_IDS[0]],
                "unknown": ["does-not-exist"],
                "out_of_range": ["wiki_rename102_v2-line-000999"],
            }
            expected_codes = {
                "empty": "CANDIDATE_KEEP_EMPTY",
                "duplicate_event": "CANDIDATE_DUPLICATE_EVENT",
                "out_of_order": "CANDIDATE_ORDER_INVALID",
                "unknown": "CANDIDATE_EVENT_UNKNOWN",
                "out_of_range": "CANDIDATE_LINE_OUT_OF_RANGE",
            }
            for name, keep_ids in cases.items():
                with self.subTest(name=name):
                    keep = _write_keep(tmp / (name + ".json"), keep_ids)
                    with self.assertRaises(device_replay.StageError) as ctx:
                        device_replay.build_candidate_trace(uploaded_package_dir=UPLOADED, candidate_keep_path=keep, out_path=tmp / (name + ".jsonl"))
                    self.assertEqual(ctx.exception.code, expected_codes[name])
            # Missing keep file / invalid JSON / non-list
            with self.assertRaises(device_replay.StageError) as ctx:
                device_replay.build_candidate_trace(uploaded_package_dir=UPLOADED, candidate_keep_path=tmp / "missing.json", out_path=tmp / "x.jsonl")
            self.assertEqual(ctx.exception.code, "CANDIDATE_KEEP_MISSING")
            bad = tmp / "bad.json"
            bad.write_text("{not json\n", encoding="utf-8")
            with self.assertRaises(device_replay.StageError) as ctx:
                device_replay.build_candidate_trace(uploaded_package_dir=UPLOADED, candidate_keep_path=bad, out_path=tmp / "x.jsonl")
            self.assertEqual(ctx.exception.code, "CANDIDATE_KEEP_INVALID")
            # Duplicate source line via synthetic package with no metadata maps (two ids -> same line).
            pkg = tmp / "dup_pkg"
            (pkg / "extracted").mkdir(parents=True)
            raw_steps = (UPLOADED / "steps.log").read_bytes().splitlines(keepends=True)
            (pkg / "extracted" / "steps.log").write_bytes(raw_steps[32] + raw_steps[33])
            keep_dup_line = _write_keep(tmp / "dup_line.json", ["synthetic-line-000001", "other-line-000001"])
            with self.assertRaises(device_replay.StageError) as ctx:
                device_replay.build_candidate_trace(uploaded_package_dir=pkg / "extracted", candidate_keep_path=keep_dup_line, out_path=tmp / "dup.jsonl")
            self.assertEqual(ctx.exception.code, "CANDIDATE_DUPLICATE_LINE")

    def test_parser_accepts_local_replay_adapter_cli_and_optional_flags(self):
        parser = device_replay._build_parser()
        backend_args = [
            "--version", "8.1", "--execute", "--run-id", "backend_run__device",
            "--package-cache-dir", str(UPLOADED.parent),
            "--candidate-keep", str(M3_KEEP),
            "--baseline-profile", str(UPLOADED / "device_profile.json"),
            "--run-dir", str(REPO_ROOT / "runs" / "backend_run__device"),
        ]
        parsed = parser.parse_args(backend_args)
        self.assertEqual(parsed.version, "8.1")
        self.assertTrue(parsed.execute)
        self.assertEqual(parsed.run_id, "backend_run__device")
        self.assertEqual(parsed.package_cache_dir, str(UPLOADED.parent))
        self.assertEqual(parsed.candidate_keep, str(M3_KEEP))
        self.assertEqual(parsed.baseline_profile, str(UPLOADED / "device_profile.json"))
        self.assertEqual(parsed.run_dir, str(REPO_ROOT / "runs" / "backend_run__device"))
        self.assertEqual(parsed.ime_mode, "gboard-show-ime")
        self.assertEqual(parsed.oracle_contract, str(device_replay.DEFAULT_ORACLE_CONTRACT_PATH))
        self.assertEqual(parsed.reference_reset_xml, str(device_replay.DEFAULT_REFERENCE_RESET_XML))
        optional = parser.parse_args(backend_args + ["--oracle-contract", "c.json", "--reference-reset-xml", "r.xml", "--ime-mode", "none", "--desired-ime", "x/y"])
        self.assertEqual(optional.oracle_contract, "c.json")
        self.assertEqual(optional.reference_reset_xml, "r.xml")
        self.assertEqual(optional.ime_mode, "none")
        self.assertEqual(optional.desired_ime, "x/y")


class FakeImeShell:
    """Offline state machine mirroring ADB settings/ime/dumpsys responses."""

    def __init__(self, *, show="0", default="com.github.uiautomator/.AdbKeyboard", observer=2):
        self.show = show
        self.default = default
        self.cur = default
        self.observer = observer
        self.enabled = [
            "com.google.android.tts/com.google.android.apps.speech.tts.googletts.settings.asr.voiceime.VoiceInputMethodService",
            "com.google.android.inputmethod.latin/com.android.inputmethod.latin.LatinIME",
            "com.github.uiautomator/.AdbKeyboard",
        ]
        self.commands = []

    def __call__(self, args):
        args = list(args)
        self.commands.append(args)
        out = ""
        rc = 0
        if args[:3] == ["settings", "get", "secure"]:
            key = args[3]
            if key == "show_ime_with_hard_keyboard":
                out = self.show
            elif key == "default_input_method":
                out = self.default
            elif key == "enabled_input_methods":
                out = ":".join(self.enabled)
        elif args[:3] == ["settings", "put", "secure"]:
            key, value = args[2], args[4] if len(args) > 4 else ""
            # args[:3] is ["settings", "put", "secure"]; key is args[3], value args[4]
            key = args[3]
            value = args[4]
            if key == "show_ime_with_hard_keyboard":
                self.show = value
            elif key == "default_input_method":
                self.default = value
                self.cur = value
        elif args[:3] == ["settings", "delete", "secure"]:
            if args[3] == "show_ime_with_hard_keyboard":
                self.show = "null"
        elif args[:2] == ["ime", "enable"]:
            if args[2] not in self.enabled:
                self.enabled.append(args[2])
        elif args[:2] == ["ime", "set"]:
            self.default = args[2]
            self.cur = args[2]
        elif args[:3] == ["ime", "list", "-s"]:
            out = "\n".join(self.enabled)
        elif args[:3] == ["dumpsys", "input_method"]:
            out = "\n".join([
                "mCurId=%s" % self.cur,
                "mInputShown=false",
                "mImeWindowVis=0",
                "mSettingsObserver=SettingsObserver{mShowImeWithHardKeyboard=%d}" % self.observer,
            ])
        return subprocess.CompletedProcess(args, rc, stdout=out, stderr="")


class ImeEnvironmentTests(unittest.TestCase):
    def _state(self, **overrides):
        state = {
            "show_ime_with_hard_keyboard": "1",
            "default_input_method": ime_environment.DESIRED_IME,
            "enabled_imes": [ime_environment.DESIRED_IME, "com.github.uiautomator/.AdbKeyboard"],
            "dumpsys": {"cur_ime": ime_environment.DESIRED_IME, "show_ime_observer": 2},
        }
        state.update(overrides)
        return state

    def test_readiness_ignores_settings_observer_integer(self):
        ready, failures = ime_environment.ime_ready(self._state(), ime_environment.DESIRED_IME)
        self.assertTrue(ready, failures)
        self.assertEqual(failures, [])
        # Observer=2 recorded after reset is explicitly NOT a failure.
        ready2, failures2 = ime_environment.ime_ready(self._state(dumpsys={"cur_ime": ime_environment.DESIRED_IME, "show_ime_observer": 2}), ime_environment.DESIRED_IME)
        self.assertTrue(ready2)
        self.assertEqual(failures2, [])
        for bad in (
            self._state(show_ime_with_hard_keyboard="0"),
            self._state(default_input_method="com.github.uiautomator/.AdbKeyboard"),
            self._state(enabled_imes=["com.github.uiautomator/.AdbKeyboard"]),
            self._state(dumpsys={"cur_ime": "com.github.uiautomator/.AdbKeyboard", "show_ime_observer": 2}),
            {},
        ):
            ready_bad, failures_bad = ime_environment.ime_ready(bad, ime_environment.DESIRED_IME)
            self.assertFalse(ready_bad)
            self.assertTrue(failures_bad)

    def test_apply_and_restore_with_fake_shell(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            shell = FakeImeShell(show="0", default="com.github.uiautomator/.AdbKeyboard", observer=2)
            env = ime_environment.apply_ime_environment(run_dir, mode="gboard-show-ime", shell_runner=shell, settle_seconds=0)
            self.assertTrue(env["recorded"])
            self.assertTrue(env["applied"])
            self.assertTrue(env["ready"], env.get("ready_failures"))
            self.assertEqual(env["before"]["show_ime_with_hard_keyboard"], "0")
            self.assertEqual(env["before"]["default_input_method"], "com.github.uiautomator/.AdbKeyboard")
            self.assertEqual(env["after_apply"]["show_ime_with_hard_keyboard"], "1")
            self.assertEqual(env["after_apply"]["default_input_method"], ime_environment.DESIRED_IME)
            self.assertEqual(env["after_apply"]["dumpsys"]["cur_ime"], ime_environment.DESIRED_IME)
            self.assertEqual(env["after_apply"]["dumpsys"]["show_ime_observer"], 2)
            self.assertTrue((run_dir / "ime" / "ime_environment.json").is_file())
            self.assertTrue((run_dir / "ime" / "before_apply.json").is_file())
            self.assertTrue((run_dir / "ime" / "after_apply.json").is_file())
            self.assertIn(["ime", "set", ime_environment.DESIRED_IME], shell.commands)
            self.assertIn(["settings", "put", "secure", "show_ime_with_hard_keyboard", "1"], shell.commands)
            restore = ime_environment.restore_ime_environment(run_dir, env, shell_runner=shell, settle_seconds=0)
            self.assertTrue(restore["needed"])
            self.assertTrue(restore["restored"], restore.get("errors"))
            self.assertEqual(restore["errors"], [])
            self.assertEqual(env["after_restore"]["show_ime_with_hard_keyboard"], "0")
            self.assertEqual(env["after_restore"]["default_input_method"], "com.github.uiautomator/.AdbKeyboard")
            self.assertEqual(env["after_restore"]["dumpsys"]["cur_ime"], "com.github.uiautomator/.AdbKeyboard")
            self.assertTrue(env["restored"])
            self.assertTrue((run_dir / "ime" / "after_restore.json").is_file())
            commands = [cmd["args"] for cmd in restore["commands"]]
            self.assertIn(["ime", "set", "com.github.uiautomator/.AdbKeyboard"], commands)
            self.assertIn(["settings", "put", "secure", "show_ime_with_hard_keyboard", "0"], commands)

    def test_build_restore_commands_and_none_mode(self):
        cmds = ime_environment.build_restore_commands({"default_input_method": "a/b", "show_ime_with_hard_keyboard": "1"})
        self.assertIn(["ime", "set", "a/b"], cmds)
        self.assertIn(["settings", "put", "secure", "show_ime_with_hard_keyboard", "1"], cmds)
        cmds_null = ime_environment.build_restore_commands({"default_input_method": "null", "show_ime_with_hard_keyboard": "null"})
        self.assertIn(["settings", "delete", "secure", "show_ime_with_hard_keyboard"], cmds_null)
        self.assertFalse(any(cmd[:2] == ["ime", "set"] for cmd in cmds_null))
        with tempfile.TemporaryDirectory() as tmp:
            env = ime_environment.apply_ime_environment(Path(tmp), mode="none", shell_runner=FakeImeShell(), settle_seconds=0)
            self.assertFalse(env["applied"])
            self.assertFalse(env["ready"])
            restore = ime_environment.restore_ime_environment(Path(tmp), env, shell_runner=FakeImeShell(), settle_seconds=0)
            self.assertFalse(restore["needed"])
            self.assertTrue(restore["restored"])
            self.assertTrue(env["restored"])


class CleanResetGateTests(unittest.TestCase):
    @unittest.skipUnless(
        (LT12B_V2 / "clean_reset_binding_validation.json").is_file()
        and (LT12B_V2 / "ime" / "after_reset.json").is_file()
        and CLEAN_CONTRACT_PATH.is_file(),
        "LT-12B v2 binding/IME artifacts or clean-reset contract not present",
    )
    def test_gate_passes_with_valid_binding_and_observer_two_ime_state(self):
        binding = json.loads((LT12B_V2 / "clean_reset_binding_validation.json").read_text(encoding="utf-8"))
        ime_state = json.loads((LT12B_V2 / "ime" / "after_reset.json").read_text(encoding="utf-8"))
        self.assertEqual(ime_state["dumpsys"]["show_ime_observer"], 2)
        contract = independent_oracle.load_contract(CLEAN_CONTRACT_PATH)
        gate = device_replay.evaluate_pre_replay_gate(
            binding_report=binding, ime_state=ime_state, ime_mode="gboard-show-ime",
            desired_ime=ime_environment.DESIRED_IME, contract=contract,
        )
        self.assertTrue(gate["gate_passed"])
        self.assertTrue(gate["clean_reset_binding_valid"])
        self.assertTrue(gate["ime_ready_after_reset"])
        self.assertEqual(gate["ime_failures_after_reset"], [])
        self.assertEqual(gate["ime_after_reset"]["show_ime_observer"], 2)
        self.assertEqual(gate["failures"], [])
        self.assertFalse(gate["ok_bounds_precheck"]["available"])
        self.assertTrue(gate["no_extra_ui_actions_before_replayer"])
        self.assertEqual(gate["ok_click_target"]["point"], [842.0, 1060.0])
        self.assertEqual(gate["ok_click_target"]["expected_resource_id"], "android:id/button1")

    def test_gate_fails_closed_on_bad_binding_or_bad_ime(self):
        good_binding = json.loads((LT12B_V2 / "clean_reset_binding_validation.json").read_text(encoding="utf-8")) if (LT12B_V2 / "clean_reset_binding_validation.json").is_file() else {"valid": True, "observed_titles": ["alpha", "beta", "gamma"], "target_row": {"title": "beta"}, "failure_codes": []}
        good_ime = json.loads((LT12B_V2 / "ime" / "after_reset.json").read_text(encoding="utf-8")) if (LT12B_V2 / "ime" / "after_reset.json").is_file() else {"show_ime_with_hard_keyboard": "1", "default_input_method": ime_environment.DESIRED_IME, "enabled_imes": [ime_environment.DESIRED_IME], "dumpsys": {"cur_ime": ime_environment.DESIRED_IME, "show_ime_observer": 2}}
        bad_binding = {"valid": False, "observed_titles": ["alpha", "gamma", "beta"], "target_row": None, "failure_codes": ["TARGET_ROW_ORDER_MISMATCH", "CONTEXT_ROWS_MISMATCH"]}
        gate_b = device_replay.evaluate_pre_replay_gate(binding_report=bad_binding, ime_state=good_ime, ime_mode="gboard-show-ime", desired_ime=ime_environment.DESIRED_IME)
        self.assertFalse(gate_b["gate_passed"])
        self.assertIn("CLEAN_RESET_BINDING_FAILED", gate_b["failures"])
        self.assertTrue(gate_b["ime_ready_after_reset"])
        bad_ime = dict(good_ime)
        bad_ime["show_ime_with_hard_keyboard"] = "0"
        bad_ime["default_input_method"] = "com.github.uiautomator/.AdbKeyboard"
        gate_i = device_replay.evaluate_pre_replay_gate(binding_report=good_binding, ime_state=bad_ime, ime_mode="gboard-show-ime", desired_ime=ime_environment.DESIRED_IME)
        self.assertFalse(gate_i["gate_passed"])
        self.assertIn("IME_ENVIRONMENT_NOT_READY", gate_i["failures"])
        self.assertTrue(gate_i["clean_reset_binding_valid"])
        gate_none = device_replay.evaluate_pre_replay_gate(binding_report=good_binding, ime_state=None, ime_mode="none")
        self.assertTrue(gate_none["gate_passed"])
        self.assertIsNone(gate_none["ime_ready_after_reset"])

    def test_actual_reference_reset_xml_binds_clean_contract(self):
        contract = independent_oracle.load_contract(CLEAN_CONTRACT_PATH)
        report = clean_reset_binding.validate_clean_reset_binding(contract, RESET_REFERENCE)
        self.assertTrue(report["valid"], report.get("failure_codes"))
        self.assertEqual(report["observed_titles"], ["alpha", "beta", "gamma"])
        self.assertEqual(report["target_row"]["title"], "beta")


class OracleSelectionTests(unittest.TestCase):
    @unittest.skipUnless((LT12B_V2 / "xml" / "replay_after.xml").is_file(), "LT-12B v2 replay_after not present")
    def test_completed_positive_uses_independent_oracle_only(self):
        contract = independent_oracle.load_contract(CLEAN_CONTRACT_PATH)
        selection = device_replay.resolve_oracle_selection(
            replayer_outcome=_completed_outcome(),
            candidate_events=_actual_event_records(),
            contract=contract,
            run_dir=LT12B_V2,
        )
        self.assertEqual(selection["execution_status"], "COMPLETED")
        self.assertEqual(selection["mode"], "completed_oracle")
        raw = selection["raw_oracle"]
        self.assertEqual(raw["oracle_status"], "TARGET_VIOLATION")
        self.assertIs(raw["target_reproduced"], True)
        self.assertEqual(len(raw["violation_details"]), 1)
        violation = raw["violation_details"][0]
        self.assertEqual(violation["observed"], "f}&(")
        self.assertEqual(violation["expected"], "f}&(<%xW")
        self.assertEqual(violation["step"], 38)
        self.assertEqual(violation["event_id"], "wiki_rename102_v2-line-000038")
        self.assertEqual(raw["target_binding"]["status"], "TARGET_ROW_BOUND_TRUNCATED_PREFIX")
        self.assertTrue(raw["target_binding"]["binding_ok"])
        self.assertEqual(selection["outcome"]["unresolved_events"], [])
        self.assertEqual(selection["outcome"]["input_event_count"], 6)
        self.assertEqual(selection["outcome"]["input_action_count"], 4)
        self.assertEqual(selection["outcome"]["actual_action_count"], 4)
        self.assertIsNone(selection["precondition_missing_events"])
        # Legacy single boolean is not even present in the raw Oracle.
        self.assertNotIn("bug_reproduced", raw)
        self.assertNotIn("bug_reproduced", selection["outcome"])
        # Result assembly from this raw selection has Oracle fields only.
        result = oracle_result.result_from_oracle(
            run_id="offline-unit",
            execution_status="COMPLETED",
            oracle_evaluation=raw,
            evidence={"run_dir": "runs/offline-unit", "manifest": "manifest.json", "events": "events.jsonl", "oracle_result": "oracle_result.json", "replay_log": "replayer_stdout.log"},
            versions={"replayer_version": "x", "oracle_version": independent_oracle.ORACLE_VERSION, "platform_version": "x", "adapter_version": "x"},
            hashes={"candidate_trace_sha256": "0" * 64, "device_profile_hash": device_replay.BASELINE_PROFILE_HASH},
            precondition_missing_events=selection["precondition_missing_events"],
            skipped_events=selection["outcome"]["skipped_events"],
            input_event_count=6,
            input_action_count=4,
            actual_action_count=4,
            verify_evidence=False,
        )
        self.assertEqual(result["oracle_status"], "TARGET_VIOLATION")
        self.assertIs(result["target_reproduced"], True)
        self.assertNotIn("bug_reproduced", result)
        oracle_result.validate_invariants(result)

    @unittest.skipUnless((LT10_DIR / "xml" / "replay_after.xml").is_file(), "LT-10 replay_after not present")
    def test_action_target_mismatch_is_execution_unresolved_not_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            _copy_lt10_replay_after(run_dir)
            contract = independent_oracle.load_contract(CLEAN_CONTRACT_PATH)
            selection = device_replay.resolve_oracle_selection(
                replayer_outcome=_completed_outcome(),
                candidate_events=_actual_event_records(),
                contract=contract,
                run_dir=run_dir,
            )
            self.assertEqual(selection["execution_status"], "EXECUTION_UNRESOLVED")
            self.assertEqual(selection["mode"], "action_target_mismatch")
            self.assertEqual(selection["raw_oracle"]["oracle_status"], "NOT_EVALUABLE")
            self.assertIsNone(selection["raw_oracle"]["target_reproduced"])
            outcome = selection["outcome"]
            self.assertEqual(len(outcome["unresolved_events"]), 1)
            self.assertEqual(outcome["unresolved_events"][0]["event_id"], "wiki_rename102_v2-line-000037")
            target_event = [e for e in outcome["events"] if e["event_id"].endswith("000037")][0]
            self.assertEqual(target_event["status"], "UNRESOLVED")
            self.assertEqual(target_event["confirmation"], "audit_override")
            self.assertTrue(target_event["audit_override"])
            self.assertIsNone(outcome["actual_action_count"])
            self.assertEqual(selection["raw_oracle"]["target_binding"]["action_target_mismatch"], True)
            result = oracle_result.result_from_oracle(
                run_id="offline-mismatch",
                execution_status="EXECUTION_UNRESOLVED",
                oracle_evaluation=selection["raw_oracle"],
                evidence={"run_dir": "runs/offline-mismatch", "manifest": "manifest.json", "events": "events.jsonl", "oracle_result": "oracle_result.json", "replay_log": "replayer_stdout.log"},
                versions={"replayer_version": "x", "oracle_version": independent_oracle.ORACLE_VERSION, "platform_version": "x", "adapter_version": "x"},
                hashes={"candidate_trace_sha256": "0" * 64, "device_profile_hash": device_replay.BASELINE_PROFILE_HASH},
                unresolved_events=outcome["unresolved_events"],
                skipped_events=outcome["skipped_events"],
                input_event_count=6,
                input_action_count=4,
                verify_evidence=False,
            )
            self.assertEqual(result["oracle_status"], "NOT_EVALUABLE")
            self.assertIsNone(result["target_reproduced"])
            self.assertEqual(len(result["unresolved_events"]), 1)
            oracle_result.validate_invariants(result)

    @unittest.skipUnless(LT13_NEGATIVE_XML.is_file(), "real LT-13 negative-control replay_after XML not present")
    def test_lt13_real_dialog_open_input_stays_precondition_missing_with_suppressed_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            _copy_replay_after(run_dir, LT13_NEGATIVE_XML)
            contract = independent_oracle.load_contract(CLEAN_CONTRACT_PATH)
            events5 = [e for e in _actual_event_records() if not e["event_id"].endswith("000037")]
            outcome5 = _completed_outcome(events5)
            self.assertEqual(outcome5["input_event_count"], 5)
            self.assertEqual(outcome5["input_action_count"], 3)
            self.assertEqual(len(outcome5["skipped_events"]), 2)
            selection = device_replay.resolve_oracle_selection(
                replayer_outcome=outcome5,
                candidate_events=events5,
                contract=contract,
                run_dir=run_dir,
            )
            self.assertEqual(selection["execution_status"], "COMPLETED")
            self.assertEqual(selection["mode"], "candidate_missing_target_action_fail_closed")
            raw = selection["raw_oracle"]
            self.assertEqual(raw["oracle_status"], "PRECONDITION_MISSING")
            self.assertIsNone(raw["target_reproduced"])
            # LT-WO-13 policy, tightened by LT-WO-15E: real LT-13 input has
            # binding.dialog_open=True and binding.status=RENAME_DIALOG_OPEN.
            self.assertIs(raw["target_binding"]["dialog_open"], True)
            self.assertEqual(raw["target_binding"]["status"], "RENAME_DIALOG_OPEN")
            self.assertEqual(raw["violation_details"], [])
            self.assertIs(raw["target_action_present_in_candidate"], False)
            policy = raw["candidate_policy"]
            self.assertIs(policy["violation_details_suppressed"], True)
            self.assertIs(policy["dialog_open"], True)
            self.assertEqual(policy["binding_status"], "RENAME_DIALOG_OPEN")
            self.assertEqual(policy["missing_target_action_event_id"], "wiki_rename102_v2-line-000037")
            self.assertGreaterEqual(policy["original_finding_count_suppressed"], 1)
            summaries = policy["suppressed_original_findings"]
            self.assertEqual(len(summaries), policy["original_finding_count_suppressed"])
            self.assertEqual(summaries, policy["original_finding_summaries"])
            summary = summaries[0]
            for key in ("code", "step", "event_id", "pbt_id", "observed", "expected", "evidence_path"):
                self.assertIn(key, summary, "suppressed finding summary missing %s" % key)
            self.assertEqual(summary["code"], "RENAME_DIALOG_OPEN")
            self.assertEqual(summary["step"], 37)
            self.assertEqual(summary["event_id"], "wiki_rename102_v2-line-000037")
            self.assertEqual(summary["pbt_id"], "pbt-03")
            self.assertIs(summary["observed"]["dialog_open"], True)
            self.assertIn("f}&(<%xW", summary["expected"])
            self.assertEqual(summary["evidence_path"], "xml/replay_after.xml")
            self.assertFalse(selection["target_action_present"])
            pre = selection["precondition_missing_events"]
            self.assertTrue(pre)
            self.assertEqual(len(pre), 1)
            self.assertEqual(pre[0]["event_id"], "wiki_rename102_v2-line-000038")
            self.assertEqual(pre[0]["reason"]["code"], "TARGET_ACTION_NOT_IN_CANDIDATE")
            self.assertIs(pre[0]["reason"]["target_action_present_in_candidate"], False)
            self.assertEqual(pre[0]["reason"]["missing_target_action_event_id"], "wiki_rename102_v2-line-000037")
            self.assertIs(pre[0]["reason"]["dialog_open"], True)
            self.assertEqual(pre[0]["reason"]["binding_status"], "RENAME_DIALOG_OPEN")
            self.assertEqual(pre[0]["reason"]["evidence_path"], "xml/replay_after.xml")
            self.assertEqual(selection["outcome"]["input_event_count"], 5)
            self.assertEqual(selection["outcome"]["actual_action_count"], 3)
            result = oracle_result.result_from_oracle(
                run_id="offline-5event",
                execution_status="COMPLETED",
                oracle_evaluation=selection["raw_oracle"],
                evidence={"run_dir": "runs/offline-5event", "manifest": "manifest.json", "events": "events.jsonl", "oracle_result": "oracle_result.json", "replay_log": "replayer_stdout.log"},
                versions={"replayer_version": "x", "oracle_version": independent_oracle.ORACLE_VERSION, "platform_version": "x", "adapter_version": "x"},
                hashes={"candidate_trace_sha256": "0" * 64, "device_profile_hash": device_replay.BASELINE_PROFILE_HASH},
                precondition_missing_events=pre,
                skipped_events=selection["outcome"]["skipped_events"],
                input_event_count=5,
                input_action_count=3,
                actual_action_count=3,
                verify_evidence=False,
            )
            self.assertEqual(result["execution_status"], "COMPLETED")
            self.assertEqual(result["oracle_status"], "PRECONDITION_MISSING")
            self.assertIsNone(result["target_reproduced"])
            self.assertEqual(result["violation_details"], [])
            self.assertTrue(result["precondition_missing_events"])
            self.assertEqual(result["precondition_missing_events"][0]["reason"]["code"], "TARGET_ACTION_NOT_IN_CANDIDATE")
            self.assertNotIn("bug_reproduced", result)
            validation = oracle_result.validate_invariants(result)
            self.assertTrue(validation["d8_completed_precondition_missing"])
            self.assertEqual(validation["display_conclusion"], "PRECONDITION_MISSING")

    @unittest.skipUnless((LT10_DIR / "xml" / "replay_after.xml").is_file(), "LT-10 replay_after not present")
    def test_missing_target_action_with_action_target_mismatch_binding_is_not_normalized(self):
        """LT-WO-15E negative: raw PRE + missing target action, but binding is
        ACTION_TARGET_MISMATCH (dialog_open=True, not RENAME_DIALOG_OPEN).  Must
        NOT normalize to TARGET_ACTION_NOT_IN_CANDIDATE and must keep raw findings."""
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            _copy_lt10_replay_after(run_dir)
            contract = independent_oracle.load_contract(CLEAN_CONTRACT_PATH)
            events5 = [e for e in _actual_event_records() if not e["event_id"].endswith("000037")]
            selection = device_replay.resolve_oracle_selection(
                replayer_outcome=_completed_outcome(events5),
                candidate_events=events5,
                contract=contract,
                run_dir=run_dir,
            )
            raw = selection["raw_oracle"]
            self.assertEqual(raw["target_binding"]["status"], "ACTION_TARGET_MISMATCH")
            self.assertIs(raw["target_binding"]["dialog_open"], True)
            self.assertEqual(raw["oracle_status"], "PRECONDITION_MISSING")
            self.assertNotEqual(selection["mode"], "candidate_missing_target_action_fail_closed")
            self.assertNotEqual(selection["execution_status"], "EXECUTION_UNRESOLVED")
            self.assertNotIn("candidate_policy", raw)
            findings = raw.get("violation_details") or []
            self.assertGreaterEqual(len(findings), 1, "original raw Oracle findings must be preserved")
            self.assertIn(findings[0].get("code"), ("ACTION_TARGET_MISMATCH", "RENAME_DIALOG_OPEN"))
            self.assertIn("observed", findings[0])
            pre = selection.get("precondition_missing_events") or []
            codes = [item.get("reason", {}).get("code") for item in pre]
            self.assertNotIn("TARGET_ACTION_NOT_IN_CANDIDATE", codes)
            self.assertNotIn("TARGET_ACTION_NOT_IN_CANDIDATE", json.dumps(selection, ensure_ascii=False))
            self.assertTrue(any("normalization NOT applied" in note for note in selection.get("notes") or []))
            self.assertTrue(any("normalization NOT applied" in note for note in raw.get("notes") or []))

    def test_dialog_open_false_or_other_binding_status_is_not_normalized(self):
        """LT-WO-15E negative: raw PRE + missing target action, but binding is
        dialog_open=False, or status != RENAME_DIALOG_OPEN; raw findings preserved."""
        contract = independent_oracle.load_contract(CLEAN_CONTRACT_PATH)
        events5 = [e for e in _actual_event_records() if not e["event_id"].endswith("000037")]
        original_finding = {
            "code": "RENAME_DIALOG_OPEN",
            "step": 37,
            "event_id": "wiki_rename102_v2-line-000037",
            "pbt_id": "pbt-03",
            "observed": {"dialog_open": True, "item_title_count": 0},
            "expected": "rename dialog must be closed after line-37 OK click",
            "evidence_path": "xml/replay_after.xml",
            "context": "synthetic negative-control raw finding",
        }
        cases = {
            "dialog_closed": {"status": "RENAME_DIALOG_OPEN", "dialog_open": False, "codes": ["RENAME_DIALOG_OPEN"]},
            "other_status": {"status": "ACTION_TARGET_MISMATCH", "dialog_open": True, "codes": ["RENAME_DIALOG_OPEN", "ACTION_TARGET_MISMATCH"], "action_target_mismatch": False},
        }
        for label, binding in cases.items():
            with self.subTest(binding=label), tempfile.TemporaryDirectory() as tmp:
                run_dir = Path(tmp)
                _copy_replay_after(run_dir, LT13_NEGATIVE_XML)
                raw_pre = {
                    "schema": "llm-tr-independent-oracle-1",
                    "oracle_status": "PRECONDITION_MISSING",
                    "target_reproduced": None,
                    "violation_details": [copy.deepcopy(original_finding)],
                    "precondition_missing_events": [{"event_id": "wiki_rename102_v2-line-000037", "reason": {"code": "RENAME_DIALOG_OPEN", "evidence_path": "xml/replay_after.xml"}}],
                    "target_binding": copy.deepcopy(binding),
                    "notes": ["synthetic raw PRE for negative normalization test"],
                }
                with mock.patch.object(replay_gates.oracle, "evaluate_wiki_rename", return_value=copy.deepcopy(raw_pre)):
                    selection = device_replay.resolve_oracle_selection(
                        replayer_outcome=_completed_outcome(events5),
                        candidate_events=events5,
                        contract=contract,
                        run_dir=run_dir,
                    )
                raw = selection["raw_oracle"]
                self.assertEqual(selection["execution_status"], "COMPLETED")
                self.assertNotEqual(selection["mode"], "candidate_missing_target_action_fail_closed")
                self.assertNotIn("candidate_policy", raw)
                self.assertEqual(raw["oracle_status"], "PRECONDITION_MISSING")
                self.assertEqual(raw["violation_details"], [original_finding], "raw finding must not be erased")
                self.assertEqual(raw["target_binding"]["dialog_open"], binding["dialog_open"])
                self.assertEqual(raw["target_binding"]["status"], binding["status"])
                pre = selection.get("precondition_missing_events") or []
                codes = [item.get("reason", {}).get("code") for item in pre]
                self.assertNotIn("TARGET_ACTION_NOT_IN_CANDIDATE", codes)
                self.assertNotIn("TARGET_ACTION_NOT_IN_CANDIDATE", json.dumps(selection, ensure_ascii=False))
                self.assertTrue(any("normalization NOT applied" in note for note in selection.get("notes") or []))


class TaskLabelParameterizationTests(unittest.TestCase):
    """LT-WO-15E: task labels are parameterized, neutral by default, CLI-compatible."""

    def test_parser_default_and_optional_task_keep_legacy_cli_compatible(self):
        self.assertEqual(device_replay.DEFAULT_TASK, "LLM-TR")
        self.assertEqual(clean_reset_binding.DEFAULT_TASK, "LLM-TR")
        self.assertEqual(clean_reset_binding.resolve_task(None), "LLM-TR")
        self.assertEqual(device_replay.TASK, device_replay.DEFAULT_TASK)
        for stale in ("LT-WO-12C", "LT-WO-12B", "lt-wo-12c"):
            self.assertNotIn(stale, device_replay.DEFAULT_TASK)
            self.assertNotIn(stale, device_replay.FORMAL_ENTRY_VERSION)
            self.assertNotIn(stale, clean_reset_binding.DEFAULT_TASK)
        # Existing LocalReplayAdapter command shape (no --task) still parses; module default unchanged.
        args = device_replay._build_parser().parse_args([
            "--version", "8.1", "--run-id", "legacy_cli_check", "--execute",
            "--package-cache-dir", "a", "--candidate-keep", "b", "--baseline-profile", "c", "--run-dir", "d",
        ])
        self.assertIsNone(args.task)
        self.assertEqual(clean_reset_binding.resolve_task(args.task), "LLM-TR")
        # Optional flag is additive only.
        args2 = device_replay._build_parser().parse_args(["--version", "8.1", "--task", "LT-WO-15E"])
        self.assertEqual(args2.task, "LT-WO-15E")
        self.assertEqual(clean_reset_binding.resolve_task(args2.task), "LT-WO-15E")
        for bad in ("", "   ", "a\nb", "x" * 121):
            with self.assertRaises(ValueError):
                clean_reset_binding.resolve_task(bad)

    def test_clean_reset_binding_task_default_explicit_and_cli(self):
        contract = clean_reset_binding.load_clean_reset_contract(CLEAN_CONTRACT_PATH)
        default_report = clean_reset_binding.validate_clean_reset_binding(contract, RESET_REFERENCE)
        self.assertEqual(default_report["task"], "LLM-TR")
        self.assertTrue(default_report["valid"])
        explicit_report = clean_reset_binding.validate_clean_reset_binding(contract, RESET_REFERENCE, task="LT-WO-15E")
        self.assertEqual(explicit_report["task"], "LT-WO-15E")
        self.assertTrue(explicit_report["valid"])
        self.assertNotIn("LT-WO-12B", json.dumps(default_report, ensure_ascii=False))
        self.assertNotIn("LT-WO-12B", json.dumps(explicit_report, ensure_ascii=False))
        # Old CLI invocation (no --task) still succeeds; optional --task propagates.
        for extra, expected_task in (([], "LLM-TR"), (["--task", "LT-WO-15E"], "LT-WO-15E")):
            proc = subprocess.run(
                [sys.executable, "-X", "utf8", "-B", str(DEVICE_DIR / "clean_reset_binding.py"),
                 "--contract", str(CLEAN_CONTRACT_PATH), "--reset-xml", str(RESET_REFERENCE)] + extra,
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + "\n" + proc.stderr)
            report = json.loads(proc.stdout)
            self.assertEqual(report["task"], expected_task)
            self.assertNotIn("LT-WO-12B", proc.stdout)
            self.assertNotIn("LT-WO-12C", proc.stdout)


if __name__ == "__main__":
    unittest.main()
