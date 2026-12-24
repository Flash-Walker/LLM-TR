"""LT-WO-21 offline tests for the backend real-model reducer opt-in path.

No real provider configuration is read and no real network request is made:
the external providers file used here is a temporary fake file in the system
temp directory (outside the repository), and every real-adapter call goes to a
local ``127.0.0.1`` loopback fake HTTP provider.  Repository ``runs/`` is never
written by these tests.

Coverage:
* default mock launcher never imports the network-capable adapter module and
  never reads provider configuration;
* real-model without the explicit allow flag, allow without real-model, and
  read-only conflicts are all rejected fail-closed (``ValueError`` / exit 2);
* explicit ``--reduction-adapter real-model --allow-real-reduction`` builds the
  adapter through the loopback fake and advances ``create_run`` to VALIDATED
  with ``mock=false`` / ``real_model_called=true`` and a complete artifact set;
* HTTP 500 and malformed model output fail closed without any mock fallback;
* missing configuration / missing provider entry fail startup;
* the provider entry label, credential and endpoint never appear in health,
  launch_options, artifacts or error messages.
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import io
import json
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "platform" / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import reducer  # noqa: E402
from run_service import CreateRunInput, RunServiceError  # noqa: E402

try:  # FastAPI/TestClient are present in the Python 3.9 interpreter used for the backend suite.
    from fastapi.testclient import TestClient

    import api as api_module

    FASTAPI_AVAILABLE = True
except Exception:  # pragma: no cover - depends on interpreter
    TestClient = None  # type: ignore[assignment]
    api_module = None  # type: ignore[assignment]
    FASTAPI_AVAILABLE = False

try:
    from tests.test_platform_replay_jobs import StubReplayAdapter
except ImportError:  # unittest discover -s tests imports modules as top-level
    from test_platform_replay_jobs import StubReplayAdapter  # type: ignore[no-redef]

try:
    from tests.test_platform_api import _synthetic_package_files, _zip_from_files
except ImportError:  # unittest discover -s tests imports modules as top-level
    from test_platform_api import _synthetic_package_files, _zip_from_files  # type: ignore[no-redef]

TRACE_ID = "wiki_rename102_v2"
FAKE_PROVIDER_LABEL = "fake-provider-lt21-alpha"
FAKE_OTHER_PROVIDER = "fake-provider-lt21-other"
# Synthetic test credential, assembled at runtime; it is not a real key and is
# never written into health/launch_options/artifacts/logs/error messages.
FAKE_SECRET = "FAKE-LT21-" + "TEST-CREDENTIAL-" + "7c2e9a1b4d6f8035"
FAKE_META = "FAKE-LT21-PROVIDER-META-XYZ"
FAKE_MODEL = "fake-model-lt21-v1"
VALID_KEEP = [f"{TRACE_ID}-line-{line:06d}" for line in range(33, 39)]
EXPECTED_ARTIFACTS = (
    reducer.PROMPT_ARTIFACT,
    reducer.RAW_RESPONSE_ARTIFACT,
    reducer.CANDIDATE_ARTIFACT,
    reducer.VALIDATION_ARTIFACT,
    reducer.MODEL_CALL_ARTIFACT,
)


def keep_json(keep: list[str] | None = None, *, rationale: str = "fake model keep decision") -> str:
    return json.dumps({"keep": VALID_KEEP if keep is None else keep, "rationale": rationale}, ensure_ascii=False)


def openai_response(
    content: str,
    *,
    usage: dict | None = None,
    finish_reason: str = "stop",
    model: str = FAKE_MODEL,
    response_id: str = "chatcmpl-fake-lt21-1",
) -> dict:
    return {
        "id": response_id,
        "object": "chat.completion",
        "model": model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": finish_reason}],
        "usage": copy.deepcopy({"prompt_tokens": 321, "completion_tokens": 45, "total_tokens": 366} if usage is None else usage),
    }


class LocalFakeProvider:
    """Local 127.0.0.1 HTTP server acting as a fake OpenAI-compatible provider."""

    def __init__(self, responder) -> None:
        self.responder = responder
        self.requests: list[dict] = []
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def __enter__(self) -> "LocalFakeProvider":
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802 - stdlib naming
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length)
                try:
                    payload = json.loads(raw.decode("utf-8"))
                except Exception:
                    payload = None
                record = {
                    "path": self.path,
                    "authorization": self.headers.get("Authorization"),
                    "content_type": self.headers.get("Content-Type"),
                    "payload": payload,
                }
                outer.requests.append(record)
                status, body = outer.responder(record)
                if isinstance(body, (dict, list)):
                    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
                elif isinstance(body, str):
                    data = body.encode("utf-8")
                else:
                    data = bytes(body)
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, fmt: str, *args) -> None:  # keep the fake server quiet
                return

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc_info) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)

    @property
    def base_url(self) -> str:
        assert self._server is not None
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}/v1"


def make_namespace(**overrides: Any) -> argparse.Namespace:
    defaults: dict[str, Any] = {
        "replay_adapter": "none",
        "allow_real_device": False,
        "allow_oracle_verdict": False,
        "read_only": False,
        "runs_root": None,
        "reduction_adapter": "none",
        "allow_real_reduction": False,
        "reduction_provider": None,
        "reduction_model": None,
        "reduction_providers_config": None,
        "reduction_config_source": "auto",
    }
    defaults.update(overrides)
    return argparse.Namespace(**defaults)


class LT21OfflineBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        self.tmp = Path(self._tmpdir.name)
        self.runs_root = self.tmp / "runs"
        self.uploads_root = self.tmp / "uploads"
        # The temporary providers file lives outside the repository.
        self.assertFalse(str(self.tmp).startswith(str(ROOT)))

    def write_provider_config(self, base_url: str, *, entry_overrides: dict | None = None, label: str = FAKE_PROVIDER_LABEL) -> Path:
        entry: dict[str, Any] = {
            "base_url": base_url,
            "model": FAKE_MODEL,
            "api_key": FAKE_SECRET,
            "temperature": 0.2,
            "max_tokens": 256,
            "timeout": 15,
            "project": FAKE_META,
            "owner": FAKE_OTHER_PROVIDER,
        }
        if entry_overrides:
            entry.update(entry_overrides)
        path = self.tmp / "providers.json"
        path.write_text(json.dumps({label: entry}, ensure_ascii=False), encoding="utf-8")
        return path

    def read_artifacts(self, directory: Path) -> dict[str, str]:
        files: dict[str, str] = {}
        for path in sorted(directory.rglob("*")):
            if path.is_file():
                files[path.relative_to(directory).as_posix()] = path.read_bytes().decode("utf-8", "replace")
        return files

    def assert_no_forbidden(self, blob: str, *, extra: tuple[str, ...] = ()) -> None:
        forbidden = (
            FAKE_SECRET,
            FAKE_PROVIDER_LABEL,
            FAKE_OTHER_PROVIDER,
            FAKE_META,
            "api_key",
            "Authorization",
            "Bearer ",
            *extra,
        )
        for needle in forbidden:
            self.assertNotIn(needle, blob, f"forbidden value leaked into output: {needle!r}")


@unittest.skipUnless(FASTAPI_AVAILABLE, "FastAPI/TestClient not available in this interpreter")
class DefaultMockReductionTests(LT21OfflineBase):
    def test_default_mock_does_not_import_real_adapter_or_read_config(self) -> None:
        module_loaded_before = "llm_model_adapter" in sys.modules
        app = api_module.build_app_from_args(
            make_namespace(),
            runs_root=self.runs_root,
            uploads_root=self.uploads_root,
        )
        self.addCleanup(app.state.service.close)
        # The network-capable adapter module must not be newly imported on the
        # default mock path.
        self.assertEqual("llm_model_adapter" in sys.modules, module_loaded_before)
        describe = app.state.service.describe()
        self.assertFalse(describe["reduction_adapter_configured"])
        self.assertFalse(describe["reduction_real_model_enabled"])
        self.assertFalse(describe["allow_real_reduction"])
        self.assertIsNone(describe["reduction_adapter"])
        self.assertIsNone(describe["reduction_adapter_model"])
        self.assertIsNone(describe["reduction_adapter_is_mock"])
        launch_options = app.state.launch_options or {}
        self.assertEqual(launch_options["reduction_adapter"], "none")
        self.assertFalse(launch_options["allow_real_reduction"])

    def test_default_mock_health_exposes_only_generic_flags_and_model_name(self) -> None:
        app = api_module.build_app_from_args(
            make_namespace(),
            runs_root=self.runs_root,
            uploads_root=self.uploads_root,
        )
        self.addCleanup(app.state.service.close)
        client = TestClient(app)
        health = client.get("/api/health").json()
        self.assertFalse(health["reduction_adapter_configured"])
        self.assertFalse(health["reduction_real_model_enabled"])
        self.assertFalse(health["allow_real_reduction"])
        self.assertIsNone(health["reduction_adapter"])
        self.assertIn("reduction_adapter_default", health)


@unittest.skipUnless(FASTAPI_AVAILABLE, "FastAPI/TestClient not available in this interpreter")
class RejectedOptInCombinationTests(LT21OfflineBase):
    def _build(self, **overrides: Any):
        return api_module.build_app_from_args(
            make_namespace(**overrides),
            runs_root=self.runs_root,
            uploads_root=self.uploads_root,
        )

    def test_real_model_without_allow_is_rejected(self) -> None:
        with self.assertRaises(ValueError) as caught:
            self._build(reduction_adapter="real-model", allow_real_reduction=False)
        self.assertIn("--allow-real-reduction", str(caught.exception))
        # No service/lock was created for the rejected combination.
        self.assertFalse(self.runs_root.exists() and any(self.runs_root.iterdir()))

    def test_allow_without_real_model_is_rejected(self) -> None:
        with self.assertRaises(ValueError) as caught:
            self._build(reduction_adapter="none", allow_real_reduction=True)
        self.assertIn("--reduction-adapter real-model", str(caught.exception))

    def test_read_only_conflicts_with_real_reduction(self) -> None:
        with self.assertRaises(ValueError) as caught_a:
            self._build(read_only=True, reduction_adapter="real-model", allow_real_reduction=True)
        self.assertIn("--read-only", str(caught_a.exception))
        with self.assertRaises(ValueError) as caught_b:
            self._build(read_only=True, reduction_adapter="none", allow_real_reduction=True)
        self.assertIn("--read-only", str(caught_b.exception))

    def test_run_server_rejects_invalid_reduction_options_with_exit_2(self) -> None:
        for kwargs in (
            {"reduction_adapter_name": "real-model", "allow_real_reduction": False},
            {"reduction_adapter_name": "none", "allow_real_reduction": True},
            {"read_only": True, "reduction_adapter_name": "real-model", "allow_real_reduction": True},
        ):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = api_module.run_server(
                    port=8231,
                    runs_root=self.runs_root,
                    uploads_root=self.uploads_root,
                    **kwargs,
                )
            self.assertEqual(rc, 2, f"kwargs={kwargs} stderr={err.getvalue()!r}")
            payload = json.loads(err.getvalue().strip().splitlines()[-1])
            self.assertEqual(payload["status"], "error")
            self.assertIn(payload["code"], ("LAUNCH_OPTIONS_INVALID", "READ_ONLY_OPTIONS_CONFLICT"))

    def test_main_parser_rejects_invalid_reduction_options(self) -> None:
        bad_argv = [
            ["--reduction-adapter", "real-model"],
            ["--allow-real-reduction"],
            ["--read-only", "--reduction-adapter", "real-model", "--allow-real-reduction"],
        ]
        for argv in bad_argv:
            with self.subTest(argv=argv):
                err = io.StringIO()
                with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as caught:
                    api_module.main(argv + ["--runs-root", str(self.runs_root), "--port", "8232"])
                self.assertEqual(caught.exception.code, 2)
                self.assertNotIn(FAKE_PROVIDER_LABEL, err.getvalue())


@unittest.skipUnless(FASTAPI_AVAILABLE, "FastAPI/TestClient not available in this interpreter")
class RealReductionSuccessTests(LT21OfflineBase):
    def _build_app(self, cfg: Path, responder) -> Any:
        provider = LocalFakeProvider(responder)
        provider.__enter__()
        self.addCleanup(provider.__exit__)
        cfg.write_text(
            json.dumps(
                {
                    FAKE_PROVIDER_LABEL: {
                        "base_url": provider.base_url,
                        "model": FAKE_MODEL,
                        "api_key": FAKE_SECRET,
                        "temperature": 0.2,
                        "max_tokens": 256,
                        "timeout": 15,
                        "project": FAKE_META,
                        "owner": FAKE_OTHER_PROVIDER,
                    }
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        app = api_module.build_app_from_args(
            make_namespace(
                reduction_adapter="real-model",
                allow_real_reduction=True,
                reduction_provider=FAKE_PROVIDER_LABEL,
                reduction_providers_config=str(cfg),
                reduction_config_source="providers-file",
                reduction_model=FAKE_MODEL,
            ),
            runs_root=self.runs_root,
            uploads_root=self.uploads_root,
        )
        return app

    def test_real_reduction_run_advances_to_validated_with_full_artifacts(self) -> None:
        cfg = self.tmp / "providers.json"

        def responder(_record: dict) -> tuple[int, dict]:
            return 200, openai_response(keep_json())

        app = self._build_app(cfg, responder)
        self.addCleanup(app.state.service.close)
        detail = app.state.service.create_run(CreateRunInput(run_id="lt21-real-ok-001", note="LT-WO-21 loopback fake", reduction_adapter="real-model"))
        self.assertEqual(detail["state"], "VALIDATED")
        self.assertEqual(detail["status"], "ok")
        self.assertFalse(detail["mock"])
        self.assertTrue(detail["real_model_called"])
        self.assertFalse(detail["device_started"])

        run_dir = self.runs_root / "lt21-real-ok-001"
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        candidate = json.loads((run_dir / "candidate_keep.json").read_text(encoding="utf-8"))
        validation = json.loads((run_dir / "validation.json").read_text(encoding="utf-8"))
        self.assertFalse(manifest["mock"])
        self.assertTrue(manifest["real_model_called"])
        self.assertFalse(candidate["mock_run"])
        self.assertTrue(candidate["parse"]["ok"])
        self.assertEqual(candidate["keep"], VALID_KEEP)
        self.assertTrue(validation["valid"])
        self.assertEqual(validation["scope"], reducer.REAL_MODEL_SCOPE)
        for name in EXPECTED_ARTIFACTS:
            self.assertTrue((run_dir / name).is_file(), name)

        describe = app.state.service.describe()
        self.assertTrue(describe["reduction_adapter_configured"])
        self.assertTrue(describe["reduction_real_model_enabled"])
        self.assertTrue(describe["allow_real_reduction"])
        self.assertFalse(describe["reduction_adapter_is_mock"])
        self.assertEqual(describe["reduction_adapter_model"], FAKE_MODEL)
        self.assertEqual(describe["reduction_adapter"]["model"], FAKE_MODEL)

        client = TestClient(app)
        health = client.get("/api/health").json()
        self.assertTrue(health["reduction_adapter_configured"])
        self.assertTrue(health["reduction_real_model_enabled"])
        self.assertEqual(health["reduction_adapter_model"], FAKE_MODEL)
        health_blob = json.dumps(health, ensure_ascii=False)
        self.assert_no_forbidden(health_blob)
        self.assertNoForbiddenLaunchOptions(health["launch_options"])

        artifacts = self.read_artifacts(run_dir)
        artifact_blob = "\n".join(f"### {name}\n{text}" for name, text in artifacts.items())
        self.assert_no_forbidden(artifact_blob)

    def assertNoForbiddenLaunchOptions(self, launch_options: dict[str, Any]) -> None:
        self.assertNotIn("reduction_provider", launch_options)
        self.assertNotIn("provider", launch_options)
        self.assertEqual(launch_options["reduction_adapter"], "real-model")
        self.assertTrue(launch_options["allow_real_reduction"])
        self.assert_no_forbidden(json.dumps(launch_options, ensure_ascii=False))


@unittest.skipUnless(FASTAPI_AVAILABLE, "FastAPI/TestClient not available in this interpreter")
class RealReductionFailureTests(LT21OfflineBase):
    def _build_app_with_responder(self, responder) -> Any:
        cfg = self.tmp / "providers.json"
        provider = LocalFakeProvider(responder)
        provider.__enter__()
        self.addCleanup(provider.__exit__)
        cfg.write_text(
            json.dumps(
                {
                    FAKE_PROVIDER_LABEL: {
                        "base_url": provider.base_url,
                        "model": FAKE_MODEL,
                        "api_key": FAKE_SECRET,
                        "temperature": 0.2,
                        "max_tokens": 256,
                        "timeout": 15,
                    }
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return api_module.build_app_from_args(
            make_namespace(
                reduction_adapter="real-model",
                allow_real_reduction=True,
                reduction_provider=FAKE_PROVIDER_LABEL,
                reduction_providers_config=str(cfg),
                reduction_config_source="providers-file",
                reduction_model=FAKE_MODEL,
            ),
            runs_root=self.runs_root,
            uploads_root=self.uploads_root,
        )

    def test_http_500_fails_closed_without_mock_fallback(self) -> None:
        def responder(_record: dict) -> tuple[int, bytes]:
            return 500, f"upstream failure {FAKE_SECRET} {FAKE_PROVIDER_LABEL} {FAKE_META}".encode("utf-8")

        app = self._build_app_with_responder(responder)
        self.addCleanup(app.state.service.close)
        detail = app.state.service.create_run(CreateRunInput(run_id="lt21-real-http500-001", reduction_adapter="real-model"))
        self.assertEqual(detail["state"], "REDUCED")
        self.assertEqual(detail["status"], "validation_failed")
        # Fail-closed: the run must not fall back to a mock reducer.
        self.assertFalse(detail["mock"])
        self.assertTrue(detail["real_model_called"])
        run_dir = self.runs_root / "lt21-real-http500-001"
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        call_file = json.loads((run_dir / reducer.MODEL_CALL_ARTIFACT).read_text(encoding="utf-8"))
        self.assertFalse(manifest["mock"])
        self.assertEqual(call_file["status"], "error")
        self.assertEqual(call_file["http_status"], 500)
        self.assertEqual(call_file["error"]["code"], "MODEL_HTTP_ERROR")
        for name in EXPECTED_ARTIFACTS:
            self.assertTrue((run_dir / name).is_file(), name)
        self.assert_no_forbidden("\n".join(self.read_artifacts(run_dir).values()))

    def test_parse_failure_fails_closed_without_mock_fallback(self) -> None:
        def responder(_record: dict) -> tuple[int, dict]:
            return 200, openai_response("I cannot produce JSON today.")

        app = self._build_app_with_responder(responder)
        self.addCleanup(app.state.service.close)
        detail = app.state.service.create_run(CreateRunInput(run_id="lt21-real-parse-001", reduction_adapter="real-model"))
        self.assertEqual(detail["state"], "REDUCED")
        self.assertEqual(detail["status"], "validation_failed")
        self.assertFalse(detail["mock"])
        self.assertTrue(detail["real_model_called"])
        run_dir = self.runs_root / "lt21-real-parse-001"
        candidate = json.loads((run_dir / "candidate_keep.json").read_text(encoding="utf-8"))
        validation = json.loads((run_dir / "validation.json").read_text(encoding="utf-8"))
        self.assertFalse(candidate["mock_run"])
        self.assertFalse(candidate["parse"]["ok"])
        self.assertFalse(validation["valid"])
        self.assertIn("MODEL_OUTPUT_NOT_JSON", [error["code"] for error in validation["errors"]])
        self.assert_no_forbidden("\n".join(self.read_artifacts(run_dir).values()))


@unittest.skipUnless(FASTAPI_AVAILABLE, "FastAPI/TestClient not available in this interpreter")
class MissingConfigurationTests(LT21OfflineBase):
    def test_missing_providers_file_fails_startup(self) -> None:
        missing = self.tmp / "missing-providers.json"
        with self.assertRaises(ValueError) as caught:
            api_module.build_app_from_args(
                make_namespace(
                    reduction_adapter="real-model",
                    allow_real_reduction=True,
                    reduction_provider=FAKE_PROVIDER_LABEL,
                    reduction_providers_config=str(missing),
                    reduction_config_source="providers-file",
                ),
                runs_root=self.runs_root,
                uploads_root=self.uploads_root,
            )
        self.assert_no_forbidden(str(caught.exception))

    def test_missing_provider_entry_fails_startup(self) -> None:
        cfg = self.tmp / "providers.json"
        cfg.write_text(
            json.dumps({FAKE_OTHER_PROVIDER: {"base_url": "http://127.0.0.1:9/v1", "model": FAKE_MODEL, "api_key": FAKE_SECRET}}, ensure_ascii=False),
            encoding="utf-8",
        )
        with self.assertRaises(ValueError) as caught:
            api_module.build_app_from_args(
                make_namespace(
                    reduction_adapter="real-model",
                    allow_real_reduction=True,
                    reduction_provider=FAKE_PROVIDER_LABEL,
                    reduction_providers_config=str(cfg),
                    reduction_config_source="providers-file",
                ),
                runs_root=self.runs_root,
                uploads_root=self.uploads_root,
            )
        self.assert_no_forbidden(str(caught.exception))
        self.assertNotIn(FAKE_PROVIDER_LABEL, str(caught.exception))


@unittest.skipUnless(FASTAPI_AVAILABLE, "FastAPI/TestClient not available in this interpreter")
class RealReductionReplayPreservationTests(LT21OfflineBase):
    """LT-WO-21B: the replay backfill must not reset the reducer-stage flag."""

    # Synthetic trace keep set (lines 2..5) proven by the existing platform_api suite.
    SYNTH_KEEP = [f"pkg_synth_v1-line-{line:06d}" for line in range(2, 6)]

    def _build_real_reducer_app(self, keep_ids: list[str]) -> Any:
        cfg = self.tmp / "providers.json"
        provider = LocalFakeProvider(lambda _record: (200, openai_response(keep_json(keep_ids))))
        provider.__enter__()
        self.addCleanup(provider.__exit__)
        cfg.write_text(
            json.dumps(
                {
                    FAKE_PROVIDER_LABEL: {
                        "base_url": provider.base_url,
                        "model": FAKE_MODEL,
                        "api_key": FAKE_SECRET,
                        "temperature": 0.2,
                        "max_tokens": 256,
                        "timeout": 15,
                        "project": FAKE_META,
                        "owner": FAKE_OTHER_PROVIDER,
                    }
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return api_module.build_app_from_args(
            make_namespace(
                reduction_adapter="real-model",
                allow_real_reduction=True,
                reduction_provider=FAKE_PROVIDER_LABEL,
                reduction_providers_config=str(cfg),
                reduction_config_source="providers-file",
                reduction_model=FAKE_MODEL,
            ),
            runs_root=self.runs_root,
            uploads_root=self.uploads_root,
        )

    def _upload_package(self, client: Any) -> str:
        resp = client.post(
            "/api/packages",
            files={"file": ("lt21_pkg.zip", _zip_from_files(_synthetic_package_files()), "application/zip")},
        )
        self.assertEqual(resp.status_code, 201, resp.text)
        return resp.json()["package_id"]

    def _wait_verdict(self, client: Any, run_id: str, *, timeout: float = 12.0) -> dict[str, Any]:
        deadline = time.time() + timeout
        last: Any = None
        while time.time() < deadline:
            resp = client.get(f"/api/runs/{run_id}")
            if resp.status_code == 200:
                last = resp.json()
                if last.get("state") == "VERDICT":
                    return last
            time.sleep(0.02)
        self.fail(f"timed out waiting VERDICT for {run_id}; last={last!r}")

    def test_real_reduction_flag_survives_replay_success_backfill(self) -> None:
        app = self._build_real_reducer_app(self.SYNTH_KEEP)
        self.addCleanup(app.state.service.close)
        service = app.state.service
        adapter = StubReplayAdapter()
        service.replay_adapter = adapter
        client = TestClient(app)
        package_id = self._upload_package(client)
        detail = service.create_run(
            CreateRunInput(run_id="lt21-real-replay-001", package_id=package_id, note="LT-21B real reducer + stub replay", reduction_adapter="real-model")
        )
        self.assertEqual(detail["state"], "VALIDATED")
        self.assertFalse(detail["mock"])
        self.assertTrue(detail["real_model_called"])
        initial_notes = "\n".join(detail["notes"])
        self.assertIn("real model reducer call was recorded", initial_notes)
        self.assertNotIn("No real LLM/model call", initial_notes)
        self.assertNotIn("candidate_keep.json is mock output", initial_notes)
        adapter.configure("lt21-real-replay-001", mode="completed")
        enqueue = client.post("/api/runs/lt21-real-replay-001/replay")
        self.assertEqual(enqueue.status_code, 202, enqueue.text)
        final = self._wait_verdict(client, "lt21-real-replay-001")
        self.assertFalse(final["mock"])
        self.assertTrue(final["real_model_called"])
        self.assertEqual(final["candidate"]["adapter"]["model"], FAKE_MODEL)
        final_notes = "\n".join(final["notes"])
        self.assertNotIn("No real model was called", final_notes)
        self.assertIn("real model reducer call was recorded", final_notes)
        manifest = json.loads((self.runs_root / "lt21-real-replay-001" / "manifest.json").read_text(encoding="utf-8"))
        self.assertFalse(manifest["mock"])
        self.assertTrue(manifest["real_model_called"])
        self.assertEqual(manifest["candidate"]["adapter"]["model"], FAKE_MODEL)

    def test_mock_run_replay_keeps_real_model_called_false(self) -> None:
        # Test-only dependency injection: the platform no longer exposes mock,
        # but replay preservation semantics are still exercised with a stub adapter.
        from reducer import MockTargetRoundAdapter
        app = api_module.create_app(
            runs_root=self.runs_root,
            uploads_root=self.uploads_root,
            reduction_adapter=MockTargetRoundAdapter(),
        )
        self.addCleanup(app.state.service.close)
        service = app.state.service
        adapter = StubReplayAdapter()
        service.replay_adapter = adapter
        client = TestClient(app)
        package_id = self._upload_package(client)
        detail = service.create_run(
            CreateRunInput(run_id="lt21-mock-replay-001", package_id=package_id, note="LT-21B mock reducer + stub replay")
        )
        self.assertEqual(detail["state"], "VALIDATED")
        self.assertTrue(detail["mock"])
        self.assertFalse(detail["real_model_called"])
        self.assertIn("No real model was called", "\n".join(detail["notes"]))
        adapter.configure("lt21-mock-replay-001", mode="completed")
        enqueue = client.post("/api/runs/lt21-mock-replay-001/replay")
        self.assertEqual(enqueue.status_code, 202, enqueue.text)
        final = self._wait_verdict(client, "lt21-mock-replay-001")
        self.assertTrue(final["mock"])
        self.assertFalse(final["real_model_called"])
        manifest = json.loads((self.runs_root / "lt21-mock-replay-001" / "manifest.json").read_text(encoding="utf-8"))
        self.assertTrue(manifest["mock"])
        self.assertFalse(manifest["real_model_called"])


if __name__ == "__main__":
    unittest.main()
