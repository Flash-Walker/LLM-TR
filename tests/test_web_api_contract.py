# -*- coding: utf-8 -*-
"""Static contract tests for the LT-WO-09B / M3 local-API-driven H5 pages.

Lightweight and server-free: these lock in the M3 acceptance contract that can
be checked from the source tree and the built dist.  Browser/API integration is
verified separately (see ``web/docs/verify/verification.md``).

Checks:
* default API base is http://127.0.0.1:8000 and VITE_API_BASE can override it;
* the upload page uses a real multipart POST /api/packages (FormData field
  ``file``), keeps the File/tempFilePath, renders package validation, then calls
  POST /api/runs with ``package_id``;
* the server-side sample path remains only a collapsed secondary debug option;
* the list/detail pages are API-driven and show uploaded-package provenance;
* coverage values are rendered from API data, not hard-coded 56/14/0;
* no D1 placeholder run ids remain; no external network URL is present.
"""
import re
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
WEB = REPO_ROOT / "web"
SRC = WEB / "src"
CLIENT = SRC / "api" / "client.js"
UPLOAD = SRC / "pages" / "index" / "index.vue"
RUNS = SRC / "pages" / "runs" / "index.vue"
DETAIL = SRC / "pages" / "runs" / "detail.vue"

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


class WebApiContractTests(unittest.TestCase):
    def test_default_api_base_and_env_override(self):
        text = CLIENT.read_text(encoding="utf-8")
        self.assertIn("export const DEFAULT_API_BASE = 'http://127.0.0.1:8000'", text)
        self.assertIn("VITE_API_BASE", text)
        self.assertIn("/api/health", text)
        self.assertIn("/api/runs", text)
        self.assertIn("encodeURIComponent(runId)", text)
        self.assertIn("toErrorView", text)
        self.assertIn("API_UNREACHABLE", text)

    def test_upload_client_sends_real_multipart_formdata(self):
        text = CLIENT.read_text(encoding="utf-8")
        for needle in (
            "new FormData()",
            "formData.append('file', file, name)",
            "export function uploadPackage(file, filename)",
            "/api/packages",
            "init.body = options.formData",
            "PACKAGE_FILE_MISSING",
            "FORM_DATA_UNAVAILABLE",
            "packageId",
            "runId",
        ):
            self.assertIn(needle, text, "client missing %r" % needle)
        # JSON requests keep their JSON content type; multipart must not set it.
        self.assertIn("init.headers['Content-Type'] = 'application/json'", text)
        self.assertIn("if (options.formData !== undefined)", text)

    def test_upload_page_real_upload_flow_and_debug_is_secondary(self):
        text = UPLOAD.read_text(encoding="utf-8")
        for needle in (
            "uploadPackage(picked.file, picked.name)",
            "createRun(buildRunPayload({ package_id: pkg.package_id }))",
            "uni.chooseFile",
            "selectedFile",
            "tempFilePath",
            "本地 File 已保留",
            "nativeDrop",
            "dataTransfer",
            "package_id",
            "packageChecks",
            "packageValidation",
            "PACKAGE_FILE_MISSING",
            "submitError",
            "debugOpen = ref(false)",
            "DEBUG / SECONDARY",
            "服务端样本包路径",
            "RUN_ID_EXISTS",
            "MOCK",
        ):
            self.assertIn(needle, text, "upload page missing %r" % needle)
        # The old local-preflight-only copy must be gone: selection now uploads.
        for stale in ("本地文件预检", "不会上传", "仅浏览器本地列出"):
            self.assertNotIn(stale, text, "stale preflight copy remains: %r" % stale)
        # Server-side sample path must not be the default/main flow input.
        self.assertIn('debugOpen = ref(false)', text)
        self.assertIn("非主流程", text)
        self.assertIn("上传 .zip 并创建运行", text)

    def test_runs_list_uses_get_api_and_has_empty_and_error_states(self):
        text = RUNS.read_text(encoding="utf-8")
        for needle in (
            "listRuns(",
            "onShow(",
            "StatePanel",
            "还没有运行记录",
            "无法读取运行列表",
            "GET /api/runs",
            "toErrorView",
            "UPLOADED PACKAGE",
            "run.source",
        ):
            self.assertIn(needle, text, "runs list missing %r" % needle)

    def test_detail_loads_detail_result_and_artifacts(self):
        text = DETAIL.read_text(encoding="utf-8")
        for needle in (
            "getRun(",
            "getRunResult(",
            "fetchArtifact(",
            "candidate_keep.json",
            "graph.json",
            "validation.json",
            "reducer_raw_response.txt",
            "onLoad(",
            "MOCK RUN",
            "未判定 / 未产出 VERDICT",
            "oracle_status",
            "UPLOADED PACKAGE",
            "package_id",
            "package_sha256",
            "device_profile_hash",
            "validationView.stats",
            "formatCoverageTriple(coverageAll)",
            "formatCoverageTriple(coverageActions)",
        ):
            self.assertIn(needle, text, "detail page missing %r" % needle)

    def test_coverage_is_rendered_from_api_values_not_hardcoded(self):
        upload_text = UPLOAD.read_text(encoding="utf-8")
        detail_text = DETAIL.read_text(encoding="utf-8")
        combined = upload_text + "\n" + detail_text
        for hardcoded in ("56 / 14 / 0", "50 / 14 / 0"):
            self.assertNotIn(hardcoded, combined)
        self.assertIn("formatCoverageTriple(createdCoverage", upload_text)
        self.assertIn("formatCoverageTriple(coverageAll)", detail_text)

    def test_no_d1_placeholder_run_ids_or_no_backend_branding_in_src(self):
        texts = [p for p in SRC.rglob("*") if p.is_file() and p.suffix in (".vue", ".js", ".json")]
        combined = "\n".join(p.read_text(encoding="utf-8") for p in texts)
        for needle in (
            "placeholder-run-01",
            "placeholder-run-02",
            "placeholder-run-03",
            "NO BACKEND",
            "H5 SCAFFOLD / NO BACKEND",
        ):
            self.assertNotIn(needle, combined, "unexpected placeholder token %r" % needle)

    def test_frontend_source_contains_no_external_network_url(self):
        files = [
            CLIENT,
            UPLOAD,
            RUNS,
            DETAIL,
            WEB / "index.html",
            WEB / "vite.config.js",
            SRC / "App.vue",
            SRC / "components" / "ConsoleHeader.vue",
            SRC / "components" / "StatePanel.vue",
            SRC / "utils" / "format.js",
        ]
        urls = []
        for path in files:
            urls.extend(
                url.rstrip(".,;")
                for url in re.findall(r"https?://[^\s\"'`)<>]+", path.read_text(encoding="utf-8"))
            )
        non_local = [
            url for url in urls
            if not re.match(r"^https?://(127\.0\.0\.1|localhost)(:\d+)?($|[/?])", url)
        ]
        self.assertEqual(non_local, [], "external URLs found in frontend: %r" % non_local)

    def test_built_h5_contains_m3_upload_contract_if_built(self):
        dist = WEB / "dist"
        if not (dist / "index.html").is_file():
            self.skipTest("web/dist not built in this checkout")
        js = b"\n".join(p.read_bytes() for p in dist.rglob("*.js"))
        for needle in (
            b"127.0.0.1:8000",
            b"/api/packages",
            b"/api/runs",
            b"PACKAGE_FILE_MISSING",
            b"RUN_ID_EXISTS",
            b"FormData",
        ):
            self.assertIn(needle, js, "built dist missing %r" % needle)
        for placeholder in (b"placeholder-run-01", b"placeholder-run-02", b"placeholder-run-03"):
            self.assertNotIn(placeholder, js)
        # Old local-preflight-only wording must not appear in the built bundle.
        self.assertNotIn("本地文件预检".encode("utf-8"), js)


if __name__ == "__main__":
    unittest.main()
