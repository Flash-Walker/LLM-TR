# -*- coding: utf-8 -*-
"""LT-WO-15B A tests: read-only D9 repeat-run comparison script (waiting + pair).

These tests never start a device/Replayer, never POST to a backend, and never
write to existing runs/uploads.  A local fake HTTP server (GET only; backed by
the captured LT-14 API evidence + real read-only stage-B run files) exercises
the waiting smoke; pure helpers exercise MATCH/MISMATCH/interrupted-B logic.
"""
from __future__ import annotations

import copy
import hashlib
import http.server
import importlib.util
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.parse import unquote, urlsplit

REPO_ROOT = Path(__file__).resolve().parents[1]
WEB = REPO_ROOT / "web"
DOCS = WEB / "docs" / "verify"
SCRIPT = DOCS / "lt15_repeat_compare.py"
EVIDENCE = DOCS / "lt14_api_evidence.json"
LT14_MANIFEST = DOCS / "lt14_file_hashes.json"
RUN_A = "lt11c_stage_b_real_v1"
# LT-WO-15E: default second run is now the accepted repeat #3 (v3); the failed
# LT-WO-15B v2 run/screenshot evidence remains archived unchanged.
RUN_B = "lt15_repeat_real_v3"
RUN_A_DIR = REPO_ROOT / "runs" / RUN_A


def load_module():
    spec = importlib.util.spec_from_file_location("lt15_repeat_compare", str(SCRIPT))
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class FakeReadOnlyServer:
    """Minimal GET-only API double backed by LT-14 evidence + stage-B files."""

    def __init__(self, mode: str = "waiting") -> None:
        self.mode = mode
        self.requests = []
        self.evidence = json.loads(EVIDENCE.read_text(encoding="utf-8"))
        self.server = None
        self.thread = None
        self.base_url = ""
        self._start()

    def _start(self) -> None:
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):  # noqa: D401
                return

            def _send(self, status: int, body: bytes, content_type: str = "application/json; charset=utf-8") -> None:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):  # noqa: N802
                path = urlsplit(self.path).path
                outer.requests.append({"method": "GET", "path": path})
                if path == "/api/health":
                    body = copy.deepcopy(outer.evidence["health"]["body"])
                    # LT-WO-15E strict read-only observer gate fields.
                    body["read_only"] = True
                    body["auto_recover_replay"] = False
                    body["runs_root"] = str(RUN_A_DIR.parent)
                    body["runs_root_lock"] = {
                        "mode": "read-only-observer",
                        "held": False,
                        "lock_path": str(RUN_A_DIR.parent / ".runs.llm-tr-backend.lock"),
                        "read_only_observer": True,
                    }
                    body["write_policy"] = "read-only (GET/HEAD only; no lock, no staging cleanup, no recovery, no worker)"
                    if outer.mode == "configured":
                        body["read_only"] = False
                        body["auto_recover_replay"] = True
                        body["runs_root_lock"] = {"mode": "exclusive-writer", "held": True, "read_only_observer": False}
                        body["replay_adapter_configured"] = True
                        body["launch_options"] = {"replay_adapter": "local-device", "allow_real_device": False, "allow_oracle_verdict": False}
                    elif outer.mode == "old_health":
                        # Legacy read-only backend without the three explicit gate fields.
                        for key in ("read_only", "auto_recover_replay", "runs_root_lock", "runs_root", "write_policy"):
                            body.pop(key, None)
                    elif outer.mode == "wrong_lock":
                        body["runs_root_lock"] = {"mode": "exclusive-writer", "held": False}
                    elif outer.mode == "auto_recover":
                        body["auto_recover_replay"] = True
                    return self._send(200, json.dumps(body, ensure_ascii=False).encode("utf-8"))
                if path == "/api/runs":
                    return self._send(200, json.dumps(outer.evidence["runs"]["body"], ensure_ascii=False).encode("utf-8"))
                if path == "/api/runs/%s" % RUN_A:
                    return self._send(200, json.dumps(outer.evidence["run"][RUN_A]["body"], ensure_ascii=False).encode("utf-8"))
                if path == "/api/runs/%s/result" % RUN_A:
                    return self._send(200, json.dumps(outer.evidence["result"][RUN_A]["body"], ensure_ascii=False).encode("utf-8"))
                if path == "/api/runs/%s/replay-result" % RUN_A:
                    return self._send(200, json.dumps(outer.evidence["replay_result"][RUN_A]["body"], ensure_ascii=False).encode("utf-8"))
                prefix = "/api/runs/%s/artifacts/" % RUN_A
                if path.startswith(prefix):
                    rel = unquote(path[len(prefix):])
                    target = (RUN_A_DIR / rel).resolve()
                    try:
                        target.relative_to(RUN_A_DIR.resolve())
                    except ValueError:
                        return self._send(400, b'{"detail":"bad path"}')
                    if target.is_file():
                        raw = target.read_bytes()
                        ctype = "image/png" if rel.endswith(".png") else ("application/json; charset=utf-8" if rel.endswith(".json") else "application/octet-stream")
                        return self._send(200, raw, ctype)
                    return self._send(404, b'{"detail":"artifact not found"}')
                if path.startswith("/api/runs/%s" % RUN_B):
                    return self._send(404, json.dumps({"detail": {"code": "RUN_NOT_FOUND", "message": "run '%s' not found" % RUN_B, "run_id": RUN_B, "package_id": None, "details": None}}, ensure_ascii=False).encode("utf-8"))
                return self._send(404, json.dumps({"detail": {"code": "NOT_FOUND", "message": path}}).encode("utf-8"))

            def do_POST(self):  # noqa: N802
                outer.requests.append({"method": "POST", "path": self.path})
                return self._send(405, b'{"detail":"POST not allowed in read-only test double"}')

            def do_PUT(self):  # noqa: N802
                outer.requests.append({"method": "PUT", "path": self.path})
                return self._send(405, b'{"detail":"PUT not allowed in read-only test double"}')

            def do_DELETE(self):  # noqa: N802
                outer.requests.append({"method": "DELETE", "path": self.path})
                return self._send(405, b'{"detail":"DELETE not allowed in read-only test double"}')

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        host, port = self.server.server_address
        self.base_url = "http://%s:%s" % (host, port)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.server = None


class Lt15bCompareTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_module()

    def test_waiting_mode_read_only_smoke(self):
        server = FakeReadOnlyServer(mode="waiting")
        try:
            with tempfile.TemporaryDirectory() as tmp:
                out_json = Path(tmp) / "compare.json"
                out_md = Path(tmp) / "compare.md"
                proc = subprocess.run(
                    [sys.executable, "-X", "utf8", "-B", str(SCRIPT), "--base-url", server.base_url, "--output-json", str(out_json), "--output-md", str(out_md)],
                    cwd=str(REPO_ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
                )
                self.assertEqual(proc.returncode, 0, proc.stdout + "\n" + proc.stderr)
                report = json.loads(out_json.read_text(encoding="utf-8"))
                md = out_md.read_text(encoding="utf-8")
                self.assertEqual(report["schema"], "llm-tr-lt15-repeat-compare-1")
                self.assertEqual(report["status"], "WAITING_FOR_SECOND_RUN")
                self.assertTrue(report["read_only"]["all_get"])
                self.assertEqual(report["read_only"]["methods_used"], ["GET"])
                self.assertTrue(report["read_only"]["ok"])
                self.assertEqual(report["read_only"]["gate_errors"], [])
                gate = report["read_only"]["gate"]
                self.assertIs(gate["read_only"], True)
                self.assertIs(gate["auto_recover_replay"], False)
                self.assertEqual(gate["runs_root_lock"]["mode"], "read-only-observer")
                self.assertEqual(report["runs"]["A"]["run_id"], RUN_A)
                self.assertTrue(report["runs"]["A"]["present"])
                self.assertTrue(report["runs"]["A"]["single_pass"], report["runs"]["A"].get("failed_checks"))
                self.assertEqual(report["runs"]["A"]["failed_checks"], [])
                self.assertFalse(report["runs"]["B"]["present"])
                self.assertEqual(report["runs"]["B"]["detail_http_status"], 404)
                self.assertEqual(report["acceptance"]["A"]["accepted"], True)
                self.assertFalse(report["acceptance"]["B"]["accepted"])
                self.assertFalse(report["pair_comparison"]["available"])
                self.assertIsNone(report["pair_comparison"]["pass"])
                # Waiting report must not contain fabricated B evidence.
                self.assertNotIn("TARGET_VIOLATION", json.dumps(report["runs"]["B"]))
                self.assertIn("等待甲第二次运行", md)
                self.assertIn("未采集、未推断、未伪造第二次结果", md)
                self.assertIn("WAITING_FOR_SECOND_RUN", md)
                self.assertNotIn("MATCH**", md)
                # All fake-server requests were GET; no POST/PUT/DELETE.
                self.assertTrue(server.requests)
                self.assertEqual({r["method"] for r in server.requests}, {"GET"})
                self.assertIn("/api/runs/%s" % RUN_B, {r["path"] for r in server.requests})
                self.assertIn("/api/runs/%s/replay-result" % RUN_A, {r["path"] for r in server.requests})
                self.assertTrue(any(r["path"].startswith("/api/runs/%s/artifacts/" % RUN_A) for r in server.requests))
                # Audit trail is complete and GET-only.
                self.assertTrue(all(a["method"] == "GET" for a in report["request_audit"]))
                self.assertEqual(report["exit_code"], 0)
        finally:
            server.close()

    def test_require_second_and_guards(self):
        server = FakeReadOnlyServer(mode="waiting")
        try:
            with tempfile.TemporaryDirectory() as tmp:
                out_json = Path(tmp) / "strict.json"
                out_md = Path(tmp) / "strict.md"
                proc = subprocess.run(
                    [sys.executable, "-X", "utf8", "-B", str(SCRIPT), "--base-url", server.base_url, "--require-second", "--output-json", str(out_json), "--output-md", str(out_md)],
                    cwd=str(REPO_ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
                )
                self.assertEqual(proc.returncode, 2)
                report = json.loads(out_json.read_text(encoding="utf-8"))
                self.assertEqual(report["status"], "WAITING_FOR_SECOND_RUN")
                self.assertTrue(report["require_second"])
                self.assertEqual(report["exit_code"], 2)
                self.assertNotIn("MATCH", report["status"])
        finally:
            server.close()

        # Non-loopback base URL is refused before any HTTP call.
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.run(
                [sys.executable, "-X", "utf8", "-B", str(SCRIPT), "--base-url", "http://192.0.2.10:8001", "--output-json", str(Path(tmp) / "x.json"), "--output-md", str(Path(tmp) / "x.md")],
                cwd=str(REPO_ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
            )
            self.assertEqual(proc.returncode, 2)
            self.assertIn("loopback", (proc.stdout + proc.stderr).lower())
            self.assertFalse((Path(tmp) / "x.json").exists())

        # Backend with adapter wired is not default read-only -> refuse; only /api/health is read.
        configured = FakeReadOnlyServer(mode="configured")
        try:
            with tempfile.TemporaryDirectory() as tmp:
                out_json = Path(tmp) / "cfg.json"
                out_md = Path(tmp) / "cfg.md"
                proc = subprocess.run(
                    [sys.executable, "-X", "utf8", "-B", str(SCRIPT), "--base-url", configured.base_url, "--output-json", str(out_json), "--output-md", str(out_md)],
                    cwd=str(REPO_ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
                )
                self.assertEqual(proc.returncode, 2)
                report = json.loads(out_json.read_text(encoding="utf-8"))
                self.assertEqual(report["status"], "BACKEND_NOT_READ_ONLY")
                self.assertFalse(report["read_only"]["ok"])
                self.assertEqual(report["read_only"]["methods_used"], ["GET"])
                self.assertEqual([r["path"] for r in configured.requests], ["/api/health"])
                self.assertIn("BACKEND_NOT_READ_ONLY", out_md.read_text(encoding="utf-8"))
        finally:
            configured.close()

        # LT-WO-15E fail-closed gate: missing explicit fields or wrong lock/auto-recover modes must refuse.
        for bad_mode, expect_fragment in (
            ("old_health", "read_only must be explicitly true"),
            ("wrong_lock", "runs_root_lock.mode must be 'read-only-observer'"),
            ("auto_recover", "auto_recover_replay must be explicitly false"),
        ):
            bad_server = FakeReadOnlyServer(mode=bad_mode)
            try:
                with tempfile.TemporaryDirectory() as tmp:
                    out_json = Path(tmp) / "bad.json"
                    out_md = Path(tmp) / "bad.md"
                    proc = subprocess.run(
                        [sys.executable, "-X", "utf8", "-B", str(SCRIPT), "--base-url", bad_server.base_url, "--output-json", str(out_json), "--output-md", str(out_md)],
                        cwd=str(REPO_ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
                    )
                    self.assertEqual(proc.returncode, 2, bad_mode)
                    report = json.loads(out_json.read_text(encoding="utf-8"))
                    self.assertEqual(report["status"], "BACKEND_NOT_READ_ONLY", bad_mode)
                    self.assertFalse(report["read_only"]["ok"])
                    self.assertTrue(report["read_only"]["gate_errors"], bad_mode)
                    self.assertTrue(any(expect_fragment in err for err in report["read_only"]["gate_errors"]), (bad_mode, report["read_only"]["gate_errors"]))
                    # Only health was read; no runs/artifacts.
                    self.assertEqual([r["path"] for r in bad_server.requests], ["/api/health"], bad_mode)
                    self.assertIn("拒绝执行（LT-WO-15E 前置门禁）", out_md.read_text(encoding="utf-8"), bad_mode)
            finally:
                bad_server.close()

    def test_pair_match_mismatch_and_interrupted_b(self):
        # Collect a real A snapshot via the fake read-only server.
        server = FakeReadOnlyServer(mode="waiting")
        try:
            with tempfile.TemporaryDirectory() as tmp:
                out_json = Path(tmp) / "compare.json"
                out_md = Path(tmp) / "compare.md"
                proc = subprocess.run(
                    [sys.executable, "-X", "utf8", "-B", str(SCRIPT), "--base-url", server.base_url, "--output-json", str(out_json), "--output-md", str(out_md)],
                    cwd=str(REPO_ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
                )
                self.assertEqual(proc.returncode, 0, proc.stdout + "\n" + proc.stderr)
                a = json.loads(out_json.read_text(encoding="utf-8"))["runs"]["A"]
        finally:
            server.close()

        mod = self.mod
        # MATCH scenario: copy A and change only expected per-run differences.
        b = copy.deepcopy(a)
        b["run_id"] = RUN_B
        b["timing"].update({
            "job_id": "replay-test-second",
            "created_at": "2026-12-18T01:53:39.000Z",
            "created_at_local": "2026-12-18T09:53:39+08:00",
            "finished_at": "2026-12-18T01:56:27.000Z",
            "finished_at_local": "2026-12-18T09:56:27+08:00",
        })
        b["directory"]["fingerprint_sha256"] = "f" * 64
        b["directory"]["artifact_hashes"]["manifest.json"]["sha256"] = "1" * 64
        b["key_artifacts"]["manifest.json"]["sha256"] = "1" * 64
        b["checks"] = mod.evaluate_single(b)
        b["single_pass"] = all(c["ok"] for c in b["checks"])
        b["failed_checks"] = [c["id"] for c in b["checks"] if not c["ok"]]
        self.assertTrue(b["single_pass"], b["failed_checks"])
        self.assertTrue(mod.run_acceptance(a)["accepted"])
        self.assertTrue(mod.run_acceptance(b)["accepted"])
        pair = mod.pair_compare(a, b)
        self.assertTrue(pair["pass"], pair["failed_checks"])
        self.assertEqual(pair["failed_checks"], [])
        self.assertTrue(pair["violation_full_dict_equal"])
        self.assertTrue(pair["directory_diff"]["fingerprint_differs"])
        self.assertTrue(pair["timing_and_jobs"]["job_id_a"] != pair["timing_and_jobs"]["job_id_b"])

        # Violation-field mismatch -> pair fails and lists the field check.
        bad = copy.deepcopy(b)
        bad["violation"]["first"]["observed"] = "wrong"
        bad["violation"]["details"][0]["observed"] = "wrong"
        bad["checks"] = mod.evaluate_single(bad)
        bad["single_pass"] = all(c["ok"] for c in bad["checks"])
        bad["failed_checks"] = [c["id"] for c in bad["checks"] if not c["ok"]]
        pair_bad = mod.pair_compare(a, bad)
        self.assertFalse(pair_bad["pass"])
        self.assertIn("pair_violation_observed", pair_bad["failed_checks"])
        self.assertIn("pair_violation_full_dict_equal", pair_bad["failed_checks"])
        self.assertFalse(mod.run_acceptance(bad)["accepted"])

        # Flag / target mismatch -> not accepted; pair flags fail.
        bad_flag = copy.deepcopy(b)
        bad_flag["flags"]["device_started"] = False
        bad_flag["identity"]["target_reproduced_effective"] = None
        bad_flag["checks"] = mod.evaluate_single(bad_flag)
        bad_flag["single_pass"] = all(c["ok"] for c in bad_flag["checks"])
        bad_flag["failed_checks"] = [c["id"] for c in bad_flag["checks"] if not c["ok"]]
        acc_flag = mod.run_acceptance(bad_flag)
        self.assertFalse(acc_flag["accepted"])
        pair_flag = mod.pair_compare(a, bad_flag)
        self.assertIn("pair_flags_expected", pair_flag["failed_checks"])

        # Cleanup / IME mismatch -> cleanup checks fail.
        bad_clean = copy.deepcopy(b)
        bad_clean["cleanup_ime"]["cleanup_verification"]["clean"] = False
        bad_clean["cleanup_ime"]["cleanup_verification"]["ime_restored"] = False
        bad_clean["cleanup_ime"]["request_cleanup"]["clean"] = False
        bad_clean["cleanup_ime"]["request_ime_restore"]["restored"] = False
        bad_clean["checks"] = mod.evaluate_single(bad_clean)
        bad_clean["single_pass"] = all(c["ok"] for c in bad_clean["checks"])
        bad_clean["failed_checks"] = [c["id"] for c in bad_clean["checks"] if not c["ok"]]
        pair_clean = mod.pair_compare(a, bad_clean)
        self.assertIn("pair_cleanup_ime_clean", pair_clean["failed_checks"])
        self.assertFalse(mod.run_acceptance(bad_clean)["accepted"])

        # Interrupted B (actual current failure shape) -> rejected with explicit reason; markdown warns.
        interrupted = copy.deepcopy(b)
        interrupted["identity"].update({
            "state": "VERDICT",
            "status": "replay_interrupted",
            "replay_status_block": "INTERRUPTED",
            "replay_status_top": "INTERRUPTED",
            "execution_status_effective": "INFRA_ERROR",
            "oracle_status_effective": "NOT_EVALUABLE",
            "target_reproduced_effective": None,
            "is_replay_result": False,
            "is_replay_result_sources": {"detail.is_replay_result": False, "detail.replay.is_replay_result": False, "detail.verdict.is_replay_result": False},
        })
        interrupted["flags"].update({"device_started": False, "device_started_sources": {"detail.device_started": False, "replay.adapter_metadata.device_started": None}, "fixture_sources": {}, "fixture": None})
        interrupted["endpoints"]["replay_result"] = {"http_status": 409, "body": {"detail": {"code": "REPLAY_RESULT_UNAVAILABLE", "message": "no valid replay-result-1 is available (state=VERDICT, replay_status=INTERRUPTED)"}}}
        interrupted["detail"]["errors"] = [{"code": "REPLAY_INTERRUPTED", "message": "process restarted while replay job was REPLAYING; job marked interrupted (fail-closed) and is never treated as success"}]
        interrupted["violation"] = {"present": True, "details": [], "first": None, "count": 0}
        interrupted["counts"].update({"input_event_count": None, "input_action_count": None, "actual_action_count": None, "skipped_events": 0, "unresolved_events": 0, "extra_violations": 0, "evidence_files": 0})
        interrupted["checks"] = mod.evaluate_single(interrupted)
        interrupted["single_pass"] = all(c["ok"] for c in interrupted["checks"])
        interrupted["failed_checks"] = [c["id"] for c in interrupted["checks"] if not c["ok"]]
        acc_int = mod.run_acceptance(interrupted)
        self.assertFalse(acc_int["accepted"])
        self.assertEqual(acc_int["status"], "replay_interrupted")
        self.assertIn("REPLAY_INTERRUPTED", acc_int["failure_reason"])
        pair_int = mod.pair_compare(a, interrupted)
        self.assertFalse(pair_int["pass"])
        self.assertIn("pair_identity_expected", pair_int["failed_checks"])
        self.assertIn("pair_violation_full_dict_equal", pair_int["failed_checks"])
        report = {
            "generated_at": "2026-12-18T10:00:00+08:00",
            "base_url": "http://127.0.0.1:8001",
            "run_a": RUN_A,
            "run_b": RUN_B,
            "read_only": {"methods_used": ["GET"], "requests_count": 1, "all_get": True, "ok": True, "backend": {"http_status": 200, "flags": {"replay_adapter_configured": False, "replay_real_device_enabled": False, "oracle_verdict_capability": False, "launch_options": {"replay_adapter": "none", "allow_real_device": False, "allow_oracle_verdict": False}}}},
            "status": "MISMATCH",
            "status_message": "B interrupted",
            "runs": {"A": a, "B": interrupted},
            "acceptance": {"A": mod.run_acceptance(a), "B": acc_int},
            "pair_comparison": pair_int,
            "timings_and_jobs": pair_int["timing_and_jobs"],
            "directory_diff": pair_int["directory_diff"],
            "task_labels": pair_int["task_labels"],
            "notes": ["B interrupted"],
            "next_steps": ["wait for A re-run"],
            "exit_code": 2,
        }
        md = mod.render_markdown(report)
        self.assertIn("B 已落盘但未通过验收", md)
        self.assertIn("REPLAY_INTERRUPTED", md)
        self.assertIn("不视为第二次真机运行成功", md)
        self.assertIn("pair_violation_full_dict_equal", md)

    def test_lt14_sixteen_screenshots_untouched(self):
        manifest = json.loads(LT14_MANIFEST.read_text(encoding="utf-8"))
        screenshots = [e for e in manifest["entries"] if e["path"].startswith("web/docs/verify/lt14-") and e["path"].endswith(".png")]
        self.assertEqual(len(screenshots), 16)
        for entry in screenshots:
            path = REPO_ROOT / entry["path"]
            self.assertTrue(path.is_file(), "LT-14 screenshot missing: %s" % entry["path"])
            self.assertEqual(sha256_file(path), entry["sha256"], "LT-14 screenshot changed: %s" % entry["path"])


if __name__ == "__main__":
    unittest.main()
