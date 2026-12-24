# -*- coding: utf-8 -*-
"""LT-WO-14 Web tests: five-state replay/verdict + independent Oracle evidence.

Covers:
* client replay POST / replay-result / artifact hooks and 202/409/503 error codes;
* detail page action/polling (bounded, stops on VERDICT/error/unload), five-state
  rendering, PRECONDITION_MISSING / NOT_EVALUABLE handling, is_replay_result=false
  and 409 unavailable/invalid states, clickable evidence_path + screenshot preview;
* current copy on runs list / upload page (offline runs marked 未执行; no stale
  "回放未执行/当前不会进入" claims);
* Node tests for 202/409/503, polling to terminal, five-state/evidence helpers;
* captured real API response evidence, E2E assertions/screenshots, built dist;
* out-of-scope assets and old runs remain byte-identical.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
WEB = REPO_ROOT / "web"
SRC = WEB / "src"
DOCS = WEB / "docs" / "verify"
DETAIL = SRC / "pages" / "runs" / "detail.vue"
RUNS = SRC / "pages" / "runs" / "index.vue"
UPLOAD = SRC / "pages" / "index" / "index.vue"
CLIENT = SRC / "api" / "client.js"
HEADER = SRC / "components" / "ConsoleHeader.vue"
REPLAY_UTIL = SRC / "utils" / "replay.js"
NODE_TEST = WEB / "tests" / "replay.test.mjs"
DIST = WEB / "dist"
API_EVIDENCE = DOCS / "lt14_api_evidence.json"
E2E_MAIN = DOCS / "lt14_e2e_assertions_main.json"
E2E_ISO = DOCS / "lt14_e2e_assertions_isolated.json"
BACKUP_RECORD = DOCS / "lt14_backup_record.json"
# LT-25 (revision 5): the historical LT-14 / LT-17 / LT-WO-17B / LT-22 manifests are preserved
# byte-identically, while the current Web hash baseline lives in lt25_file_hashes.json
# (it re-baselines the authorized LT-25 bilingual copy + readable font UI, rebuilt dist,
# and revisioned guard tests, and still covers every historical LT-14 path).
# No whitelist / skip / weakened assertion: every entry of the current baseline is checked
# directly, and the historical manifests / preserved assets are checked explicitly.
HASH_MANIFEST = DOCS / "lt25_file_hashes.json"
LT14_HISTORICAL_MANIFEST = DOCS / "lt14_file_hashes.json"
LT17_HISTORICAL_MANIFEST = DOCS / "lt17_file_hashes.json"
LT17B_HISTORICAL_MANIFEST = DOCS / "lt17b_file_hashes.json"
LT14_HISTORICAL_SHA256 = "ab683656e52af97a931b43b4bdbc9f50bcbe064fd4f7012cf0e7d42ff5574bfa"
LT17_HISTORICAL_SHA256 = "60296d698867c98beafb397ea286367cde2eac02ff911ddcc38d31e92e9290e4"
LT17B_HISTORICAL_SHA256 = "ea845a80e9791430920b732eb28de2af522841bd38f94fc2a65ff10a55857635"

REQUIRED_SCREENSHOTS = [
    "lt14-runs-ledger-desktop.png",
    "lt14-runs-ledger-mobile.png",
    "lt14-upload-health-desktop.png",
    "lt14-offline-validated-desktop.png",
    "lt14-offline-validated-mobile.png",
    "lt14-default-503-desktop.png",
    "lt14-default-503-mobile.png",
    "lt14-real-positive-desktop.png",
    "lt14-real-positive-mobile.png",
    "lt14-real-positive-evidence-preview-desktop.png",
    "lt14-non-target-invalid-trace-desktop.png",
    "lt14-non-target-invalid-trace-mobile.png",
    "lt14-invalid-result-desktop.png",
    "lt14-invalid-result-mobile.png",
    "lt14-isolated-polling-terminal-desktop.png",
    "lt14-conflict-409-desktop.png",
]

# Frozen values for out-of-scope assets / old runs; LT-WO-14 must not change them.
# LT-WO-15E formal version sync: platform/backend/api.py was authorized by
# LT-WO-15C to change for shared runs_root locking, --runs-root and --read-only.
# The Web LT-14 manifest is now formally re-baselined (one-time, reviewed by
# LT-WO-15E) to the current api.py hash and to this final guard file; the old
# manifest is preserved by backup (<manifest>.bak_lt15e_pre_20261218_lt14_hashes)
# and the LT-15B snapshot.  No hidden whitelist / self-exemption remains: every
# manifest entry is checked directly (including this test file itself) and must
# be 0 mismatch.
# LT-22 revision 4: platform/backend/api.py was authorized to change for per-run reducer
# selection (CreateRunRequest.reduction_adapter + LT-22 health fields).  The current Web
# baseline is formally re-baselined to the LT-22 api.py hash; the LT-15E baseline stays
# recorded in the immutable historical manifests (lt14_file_hashes.json / lt15e_file_hashes.json).
# LT-30 revision 9: platform/backend/api.py was authorized to change for the K2R reducer option
# (--reduction-adapter k2r/--allow-k2r-reduction) and raw-trace ablation selector. The current Web
# baseline is formally re-baselined to the LT-30 api.py hash; the LT-22 baseline stays recorded in
# the immutable historical manifests (lt14_file_hashes.json / lt15e_file_hashes.json).
# LT-31 revision 10: api.py, run_service.py and reducer.py were authorized to change to remove
# mock from platform methods (explicit real-model/real-model-raw/k2r required, fail-closed).
# Current baseline is re-baselined to the LT-31 hashes; historical manifests stay immutable.
LT15E_API_BASELINE_SHA256 = "9991f666e96920494bf733f484f0c92300af7287ebff56c2f8aec88716d62b27"
# LT-WO-15E B segment (authorized, offline): device task-label parameterization
# changed device_replay.py and the normalization tightening changed replay_gates.py.
# LT-22 revision 4: the LT-20/LT-20C 5556 adaptation (authorized earlier; see
# platform/device/LT-20_5556_ADAPTATION_RECEIPT.md) changed device_replay.py and
# clean_reset_binding.py again; the current revision-4 baseline is re-baselined to
# the current hashes.  The historical LT-15E hashes stay immutable in
# lt14_file_hashes.json / lt15e_file_hashes.json.  replay_gates.py is unchanged.
LT15E_DEVICE_BASELINE_SHA256 = {
    "platform/device/device_replay.py": "4e62eba9ef174f0e25d6066439e2cf94e9c0f054ccd5ba05ebcee1c6a84779ca",
    "platform/device/replay_gates.py": "92e2c3e997b49d10d362904251e65ef6705ad648582a7eede9ce913477f04f0d",
}
UNCHANGED_SHA256 = {
    "platform/device/device_replay.py": LT15E_DEVICE_BASELINE_SHA256["platform/device/device_replay.py"],
    "platform/device/replay_gates.py": LT15E_DEVICE_BASELINE_SHA256["platform/device/replay_gates.py"],
    "platform/backend/api.py": LT15E_API_BASELINE_SHA256,
    # LT-22 revision 4: local_replay_adapter.py was changed by the earlier LT-20 5556 adaptation
    # (profile alias compatibility); current baseline uses that hash, historical manifests keep old hash.
    "platform/backend/local_replay_adapter.py": "ccfdf5963984ec63ac5e2d915170e91cfd0c008a38b8648f08a0e5437427f919",
    "platform/device/oracle_inputs/wiki_rename102_v2_clean_reset.json": "220f198062ae9eaf0eada2a77f11d2d541935725c82fb59d6fb44ff19a9e05f0",
    "platform/device/oracle_fixtures/lt13_candidate_keep_5event.json": "4375670570e05221b767960561ba90b0566f540829a7361068e8ebc99f97a19d",
    "contracts/replay-result-1.schema.json": "67522927873068e06059aeead13d71a6019d325875690d5a25c4e4090ea2b24d",
    "uploads/pkg_cfde57d5823e9a96/extracted/vc/violation_checks.py": "c03da2cc69158913d18469a97d7cf9cf25b5800d682d1e4aa93b7603c4323be4",
    "runs/lt11c_stage_b_real_v1/replay-result-1.json": "3b4d59d26835c246b3b7ca7180bb0c7d542eeee06417eda8f96132b0b90d4bdd",
    "runs/lt11c_stage_b_real_v1/manifest.json": "32097e90658d097ffd6ebe17d2748c437bc65d8b4b02862158ceadbae1693238",
    "runs/m3_upload_ui_v1/manifest.json": "2f590aaef4620d79ed73b2d6d6939de2253e7ed0e337cd90372a3032bb72d7e7",
    "runs/lt12c_device_replay_v81_v1/replay-result-1.json": "61adcb2a62e3aaa26c1d0b49300d7053f5307109ca163508b6d90fc99a95fae8",
    "runs/lt13_device_replay_v81_negative_v1/replay-result-1.json": "3985dcab10fe73c84b6ceab6e2b0ba860f1320799063eba62d33481dd2206c53",
    "tests/test_web_api_contract.py": "f1ce3d93d77bd0d4eddaad894817399bc00af8e9ae0a4ca989885a016376c5c7",
    "tests/test_web_m3_package.py": "afe2498c3a78e4278f0dc4babe10fd8d3f0418b6bec4e210ee6abdeaa12e8d05",
}
REPLAYER_SHA256 = "eb226d009e52246fddbe06ea5362b9dca6b8d62e0362b912c0eac4321e7ae39b"
REPLAYER_PATH = Path(r"D:\KEA\v1.0.3\Kea2\Reducer_kea\version_8.1\Replayer_Mode1.py")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class WebLt14ContractTests(unittest.TestCase):
    def test_client_replay_endpoints_and_error_handling(self):
        text = read(CLIENT)
        for needle in (
            "export function startRunReplay",
            "export function getReplayResult",
            "method: 'POST'",
            "body: {}",
            "/replay",
            "/replay-result",
            "resolveRequestUrl",
            "options.apiBase",
            "REPLAY_ADAPTER_NOT_CONFIGURED",
            "parseErrorPayload",
            "error.code",
        ):
            self.assertIn(needle, text, "client missing %r" % needle)
        # Errors are propagated as ApiError with real HTTP status/code/message; no silent fallback.
        self.assertIn("throw new ApiError(parsed.message", text)

    def test_detail_action_polling_and_five_state_contract(self):
        text = read(DETAIL)
        for needle in (
            "开始回放",
            "startReplay",
            "startRunReplay",
            "getReplayResult",
            "getHealth",
            "createReplayPoller",
            "stopReplayPolling",
            "onUnload(",
            "onHide(",
            "QUEUED",
            "REPLAYING",
            "VERDICT",
            "202 Accepted",
            "503 REPLAY_ADAPTER_NOT_CONFIGURED",
            "REPLAY_ALREADY_FINISHED",
            "REPLAY_NOT_ALLOWED_BY_STATE",
            "轮询中",
            "最大次数",
            "execution_status",
            "oracle_status",
            "target_reproduced",
            "replay.status",
            "verdict.kind",
            "is_replay_result",
            "device_started",
            "fixture",
            "real_model_called",
            "oracle_verdict_allowed",
            "replay_adapter_configured",
            "replay_real_device_enabled",
            "oracle_verdict_capability",
            "launch_options",
            "observed",
            "expected",
            "step",
            "event_id",
            "pbt_id",
            "code",
            "context",
            "evidence_path",
            "evidencePreview",
            "openEvidence",
            "previewEvidence",
            "新窗口打开",
            "extra_violations",
            "unresolved_events",
            "skipped_events",
            "precondition_missing_events",
            "REPLAY_NOT_COMPLETED",
            "REPLAY_RESULT_UNAVAILABLE",
            "REPLAY_RESULT_INVALID",
            "未判定 / 未产出 VERDICT",
            "PRECONDITION_MISSING：缺失前置",
            "无效结果，不构成有效 VERDICT",
            "root_request_sha256",
            "child_request_sha256",
            "bindings_separate",
            "MOCK RUN",
            "bug_reproduced",
        ):
            self.assertIn(needle, text, "detail page missing %r" % needle)
        # PRECONDITION_MISSING must never be labelled as target reproduced.
        self.assertNotIn("PRECONDITION_MISSING：目标复现", text)
        self.assertNotIn("TARGET_REPRODUCED=true", text)
        # No raw bug_reproduced field is read for verdict logic (only explanatory copy).
        self.assertNotIn("replay.bug_reproduced", text)
        self.assertNotIn("verdict.bug_reproduced", text)
        self.assertNotIn("target_reproduced: replay", text)

    def test_helpers_cover_precondition_not_evaluable_and_poll_bounds(self):
        text = read(REPLAY_UTIL)
        for needle in (
            "PRECONDITION_MISSING",
            "NOT_REPRODUCED",
            "TARGET_VIOLATION",
            "NOT_EVALUABLE",
            "null · 未评估",
            "createReplayPoller",
            "maxAttempts",
            "timeoutMs",
            "REPLAY_NOT_COMPLETED",
            "REPLAY_RESULT_UNAVAILABLE",
            "REPLAY_RESULT_INVALID",
            "REPLAY_ADAPTER_NOT_CONFIGURED",
            "REPLAY_ALREADY_ACTIVE",
            "REPLAY_ALREADY_FINISHED",
            "RUN_NOT_VALIDATED",
            "REPLAY_POLL_TIMEOUT",
            "stoppedReason",
            "buildEvidenceView",
            "buildReplayModel",
            "isReplayTerminal",
            "artifactUrl",
        ):
            self.assertIn(needle, text, "replay util missing %r" % needle)
        self.assertIn("never schedules", text.lower())

    def test_list_and_upload_copy_is_current(self):
        runs = read(RUNS)
        upload = read(UPLOAD)
        header = read(HEADER)
        for stale in (
            "当前不会进入",
            "回放和 Oracle 判定未执行",
            "回放/判定保留",
            "保留 / 未接入",
            "MOCK ONLY · NO DEVICE",
            "保留状态，本次不进入",
            "不产生回放或 VERDICT",
            "回放/判定未接入",
            "回放/判定保留且未执行",
            "保留阶段尚未接入",
        ):
            self.assertNotIn(stale, runs + upload + header, "stale copy remains: %r" % stale)
        self.assertIn("回放未执行", runs)
        self.assertIn("is_replay_result=false", runs)
        self.assertIn("rowModel(run).isNotExecuted", runs)
        self.assertIn("回放已执行", runs)
        self.assertIn("VERDICT", runs)
        self.assertIn("replay_adapter_configured", upload)
        self.assertIn("replay_real_device_enabled", upload)
        self.assertIn("oracle_verdict_capability", upload)
        self.assertIn("launch_options", upload)
        self.assertIn("回放/判定已在详情页接入", upload)
        self.assertNotIn("MOCK ONLY", header)
        self.assertIn("REPLAY &amp; ORACLE", header)

    def test_api_evidence_is_real_and_matches_frozen_expectations(self):
        self.assertTrue(API_EVIDENCE.is_file(), "API evidence captured file missing")
        ev = json.loads(read(API_EVIDENCE))
        self.assertEqual(ev["schema"], "llm-tr-lt14-api-evidence-1")
        self.assertEqual(ev["api_base"], "http://127.0.0.1:8000")
        self.assertTrue(ev["read_only"])
        health = ev["health"]["body"]
        self.assertFalse(health["replay_adapter_configured"])
        self.assertFalse(health["replay_real_device_enabled"])
        self.assertFalse(health["oracle_verdict_capability"])
        self.assertEqual(health["launch_options"], {"replay_adapter": "none", "allow_real_device": False, "allow_oracle_verdict": False})
        self.assertEqual(ev["health"]["status"], 200)

        runs = ev["runs"]["body"]
        self.assertEqual(runs["count"], 7)
        states = {r["run_id"]: r["state"] for r in runs["runs"]}
        self.assertEqual(states["lt11c_stage_b_real_v1"], "VERDICT")
        self.assertEqual(states["m3_upload_ui_v1"], "VALIDATED")

        stage_b = ev["replay_result"]["lt11c_stage_b_real_v1"]
        self.assertEqual(stage_b["status"], 200)
        rb = stage_b["body"]
        self.assertEqual(rb["execution_status"], "COMPLETED")
        self.assertEqual(rb["oracle_status"], "TARGET_VIOLATION")
        self.assertIs(rb["target_reproduced"], True)
        self.assertEqual(len(rb["violation_details"]), 1)
        v = rb["violation_details"][0]
        for key in ("observed", "expected", "step", "event_id", "pbt_id", "code", "context", "evidence_path"):
            self.assertIn(key, v)
        self.assertEqual(v["observed"], "f}&(")
        self.assertEqual(v["expected"], "f}&(<%xW")
        self.assertEqual(v["step"], 38)
        self.assertEqual(v["event_id"], "wiki_rename102_v2-line-000038")
        self.assertEqual(v["pbt_id"], "pbt-03")
        self.assertEqual(v["code"], "TITLE_TRUNCATED_PREFIX")
        self.assertEqual(v["evidence_path"], "replay/xml/replay_after.xml")
        evidence_files = {f["path"]: f for f in rb["evidence"]["files"]}
        self.assertIn("replay/screenshots/replay_after.png", evidence_files)
        self.assertEqual(evidence_files["replay/screenshots/replay_after.png"]["kind"], "replay_after_screenshot")
        self.assertEqual(rb["evidence"]["request"], "replay/request.json")
        self.assertEqual(rb["evidence"]["manifest"], "replay/device_manifest.json")
        for key in ("input_event_count", "input_action_count", "actual_action_count", "extra_violations", "unresolved_events", "skipped_events"):
            self.assertIn(key, rb)
        self.assertNotIn("bug_reproduced", rb)
        # HTTP response body bytes hash (the on-disk replay-result-1.json SHA is locked in test_scope_outside_web_and_old_runs_unchanged).
        self.assertEqual(stage_b["sha256"], "4ca9e1d2c9a2e877bc774a506d29b92cf8bfdb64363c378f17ad00c529451aeb")
        self.assertEqual(sha256_file(REPO_ROOT / "runs/lt11c_stage_b_real_v1/replay-result-1.json"), UNCHANGED_SHA256["runs/lt11c_stage_b_real_v1/replay-result-1.json"])

        # 409: replay-result not ready / unavailable.
        m3_rr = ev["replay_result"]["m3_upload_ui_v1"]
        self.assertEqual(m3_rr["status"], 409)
        self.assertEqual(m3_rr["body"]["detail"]["code"], "REPLAY_NOT_COMPLETED")
        inv_rr = ev["replay_result"]["replay_stub_invalid_result_v1"]
        self.assertEqual(inv_rr["status"], 409)
        self.assertEqual(inv_rr["body"]["detail"]["code"], "REPLAY_RESULT_UNAVAILABLE")
        self.assertFalse(ev["run"]["replay_stub_invalid_result_v1"]["body"]["is_replay_result"])
        self.assertEqual(ev["run"]["replay_stub_invalid_result_v1"]["body"]["verdict"]["kind"], "invalid_result")

        # Non-target state: INVALID_TRACE + NOT_EVALUABLE + target null.
        inv = ev["replay_result"]["replay_stub_invalid_trace_v1"]
        self.assertEqual(inv["status"], 200)
        self.assertEqual(inv["body"]["execution_status"], "INVALID_TRACE")
        self.assertEqual(inv["body"]["oracle_status"], "NOT_EVALUABLE")
        self.assertIsNone(inv["body"]["target_reproduced"])
        self.assertEqual(inv["body"]["errors"][0]["code"], "UNSUPPORTED_ACTION")
        smoke = ev["replay_result"]["replay_stub_smoke_v1"]["body"]
        self.assertEqual(smoke["execution_status"], "COMPLETED")
        self.assertEqual(smoke["oracle_status"], "NOT_EVALUABLE")
        self.assertIsNone(smoke["target_reproduced"])

        # POST replay: default 503 / finished 409.
        post_m3 = ev["post_replay"]["m3_upload_ui_v1"]
        self.assertEqual(post_m3["status"], 503)
        self.assertEqual(post_m3["body"]["detail"]["code"], "REPLAY_ADAPTER_NOT_CONFIGURED")
        self.assertIn("no replay adapter is configured", post_m3["body"]["detail"]["message"])
        post_b = ev["post_replay"]["lt11c_stage_b_real_v1"]
        self.assertEqual(post_b["status"], 409)
        self.assertEqual(post_b["body"]["detail"]["code"], "REPLAY_ALREADY_FINISHED")
        self.assertIn("already finished", post_b["body"]["detail"]["message"])
        for run_id in ("replay_stub_invalid_trace_v1", "replay_stub_invalid_result_v1"):
            self.assertEqual(ev["post_replay"][run_id]["status"], 409)

        # Artifact access for violation XML + screenshot.
        artifacts = {a["path"]: a for a in ev["artifacts"]}
        self.assertEqual(artifacts["replay/xml/replay_after.xml"]["status"], 200)
        self.assertEqual(artifacts["replay/xml/replay_after.xml"]["bytes"], 39383)
        self.assertEqual(artifacts["replay/screenshots/replay_after.png"]["status"], 200)
        self.assertEqual(artifacts["replay/screenshots/replay_after.png"]["bytes"], 127629)
        self.assertIn("image/png", artifacts["replay/screenshots/replay_after.png"]["content_type"])

    def test_e2e_assertions_and_screenshots(self):
        for path in (E2E_MAIN, E2E_ISO):
            self.assertTrue(path.is_file(), "E2E assertions missing: %s" % path)
        main = json.loads(read(E2E_MAIN))
        iso = json.loads(read(E2E_ISO))
        scenarios = main["scenarios"] + iso["scenarios"]
        self.assertGreaterEqual(len(main["scenarios"]), 14)
        self.assertGreaterEqual(len(iso["scenarios"]), 4)
        for scenario in scenarios:
            for key, value in (scenario.get("assertions") or {}).items():
                self.assertIs(value, True, "%s.%s failed: %r" % (scenario["id"], key, value))
            self.assertEqual(scenario.get("page_errors"), [], "page errors in %s" % scenario["id"])
        ids = {s["id"] for s in scenarios}
        for required in (
            "runs-ledger-desktop",
            "runs-ledger-mobile",
            "upload-health-desktop",
            "offline-validated-desktop",
            "offline-validated-mobile",
            "default-503-desktop",
            "default-503-mobile",
            "real-positive-desktop",
            "real-positive-mobile",
            "evidence-preview-desktop",
            "invalid-trace-desktop",
            "invalid-trace-mobile",
            "invalid-result-desktop",
            "invalid-result-mobile",
            "isolated-live-polling",
            "real-409-conflict",
            "polling-sequence-harness",
            "unload-stops-polling-harness",
        ):
            self.assertIn(required, ids)
        # Required screenshots: desktop + mobile, real PNG, hash matches capture log.
        screenshot_records = {s["name"]: s for s in main["screenshots"] + iso["screenshots"]}
        for name in REQUIRED_SCREENSHOTS:
            self.assertIn(name, screenshot_records, "screenshot log missing %s" % name)
            path = DOCS / name
            self.assertTrue(path.is_file(), "screenshot missing: %s" % path)
            data = path.read_bytes()
            self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n", "%s is not PNG" % name)
            self.assertGreater(len(data), 40000, "%s unexpectedly small" % name)
            width = int.from_bytes(data[16:20], "big")
            height = int.from_bytes(data[20:24], "big")
            self.assertGreater(width, 300)
            self.assertGreater(height, 300)
            self.assertEqual(sha256_file(path), screenshot_records[name]["sha256"], "hash mismatch for %s" % name)

    def test_node_tests_cover_statuses_polling_and_rendering(self):
        self.assertTrue(NODE_TEST.is_file(), "Node test missing: %s" % NODE_TEST)
        node = shutil.which("node")
        if not node:
            self.skipTest("node executable not available")
        proc = subprocess.run(
            [node, "--test", "tests/replay.test.mjs"],
            cwd=str(WEB),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
        combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
        self.assertEqual(proc.returncode, 0, "node tests failed:\n%s" % combined[-5000:])
        m_pass = re.search(r"pass\s+(\d+)", combined)
        m_fail = re.search(r"fail\s+(\d+)", combined)
        self.assertIsNotNone(m_pass, combined[-3000:])
        self.assertIsNotNone(m_fail, combined[-3000:])
        self.assertGreaterEqual(int(m_pass.group(1)), 9)
        self.assertEqual(int(m_fail.group(1)), 0)
        src = read(NODE_TEST)
        for needle in (
            "202",
            "409",
            "503",
            "REPLAY_ALREADY_FINISHED",
            "REPLAY_ALREADY_ACTIVE",
            "RUN_NOT_VALIDATED",
            "REPLAY_ADAPTER_NOT_CONFIGURED",
            "REPLAY_NOT_COMPLETED",
            "REPLAY_RESULT_UNAVAILABLE",
            "REPLAY_RESULT_INVALID",
            "QUEUED -> REPLAYING -> VERDICT",
            "PRECONDITION_MISSING",
            "NOT_EVALUABLE",
            "is_replay_result=false",
            "violation_details",
            "evidence_path",
            "maxAttempts",
            "getStoppedReason",
        ):
            self.assertIn(needle, src, "Node test missing coverage marker %r" % needle)

    def test_built_dist_contains_lt14_contract(self):
        self.assertTrue((DIST / "index.html").is_file(), "web/dist not built")
        js = b"\n".join(p.read_bytes() for p in DIST.rglob("*.js"))
        for needle in (
            "REPLAY_ADAPTER_NOT_CONFIGURED",
            "REPLAY_NOT_COMPLETED",
            "REPLAY_RESULT_UNAVAILABLE",
            "REPLAY_RESULT_INVALID",
            "REPLAY_ALREADY_FINISHED",
            "开始回放",
            "未评估",
            "replay_adapter_configured",
            "oracle_verdict_capability",
            "PRECONDITION_MISSING",
            "evidence_path",
            "violation_details",
            "is_replay_result",
            "回放未执行",
            "127.0.0.1:8000",
        ):
            self.assertIn(needle.encode("utf-8"), js, "dist missing %r" % needle)
        for stale in ("当前不会进入", "回放和 Oracle 判定未执行", "保留 / 未接入", "MOCK ONLY"):
            self.assertNotIn(stale.encode("utf-8"), js, "dist contains stale copy %r" % stale)

    def test_scope_outside_web_and_old_runs_unchanged(self):
        for rel, expected in UNCHANGED_SHA256.items():
            path = REPO_ROOT / rel
            self.assertTrue(path.is_file(), "expected untouched file missing: %s" % rel)
            self.assertEqual(sha256_file(path), expected, "out-of-scope file changed: %s" % rel)
        if REPLAYER_PATH.is_file():
            self.assertEqual(sha256_file(REPLAYER_PATH), REPLAYER_SHA256, "Replayer v8.1 changed")

    def test_backups_and_verify_deliverables(self):
        self.assertTrue(BACKUP_RECORD.is_file(), "backup record missing")
        record = json.loads(read(BACKUP_RECORD))
        self.assertEqual(record["schema"], "llm-tr-lt14-backup-record-1")
        entries = record["entries"]
        for rel in (
            "web/src/api/client.js",
            "web/src/pages/runs/detail.vue",
            "web/src/pages/runs/index.vue",
            "web/src/pages/index/index.vue",
            "web/src/components/ConsoleHeader.vue",
            "web/src/App.vue",
            "web/README.md",
            "web/docs/verify/verification.md",
            "web/package.json",
        ):
            entry = next((e for e in entries if e["file"] == rel), None)
            self.assertIsNotNone(entry, "backup record missing %s" % rel)
            backup = REPO_ROOT / entry["backup"]
            self.assertTrue(backup.is_file(), "backup missing: %s" % backup)
            self.assertEqual(sha256_file(backup), entry["pre_sha256"], "backup hash mismatch: %s" % backup)
            self.assertTrue(entry["pre_md5"])
            self.assertTrue(entry["pre_bytes"] > 0)
        self.assertTrue(record.get("dist_backup"), "dist backup record missing")
        self.assertTrue((REPO_ROOT / record["dist_backup"]["backup_dir"]).is_dir())
        for item in record["dist_backup"]["files"]:
            path = REPO_ROOT / record["dist_backup"]["backup_dir"] / item["path"]
            self.assertTrue(path.is_file(), "dist backup file missing: %s" % path)
            self.assertEqual(sha256_file(path), item["sha256"])

    def test_file_hash_manifest_zero_mismatches(self):
        self.assertTrue(HASH_MANIFEST.is_file(), "current Web hash baseline (lt22_file_hashes.json) missing")
        manifest = json.loads(read(HASH_MANIFEST))
        self.assertEqual(manifest["schema"], "llm-tr-lt25-file-hashes-1")
        self.assertEqual(manifest.get("revision"), 10, "expected LT-31 revision 10 baseline")
        mismatches = []
        for entry in manifest["entries"]:
            path = REPO_ROOT / entry["path"]
            if not path.is_file():
                mismatches.append("%s missing" % entry["path"])
                continue
            # LT-WO-17B: no whitelist / self-exemption / skip. Every entry in the current
            # baseline (including web/src, web/dist, the guard tests and platform refs) is checked.
            if sha256_file(path) != entry["sha256"]:
                mismatches.append("%s sha mismatch" % entry["path"])
            elif path.stat().st_size != entry["bytes"]:
                mismatches.append("%s bytes mismatch" % entry["path"])
        self.assertEqual(mismatches, [], "current baseline manifest mismatches: %r" % mismatches)
        # Historical manifests are preserved byte-identically (never rewritten by LT-WO-17B / LT-22).
        self.assertEqual(sha256_file(LT14_HISTORICAL_MANIFEST), LT14_HISTORICAL_SHA256, "historical LT-14 manifest changed")
        self.assertEqual(sha256_file(LT17_HISTORICAL_MANIFEST), LT17_HISTORICAL_SHA256, "historical LT-17 manifest changed")
        self.assertEqual(sha256_file(LT17B_HISTORICAL_MANIFEST), LT17B_HISTORICAL_SHA256, "historical LT-WO-17B manifest changed")
        # Coverage invariant: every path from the historical LT-14 manifest is still represented
        # in the current baseline. Preserved LT-14 evidence assets must equal their historical hashes.
        historical = json.loads(read(LT14_HISTORICAL_MANIFEST))
        current = {e["path"]: e for e in manifest["entries"]}
        preserved_prefixes = ("web/docs/verify/lt14-", "web/docs/verify/lt14_", "web/dist.bak_lt14_", "runs/", "uploads/", "contracts/", "tests/test_web_api_contract.py", "tests/test_web_m3_package.py")
        for entry in historical["entries"]:
            rel = entry["path"]
            if rel == ".runs.llm-tr-backend.lock":
                # LT-25: runtime lock is held while the local backend is intentionally online; excluded from the live baseline.
                continue
            if rel.startswith("web/dist/") and rel not in current:
                # LT-WO-17B rebuilt web/dist: a replaced hashed dist file must be preserved
                # byte-identically in the full pre-fix dist backup (not skipped / dropped).
                bak = "web/dist.bak_lt17b_pre_20261218_dist/" + rel[len("web/dist/"):]
                self.assertIn(bak, current, "pre-fix dist file not preserved in backup: %s" % rel)
                self.assertEqual(current[bak]["sha256"], entry["sha256"], "pre-fix dist backup hash mismatch: %s" % rel)
                continue
            self.assertIn(rel, current, "current baseline missing historical LT-14 path: %s" % rel)
            if rel.startswith(preserved_prefixes):
                self.assertEqual(current[rel]["sha256"], entry["sha256"], "preserved LT-14 asset changed: %s" % rel)

    def test_manifest_sync_baselines_api_and_guard_file(self):
        self.assertTrue(HASH_MANIFEST.is_file(), "current Web hash baseline missing")
        manifest = json.loads(read(HASH_MANIFEST))
        by_path = {entry["path"]: entry for entry in manifest["entries"]}
        # Authorized backend baseline (LT-WO-15C) must be formally recorded.
        self.assertIn("platform/backend/api.py", by_path)
        self.assertEqual(by_path["platform/backend/api.py"]["sha256"], LT15E_API_BASELINE_SHA256)
        self.assertEqual(sha256_file(REPO_ROOT / "platform/backend/api.py"), LT15E_API_BASELINE_SHA256)
        # Authorized LT-WO-15E device B-segment patches are recorded too.
        for rel, digest in LT15E_DEVICE_BASELINE_SHA256.items():
            self.assertIn(rel, by_path, rel)
            self.assertEqual(by_path[rel]["sha256"], digest, rel)
            self.assertEqual(sha256_file(REPO_ROOT / rel), digest, rel)
        # The final guard file itself is recorded and byte-identical to its manifest entry.
        self.assertIn("tests/test_web_lt14.py", by_path)
        self.assertEqual(by_path["tests/test_web_lt14.py"]["sha256"], sha256_file(Path(__file__).resolve()))
        # LT-22 authorized Web changes are recorded in the current baseline (not via a whitelist);
        # the LT-WO-17B pre-edit backups remain on disk and in the historical manifest.
        for rel in ("web/src/pages/index/index.vue", "web/src/pages/runs/detail.vue"):
            self.assertIn(rel, by_path, rel)
            self.assertEqual(by_path[rel]["sha256"], sha256_file(REPO_ROOT / rel), rel)
            self.assertIn("LT-22", by_path[rel].get("role", ""), rel)
            self.assertIn("LT-WO-17B", by_path[rel].get("role", ""), rel)
            suffix = "index_vue" if rel.endswith("index/index.vue") else "detail_vue"
            self.assertTrue((REPO_ROOT / (rel + ".bak_lt17b_pre_20261218_" + suffix)).is_file(), rel)
            self.assertTrue((REPO_ROOT / (rel + ".bak_lt22_pre_20261222_" + suffix)).is_file(), rel)
        for rel in ("web/src/utils/reducer.js", "web/tests/reducer.test.mjs", "tests/test_platform_lt22_per_run_selection.py"):
            self.assertIn(rel, by_path, rel)
            self.assertEqual(by_path[rel]["sha256"], sha256_file(REPO_ROOT / rel), rel)
        self.assertIn("tests/test_web_lt17b.py", by_path)
        self.assertEqual(by_path["tests/test_web_lt17b.py"]["sha256"], sha256_file(REPO_ROOT / "tests/test_web_lt17b.py"))
        # Historical manifests preserved by backup; old LT-14 baseline contents still present in history.
        self.assertTrue((DOCS / "lt14_file_hashes.json.bak_lt15e_pre_20261218_lt14_hashes").is_file())
        old_backup = DOCS / "lt14_file_hashes.json.bak_lt15e_pre_20261218_lt14_hashes"
        self.assertEqual(sha256_file(old_backup), "bf6571f57246152713c42841d56f781a292ab2d13092464a6e08ae6c6b5a4b19")
        self.assertEqual(sha256_file(DOCS / "lt14_file_hashes.json.bak_lt15b_pre_20261218_lt14_hashes"), "5895ddcb9cb3634d70625bb18ea87811cac7503d8a9c856024dbec8256caefd2")
        # Historical LT-14 manifest (revision 2) itself keeps the LT-WO-15C api baseline and the
        # LT-WO-15E guard baseline; the older pre-LT-15E baseline stays in the backup.
        old = json.loads(read(LT14_HISTORICAL_MANIFEST))
        old_by_path = {entry["path"]: entry for entry in old["entries"]}
        self.assertEqual(old_by_path["platform/backend/api.py"]["sha256"], "f508d60e96da291b92df0b8d3fc2003f45e2b0e5795e59680800b122d1c2abfd")
        self.assertEqual(old_by_path["tests/test_web_lt14.py"]["sha256"], "e3b1e09979deef912c09511ee9145286f7e57de0446a0f60cf34be31b4525213")
        old_backup = json.loads(read(DOCS / "lt14_file_hashes.json.bak_lt15e_pre_20261218_lt14_hashes"))
        old_bp = {entry["path"]: entry for entry in old_backup["entries"]}
        self.assertEqual(old_bp["platform/backend/api.py"]["sha256"], "474e8345ef1b17f9fb0d1fb7ba296a01ce4ba626be1aed3c4af333b068b96d8f")
        self.assertEqual(old_bp["tests/test_web_lt14.py"]["sha256"], "ed5416a1fb43e2e0f688c951eb337686615d7a02324dc768e615baf19e5d9d9d")
        # Backup record of the LT-17B changes is present and hashed.
        self.assertTrue((DOCS / "lt17b_backup_record.json").is_file())
        self.assertIn("web/docs/verify/lt17b_backup_record.json", by_path)
        self.assertIn("web/dist.bak_lt17b_pre_20261218_dist", json.dumps(manifest, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
