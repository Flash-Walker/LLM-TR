# -*- coding: utf-8 -*-
"""LT-WO-12C offline integration tests for the formal device_replay entry.

No device / emulator / Replayer process is started: device stage functions are
patched, while candidate preparation, clean-reset binding, Oracle selection,
result assembly, Anaconda/jsonschema validation, cleanup/IME bookkeeping and
backend ingestion validation all run for real against LT-12B v2 artifacts.
"""
from __future__ import annotations

import copy
import hashlib
import json
import shutil
import sys
import tempfile
import types
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
DEVICE_DIR = REPO_ROOT / "platform" / "device"
BACKEND_DIR = REPO_ROOT / "platform" / "backend"
for p in (str(DEVICE_DIR), str(BACKEND_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import device_replay as dr  # noqa: E402
import ime_environment as ie  # noqa: E402
import replayer_adapter as ra  # noqa: E402
import replay_validation  # noqa: E402

UPLOADED = REPO_ROOT / "uploads" / "pkg_cfde57d5823e9a96" / "extracted"
M3_KEEP = REPO_ROOT / "runs" / "m3_upload_ui_v1" / "candidate_keep.json"
BASELINE = UPLOADED / "device_profile.json"
CONTRACT = DEVICE_DIR / "oracle_inputs" / "wiki_rename102_v2_clean_reset.json"
REFERENCE = REPO_ROOT / "runs" / "lt10_replay_v81_v1" / "reset" / "after.xml"
LT12B_V2 = REPO_ROOT / "runs" / "lt12b_replay_v81_positive_v2"
REAL_RUN = REPO_ROOT / "runs" / "lt12c_device_replay_v81_v1"
REAL_LT13_RUN = REPO_ROOT / "runs" / "lt13_device_replay_v81_negative_v1"
LT13_REPLAY_AFTER_XML = REAL_LT13_RUN / "xml" / "replay_after.xml"
LT13_REPLAY_AFTER_PNG = REAL_LT13_RUN / "screenshots" / "replay_after.png"
FIXTURES = DEVICE_DIR / "oracle_fixtures" / "clean_reset"
AVAILABLE = all(p.is_file() for p in (UPLOADED / "steps.log", M3_KEEP, BASELINE, CONTRACT, REFERENCE, LT12B_V2 / "xml" / "replay_after.xml"))


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class OfflineFormalFlowBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="lt12c_flow_test_"))
        (self.tmp / "runs").mkdir(parents=True, exist_ok=True)
        self.calls = {"launch": 0, "reset": 0, "replay": 0, "stop": 0, "ime_restore": 0}
        self.extra_patches = []

    def tearDown(self):
        for p in self.extra_patches:
            p.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _state(self, label, *, show="1", default=ie.DESIRED_IME):
        return {
            "label": label,
            "captured_at": "2026-12-17T19:00:00+08:00",
            "show_ime_with_hard_keyboard": show,
            "default_input_method": default,
            "enabled_imes": [ie.DESIRED_IME, "com.github.uiautomator/.AdbKeyboard"],
            "all_imes": [ie.DESIRED_IME, "com.github.uiautomator/.AdbKeyboard"],
            "enabled_input_methods_setting": "x",
            "dumpsys": {
                "cur_ime": default,
                "show_ime_observer": 2,
                "input_shown": False,
                "lines": ["mCurId=%s" % default, "mSettingsObserver=SettingsObserver{mShowImeWithHardKeyboard=2}"],
                "raw_file": "ime/%s_dumpsys_input_method.txt" % label,
            },
            "commands_file": "ime/%s_commands.json" % label,
            "command_returncodes": {},
        }

    def _run_flow(self, *, after_fixture: Path | None = None, ime_ready: bool = True, negative_5event: bool = False, run_id: str = "lt12c_offline_flow", task: str | None = None):
        run_dir = self.tmp / "runs" / run_id
        calls = self.calls
        tmp = self.tmp
        LT12B_V2 = globals()["LT12B_V2"]
        candidate_keep_path = M3_KEEP
        if negative_5event:
            keep_doc = json.loads(M3_KEEP.read_text(encoding="utf-8"))
            keep_doc["keep"] = [item for item in keep_doc["keep"] if not item.endswith("000037")]
            candidate_keep_path = self.tmp / "lt13_keep_5event.json"
            candidate_keep_path.write_text(json.dumps(keep_doc, ensure_ascii=False, indent=2), encoding="utf-8")

        def fake_apply(run_dir, *, mode="gboard-show-ime", desired_ime=ie.DESIRED_IME, **kwargs):
            run_dir = Path(run_dir)
            (run_dir / "ime").mkdir(parents=True, exist_ok=True)
            before = self._state("before_apply", show="0", default="com.github.uiautomator/.AdbKeyboard")
            after = self._state("after_apply", show="1" if ime_ready else "0", default=ie.DESIRED_IME if ime_ready else "com.github.uiautomator/.AdbKeyboard")
            env = {
                "schema": "llm-tr-lt12c-ime-environment-1", "mode": mode, "desired_ime": desired_ime,
                "recorded": True, "applied": True, "ready": bool(ime_ready), "restored": False,
                "ready_failures": [] if ime_ready else ["fake IME not ready"],
                "before": before, "after_apply": after, "after_restore": None, "commands": [], "notes": [],
            }
            for name, obj in (("before_apply", before), ("after_apply", after)):
                (run_dir / "ime" / (name + ".json")).write_text(json.dumps(obj), encoding="utf-8")
            (run_dir / "ime" / "ime_environment.json").write_text(json.dumps(env), encoding="utf-8")
            return env

        def fake_read_ime(run_dir, label, **kwargs):
            st = self._state(label)
            if label == "after_reset":
                (Path(run_dir) / "ime").mkdir(parents=True, exist_ok=True)
                (Path(run_dir) / "ime" / "after_reset.json").write_text(json.dumps(st), encoding="utf-8")
            return st

        def fake_restore(run_dir, env, **kwargs):
            calls["ime_restore"] += 1
            st = self._state("after_restore", show="0", default="com.github.uiautomator/.AdbKeyboard")
            env["after_restore"] = st
            env["restored"] = True
            env["restore"] = {"needed": True, "restored": True, "errors": [], "commands": [], "original": {"default_input_method": "com.github.uiautomator/.AdbKeyboard", "show_ime_with_hard_keyboard": "0"}, "after_restore": st}
            (Path(run_dir) / "ime").mkdir(parents=True, exist_ok=True)
            (Path(run_dir) / "ime" / "after_restore.json").write_text(json.dumps(st), encoding="utf-8")
            (Path(run_dir) / "ime" / "ime_environment.json").write_text(json.dumps(env), encoding="utf-8")
            return env["restore"]

        def fake_launch(adb, emu, launched_run_dir):
            calls["launch"] += 1
            (Path(launched_run_dir) / "launch.json").write_text(json.dumps({"pid": 4242, "args": ["fake-launch"]}), encoding="utf-8")
            return types.SimpleNamespace(pid=4242, args=["-avd", "Pixel_9", "-port", "5554", "-no-window"])

        def fake_wait(session, **kwargs):
            Path(kwargs["boot_log_path"]).write_text("fake boot\n", encoding="utf-8")
            return {"elapsed_seconds": 0.01, "boot_completed": "1"}

        def fake_install(adb, serial, run_dir, *, apk_path):
            check = {"expected_version_name": "2.7.50550-alpha-2025-11-17", "expected_version_code": "50550", "actual_version_name": "2.7.50550-alpha-2025-11-17", "actual_version_code": "50550", "match": True}
            rec = {"returncode": 0, "version_check": check}
            (Path(run_dir) / "install_result.json").write_text(json.dumps(rec), encoding="utf-8")
            return rec

        def fake_collect(adb, serial, run_dir, **kwargs):
            prof = json.loads(BASELINE.read_text(encoding="utf-8"))
            (Path(run_dir) / "device_profile.json").write_text(json.dumps(prof), encoding="utf-8")
            return prof, {"fake": True}

        def fake_profile_gate(baseline, live, **kwargs):
            return {"match": True, "live_profile_own_hash": "fake-own", "stable_fields_hash_live": dr.BASELINE_PROFILE_HASH, "comparison": {"diff_fields": [], "diffs": []}, "baseline_source": str(BASELINE), "live_source": str(run_dir / "device_profile.json")}

        def fake_capture(run_dir, *, label, screenshot_path, xml_path, state_path, **kwargs):
            run_dir = Path(run_dir)
            if label == "replay_after":
                if negative_5event:
                    # LT-WO-15E: LT-13 negative-control fixture is the real LT-13
                    # replay_after XML (binding dialog_open=true + RENAME_DIALOG_OPEN).
                    src_xml, src_png = LT13_REPLAY_AFTER_XML, LT13_REPLAY_AFTER_PNG
                    titles = []
                else:
                    src_xml, src_png = LT12B_V2 / "xml" / "replay_after.xml", LT12B_V2 / "screenshots" / "replay_after.png"
                    titles = ["alpha", "f}&( ", "gamma"]
            elif label == "after":
                if after_fixture is not None:
                    src_xml, src_png = after_fixture, None
                else:
                    src_xml, src_png = LT12B_V2 / "reset" / "after.xml", LT12B_V2 / "reset" / "after.png"
                titles = ["alpha", "beta", "gamma"]
            else:
                src_xml, src_png = LT12B_V2 / "reset" / "before.xml", LT12B_V2 / "reset" / "before.png"
                titles = []
            xml_path = Path(xml_path)
            screenshot_path = Path(screenshot_path)
            xml_path.parent.mkdir(parents=True, exist_ok=True)
            screenshot_path.parent.mkdir(parents=True, exist_ok=True)
            if src_xml.is_file():
                shutil.copy2(src_xml, xml_path)
            if src_png is not None and src_png.is_file():
                shutil.copy2(src_png, screenshot_path)
            state = {"label": label, "top_activity": "org.wikipedia.alpha/org.wikipedia.main.MainActivity", "list_titles": titles, "errors": [], "ui_xml": str(xml_path), "screenshot": str(screenshot_path)}
            Path(state_path).write_text(json.dumps(state), encoding="utf-8")
            return state

        def fake_reset(run_dir, *, reset_script, preset_path, **kwargs):
            calls["reset"] += 1
            (Path(run_dir) / "reset").mkdir(parents=True, exist_ok=True)
            (Path(run_dir) / "reset" / "reset_stdout.log").write_text("RESTART-WIKI-RENAME OK\nverify: 3 lists present: ['alpha', 'beta', 'gamma']\n", encoding="utf-8")
            (Path(run_dir) / "reset" / "reset_stderr.log").write_text("", encoding="utf-8")
            return {"success": True, "returncode": 0, "marker_restart_wiki_rename_ok": True, "marker_verify_3_lists": True, "timed_out": False, "duration_seconds": 0.01, "preset_sha256_before": dr.PRESET_SHA256, "preset_path": str(preset_path), "preset_path_source_default": False}

        def fake_replay(run_dir, *, version, candidate_path, xml_dir, replayer_path, vc_path, mismatch_log):
            calls["replay"] += 1
            raw = Path(run_dir) / "raw"
            raw.mkdir(parents=True, exist_ok=True)
            if negative_5event:
                internal = json.loads((LT12B_V2 / "raw" / "replayer_internal.json").read_text(encoding="utf-8"))
                # Remove index 4 (line-37 click) from both parsed events and exec_log => 5-event/3-action trace.
                internal["events"] = [e for i, e in enumerate(internal.get("events") or []) if i != 4]
                internal["exec_log"] = [e for i, e in enumerate(internal.get("exec_log") or []) if i != 4]
                internal["event_count"] = len(internal["events"])
                internal["exec_count"] = len(internal["exec_log"])
                (raw / "replayer_internal.json").write_text(json.dumps(internal, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                old_raw = json.loads((LT12B_V2 / "raw" / "replayer_result_v81.json").read_text(encoding="utf-8"))
                old_raw["total_events"] = 5
                old_raw["ok"] = 3
                old_raw["scriptinfo_fail"] = 1
                old_raw["bug_reproduced"] = False
                old_raw["verdict_kind"] = "not_reproduced"
                old_raw["reproduced_fails"] = []
                old_raw["violation_details"] = []
                (raw / "replayer_result_v81.json").write_text(json.dumps(old_raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                (Path(run_dir) / "replayer_stdout.log").write_text("fake 5-event Replayer stdout (dialog left open)\n", encoding="utf-8")
                (Path(run_dir) / "replayer_stderr.log").write_text("", encoding="utf-8")
                (raw / "replay_mismatch.jsonl").write_text("", encoding="utf-8")
                (Path(run_dir) / "replayer_runner.json").write_text(json.dumps({"version": "8.1", "synthetic": True, "event_count": 5}, ensure_ascii=False) + "\n", encoding="utf-8")
                (Path(run_dir) / "replayer_process.json").write_text(json.dumps({"returncode": 0, "timed_out": False, "duration_seconds": 0.01, "legacy_result_path": "raw/replayer_result_v81.json"}, ensure_ascii=False) + "\n", encoding="utf-8")
            else:
                shutil.copy2(LT12B_V2 / "raw" / "replayer_result_v81.json", raw / "replayer_result_v81.json")
                shutil.copy2(LT12B_V2 / "raw" / "replayer_internal.json", raw / "replayer_internal.json")
                if (LT12B_V2 / "raw" / "replay_mismatch.jsonl").is_file():
                    shutil.copy2(LT12B_V2 / "raw" / "replay_mismatch.jsonl", raw / "replay_mismatch.jsonl")
                shutil.copy2(LT12B_V2 / "replayer_stdout.log", Path(run_dir) / "replayer_stdout.log")
                shutil.copy2(LT12B_V2 / "replayer_stderr.log", Path(run_dir) / "replayer_stderr.log")
                shutil.copy2(LT12B_V2 / "replayer_runner.json", Path(run_dir) / "replayer_runner.json")
                shutil.copy2(LT12B_V2 / "replayer_process.json", Path(run_dir) / "replayer_process.json")
            old = raw / "replayer_result_v81.json"
            return {"returncode": 0, "timed_out": False, "duration_seconds": 0.01, "stdout_file": "replayer_stdout.log", "stderr_file": "replayer_stderr.log", "legacy_result_path": "raw/replayer_result_v81.json", "legacy_result_exists": True, "legacy_result_sha256": _sha256(old), "legacy_result_bytes": old.stat().st_size, "runner_meta_path": "replayer_runner.json", "internal_path": "raw/replayer_internal.json", "mismatch_log_path": "raw/replay_mismatch.jsonl"}

        def fake_cleanup(run_dir, session, *, ime_restored=None, wait_seconds=35.0):
            calls["stop"] += 1
            stop = {"status": "stopped", "pid": 4242, "adb_emu_kill": {"returncode": 0}, "clean": True}
            cleanup = {"schema": "llm-tr-lt12c-cleanup-verification-1", "checked_at": dr.now_iso(), "adb_serials": [], "port_5554_in_use": False, "initial_emulator_qemu_processes_after": [], "emulator_qemu_processes_after": [], "clean": True, "ime_restored": ime_restored}
            (Path(run_dir) / "emulator_stop.json").write_text(json.dumps(stop), encoding="utf-8")
            (Path(run_dir) / "cleanup_verification.json").write_text(json.dumps(cleanup), encoding="utf-8")
            return stop, cleanup

        patches = [
            # The formal entry checks uiautomator2 import in device preflight; device stage
            # functions are patched here, so provide a stub when running under Anaconda.
            mock.patch.dict(sys.modules, {"uiautomator2": types.ModuleType("uiautomator2")}),
            mock.patch.object(dr, "REPO_ROOT", tmp),
            mock.patch.object(dr, "apply_ime_environment", fake_apply),
            mock.patch.object(dr, "read_ime_state", fake_read_ime),
            mock.patch.object(dr, "restore_ime_environment", fake_restore),
            mock.patch.object(dr, "launch_emulator", fake_launch),
            mock.patch.object(dr, "wait_for_boot", fake_wait),
            mock.patch.object(dr, "verify_avd_name", lambda *a, **k: {"avd_name": "Pixel_9"}),
            mock.patch.object(dr, "install_apk", fake_install),
            mock.patch.object(dr, "collect_profile", fake_collect),
            mock.patch.object(dr, "evaluate_profile_gate", fake_profile_gate),
            mock.patch.object(dr, "capture_device_state", fake_capture),
            mock.patch.object(dr, "run_reset_child", fake_reset),
            mock.patch.object(dr, "run_replayer_child", fake_replay),
            mock.patch.object(dr, "_stop_and_verify_cleanup", fake_cleanup),
            mock.patch.object(dr, "adb_devices", lambda *a, **k: (types.SimpleNamespace(returncode=0, stdout="", stderr=""), [])),
            mock.patch.object(dr, "port_in_use", lambda port: False),
        ]
        started = [p.start() for p in patches]
        try:
            rc = dr.main([
                "--version", "8.1", "--execute", "--run-id", run_id,
                "--package-cache-dir", str(UPLOADED.parent),
                "--candidate-keep", str(candidate_keep_path),
                "--baseline-profile", str(BASELINE),
                "--run-dir", str(run_dir),
                "--oracle-contract", str(CONTRACT),
                "--reference-reset-xml", str(REFERENCE),
            ] + (["--attempt-note", "LT-WO-15E offline 5-event negative control"] if negative_5event else []) + (["--task", task] if task is not None else []))
        finally:
            for p in reversed(patches):
                p.stop()
        return rc, run_dir

    def _rewrite_for_backend(self, child_run_dir: Path, *, backend_id: str = "lt12c_backend_sim"):
        """Simulate LocalReplayAdapter copy+rewrite, then validate with backend."""
        child_run_dir = Path(child_run_dir)
        backend_dir = self.tmp / backend_id
        backend_dir.mkdir(parents=True, exist_ok=False)
        replay_dir = backend_dir / "replay"
        replay_dir.mkdir(parents=True)
        child_manifest = backend_dir / "manifest.json"
        child_manifest.write_text(json.dumps({"run_id": backend_id}), encoding="utf-8")
        root_request = backend_dir / "request.json"
        root_request.write_text(json.dumps({"backend": "root-request", "run_id": backend_id}), encoding="utf-8")
        root_sha = _sha256(root_request)

        renames = {"manifest.json": "device_manifest.json", "replayer_stdout.log": "replay_stdout.log"}

        def map_rel(rel: str) -> str:
            return "replay/" + renames.get(rel, rel)

        for src in sorted(child_run_dir.rglob("*")):
            if src.is_dir():
                continue
            rel = src.relative_to(child_run_dir).as_posix()
            if rel == "replay-result-1.json":
                continue
            target = backend_dir / map_rel(rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, target)

        result = json.loads((child_run_dir / "replay-result-1.json").read_text(encoding="utf-8"))
        rewritten = copy.deepcopy(result)
        rewritten["run_id"] = backend_id
        ev = rewritten["evidence"]
        ev["run_dir"] = str(backend_dir)
        for field in replay_validation.EVIDENCE_PATH_FIELDS:
            if ev.get(field) is not None:
                ev[field] = map_rel(ev[field])
        for item in ev.get("files") or []:
            original = item["path"]
            mapped = map_rel(original)
            copied = backend_dir / mapped
            item["path"] = mapped
            item["sha256"] = _sha256(copied)
            item["bytes"] = copied.stat().st_size

        def rewrite_evidence_paths(value):
            if isinstance(value, dict):
                for key, item in list(value.items()):
                    if key == "evidence_path" and isinstance(item, str):
                        value[key] = map_rel(item)
                    else:
                        rewrite_evidence_paths(item)
            elif isinstance(value, list):
                for item in value:
                    rewrite_evidence_paths(item)

        for field in ("violation_details", "extra_violations", "unresolved_events", "skipped_events", "precondition_missing_events"):
            rewrite_evidence_paths(rewritten.get(field))

        backend_manifest = {
            "run_id": backend_id,
            "device_profile_hash": dr.BASELINE_PROFILE_HASH,
            "request": {"sha256": root_sha},
            "replay": {
                "adapter": {"kind": "device-subprocess", "name": "local-device-replay-adapter", "is_mock": False},
                "require_device_profile": True,
                "root_request_sha256": root_sha,
            },
            "inputs": {"source_package": {"steps_log_sha256": result["hashes"]["source_trace_sha256"]}},
            "normalized_sha256": result["hashes"].get("normalized_trace_sha256"),
        }
        validation = replay_validation.validate_replay_result(
            rewritten,
            run_dir=backend_dir,
            manifest=backend_manifest,
            run_id=backend_id,
            expected_device_profile_hash=dr.BASELINE_PROFILE_HASH,
            allow_oracle_verdict=True,
            require_device_profile=True,
        )
        return rewritten, validation


@unittest.skipUnless(AVAILABLE, "uploaded package/LT-12B v2 artifacts not present")
class OfflineFormalFlowTests(OfflineFormalFlowBase):
    def test_success_flow_and_backend_ingest_validation(self):
        rc, run_dir = self._run_flow()
        self.assertEqual(rc, 0, "schema-valid positive result should be ingestible (exit 0)")
        result = json.loads((run_dir / "replay-result-1.json").read_text(encoding="utf-8"))
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        request = json.loads((run_dir / "request.json").read_text(encoding="utf-8"))
        summary = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
        schema_report = json.loads((run_dir / "replay-result-1.schema_validation.json").read_text(encoding="utf-8"))
        binding = json.loads((run_dir / "clean_reset_binding_validation.json").read_text(encoding="utf-8"))
        gate = json.loads((run_dir / "pre_replay_gate.json").read_text(encoding="utf-8"))
        # LT-WO-15E: default task is neutral and consistent across all four run labels.
        self.assertEqual(request["task"], "LLM-TR")
        self.assertEqual(manifest["task"], "LLM-TR")
        self.assertEqual(summary["task"], "LLM-TR")
        self.assertEqual(binding["task"], "LLM-TR")
        self.assertEqual(summary["clean_reset_contract_precheck"]["task"], "LLM-TR")
        self.assertEqual(summary["clean_reset_binding"]["task"], "LLM-TR")
        for name, payload in (("request", request), ("manifest", manifest), ("summary", summary), ("binding", binding), ("result", result), ("raw", json.loads((run_dir / "oracle_result.json").read_text(encoding="utf-8")))):
            text = json.dumps(payload, ensure_ascii=False)
            self.assertNotIn("LT-WO-12C", text, name)
            self.assertNotIn("LT-WO-12B", text, name)
            self.assertNotIn("lt-wo-12c", text, name)
        self.assertEqual(self.calls, {"launch": 1, "reset": 1, "replay": 1, "stop": 1, "ime_restore": 1})
        self.assertEqual(schema_report["result"], "PASS")
        self.assertTrue(schema_report["schema_valid"])
        self.assertTrue(schema_report["evidence_paths_valid"])
        self.assertEqual(result["execution_status"], "COMPLETED")
        self.assertEqual(result["oracle_status"], "TARGET_VIOLATION")
        self.assertIs(result["target_reproduced"], True)
        self.assertEqual(len(result["violation_details"]), 1)
        v = result["violation_details"][0]
        self.assertEqual(v["observed"], "f}&(")
        self.assertEqual(v["expected"], "f}&(<%xW")
        self.assertEqual(v["step"], 38)
        self.assertEqual(v["evidence_path"], "xml/replay_after.xml")
        self.assertEqual(result["unresolved_events"], [])
        self.assertEqual(result["evidence"]["device_profile"], "device_profile_baseline.json")
        self.assertEqual(result["evidence"]["request"], "request.json")
        self.assertEqual(result["evidence"]["candidate_trace"], "candidate.jsonl")
        self.assertTrue(binding["valid"])
        self.assertEqual(binding["observed_titles"], ["alpha", "beta", "gamma"])
        self.assertEqual(binding["target_row"]["title"], "beta")
        self.assertTrue(gate["gate_passed"])
        self.assertEqual(gate["ime_after_reset"]["show_ime_observer"], 2)
        self.assertTrue(gate["ime_ready_after_reset"])
        self.assertTrue(manifest["ime_environment"]["recorded"])
        self.assertTrue(manifest["ime_environment"]["restored"])
        self.assertTrue(manifest["cleanup"]["clean"])
        self.assertEqual(manifest["legacy_replayer_result"]["bug_reproduced"], True)
        self.assertTrue(manifest["legacy_replayer_result"]["legacy_only"])
        self.assertFalse(manifest["legacy_replayer_result"]["oracle_authority"])
        self.assertNotIn("bug_reproduced", result)
        self.assertEqual(manifest["oracle_selection_mode"], "completed_oracle")
        self.assertEqual(manifest["mock_candidate"], True)
        self.assertEqual(manifest["candidate_trace_sha256"], dr.CANDIDATE_TRACE_SHA256)
        self.assertEqual(manifest["candidate_line_count"], 6)
        self.assertEqual(manifest["candidate_action_count"], 4)
        self.assertEqual(result["hashes"]["candidate_trace_sha256"], dr.CANDIDATE_TRACE_SHA256)
        self.assertEqual(result["hashes"]["vc_sha256"], _sha256(CONTRACT))
        self.assertEqual(manifest["replayer_legacy_vc_sha256"], "c03da2cc69158913d18469a97d7cf9cf25b5800d682d1e4aa93b7603c4323be4")
        self.assertEqual(result["hashes"]["device_profile_hash"], dr.BASELINE_PROFILE_HASH)
        # Backend ingestion: copy under replay/, rewrite paths/run_id, validate with backend rules.
        rewritten, validation = self._rewrite_for_backend(run_dir)
        self.assertTrue(validation["valid"], [e.get("code") for e in validation.get("errors") or []])
        self.assertEqual(validation["status"], "PASS")
        self.assertEqual(rewritten["run_id"], "lt12c_backend_sim")
        self.assertEqual(rewritten["evidence"]["device_profile"], "replay/device_profile_baseline.json")
        self.assertEqual(rewritten["evidence"]["request"], "replay/request.json")
        self.assertEqual(rewritten["evidence"]["manifest"], "replay/device_manifest.json")
        self.assertEqual(rewritten["evidence"]["replay_log"], "replay/replay_stdout.log")
        self.assertEqual(rewritten["execution_status"], "COMPLETED")
        self.assertEqual(rewritten["oracle_status"], "TARGET_VIOLATION")
        self.assertIs(rewritten["target_reproduced"], True)
        self.assertEqual(rewritten["violation_details"][0]["evidence_path"], "replay/xml/replay_after.xml")
        self.assertEqual([e["code"] for e in validation["errors"]], [])

    def test_clean_reset_gate_failure_stops_before_replayer_and_still_cleans_up(self):
        rc, run_dir = self._run_flow(after_fixture=FIXTURES / "clean_reset_perturb_row_order_prefix_moved.xml", run_id="lt12c_offline_gatefail")
        self.assertEqual(self.calls["reset"], 1)
        self.assertEqual(self.calls["replay"], 0, "Replayer must not start when clean-reset gate fails")
        self.assertEqual(self.calls["stop"], 1)
        self.assertEqual(self.calls["ime_restore"], 1)
        result = json.loads((run_dir / "replay-result-1.json").read_text(encoding="utf-8"))
        binding = json.loads((run_dir / "clean_reset_binding_validation.json").read_text(encoding="utf-8"))
        gate = json.loads((run_dir / "pre_replay_gate.json").read_text(encoding="utf-8"))
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        schema_report = json.loads((run_dir / "replay-result-1.schema_validation.json").read_text(encoding="utf-8"))
        self.assertEqual(schema_report["result"], "PASS")
        self.assertFalse(binding["valid"])
        self.assertFalse(gate["gate_passed"])
        self.assertIn("CLEAN_RESET_BINDING_FAILED", gate["failures"])
        self.assertEqual(result["execution_status"], "PRECONDITION_MISSING")
        self.assertEqual(result["oracle_status"], "NOT_EVALUABLE")
        self.assertIsNone(result["target_reproduced"])
        self.assertEqual(result["violation_details"], [])
        self.assertEqual(result["unresolved_events"], [])
        self.assertNotIn("TARGET_VIOLATION", json.dumps(result, ensure_ascii=False))
        self.assertTrue(manifest["cleanup"]["clean"])
        self.assertTrue(manifest["ime_environment"]["restored"])
        self.assertFalse((run_dir / "xml" / "replay_after.xml").exists())
        self.assertFalse((run_dir / "raw" / "replayer_result_v81.json").exists())
        self.assertEqual(rc, 0, "valid fail-closed result with clean cleanup is ingestible")

    def test_ime_not_ready_stops_before_reset_and_restores(self):
        rc, run_dir = self._run_flow(ime_ready=False, run_id="lt12c_offline_imefail")
        self.assertEqual(self.calls["launch"], 1)
        self.assertEqual(self.calls["reset"], 0, "reset must not run when IME environment is not ready")
        self.assertEqual(self.calls["replay"], 0)
        self.assertEqual(self.calls["stop"], 1)
        self.assertEqual(self.calls["ime_restore"], 1)
        result = json.loads((run_dir / "replay-result-1.json").read_text(encoding="utf-8"))
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        schema_report = json.loads((run_dir / "replay-result-1.schema_validation.json").read_text(encoding="utf-8"))
        self.assertEqual(schema_report["result"], "PASS")
        self.assertEqual(result["execution_status"], "PRECONDITION_MISSING")
        self.assertEqual(result["oracle_status"], "NOT_EVALUABLE")
        self.assertIsNone(result["target_reproduced"])
        self.assertEqual(result["violation_details"], [])
        self.assertTrue(manifest["cleanup"]["clean"])
        self.assertTrue(manifest["ime_environment"]["restored"])
        self.assertFalse((run_dir / "clean_reset_binding_validation.json").exists())
        self.assertFalse((run_dir / "pre_replay_gate.json").exists())
        self.assertEqual(rc, 0, "valid fail-closed result with clean cleanup is ingestible")

    def test_five_event_negative_control_flow(self):
        rc, run_dir = self._run_flow(negative_5event=True, run_id="lt13_offline_negative", task="LT-WO-15E")
        self.assertEqual(self.calls, {"launch": 1, "reset": 1, "replay": 1, "stop": 1, "ime_restore": 1})
        result = json.loads((run_dir / "replay-result-1.json").read_text(encoding="utf-8"))
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        request = json.loads((run_dir / "request.json").read_text(encoding="utf-8"))
        summary = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
        raw = json.loads((run_dir / "oracle_result.json").read_text(encoding="utf-8"))
        schema_report = json.loads((run_dir / "replay-result-1.schema_validation.json").read_text(encoding="utf-8"))
        binding = json.loads((run_dir / "clean_reset_binding_validation.json").read_text(encoding="utf-8"))
        gate = json.loads((run_dir / "pre_replay_gate.json").read_text(encoding="utf-8"))
        self.assertEqual(schema_report["result"], "PASS")
        self.assertTrue(binding["valid"])
        self.assertTrue(gate["gate_passed"])
        # LT-WO-15E explicit task propagation: request/manifest/summary/binding agree and carry no legacy tags.
        self.assertEqual(request["task"], "LT-WO-15E")
        self.assertEqual(manifest["task"], "LT-WO-15E")
        self.assertEqual(summary["task"], "LT-WO-15E")
        self.assertEqual(binding["task"], "LT-WO-15E")
        self.assertEqual(summary["clean_reset_contract_precheck"]["task"], "LT-WO-15E")
        self.assertEqual(summary["clean_reset_binding"]["task"], "LT-WO-15E")
        self.assertEqual(raw["target_binding"]["status"], "RENAME_DIALOG_OPEN")
        self.assertIs(raw["target_binding"]["dialog_open"], True)
        suppressed = raw["candidate_policy"]["suppressed_original_findings"]
        self.assertGreaterEqual(len(suppressed), 1)
        self.assertEqual(len(suppressed), raw["candidate_policy"]["original_finding_count_suppressed"])
        for key in ("code", "step", "event_id", "pbt_id", "observed", "expected", "evidence_path"):
            self.assertIn(key, suppressed[0])
        for name, payload in (("request", request), ("manifest", manifest), ("summary", summary), ("binding", binding), ("result", result), ("raw", raw)):
            text = json.dumps(payload, ensure_ascii=False)
            self.assertNotIn("LT-WO-12C", text, name)
            self.assertNotIn("LT-WO-12B", text, name)
            self.assertNotIn("lt-wo-12c", text, name)
        # Mandatory LT-WO-13 negative-control verdict:
        self.assertEqual(result["execution_status"], "COMPLETED")
        self.assertEqual(result["oracle_status"], "PRECONDITION_MISSING")
        self.assertIsNone(result["target_reproduced"])
        self.assertEqual(result["violation_details"], [])
        self.assertEqual(result["unresolved_events"], [])
        self.assertEqual(len(result["skipped_events"]), 2)
        self.assertEqual(result["input_event_count"], 5)
        self.assertEqual(result["input_action_count"], 3)
        self.assertEqual(result["actual_action_count"], 3)
        self.assertNotIn("bug_reproduced", result)
        self.assertNotIn("TARGET_VIOLATION", json.dumps(result, ensure_ascii=False))
        pre = result.get("precondition_missing_events") or []
        self.assertEqual(len(pre), 1)
        self.assertEqual(pre[0]["event_id"], "wiki_rename102_v2-line-000038")
        self.assertEqual(pre[0]["reason"]["code"], "TARGET_ACTION_NOT_IN_CANDIDATE")
        self.assertIs(pre[0]["reason"]["target_action_present_in_candidate"], False)
        self.assertEqual(pre[0]["reason"]["missing_target_action_event_id"], "wiki_rename102_v2-line-000037")
        self.assertIs(pre[0]["reason"]["dialog_open"], True)
        self.assertEqual(pre[0]["reason"]["binding_status"], "RENAME_DIALOG_OPEN")
        self.assertEqual(pre[0]["reason"]["evidence_path"], "xml/replay_after.xml")
        # Raw independent Oracle: empty violation_details + retained observation/binding + candidate policy.
        self.assertEqual(raw["oracle_status"], "PRECONDITION_MISSING")
        self.assertIsNone(raw["target_reproduced"])
        self.assertEqual(raw["violation_details"], [])
        self.assertIs(raw["target_action_present_in_candidate"], False)
        self.assertIs(raw["candidate_policy"]["violation_details_suppressed"], True)
        self.assertTrue(raw["target_binding"]["dialog_open"])
        self.assertFalse(manifest["target_action_present_in_candidate"])
        self.assertFalse(request["target_action_present_in_candidate"])
        self.assertEqual(manifest["target_action_present_in_candidate"], False)
        self.assertEqual(manifest["oracle_selection_mode"], "candidate_missing_target_action_fail_closed")
        self.assertEqual(manifest["candidate_line_count"], 5)
        self.assertEqual(manifest["candidate_action_count"], 3)
        self.assertEqual(manifest["candidate_lines"], [33, 34, 35, 36, 38])
        self.assertEqual(request["candidate_event_count"], 5)
        self.assertEqual(request["candidate_action_count"], 3)
        self.assertEqual(request["candidate_lines"], [33, 34, 35, 36, 38])
        self.assertEqual(request["target_action_id"], "wiki_rename102_v2-line-000037")
        # Dialog still open in replay_after; Saved-page rows are alpha/beta/gamma in reset-after & behind dialog.
        root = ET.parse(run_dir / "xml" / "replay_after.xml").getroot()
        dialog_ids = [n.attrib.get("resource-id") for n in root.iter() if n.attrib.get("resource-id") in ("org.wikipedia.alpha:id/text_input", "org.wikipedia.alpha:id/secondary_text_input", "android:id/button1", "android:id/button2")]
        self.assertIn("org.wikipedia.alpha:id/text_input", dialog_ids)
        self.assertIn("android:id/button1", dialog_ids)
        replay_rows = [n.attrib.get("text") for n in root.iter() if n.attrib.get("resource-id") == "org.wikipedia.alpha:id/item_title"]
        self.assertEqual(replay_rows, [], "dialog window accessibility XML exposes no Saved-page rows")
        reset_rows = [n.attrib.get("text") for n in ET.parse(run_dir / "reset" / "after.xml").getroot().iter() if n.attrib.get("resource-id") == "org.wikipedia.alpha:id/item_title"]
        self.assertEqual(reset_rows, ["alpha", "beta", "gamma"])
        saved = manifest["saved_page_state"]
        self.assertEqual(saved["reset_after_rows"], ["alpha", "beta", "gamma"])
        self.assertEqual(saved["expected_underlying_rows"], ["alpha", "beta", "gamma"])
        self.assertEqual(saved["replay_after_xml_rows"], [])
        self.assertIs(saved["replay_after_dialog_open"], True)
        self.assertTrue((run_dir / "reset" / "after.xml").is_file())
        self.assertTrue((run_dir / "screenshots" / "replay_after.png").is_file())
        self.assertEqual(request["saved_page_state"]["reset_after_rows"], ["alpha", "beta", "gamma"])
        self.assertIs(manifest["legacy_replayer_result"]["bug_reproduced"], False)
        self.assertTrue(manifest["legacy_replayer_result"]["legacy_only"])
        self.assertFalse(manifest["legacy_replayer_result"]["oracle_authority"])
        # Backend ingestion of the negative-control result.
        rewritten, validation = self._rewrite_for_backend(run_dir, backend_id="lt13_backend_sim")
        self.assertTrue(validation["valid"], [e.get("code") for e in validation.get("errors") or []])
        self.assertEqual(validation["status"], "PASS")
        self.assertEqual(rewritten["execution_status"], "COMPLETED")
        self.assertEqual(rewritten["oracle_status"], "PRECONDITION_MISSING")
        self.assertIsNone(rewritten["target_reproduced"])
        self.assertEqual(rewritten["violation_details"], [])
        self.assertEqual(rc, 0)

    def test_invalid_candidate_is_rejected_before_device_launch(self):
        keep = self.tmp / "empty_keep.json"
        keep.write_text(json.dumps({"keep": [], "mock_run": True}), encoding="utf-8")
        run_id = "lt12c_offline_badcandidate"
        run_dir = self.tmp / "runs" / run_id
        calls = {"launch": 0}

        def must_not_launch(*a, **k):
            calls["launch"] += 1
            raise AssertionError("device launch must not be called for an invalid candidate")

        with mock.patch.object(dr, "REPO_ROOT", self.tmp), mock.patch.object(dr, "launch_emulator", must_not_launch):
            rc = dr.main([
                "--version", "8.1", "--execute", "--run-id", run_id,
                "--package-cache-dir", str(UPLOADED.parent),
                "--candidate-keep", str(keep),
                "--baseline-profile", str(BASELINE),
                "--run-dir", str(run_dir),
                "--oracle-contract", str(CONTRACT),
                "--reference-reset-xml", str(REFERENCE),
            ])
        self.assertEqual(rc, 2)
        self.assertEqual(calls["launch"], 0)
        self.assertTrue((run_dir / "summary.json").is_file())
        summary = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["status"], "CANDIDATE_REJECTED")
        self.assertEqual(summary["failure"]["code"], "CANDIDATE_KEEP_EMPTY")
        self.assertFalse((run_dir / "replay-result-1.json").exists())


@unittest.skipUnless((REAL_RUN / "replay-result-1.json").is_file(), "LT-12C real smoke artifacts not present")
class RealLT12CSmokeArtifactTests(OfflineFormalFlowBase):
    def test_real_smoke_verdict_evidence_ime_cleanup_and_backend_ingest(self):
        result = json.loads((REAL_RUN / "replay-result-1.json").read_text(encoding="utf-8"))
        manifest = json.loads((REAL_RUN / "manifest.json").read_text(encoding="utf-8"))
        request = json.loads((REAL_RUN / "request.json").read_text(encoding="utf-8"))
        schema_report = json.loads((REAL_RUN / "replay-result-1.schema_validation.json").read_text(encoding="utf-8"))
        binding = json.loads((REAL_RUN / "clean_reset_binding_validation.json").read_text(encoding="utf-8"))
        gate = json.loads((REAL_RUN / "pre_replay_gate.json").read_text(encoding="utf-8"))
        cleanup = json.loads((REAL_RUN / "cleanup_verification.json").read_text(encoding="utf-8"))
        old_raw = json.loads((REAL_RUN / "raw" / "replayer_result_v81.json").read_text(encoding="utf-8"))
        self.assertEqual(schema_report["result"], "PASS")
        self.assertTrue(schema_report["schema_valid"])
        self.assertTrue(schema_report["evidence_paths_valid"])
        self.assertEqual(result["execution_status"], "COMPLETED")
        self.assertEqual(result["oracle_status"], "TARGET_VIOLATION")
        self.assertIs(result["target_reproduced"], True)
        self.assertEqual(result["unresolved_events"], [])
        self.assertEqual(result["extra_violations"], [])
        self.assertEqual(len(result["violation_details"]), 1)
        v = result["violation_details"][0]
        self.assertEqual(v["observed"], "f}&(")
        self.assertEqual(v["expected"], "f}&(<%xW")
        self.assertEqual(v["step"], 38)
        self.assertEqual(v["event_id"], "wiki_rename102_v2-line-000038")
        self.assertEqual(v["pbt_id"], "pbt-03")
        self.assertEqual(v["code"], "TITLE_TRUNCATED_PREFIX")
        self.assertEqual(v["evidence_path"], "xml/replay_after.xml")
        self.assertTrue((REAL_RUN / v["evidence_path"]).is_file())
        self.assertEqual(result["evidence"]["device_profile"], "device_profile_baseline.json")
        self.assertEqual(result["evidence"]["request"], "request.json")
        self.assertEqual(result["evidence"]["candidate_trace"], "candidate.jsonl")
        self.assertEqual(result["hashes"]["candidate_trace_sha256"], dr.CANDIDATE_TRACE_SHA256)
        self.assertEqual(result["hashes"]["device_profile_hash"], dr.BASELINE_PROFILE_HASH)
        self.assertEqual(result["hashes"]["vc_sha256"], _sha256(CONTRACT))
        self.assertEqual(result["input_event_count"], 6)
        self.assertEqual(result["input_action_count"], 4)
        self.assertEqual(result["actual_action_count"], 4)
        self.assertEqual(len(result["skipped_events"]), 2)
        self.assertEqual({e["reason"] for e in result["skipped_events"]}, {"PBT_BOUNDARY_ONLY"})
        self.assertNotIn("bug_reproduced", result)
        # Actual Saved-page evidence: alpha / f}&( / gamma, dialog closed, beta gone, row1 bound.
        root = ET.parse(REAL_RUN / "xml" / "replay_after.xml").getroot()
        titles = [n.attrib.get("text") for n in root.iter() if n.attrib.get("resource-id") == "org.wikipedia.alpha:id/item_title"]
        self.assertEqual(titles, ["alpha", "f}&(", "gamma"])
        self.assertEqual(sum(1 for n in root.iter() if n.attrib.get("resource-id") == "org.wikipedia.alpha:id/item_title"), 3)
        dialog_controls = [n.attrib.get("resource-id") for n in root.iter() if n.attrib.get("resource-id") in ("org.wikipedia.alpha:id/text_input", "org.wikipedia.alpha:id/secondary_text_input", "android:id/button1")]
        self.assertEqual(dialog_controls, [])
        target_containers = [n.attrib.get("bounds") for n in root.iter() if n.attrib.get("resource-id") == "org.wikipedia.alpha:id/item_title_container"]
        self.assertEqual(target_containers[1], "[42,1255][804,1312]")
        self.assertTrue((REAL_RUN / "screenshots" / "replay_after.png").is_file())
        # clean-reset binding + pre-replay gate + IME environment.
        self.assertTrue(binding["valid"])
        self.assertEqual(binding["observed_titles"], ["alpha", "beta", "gamma"])
        self.assertEqual(binding["target_row"]["title"], "beta")
        self.assertEqual(binding["target_row"]["title_bounds"], [42, 1255, 125, 1312])
        self.assertEqual(binding["target_row"]["container_bounds"], [42, 1255, 804, 1312])
        self.assertTrue(gate["gate_passed"])
        self.assertTrue(gate["clean_reset_binding_valid"])
        self.assertTrue(gate["ime_ready_after_reset"])
        self.assertEqual(gate["ime_after_reset"]["show_ime_observer"], 2)
        self.assertFalse(gate["ok_bounds_precheck"]["available"])
        self.assertTrue(gate["no_extra_ui_actions_before_replayer"])
        self.assertEqual(manifest["mock_candidate"], True)
        self.assertEqual(manifest["candidate_lines"], [33, 34, 35, 36, 37, 38])
        self.assertEqual(manifest["candidate_line_count"], 6)
        self.assertEqual(manifest["candidate_action_count"], 4)
        self.assertEqual(manifest["clean_reset_contract"]["sha256"], _sha256(CONTRACT))
        self.assertEqual(manifest["replayer_legacy_vc_sha256"], "c03da2cc69158913d18469a97d7cf9cf25b5800d682d1e4aa93b7603c4323be4")
        self.assertEqual(manifest["oracle_selection_mode"], "completed_oracle")
        self.assertTrue(manifest["ime_environment"]["recorded"])
        self.assertTrue(manifest["ime_environment"]["applied"])
        self.assertTrue(manifest["ime_environment"]["ready"])
        self.assertTrue(manifest["ime_environment"]["restored"])
        self.assertEqual(manifest["ime_environment"]["before"]["show_ime_with_hard_keyboard"], "0")
        self.assertEqual(manifest["ime_environment"]["before"]["default_input_method"], "com.github.uiautomator/.AdbKeyboard")
        self.assertEqual(manifest["ime_environment"]["after_apply"]["show_ime_with_hard_keyboard"], "1")
        self.assertEqual(manifest["ime_environment"]["after_apply"]["default_input_method"], ie.DESIRED_IME)
        self.assertEqual(manifest["ime_environment"]["after_restore"]["show_ime_with_hard_keyboard"], "0")
        self.assertEqual(manifest["ime_environment"]["after_restore"]["default_input_method"], "com.github.uiautomator/.AdbKeyboard")
        self.assertEqual(request["ime_plan"]["mode"], "gboard-show-ime")
        self.assertEqual(request["oracle_contract"]["sha256"], _sha256(CONTRACT))
        self.assertEqual(request["candidate_trace_sha256"], dr.CANDIDATE_TRACE_SHA256)
        self.assertEqual(request["candidate_event_count"], 6)
        self.assertEqual(request["candidate_action_count"], 4)
        self.assertTrue(request["ime_restore"]["restored"])
        self.assertTrue(manifest["cleanup"]["clean"])
        self.assertTrue(manifest["cleanup"]["ime_restored"])
        self.assertFalse(cleanup["port_5554_in_use"])
        self.assertEqual(cleanup["adb_serials"], [])
        self.assertEqual(cleanup["emulator_qemu_processes_after"], [])
        self.assertEqual(cleanup["emulator_stop"]["status"], "stopped")
        # Legacy raw bug_reproduced is preserved only as legacy metadata.
        self.assertIs(old_raw.get("bug_reproduced"), True)
        self.assertIn("TRUNCATED on Saved page", json.dumps(old_raw.get("violation_details"), ensure_ascii=False))
        self.assertEqual(manifest["legacy_replayer_result"]["bug_reproduced"], True)
        self.assertTrue(manifest["legacy_replayer_result"]["legacy_only"])
        self.assertFalse(manifest["legacy_replayer_result"]["oracle_authority"])
        # Backend ingestion: copy under replay/, rewrite paths/run_id, validate with backend rules.
        rewritten, validation = self._rewrite_for_backend(REAL_RUN, backend_id="lt12c_real_backend_sim")
        self.assertTrue(validation["valid"], [e.get("code") for e in validation.get("errors") or []])
        self.assertEqual(validation["status"], "PASS")
        self.assertEqual(rewritten["execution_status"], "COMPLETED")
        self.assertEqual(rewritten["oracle_status"], "TARGET_VIOLATION")
        self.assertIs(rewritten["target_reproduced"], True)
        self.assertEqual(rewritten["run_id"], "lt12c_real_backend_sim")
        self.assertEqual(rewritten["evidence"]["device_profile"], "replay/device_profile_baseline.json")
        self.assertEqual(rewritten["evidence"]["request"], "replay/request.json")
        self.assertEqual(rewritten["evidence"]["manifest"], "replay/device_manifest.json")
        self.assertEqual([e["code"] for e in validation["errors"]], [])


@unittest.skipUnless((REAL_LT13_RUN / "replay-result-1.json").is_file(), "LT-13 real negative-control artifacts not present")
class RealLT13NegativeControlArtifactTests(OfflineFormalFlowBase):
    def test_real_negative_control_verdict_evidence_and_backend_ingest(self):
        result = json.loads((REAL_LT13_RUN / "replay-result-1.json").read_text(encoding="utf-8"))
        manifest = json.loads((REAL_LT13_RUN / "manifest.json").read_text(encoding="utf-8"))
        request = json.loads((REAL_LT13_RUN / "request.json").read_text(encoding="utf-8"))
        raw = json.loads((REAL_LT13_RUN / "oracle_result.json").read_text(encoding="utf-8"))
        schema_report = json.loads((REAL_LT13_RUN / "replay-result-1.schema_validation.json").read_text(encoding="utf-8"))
        binding = json.loads((REAL_LT13_RUN / "clean_reset_binding_validation.json").read_text(encoding="utf-8"))
        gate = json.loads((REAL_LT13_RUN / "pre_replay_gate.json").read_text(encoding="utf-8"))
        cleanup = json.loads((REAL_LT13_RUN / "cleanup_verification.json").read_text(encoding="utf-8"))
        old_raw = json.loads((REAL_LT13_RUN / "raw" / "replayer_result_v81.json").read_text(encoding="utf-8"))
        self.assertEqual(schema_report["result"], "PASS")
        self.assertTrue(schema_report["schema_valid"])
        self.assertTrue(schema_report["evidence_paths_valid"])
        # Required LT-WO-13 outcome.
        self.assertEqual(result["execution_status"], "COMPLETED")
        self.assertEqual(result["oracle_status"], "PRECONDITION_MISSING")
        self.assertIsNone(result["target_reproduced"])
        self.assertEqual(result["violation_details"], [])
        self.assertEqual(result["unresolved_events"], [])
        self.assertEqual(len(result["skipped_events"]), 2)
        self.assertEqual(result["input_event_count"], 5)
        self.assertEqual(result["input_action_count"], 3)
        self.assertEqual(result["actual_action_count"], 3)
        self.assertNotIn("bug_reproduced", result)
        self.assertNotIn("TARGET_VIOLATION", json.dumps(result, ensure_ascii=False))
        self.assertNotIn("NOT_REPRODUCED", json.dumps(result, ensure_ascii=False))
        self.assertNotIn("EXECUTION_UNRESOLVED", json.dumps(result, ensure_ascii=False))
        self.assertNotIn("NOT_EVALUABLE", json.dumps(result, ensure_ascii=False))
        pre = result.get("precondition_missing_events") or []
        self.assertEqual(len(pre), 1)
        self.assertEqual(pre[0]["event_id"], "wiki_rename102_v2-line-000038")
        self.assertEqual(pre[0]["reason"]["code"], "TARGET_ACTION_NOT_IN_CANDIDATE")
        self.assertIs(pre[0]["reason"]["target_action_present_in_candidate"], False)
        self.assertEqual(pre[0]["reason"]["missing_target_action_event_id"], "wiki_rename102_v2-line-000037")
        self.assertTrue(pre[0]["reason"]["dialog_open"])
        self.assertEqual(pre[0]["reason"]["evidence_path"], "xml/replay_after.xml")
        # Candidate is exactly the 5-event keep (33,34,35,36,38), 3 actions.
        self.assertEqual(manifest["mock_candidate"], True)
        self.assertEqual(manifest["candidate_line_count"], 5)
        self.assertEqual(manifest["candidate_action_count"], 3)
        self.assertEqual(manifest["candidate_lines"], [33, 34, 35, 36, 38])
        self.assertEqual(manifest["candidate_trace_sha256"], "05ac8e26ab5eaccd2973b4ef3f8fd774d88270e6ece0259d90e092b38f7d4be8")
        self.assertFalse(manifest["target_action_present_in_candidate"])
        self.assertFalse(request["target_action_present_in_candidate"])
        self.assertFalse(raw["target_action_present_in_candidate"])
        self.assertEqual(request["target_action_id"], "wiki_rename102_v2-line-000037")
        self.assertEqual(manifest["oracle_selection_mode"], "candidate_missing_target_action_fail_closed")
        # Raw Oracle: empty violation_details, retained dialog-open observation/binding, suppression policy recorded.
        self.assertEqual(raw["oracle_status"], "PRECONDITION_MISSING")
        self.assertIsNone(raw["target_reproduced"])
        self.assertEqual(raw["violation_details"], [])
        self.assertIs(raw["candidate_policy"]["violation_details_suppressed"], True)
        self.assertTrue(raw["target_binding"]["dialog_open"])
        self.assertEqual(raw["target_binding"]["status"], "RENAME_DIALOG_OPEN")
        self.assertEqual(raw["target_binding"]["action_target"]["hit_matches_expected_target"], True)
        self.assertEqual(raw["post_state_observation"]["name_input"]["text"], "f}&(<%xW")
        # Replay-after: dialog open; underlying Saved-page rows remain reset-after alpha/beta/gamma.
        root = ET.parse(REAL_LT13_RUN / "xml" / "replay_after.xml").getroot()
        dialog_ids = [n.attrib.get("resource-id") for n in root.iter() if n.attrib.get("resource-id") in ("org.wikipedia.alpha:id/text_input", "org.wikipedia.alpha:id/secondary_text_input", "android:id/button1", "android:id/button2")]
        self.assertIn("org.wikipedia.alpha:id/text_input", dialog_ids)
        self.assertIn("android:id/button1", dialog_ids)
        self.assertEqual(dialog_ids.count("android:id/button1"), 1)
        replay_rows = [n.attrib.get("text") for n in root.iter() if n.attrib.get("resource-id") == "org.wikipedia.alpha:id/item_title"]
        self.assertEqual(replay_rows, [], "dialog-window accessibility XML exposes no Saved-page rows")
        reset_rows = [n.attrib.get("text") for n in ET.parse(REAL_LT13_RUN / "reset" / "after.xml").getroot().iter() if n.attrib.get("resource-id") == "org.wikipedia.alpha:id/item_title"]
        self.assertEqual(reset_rows, ["alpha", "beta", "gamma"])
        saved = manifest["saved_page_state"]
        self.assertEqual(saved["reset_after_rows"], ["alpha", "beta", "gamma"])
        self.assertEqual(saved["expected_underlying_rows"], ["alpha", "beta", "gamma"])
        self.assertEqual(saved["replay_after_xml_rows"], [])
        self.assertIs(saved["replay_after_dialog_open"], True)
        self.assertTrue((REAL_LT13_RUN / "reset" / "after.xml").is_file())
        self.assertTrue((REAL_LT13_RUN / "screenshots" / "replay_after.png").is_file())
        self.assertTrue(binding["valid"])
        self.assertEqual(binding["observed_titles"], ["alpha", "beta", "gamma"])
        self.assertTrue(gate["gate_passed"])
        self.assertEqual(gate["ime_after_reset"]["show_ime_observer"], 2)
        self.assertTrue(manifest["ime_environment"]["restored"])
        self.assertEqual(manifest["ime_environment"]["after_restore"]["show_ime_with_hard_keyboard"], "0")
        # Legacy raw NOT_REPRODUCED is legacy-only; independent Oracle verdict is PRE, not NOT_REPRODUCED.
        self.assertIs(old_raw["bug_reproduced"], False)
        self.assertEqual(old_raw["verdict_kind"], "not_reproduced")
        self.assertEqual(old_raw["total_events"], 5)
        self.assertEqual(old_raw["ok"], 3)
        self.assertIs(manifest["legacy_replayer_result"]["bug_reproduced"], False)
        self.assertTrue(manifest["legacy_replayer_result"]["legacy_only"])
        self.assertFalse(manifest["legacy_replayer_result"]["oracle_authority"])
        # Cleanup and backend ingestion.
        self.assertTrue(cleanup["clean"])
        self.assertTrue(cleanup["ime_restored"])
        self.assertEqual(cleanup["adb_serials"], [])
        self.assertFalse(cleanup["port_5554_in_use"])
        self.assertEqual(cleanup["emulator_qemu_processes_after"], [])
        rewritten, validation = self._rewrite_for_backend(REAL_LT13_RUN, backend_id="lt13_real_backend_sim")
        self.assertTrue(validation["valid"], [e.get("code") for e in validation.get("errors") or []])
        self.assertEqual(validation["status"], "PASS")
        self.assertEqual(rewritten["execution_status"], "COMPLETED")
        self.assertEqual(rewritten["oracle_status"], "PRECONDITION_MISSING")
        self.assertIsNone(rewritten["target_reproduced"])
        self.assertEqual(rewritten["violation_details"], [])
        self.assertEqual(rewritten["evidence"]["request"], "replay/request.json")
        self.assertEqual(rewritten["evidence"]["device_profile"], "replay/device_profile_baseline.json")


if __name__ == "__main__":
    unittest.main()
