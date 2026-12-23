"""LT-WO-16A offline tests for the real LLM reducer adapter.

NO real provider configuration is read and NO real network request is made:
every external providers.json used here is a temporary fake file outside the
repository, all real-adapter calls use either an injected fake transport or a
local 127.0.0.1 fake HTTP server, and the default providers path is redirected
to a non-existent temp file for the duration of each test.

Coverage: explicit opt-in / default mock unchanged, external config path and
environment config, token + latency + model recording, strict JSON parsing and
invalid-candidate fail-closed artifacts, secret/metadata redaction, provider
metadata allowlisting, CLI + offline_dry_run + RunService integration.
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "platform" / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import llm_model_adapter  # noqa: E402
import offline_dry_run  # noqa: E402
import reducer  # noqa: E402
from run_service import CreateRunInput, RunService, RunServiceError  # noqa: E402

TRACE_ID = "wiki_rename102_v2"
FAKE_PROVIDER_LABEL = "fake-provider-lt16a-alpha"
FAKE_OTHER_PROVIDER = "fake-provider-lt16a-other"
# Synthetic test credential, assembled at runtime so the repository never
# contains a complete credential-shaped literal (it is not a real key).
FAKE_SECRET = "FAKE-LT16A-" + "TEST-CREDENTIAL-" + "9f3a7c1d5e8b2a40"
FAKE_META = "FAKE-LT16A-PROVIDER-META-XYZ"
FAKE_NOTES = "FAKE-LT16A-PROVIDER-NOTES-XYZ"
FAKE_RESPONSE_META = "FAKE-LT16A-RESPONSE-META-XYZ"
FAKE_MODEL = "fake-model-lt16a-v1"
FAKE_USAGE = {"prompt_tokens": 321, "completion_tokens": 45, "total_tokens": 366}
VALID_KEEP = [f"{TRACE_ID}-line-{line:06d}" for line in range(33, 39)]
SMOKE_GRAPH = reducer.DEFAULT_GRAPH
EXPECTED_ARTIFACTS = (
    reducer.PROMPT_ARTIFACT,
    reducer.RAW_RESPONSE_ARTIFACT,
    reducer.CANDIDATE_ARTIFACT,
    reducer.VALIDATION_ARTIFACT,
    reducer.MODEL_CALL_ARTIFACT,
)


def eid(line: int) -> str:
    return f"{TRACE_ID}-line-{line:06d}"


def openai_response(
    content: str,
    *,
    usage: dict | None = None,
    finish_reason: str = "stop",
    model: str = FAKE_MODEL,
    response_id: str = "chatcmpl-fake-lt16a-1",
    top_extra: dict | None = None,
) -> dict:
    body = {
        "id": response_id,
        "object": "chat.completion",
        "model": model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": finish_reason}],
        "usage": copy.deepcopy(FAKE_USAGE if usage is None else usage),
    }
    if top_extra:
        body.update(top_extra)
    return body


def keep_json(keep: list[str] | None = None, *, rationale: str = "fake model keep decision") -> str:
    return json.dumps({"keep": VALID_KEEP if keep is None else keep, "rationale": rationale}, ensure_ascii=False)


class FakeTransport:
    """Injected fake HTTP transport; stores and returns data but never prints."""

    def __init__(
        self,
        *,
        content: str | None = None,
        body: bytes | str | dict | None = None,
        status: int = 200,
        usage: dict | None = None,
        finish_reason: str = "stop",
        top_extra: dict | None = None,
        delay: float = 0.0,
        raise_exc: Exception | None = None,
        raw_result: object = None,
    ) -> None:
        self.content = content
        self.body = body
        self.status = status
        self.usage = usage
        self.finish_reason = finish_reason
        self.top_extra = top_extra
        self.delay = delay
        self.raise_exc = raise_exc
        self.raw_result = raw_result
        self.calls: list[dict] = []

    def __call__(self, url: str, payload: dict, headers: dict, timeout: float):
        self.calls.append({"url": url, "payload": copy.deepcopy(payload), "auth": headers.get("Authorization"), "timeout": timeout})
        if self.delay:
            time.sleep(self.delay)
        if self.raise_exc is not None:
            raise self.raise_exc
        if self.raw_result is not None:
            return self.raw_result
        if self.body is not None:
            data = self.body
            if isinstance(data, dict):
                data = json.dumps(data, ensure_ascii=False).encode("utf-8")
            return self.status, data
        body = openai_response(
            self.content if self.content is not None else keep_json(),
            usage=self.usage,
            finish_reason=self.finish_reason,
            top_extra=self.top_extra,
        )
        return self.status, json.dumps(body, ensure_ascii=False).encode("utf-8")


class LocalFakeProvider:
    """Local 127.0.0.1 HTTP server used only as a fake OpenAI-compatible provider."""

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

            def log_message(self, fmt: str, *args) -> None:  # keep fake server quiet / no headers logged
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


def run_cli(fn, argv: list[str]) -> tuple[int, str, str]:
    stdout, stderr = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        code = fn(argv)
    return code, stdout.getvalue(), stderr.getvalue()


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class OfflineBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        self.tmp = Path(self._tmpdir.name)
        self.assertFalse(llm_model_adapter.is_inside_repo(self.tmp))
        # Never let any test accidentally read the real external providers.json.
        self.original_default_path = llm_model_adapter.DEFAULT_PROVIDERS_PATH
        llm_model_adapter.DEFAULT_PROVIDERS_PATH = self.tmp / "default-providers-must-not-be-read.json"
        self.addCleanup(setattr, llm_model_adapter, "DEFAULT_PROVIDERS_PATH", self.original_default_path)
        self.out = self.tmp / "out"
        self.assertFalse((self.tmp / "default-providers-must-not-be-read.json").exists())

    # -- fake external provider file (outside repo) ------------------------ #
    def write_provider_config(
        self,
        base_url: str,
        *,
        entry_overrides: dict | None = None,
        omit: tuple[str, ...] = (),
        include_extra_metadata: bool = True,
    ) -> Path:
        entry = {
            "base_url": base_url,
            "model": FAKE_MODEL,
            "api_key": FAKE_SECRET,
            "temperature": 0.2,
            "max_tokens": 256,
            "timeout": 15,
        }
        if include_extra_metadata:
            entry.update({"project": FAKE_META, "notes": FAKE_NOTES, "owner": FAKE_OTHER_PROVIDER})
        if entry_overrides:
            entry.update(entry_overrides)
        for key in omit:
            entry.pop(key, None)
        path = self.tmp / "providers.json"
        path.write_text(json.dumps({FAKE_PROVIDER_LABEL: entry}, ensure_ascii=False), encoding="utf-8")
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
            FAKE_NOTES,
            FAKE_RESPONSE_META,
            "LLM_TR_REDUCER_",
            "api_key",
            "Authorization",
            "Bearer ",
            *extra,
        )
        for needle in forbidden:
            self.assertNotIn(needle, blob, f"forbidden value leaked into output: {needle!r}")

    def assert_artifacts_clean(self, directory: Path, *, extra: tuple[str, ...] = ()) -> None:
        files = self.read_artifacts(directory)
        blob = "\n".join(f"### {name}\n{text}" for name, text in files.items())
        self.assert_no_forbidden(blob, extra=extra)


# --------------------------------------------------------------------------- #
# Adapter unit tests (fake transport / temp external config / env)
# --------------------------------------------------------------------------- #


class LLMAdapterUnitTests(OfflineBase):
    def test_default_mock_unchanged_never_loads_real_config_or_call_log(self) -> None:
        with mock.patch.object(llm_model_adapter, "load_real_model_config", side_effect=AssertionError("real config must not be loaded")):
            code, stdout, stderr = run_cli(reducer.main, ["--graph", str(SMOKE_GRAPH), "--out-dir", str(self.out)])
        self.assertEqual(code, 0, stderr)
        self.assertEqual(stderr, "")
        payload = json.loads(stdout)
        self.assertTrue(payload["mock"])
        self.assertTrue(payload["valid"])
        self.assertNotIn("model_call_path", payload)
        files = self.read_artifacts(self.out)
        self.assertEqual(sorted(files), sorted((reducer.PROMPT_ARTIFACT, reducer.RAW_RESPONSE_ARTIFACT, reducer.CANDIDATE_ARTIFACT, reducer.VALIDATION_ARTIFACT)))
        candidate = json.loads(files[reducer.CANDIDATE_ARTIFACT])
        validation = json.loads(files[reducer.VALIDATION_ARTIFACT])
        self.assertTrue(candidate["mock_run"])
        self.assertTrue(candidate["adapter"]["mock"])
        self.assertEqual(candidate["adapter"]["provider"], "offline-mock")
        self.assertNotIn("model_call_file", candidate)
        self.assertEqual(validation["scope"], reducer.MOCK_SCOPE)
        self.assertNotIn("model_call_file", validation)

        dry_dir = self.tmp / "dry-mock"
        with mock.patch.object(llm_model_adapter, "load_real_model_config", side_effect=AssertionError("real config must not be loaded")):
            code, stdout, stderr = run_cli(offline_dry_run.main, ["--out-dir", str(dry_dir)])
        self.assertEqual(code, 0, stderr)
        self.assertTrue(json.loads(stdout)["mock"])
        self.assertEqual(sorted(self.read_artifacts(dry_dir)), sorted(("graph.json", "graph_build_report.json") + tuple(EXPECTED_ARTIFACTS[:-1])))

    def test_real_adapter_requires_explicit_allow_and_fails_before_config_or_call(self) -> None:
        with mock.patch.object(llm_model_adapter, "load_real_model_config", side_effect=AssertionError("config must not be read")):
            code, stdout, stderr = run_cli(reducer.main, ["--graph", str(SMOKE_GRAPH), "--out-dir", str(self.out), "--adapter", "real-model"])
            self.assertEqual(code, 2)
            self.assertIn("ADAPTER_NOT_AUTHORIZED", stderr)
            self.assertEqual(stdout, "")
            self.assertFalse(self.out.exists())
            code, stdout, stderr = run_cli(offline_dry_run.main, ["--out-dir", str(self.tmp / "dry-noallow"), "--adapter", "real-model"])
            self.assertEqual(code, 2)
            self.assertIn("ADAPTER_NOT_AUTHORIZED", stderr)
            self.assertFalse((self.tmp / "dry-noallow").exists())

            with self.assertRaises(reducer.ReducerError) as caught:
                reducer.evaluate_trace(
                    *self._trace_args(),
                    adapter_name="real-model",
                )
            self.assertEqual(caught.exception.code, "ADAPTER_NOT_AUTHORIZED")

            cfg = self.write_provider_config("http://127.0.0.1:9/v1")
            with self.assertRaises(reducer.ReducerError) as caught:
                reducer.run_reducer(
                    graph_path=SMOKE_GRAPH,
                    out_dir=self.out,
                    adapter_name="real-model",
                    allow_real_model=True,
                    write=False,
                    provider=FAKE_PROVIDER_LABEL,
                    providers_config=cfg,
                    config_source="providers-file",
                )
            self.assertEqual(caught.exception.code, "REAL_MODEL_ARTIFACTS_REQUIRED")
            self.assertFalse(self.out.exists())

        # An injected non-mock adapter is also rejected without allow_real_model.
        cfg = self.write_provider_config("http://127.0.0.1:9/v1")
        fake = FakeTransport()
        adapter = llm_model_adapter.RealModelAdapter(provider=FAKE_PROVIDER_LABEL, providers_config=cfg, config_source="providers-file", transport=fake)
        with self.assertRaises(reducer.ReducerError) as caught:
            reducer.run_reducer(graph_path=SMOKE_GRAPH, out_dir=self.out, adapter=adapter, adapter_name="real-model", allow_real_model=False, write=True)
        self.assertEqual(caught.exception.code, "ADAPTER_NOT_AUTHORIZED")
        self.assertEqual(fake.calls, [])
        self.assertFalse(self.out.exists())

    @staticmethod
    def _trace_args():
        graph, graph_sha, _ = reducer.load_graph_file(SMOKE_GRAPH)
        events = reducer.read_jsonl(reducer.DEFAULT_NORMALIZED)
        canonical = json.loads(reducer.DEFAULT_CANONICAL.read_text(encoding="utf-8"))
        contract = json.loads(reducer.DEFAULT_CONTRACT.read_text(encoding="utf-8"))
        return graph, events

    def test_external_config_fake_transport_records_prompt_raw_model_tokens_latency_candidate_validation(self) -> None:
        base_url = "http://127.0.0.1:9/v1"
        cfg = self.write_provider_config(base_url)
        fake = FakeTransport(content=keep_json(), delay=0.05)
        outcome = reducer.run_reducer(
            graph_path=SMOKE_GRAPH,
            out_dir=self.out,
            adapter_name="real-model",
            allow_real_model=True,
            provider=FAKE_PROVIDER_LABEL,
            providers_config=cfg,
            config_source="providers-file",
            temperature=0.25,
            max_tokens=321,
            timeout_seconds=12,
            transport=fake,
        )
        self.assertEqual(len(fake.calls), 1)
        call = fake.calls[0]
        self.assertEqual(call["url"], base_url + "/chat/completions")
        self.assertEqual(call["auth"], "Bearer " + FAKE_SECRET)
        self.assertEqual(call["timeout"], 12.0)
        self.assertEqual(call["payload"]["model"], FAKE_MODEL)
        self.assertEqual(call["payload"]["temperature"], 0.25)
        self.assertEqual(call["payload"]["max_tokens"], 321)
        self.assertEqual(call["payload"]["messages"][0]["role"], "user")

        evaluation = outcome.evaluation
        candidate = evaluation.candidate
        validation = evaluation.validation
        self.assertFalse(candidate["mock_run"])
        self.assertFalse(candidate["adapter"]["mock"])
        self.assertEqual(candidate["adapter"]["provider"], "external-config")
        self.assertEqual(candidate["adapter"]["model"], FAKE_MODEL)
        self.assertEqual(candidate["keep"], VALID_KEEP)
        self.assertTrue(validation["valid"])
        self.assertEqual(validation["scope"], reducer.REAL_MODEL_SCOPE)
        self.assertEqual(candidate["model_call_file"], reducer.MODEL_CALL_ARTIFACT)
        self.assertEqual(validation["model_call_file"], reducer.MODEL_CALL_ARTIFACT)
        self.assertEqual(candidate["model_call"]["usage"], {**FAKE_USAGE, "available": True})
        self.assertEqual(candidate["model_call"]["latency_ms"], outcome.call_metadata["latency_ms"])

        files = self.read_artifacts(self.out)
        self.assertEqual(sorted(files), sorted(EXPECTED_ARTIFACTS))
        for name in EXPECTED_ARTIFACTS:
            self.assertTrue((self.out / name).is_file(), name)
        self.assertEqual(files[reducer.PROMPT_ARTIFACT], evaluation.prompt)
        self.assertEqual(call["payload"]["messages"][0]["content"], files[reducer.PROMPT_ARTIFACT])
        self.assertEqual(files[reducer.RAW_RESPONSE_ARTIFACT], keep_json())
        call_file = json.loads(files[reducer.MODEL_CALL_ARTIFACT])
        self.assertEqual(call_file, outcome.call_metadata)
        self.assertEqual(call_file["schema"], "llm-tr-reducer-model-call-1")
        self.assertRegex(call_file["call_id"], r"^llmcall-[0-9a-f]{12}$")
        self.assertEqual(call_file["model"], FAKE_MODEL)
        self.assertEqual(call_file["adapter"]["model"], FAKE_MODEL)
        self.assertEqual(call_file["config_source"], "providers-file")
        self.assertEqual(call_file["transport"], "injected-transport")
        self.assertEqual(call_file["status"], "ok")
        self.assertEqual(call_file["http_status"], 200)
        self.assertEqual(call_file["finish_reason"], "stop")
        self.assertFalse(call_file["truncated"])
        self.assertEqual(call_file["usage"], {**FAKE_USAGE, "available": True})
        self.assertIsInstance(call_file["latency_ms"], int)
        self.assertGreaterEqual(call_file["latency_ms"], 20)
        self.assertEqual(call_file["request"]["attempt"], 1)
        self.assertEqual(call_file["request"]["model"], FAKE_MODEL)
        self.assertEqual(call_file["request"]["temperature"], 0.25)
        self.assertEqual(call_file["request"]["max_tokens"], 321)
        self.assertEqual(call_file["prompt_sha256"], hashlib.sha256(files[reducer.PROMPT_ARTIFACT].encode("utf-8")).hexdigest())
        self.assertEqual(call_file["raw_output_sha256"], hashlib.sha256(files[reducer.RAW_RESPONSE_ARTIFACT].encode("utf-8")).hexdigest())
        self.assertEqual(call_file["candidate_sha256"], sha256_file(self.out / reducer.CANDIDATE_ARTIFACT))
        self.assertEqual(call_file["validation_sha256"], sha256_file(self.out / reducer.VALIDATION_ARTIFACT))
        self.assertEqual(call_file["outcome"], {"parse_ok": True, "validation_valid": True, "validation_status": "PASS", "error_codes": [], "keep_count": 6})
        self.assertEqual(call_file["artifacts"], {"prompt": reducer.PROMPT_ARTIFACT, "raw_response": reducer.RAW_RESPONSE_ARTIFACT, "candidate": reducer.CANDIDATE_ARTIFACT, "validation": reducer.VALIDATION_ARTIFACT})
        self.assertEqual(outcome.model_call_sha256, sha256_file(self.out / reducer.MODEL_CALL_ARTIFACT))
        self.assertEqual(outcome.candidate_sha256, call_file["candidate_sha256"])
        self.assertEqual(outcome.validation_sha256, call_file["validation_sha256"])
        self.assertEqual(outcome.call_metadata, call_file)
        self.assert_no_forbidden("\n".join(files.values()), extra=(base_url, str(cfg)))

    def test_model_override_and_auto_config_source(self) -> None:
        base_url = "http://127.0.0.1:9/v1"
        cfg = self.write_provider_config(base_url)
        env = {
            llm_model_adapter.ENV_MODEL: FAKE_MODEL,
            llm_model_adapter.ENV_BASE_URL: base_url,
            llm_model_adapter.ENV_API_KEY: FAKE_SECRET,
        }
        # auto: file when no env credential triple, env when the env triple is present.
        file_cfg = llm_model_adapter.load_real_model_config(providers_config=cfg, provider=FAKE_PROVIDER_LABEL, config_source="auto", env={})
        self.assertEqual(file_cfg.config_source, "providers-file")
        env_cfg = llm_model_adapter.load_real_model_config(providers_config=cfg, config_source="auto", env=env)
        self.assertEqual(env_cfg.config_source, "environment")

        override = "fake-model-override-lt16a"
        fake = FakeTransport(content=keep_json())
        outcome = reducer.run_reducer(
            graph_path=SMOKE_GRAPH,
            out_dir=self.out,
            adapter_name="real-model",
            allow_real_model=True,
            provider=FAKE_PROVIDER_LABEL,
            providers_config=cfg,
            config_source="providers-file",
            model=override,
            transport=fake,
        )
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(fake.calls[0]["payload"]["model"], override)
        call_file = json.loads((self.out / reducer.MODEL_CALL_ARTIFACT).read_text(encoding="utf-8"))
        self.assertEqual(call_file["model"], override)
        self.assertEqual(call_file["request"]["model"], override)
        self.assertEqual(call_file["adapter"]["model"], override)
        self.assertEqual(call_file["response_model"], FAKE_MODEL)
        self.assertEqual(outcome.evaluation.candidate["adapter"]["model"], override)
        self.assertTrue(outcome.evaluation.validation["valid"])
        self.assert_no_forbidden("\n".join(self.read_artifacts(self.out).values()), extra=(base_url, str(cfg)))

    def test_env_config_repr_redaction_and_env_names_not_recorded(self) -> None:
        env = {
            llm_model_adapter.ENV_MODEL: FAKE_MODEL,
            llm_model_adapter.ENV_BASE_URL: "http://127.0.0.1:9/v1",
            llm_model_adapter.ENV_API_KEY: FAKE_SECRET,
            llm_model_adapter.ENV_TEMPERATURE: "0.35",
            llm_model_adapter.ENV_MAX_TOKENS: "128",
            llm_model_adapter.ENV_TIMEOUT_SECONDS: "9",
        }
        config = llm_model_adapter.load_real_model_config(config_source="env", env=env)
        self.assertEqual(config.model, FAKE_MODEL)
        self.assertEqual(config.config_source, "environment")
        self.assertEqual(config.temperature, 0.35)
        self.assertEqual(config.max_tokens, 128)
        self.assertEqual(config.timeout_seconds, 9.0)
        self.assertNotIn(FAKE_SECRET, repr(config))
        self.assertNotIn("127.0.0.1", repr(config))
        self.assertNotIn("api_key", repr(config))
        public = config.public_dict()
        self.assertEqual(public["model"], FAKE_MODEL)
        self.assertNotIn(FAKE_SECRET, json.dumps(public))
        self.assertNotIn("127.0.0.1", json.dumps(public))

        content = keep_json(rationale=f"echo {FAKE_SECRET} and Authorization: Bearer {FAKE_SECRET}")
        fake = FakeTransport(content=content, usage={"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12})
        outcome = reducer.run_reducer(
            graph_path=SMOKE_GRAPH,
            out_dir=self.out,
            adapter_name="real-model",
            allow_real_model=True,
            config_source="env",
            env=env,
            transport=fake,
        )
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(fake.calls[0]["auth"], "Bearer " + FAKE_SECRET)
        self.assertEqual(fake.calls[0]["timeout"], 9.0)
        self.assertEqual(fake.calls[0]["payload"]["temperature"], 0.35)
        self.assertEqual(fake.calls[0]["payload"]["max_tokens"], 128)
        files = self.read_artifacts(self.out)
        self.assertNotIn(FAKE_SECRET, "\n".join(files.values()))
        self.assertIn("[REDACTED]", files[reducer.RAW_RESPONSE_ARTIFACT])
        candidate = json.loads(files[reducer.CANDIDATE_ARTIFACT])
        self.assertTrue(candidate["parse"]["ok"])
        self.assertTrue(json.loads(files[reducer.VALIDATION_ARTIFACT])["valid"])
        call_file = json.loads(files[reducer.MODEL_CALL_ARTIFACT])
        self.assertEqual(call_file["config_source"], "environment")
        self.assertEqual(call_file["usage"], {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12, "available": True})
        self.assertEqual(call_file["request"]["temperature"], 0.35)
        self.assertEqual(call_file["request"]["max_tokens"], 128)
        self.assertTrue(call_file["redaction"]["applied"])
        self.assertGreaterEqual(call_file["redaction"]["count"], 2)
        self.assert_no_forbidden("\n".join(files.values()), extra=("http://127.0.0.1:9/v1",))

        adapter = llm_model_adapter.RealModelAdapter(config_source="env", env=env, transport=FakeTransport(content=keep_json()))
        for rendered in (repr(adapter), str(adapter), json.dumps(adapter.info()), json.dumps(adapter.get_last_call() or {})):
            self.assertNotIn(FAKE_SECRET, rendered)
            self.assertNotIn("127.0.0.1", rendered)
        self.assertNotIn(FAKE_SECRET, json.dumps(adapter.last_call if adapter.last_call else {}))
        self.assertNotIn("api_key", json.dumps(adapter.info()))

    def test_config_errors_fail_closed_without_leaking_metadata(self) -> None:
        fake = FakeTransport()
        base_kwargs = {"transport": fake}
        # Path inside the repository is rejected before reading.
        with self.assertRaises(llm_model_adapter.ModelAdapterError) as caught:
            llm_model_adapter.RealModelAdapter(provider=FAKE_PROVIDER_LABEL, providers_config=ROOT / "README.md", config_source="providers-file", **base_kwargs)
        self.assertEqual(caught.exception.code, "ADAPTER_CONFIG_INSIDE_REPO")
        self.assertNotIn(FAKE_PROVIDER_LABEL, str(caught.exception))

        # Missing external file.
        with self.assertRaises(llm_model_adapter.ModelAdapterError) as caught:
            llm_model_adapter.RealModelAdapter(provider=FAKE_PROVIDER_LABEL, providers_config=self.tmp / "missing.json", config_source="providers-file", **base_kwargs)
        self.assertEqual(caught.exception.code, "ADAPTER_CONFIG_MISSING")

        # Malformed external JSON: no secret/provider/meta/content echo.
        bad = self.tmp / "bad.json"
        bad.write_text('{"' + FAKE_PROVIDER_LABEL + '": {"api_key": "' + FAKE_SECRET + '", "project": "' + FAKE_META + '",', encoding="utf-8")
        with self.assertRaises(llm_model_adapter.ModelAdapterError) as caught:
            llm_model_adapter.RealModelAdapter(provider=FAKE_PROVIDER_LABEL, providers_config=bad, config_source="providers-file", **base_kwargs)
        self.assertEqual(caught.exception.code, "ADAPTER_CONFIG_INVALID")
        self.assert_no_forbidden(str(caught.exception))

        # Provider entry label not found: label is not echoed or listed.
        cfg = self.write_provider_config("http://127.0.0.1:9/v1")
        with self.assertRaises(llm_model_adapter.ModelAdapterError) as caught:
            llm_model_adapter.RealModelAdapter(provider="requested-other-provider", providers_config=cfg, config_source="providers-file", **base_kwargs)
        self.assertEqual(caught.exception.code, "ADAPTER_PROVIDER_NOT_FOUND")
        self.assert_no_forbidden(str(caught.exception), extra=("requested-other-provider",))

        # Missing credential field.
        cfg_no_key = self.write_provider_config("http://127.0.0.1:9/v1", omit=("api_key",))
        with self.assertRaises(llm_model_adapter.ModelAdapterError) as caught:
            llm_model_adapter.RealModelAdapter(provider=FAKE_PROVIDER_LABEL, providers_config=cfg_no_key, config_source="providers-file", **base_kwargs)
        self.assertEqual(caught.exception.code, "ADAPTER_CONFIG_MISSING")
        self.assert_no_forbidden(str(caught.exception))

        # Incomplete environment configuration: no env/key names echoed.
        with self.assertRaises(llm_model_adapter.ModelAdapterError) as caught:
            llm_model_adapter.RealModelAdapter(config_source="env", env={}, **base_kwargs)
        self.assertEqual(caught.exception.code, "ADAPTER_CONFIG_MISSING")
        self.assert_no_forbidden(str(caught.exception))

        # Auto source with empty env uses the default path; in tests that default
        # is redirected to a non-existent temp file (never the real providers.json).
        with self.assertRaises(llm_model_adapter.ModelAdapterError) as caught:
            llm_model_adapter.RealModelAdapter(config_source="auto", env={}, **base_kwargs)
        self.assertEqual(caught.exception.code, "ADAPTER_CONFIG_MISSING")
        self.assertEqual(llm_model_adapter.default_providers_path(), self.tmp / "default-providers-must-not-be-read.json")
        self.assertEqual(self.original_default_path, Path.home() / ".llm_probe" / "providers.json")
        self.assertTrue(str(self.original_default_path).endswith(os.path.join(".llm_probe", "providers.json")))
        self.assertFalse(self.original_default_path == llm_model_adapter.DEFAULT_PROVIDERS_PATH)

        # Endpoint with embedded credentials/query is rejected without echoing it.
        cfg_bad_url = self.write_provider_config(f"http://user:{FAKE_SECRET}@127.0.0.1:9/v1?api_key={FAKE_SECRET}")
        with self.assertRaises(llm_model_adapter.ModelAdapterError) as caught:
            llm_model_adapter.RealModelAdapter(provider=FAKE_PROVIDER_LABEL, providers_config=cfg_bad_url, config_source="providers-file", **base_kwargs)
        self.assertEqual(caught.exception.code, "ADAPTER_CONFIG_INVALID")
        self.assert_no_forbidden(str(caught.exception), extra=("http://user:", "127.0.0.1"))
        self.assertEqual(fake.calls, [])

    def test_transport_http_errors_are_redacted_and_fail_closed(self) -> None:
        cfg = self.write_provider_config("http://127.0.0.1:9/v1")
        # Transport exception echoes the credential: message/record must redact it.
        fake_exc = FakeTransport(raise_exc=RuntimeError(f"boom Authorization: Bearer {FAKE_SECRET} api_key={FAKE_SECRET} at http://127.0.0.1:9/v1/chat/completions"))
        adapter = llm_model_adapter.RealModelAdapter(provider=FAKE_PROVIDER_LABEL, providers_config=cfg, config_source="providers-file", transport=fake_exc)
        raw = adapter.generate("test prompt", context={})
        self.assertEqual(raw, "")
        last = adapter.get_last_call()
        self.assertEqual(last["status"], "error")
        self.assertEqual(last["http_status"], None)
        self.assertEqual(last["error"]["code"], "MODEL_TRANSPORT_ERROR")
        self.assertNotIn(FAKE_SECRET, json.dumps(last))
        self.assertNotIn("127.0.0.1", json.dumps(last))
        self.assertIn("[REDACTED]", last["error"]["message"])
        self.assertTrue(last["redaction"]["applied"])
        self.assertGreaterEqual(last["redaction"]["count"], 1)
        self.assertEqual(last["raw_output_bytes"], 0)
        self.assertEqual(len(fake_exc.calls), 1)

        # Non-2xx HTTP body may echo credential/provider metadata: only status +
        # generic message are recorded; the body is never persisted.
        fake_http = FakeTransport(status=500, body=f"error {FAKE_SECRET} {FAKE_PROVIDER_LABEL} {FAKE_META}".encode("utf-8"))
        adapter_http = llm_model_adapter.RealModelAdapter(provider=FAKE_PROVIDER_LABEL, providers_config=cfg, config_source="providers-file", transport=fake_http)
        self.assertEqual(adapter_http.generate("test prompt", context={}), "")
        last_http = adapter_http.get_last_call()
        self.assertEqual(last_http["status"], "error")
        self.assertEqual(last_http["http_status"], 500)
        self.assertEqual(last_http["error"]["code"], "MODEL_HTTP_ERROR")
        self.assertIn("HTTP 500", last_http["error"]["message"])
        self.assert_no_forbidden(json.dumps(last_http))
        self.assertEqual(len(fake_http.calls), 1)

        # Malformed 2xx body is also fail-closed and never echoes body content.
        fake_bad_json = FakeTransport(status=200, body=f"not json {FAKE_SECRET} {FAKE_META}".encode("utf-8"))
        adapter_bad = llm_model_adapter.RealModelAdapter(provider=FAKE_PROVIDER_LABEL, providers_config=cfg, config_source="providers-file", transport=fake_bad_json)
        self.assertEqual(adapter_bad.generate("test prompt", context={}), "")
        last_bad = adapter_bad.get_last_call()
        self.assertEqual(last_bad["status"], "error")
        self.assertEqual(last_bad["error"]["code"], "MODEL_RESPONSE_INVALID_JSON")
        self.assert_no_forbidden(json.dumps(last_bad))

        # Direct redaction helper (sk- pattern is constructed at runtime; no
        # key-looking literal is stored in the repository).
        sample_sk_token = "sk-" + "FAKEOTHERTOKEN1234567890"
        text, count = llm_model_adapter.redact_text(
            f"Authorization: Bearer {FAKE_SECRET}; api_key={FAKE_SECRET}; {sample_sk_token}; ok",
            [FAKE_SECRET],
        )
        self.assertNotIn(FAKE_SECRET, text)
        self.assertNotIn(sample_sk_token, text)
        self.assertIn("[REDACTED]", text)
        self.assertGreaterEqual(count, 3)

    def test_usage_and_response_metadata_allowlist_and_missing_usage(self) -> None:
        cfg = self.write_provider_config("http://127.0.0.1:9/v1")
        usage = {
            "prompt_tokens": 11,
            "completion_tokens": 7,
            "total_tokens": 18,
            "prompt_tokens_details": {"cached_tokens": 3, "note": FAKE_RESPONSE_META},
            "service_tier": FAKE_RESPONSE_META,
            "metadata": {"project": FAKE_META},
        }
        fake = FakeTransport(
            content=keep_json(),
            usage=usage,
            top_extra={"provider": FAKE_PROVIDER_LABEL, "system_fingerprint": FAKE_RESPONSE_META, "metadata": {"note": FAKE_META}},
        )
        outcome = reducer.run_reducer(
            graph_path=SMOKE_GRAPH,
            out_dir=self.out,
            adapter_name="real-model",
            allow_real_model=True,
            provider=FAKE_PROVIDER_LABEL,
            providers_config=cfg,
            config_source="providers-file",
            transport=fake,
        )
        call_file = json.loads((self.out / reducer.MODEL_CALL_ARTIFACT).read_text(encoding="utf-8"))
        self.assertEqual(call_file["usage"], {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18, "available": True})
        self.assertEqual(call_file["response_model"], FAKE_MODEL)
        self.assertEqual(call_file["response_id"], "chatcmpl-fake-lt16a-1")
        self.assert_no_forbidden(json.dumps(call_file), extra=("prompt_tokens_details", "service_tier", "system_fingerprint", "metadata"))
        self.assertTrue(outcome.evaluation.validation["valid"])

        # Missing usage: call still recorded; usage fields are null, not invented.
        out_missing = self.tmp / "out-missing-usage"
        fake_missing = FakeTransport(content=keep_json(), usage=None, top_extra={})
        fake_missing.body = {"id": "chatcmpl-no-usage", "model": FAKE_MODEL, "choices": [{"index": 0, "message": {"role": "assistant", "content": keep_json()}, "finish_reason": "length"}]}
        outcome_missing = reducer.run_reducer(
            graph_path=SMOKE_GRAPH,
            out_dir=out_missing,
            adapter_name="real-model",
            allow_real_model=True,
            provider=FAKE_PROVIDER_LABEL,
            providers_config=cfg,
            config_source="providers-file",
            transport=fake_missing,
        )
        call_missing = json.loads((out_missing / reducer.MODEL_CALL_ARTIFACT).read_text(encoding="utf-8"))
        self.assertEqual(call_missing["usage"], {"prompt_tokens": None, "completion_tokens": None, "total_tokens": None, "available": False})
        self.assertEqual(call_missing["finish_reason"], "length")
        self.assertTrue(call_missing["truncated"])
        self.assertEqual(call_missing["status"], "ok")
        self.assertTrue(outcome_missing.evaluation.validation["valid"])


# --------------------------------------------------------------------------- #
# CLI / offline_dry_run with local loopback fake HTTP provider
# --------------------------------------------------------------------------- #


class LLMAdapterCLILocalHTTPTests(OfflineBase):
    def test_cli_real_adapter_file_config_local_fake_http(self) -> None:
        provider = LocalFakeProvider(lambda rec: (200, openai_response(keep_json())))
        with provider:
            cfg = self.write_provider_config(provider.base_url)
            code, stdout, stderr = run_cli(
                reducer.main,
                [
                    "--graph", str(SMOKE_GRAPH),
                    "--out-dir", str(self.out),
                    "--adapter", "real-model",
                    "--allow-real-model",
                    "--config-source", "providers-file",
                    "--providers-config", str(cfg),
                    "--provider", FAKE_PROVIDER_LABEL,
                    "--temperature", "0.15",
                    "--max-tokens", "300",
                    "--timeout-seconds", "13",
                ],
            )
            self.assertEqual(code, 0, stderr)
            self.assertEqual(stderr, "")
            payload = json.loads(stdout)
            self.assertEqual(payload["status"], "PASS")
            self.assertTrue(payload["valid"])
            self.assertFalse(payload["mock"])
            self.assertEqual(payload["model"], FAKE_MODEL)
            self.assertEqual(payload["config_source"], "providers-file")
            self.assertEqual(payload["transport"], "urllib-http")
            self.assertEqual(payload["usage"], {**FAKE_USAGE, "available": True})
            self.assertIsInstance(payload["latency_ms"], int)
            self.assertGreaterEqual(payload["latency_ms"], 0)
            self.assertEqual(payload["outcome"], {"parse_ok": True, "validation_valid": True, "validation_status": "PASS", "error_codes": [], "keep_count": 6})
            self.assertEqual(len(provider.requests), 1)
            request = provider.requests[0]
            self.assertEqual(request["path"], "/v1/chat/completions")
            self.assertEqual(request["authorization"], "Bearer " + FAKE_SECRET)
            self.assertEqual(request["payload"]["model"], FAKE_MODEL)
            self.assertEqual(request["payload"]["temperature"], 0.15)
            self.assertEqual(request["payload"]["max_tokens"], 300)
            self.assertEqual(len(request["payload"]["messages"]), 1)
            files = self.read_artifacts(self.out)
            self.assertEqual(sorted(files), sorted(EXPECTED_ARTIFACTS))
            self.assertEqual(request["payload"]["messages"][0]["content"], files[reducer.PROMPT_ARTIFACT])
            self.assertEqual(files[reducer.RAW_RESPONSE_ARTIFACT], keep_json())
            call_file = json.loads(files[reducer.MODEL_CALL_ARTIFACT])
            self.assertEqual(call_file["status"], "ok")
            self.assertEqual(call_file["http_status"], 200)
            self.assertEqual(call_file["transport"], "urllib-http")
            self.assertEqual(call_file["config_source"], "providers-file")
            self.assertEqual(call_file["usage"], {**FAKE_USAGE, "available": True})
            self.assert_no_forbidden(stdout + stderr + "\n".join(files.values()), extra=(provider.base_url, str(cfg)))

    def test_cli_real_adapter_env_config_local_fake_http(self) -> None:
        provider = LocalFakeProvider(lambda rec: (200, openai_response(keep_json())))
        with provider:
            env = {
                llm_model_adapter.ENV_MODEL: FAKE_MODEL,
                llm_model_adapter.ENV_BASE_URL: provider.base_url,
                llm_model_adapter.ENV_API_KEY: FAKE_SECRET,
                llm_model_adapter.ENV_TEMPERATURE: "0.4",
                llm_model_adapter.ENV_MAX_TOKENS: "222",
                llm_model_adapter.ENV_TIMEOUT_SECONDS: "8",
            }
            with mock.patch.dict(os.environ, env, clear=False):
                code, stdout, stderr = run_cli(
                    reducer.main,
                    [
                        "--graph", str(SMOKE_GRAPH),
                        "--out-dir", str(self.out),
                        "--adapter", "real-model",
                        "--allow-real-model",
                        "--config-source", "env",
                    ],
                )
            self.assertEqual(code, 0, stderr)
            self.assertEqual(stderr, "")
            payload = json.loads(stdout)
            self.assertEqual(payload["status"], "PASS")
            self.assertFalse(payload["mock"])
            self.assertEqual(payload["config_source"], "environment")
            self.assertEqual(payload["model"], FAKE_MODEL)
            self.assertEqual(payload["usage"], {**FAKE_USAGE, "available": True})
            self.assertEqual(len(provider.requests), 1)
            request = provider.requests[0]
            self.assertEqual(request["authorization"], "Bearer " + FAKE_SECRET)
            self.assertEqual(request["payload"]["temperature"], 0.4)
            self.assertEqual(request["payload"]["max_tokens"], 222)
            files = self.read_artifacts(self.out)
            call_file = json.loads(files[reducer.MODEL_CALL_ARTIFACT])
            self.assertEqual(call_file["config_source"], "environment")
            self.assertEqual(call_file["request"]["temperature"], 0.4)
            self.assertEqual(call_file["request"]["max_tokens"], 222)
            self.assert_no_forbidden(stdout + stderr + "\n".join(files.values()), extra=(provider.base_url,))

    def test_cli_invalid_candidate_fail_closed_with_full_trace(self) -> None:
        bad_order = [eid(36), eid(33), eid(38)]
        provider = LocalFakeProvider(lambda rec: (200, openai_response(keep_json(bad_order))))
        with provider:
            cfg = self.write_provider_config(provider.base_url)
            code, stdout, stderr = run_cli(
                reducer.main,
                [
                    "--graph", str(SMOKE_GRAPH),
                    "--out-dir", str(self.out),
                    "--adapter", "real-model",
                    "--allow-real-model",
                    "--config-source", "providers-file",
                    "--providers-config", str(cfg),
                    "--provider", FAKE_PROVIDER_LABEL,
                ],
            )
            self.assertEqual(code, 1, stderr)
            self.assertEqual(stderr, "")
            payload = json.loads(stdout)
            self.assertEqual(payload["status"], "FAIL")
            self.assertFalse(payload["valid"])
            self.assertFalse(payload["mock"])
            self.assertIn("KEEP_OUT_OF_ORDER", payload["errors"])
            self.assertEqual(len(provider.requests), 1)
            files = self.read_artifacts(self.out)
            self.assertEqual(sorted(files), sorted(EXPECTED_ARTIFACTS))
            candidate = json.loads(files[reducer.CANDIDATE_ARTIFACT])
            validation = json.loads(files[reducer.VALIDATION_ARTIFACT])
            call_file = json.loads(files[reducer.MODEL_CALL_ARTIFACT])
            self.assertFalse(candidate["mock_run"])
            self.assertTrue(candidate["parse"]["ok"])
            self.assertFalse(validation["valid"])
            self.assertIn("KEEP_OUT_OF_ORDER", [error["code"] for error in validation["errors"]])
            self.assertEqual(call_file["status"], "ok")
            self.assertTrue(call_file["outcome"]["parse_ok"])
            self.assertFalse(call_file["outcome"]["validation_valid"])
            self.assertIn("KEEP_OUT_OF_ORDER", call_file["outcome"]["error_codes"])
            self.assertEqual(files[reducer.RAW_RESPONSE_ARTIFACT], keep_json(bad_order))
            self.assertEqual(call_file["outcome"]["error_codes"], [error["code"] for error in validation["errors"]])
            self.assertEqual(call_file["outcome"]["parse_ok"], candidate["parse"]["ok"])
            # fail-closed: trace retained, no pass artifact/state claim.
            self.assert_no_forbidden(stdout + stderr + "\n".join(files.values()), extra=(provider.base_url,))

    def test_cli_parse_failure_fail_closed_with_full_trace(self) -> None:
        raw_text = "I cannot produce JSON today."
        provider = LocalFakeProvider(lambda rec: (200, openai_response(raw_text)))
        with provider:
            cfg = self.write_provider_config(provider.base_url)
            code, stdout, stderr = run_cli(
                reducer.main,
                [
                    "--graph", str(SMOKE_GRAPH),
                    "--out-dir", str(self.out),
                    "--adapter", "real-model",
                    "--allow-real-model",
                    "--config-source", "providers-file",
                    "--providers-config", str(cfg),
                    "--provider", FAKE_PROVIDER_LABEL,
                ],
            )
            self.assertEqual(code, 1, stderr)
            payload = json.loads(stdout)
            self.assertFalse(payload["valid"])
            self.assertIn("MODEL_OUTPUT_NOT_JSON", payload["errors"])
            self.assertEqual(len(provider.requests), 1)
            files = self.read_artifacts(self.out)
            self.assertEqual(sorted(files), sorted(EXPECTED_ARTIFACTS))
            candidate = json.loads(files[reducer.CANDIDATE_ARTIFACT])
            validation = json.loads(files[reducer.VALIDATION_ARTIFACT])
            call_file = json.loads(files[reducer.MODEL_CALL_ARTIFACT])
            self.assertFalse(candidate["parse"]["ok"])
            self.assertIsNone(candidate["keep"])
            self.assertFalse(validation["valid"])
            self.assertEqual(validation["candidate"]["mock"], False)
            self.assertEqual(files[reducer.RAW_RESPONSE_ARTIFACT], raw_text)
            self.assertEqual(call_file["status"], "ok")
            self.assertFalse(call_file["outcome"]["parse_ok"])
            self.assertFalse(call_file["outcome"]["validation_valid"])
            self.assertIn("MODEL_OUTPUT_NOT_JSON", call_file["outcome"]["error_codes"])
            self.assert_no_forbidden(stdout + stderr + "\n".join(files.values()), extra=(provider.base_url,))

    def test_cli_http_error_redacted_fail_closed_no_body_or_key_leak(self) -> None:
        error_body = f"upstream error {FAKE_SECRET} {FAKE_PROVIDER_LABEL} {FAKE_META} Authorization: Bearer {FAKE_SECRET}"
        provider = LocalFakeProvider(lambda rec: (500, error_body))
        with provider:
            cfg = self.write_provider_config(provider.base_url)
            code, stdout, stderr = run_cli(
                reducer.main,
                [
                    "--graph", str(SMOKE_GRAPH),
                    "--out-dir", str(self.out),
                    "--adapter", "real-model",
                    "--allow-real-model",
                    "--config-source", "providers-file",
                    "--providers-config", str(cfg),
                    "--provider", FAKE_PROVIDER_LABEL,
                ],
            )
            self.assertEqual(code, 1, stderr)
            payload = json.loads(stdout)
            self.assertFalse(payload["valid"])
            self.assertIn("MODEL_CALL_FAILED", payload["errors"])
            self.assertEqual(len(provider.requests), 1)  # no retry
            files = self.read_artifacts(self.out)
            self.assertEqual(sorted(files), sorted(EXPECTED_ARTIFACTS))
            self.assertEqual(files[reducer.RAW_RESPONSE_ARTIFACT], "")
            candidate = json.loads(files[reducer.CANDIDATE_ARTIFACT])
            validation = json.loads(files[reducer.VALIDATION_ARTIFACT])
            call_file = json.loads(files[reducer.MODEL_CALL_ARTIFACT])
            self.assertFalse(candidate["parse"]["ok"])
            self.assertEqual(candidate["parse"]["error"]["code"], "MODEL_CALL_FAILED")
            self.assertFalse(validation["valid"])
            self.assertIn("MODEL_CALL_FAILED", [error["code"] for error in validation["errors"]])
            self.assertEqual(call_file["status"], "error")
            self.assertEqual(call_file["http_status"], 500)
            self.assertEqual(call_file["error"]["code"], "MODEL_HTTP_ERROR")
            self.assertIn("HTTP 500", call_file["error"]["message"])
            self.assertIn("MODEL_CALL_FAILED", call_file["outcome"]["error_codes"])
            self.assertFalse(call_file["outcome"]["parse_ok"])
            self.assertFalse(call_file["outcome"]["validation_valid"])
            self.assert_no_forbidden(stdout + stderr + "\n".join(files.values()), extra=(provider.base_url, error_body))

    def test_offline_dry_run_real_adapter_local_fake_http(self) -> None:
        provider = LocalFakeProvider(lambda rec: (200, openai_response(keep_json())))
        out_dir = self.tmp / "dry-real"
        with provider:
            cfg = self.write_provider_config(provider.base_url)
            code, stdout, stderr = run_cli(
                offline_dry_run.main,
                [
                    "--out-dir", str(out_dir),
                    "--adapter", "real-model",
                    "--allow-real-model",
                    "--config-source", "providers-file",
                    "--providers-config", str(cfg),
                    "--provider", FAKE_PROVIDER_LABEL,
                ],
            )
            self.assertEqual(code, 0, stderr)
            self.assertEqual(stderr, "")
            payload = json.loads(stdout)
            self.assertEqual(payload["status"], "PASS")
            self.assertFalse(payload["mock"])
            self.assertEqual(payload["model"], FAKE_MODEL)
            self.assertEqual(payload["usage"], {**FAKE_USAGE, "available": True})
            self.assertIsInstance(payload["latency_ms"], int)
            self.assertEqual(payload["config_source"], "providers-file")
            self.assertEqual(len(provider.requests), 1)
            files = self.read_artifacts(out_dir)
            self.assertEqual(sorted(files), sorted(("graph.json", "graph_build_report.json") + EXPECTED_ARTIFACTS))
            call_file = json.loads(files[reducer.MODEL_CALL_ARTIFACT])
            self.assertEqual(call_file["status"], "ok")
            self.assertEqual(call_file["model"], FAKE_MODEL)
            self.assert_no_forbidden(stdout + stderr + "\n".join(files.values()), extra=(provider.base_url, str(cfg)))


# --------------------------------------------------------------------------- #
# RunService integration (backend run artifacts + fail-closed state machine)
# --------------------------------------------------------------------------- #


class RunServiceRealReductionTests(OfflineBase):
    def _service(self, adapter, *, allow: bool) -> RunService:
        service = RunService(
            runs_root=self.tmp / "runs",
            uploads_root=self.tmp / "uploads",
            reduction_adapter=adapter,
            allow_real_reduction=allow,
            auto_recover_replay=False,
        )
        self.addCleanup(service.close)
        return service

    def _real_adapter(self, transport, base_url: str = "http://127.0.0.1:9/v1"):
        cfg = self.write_provider_config(base_url)
        return llm_model_adapter.RealModelAdapter(provider=FAKE_PROVIDER_LABEL, providers_config=cfg, config_source="providers-file", transport=transport)

    def test_run_service_real_reduction_success_records_artifacts_and_flags(self) -> None:
        fake = FakeTransport(content=keep_json(), delay=0.02)
        service = self._service(self._real_adapter(fake), allow=True)
        detail = service.create_run(CreateRunInput(run_id="lt16a-real-ok-001", note="LT-WO-16A fake transport", reduction_adapter="real-model"))
        self.assertEqual(detail["state"], "VALIDATED")
        self.assertEqual(detail["status"], "ok")
        self.assertTrue(detail["offline_only"])
        self.assertFalse(detail["mock"])
        self.assertTrue(detail["real_model_called"])
        self.assertFalse(detail["device_started"])
        self.assertEqual(len(fake.calls), 1)
        run_dir = self.tmp / "runs" / "lt16a-real-ok-001"
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        request = json.loads((run_dir / "request.json").read_text(encoding="utf-8"))
        candidate = json.loads((run_dir / "candidate_keep.json").read_text(encoding="utf-8"))
        validation = json.loads((run_dir / "validation.json").read_text(encoding="utf-8"))
        call_file = json.loads((run_dir / reducer.MODEL_CALL_ARTIFACT).read_text(encoding="utf-8"))
        self.assertFalse(manifest["mock"])
        self.assertTrue(manifest["real_model_called"])
        self.assertTrue(manifest["offline_only"])
        self.assertEqual(request["server_resolved"]["adapter"], "real-model")
        self.assertTrue(request["server_resolved"]["real_model"])
        self.assertFalse(candidate["mock_run"])
        self.assertTrue(candidate["parse"]["ok"])
        self.assertEqual(candidate["keep"], VALID_KEEP)
        self.assertTrue(validation["valid"])
        self.assertEqual(validation["scope"], reducer.REAL_MODEL_SCOPE)
        self.assertEqual(candidate["model_call_file"], reducer.MODEL_CALL_ARTIFACT)
        self.assertEqual(candidate["model_call"]["model"], FAKE_MODEL)
        self.assertEqual(candidate["model_call"]["usage"], {**FAKE_USAGE, "available": True})
        self.assertEqual(manifest["candidate"]["model"], FAKE_MODEL)
        self.assertEqual(manifest["candidate"]["model_call_file"], reducer.MODEL_CALL_ARTIFACT)
        self.assertEqual(manifest["candidate"]["usage"], {**FAKE_USAGE, "available": True})
        self.assertIsInstance(manifest["candidate"]["latency_ms"], int)
        self.assertEqual(manifest["candidate"]["call_status"], "ok")
        self.assertEqual(manifest["candidate"]["call_sha256"], sha256_file(run_dir / reducer.MODEL_CALL_ARTIFACT))
        self.assertEqual(manifest["validation"]["model_call_file"], reducer.MODEL_CALL_ARTIFACT)
        self.assertEqual(call_file["status"], "ok")
        self.assertEqual(call_file["model"], FAKE_MODEL)
        self.assertEqual(call_file["config_source"], "providers-file")
        self.assertEqual(call_file["usage"], {**FAKE_USAGE, "available": True})
        self.assertEqual(call_file["outcome"], {"parse_ok": True, "validation_valid": True, "validation_status": "PASS", "error_codes": [], "keep_count": 6})
        self.assertEqual(call_file["candidate_sha256"], sha256_file(run_dir / "candidate_keep.json"))
        self.assertEqual(call_file["validation_sha256"], sha256_file(run_dir / "validation.json"))
        self.assertIn(reducer.MODEL_CALL_ARTIFACT, manifest["artifacts"])
        for name in EXPECTED_ARTIFACTS:
            self.assertTrue((run_dir / name).is_file(), name)
        result = service.get_result("lt16a-real-ok-001")
        self.assertFalse(result["mock"])
        self.assertTrue(result["real_model_called"])
        self.assertEqual(result["result_kind"], "offline-reduction-only")
        self.assertFalse(result["is_replay_result"])
        self.assertTrue(any("real model reducer call was recorded" in note for note in result["notes"]))
        self.assertFalse(any("No real model was called" in note for note in result["notes"]))
        self.assert_no_forbidden("\n".join(self.read_artifacts(run_dir).values()))

    def test_run_service_real_reduction_invalid_candidate_fail_closed(self) -> None:
        fake = FakeTransport(content=keep_json([eid(36), eid(33), eid(38)]))
        service = self._service(self._real_adapter(fake), allow=True)
        detail = service.create_run(CreateRunInput(run_id="lt16a-real-bad-001", reduction_adapter="real-model"))
        self.assertEqual(detail["state"], "REDUCED")
        self.assertEqual(detail["status"], "validation_failed")
        self.assertFalse(detail["mock"])
        self.assertTrue(detail["real_model_called"])
        self.assertEqual(len(fake.calls), 1)
        run_dir = self.tmp / "runs" / "lt16a-real-bad-001"
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        candidate = json.loads((run_dir / "candidate_keep.json").read_text(encoding="utf-8"))
        validation = json.loads((run_dir / "validation.json").read_text(encoding="utf-8"))
        call_file = json.loads((run_dir / reducer.MODEL_CALL_ARTIFACT).read_text(encoding="utf-8"))
        self.assertEqual([item["state"] for item in manifest["state_history"]].count("VALIDATED"), 0)
        self.assertEqual(manifest["errors"][-1]["code"], "KEEP_OUT_OF_ORDER")
        self.assertFalse(validation["valid"])
        self.assertIn("KEEP_OUT_OF_ORDER", [error["code"] for error in validation["errors"]])
        self.assertTrue(candidate["parse"]["ok"])
        self.assertFalse(candidate["mock_run"])
        self.assertEqual(call_file["status"], "ok")
        self.assertFalse(call_file["outcome"]["validation_valid"])
        self.assertIn("KEEP_OUT_OF_ORDER", call_file["outcome"]["error_codes"])
        self.assertEqual(manifest["candidate"]["call_status"], "ok")
        self.assertEqual(manifest["validation"]["status"], "FAIL")
        for name in EXPECTED_ARTIFACTS:
            self.assertTrue((run_dir / name).is_file(), name)
        self.assertEqual((run_dir / reducer.RAW_RESPONSE_ARTIFACT).read_text(encoding="utf-8"), keep_json([eid(36), eid(33), eid(38)]))
        self.assert_no_forbidden("\n".join(self.read_artifacts(run_dir).values()))

    def test_run_service_real_adapter_requires_explicit_allow_flag(self) -> None:
        fake = FakeTransport(content=keep_json())
        adapter = self._real_adapter(fake)
        service = self._service(adapter, allow=False)
        with self.assertRaises(RunServiceError) as caught:
            service.create_run(CreateRunInput(run_id="lt16a-real-noallow-001", reduction_adapter="real-model"))
        self.assertEqual(caught.exception.code, "REAL_REDUCTION_NOT_AUTHORIZED")
        self.assertEqual(fake.calls, [])
        self.assertFalse((self.tmp / "runs" / "lt16a-real-noallow-001").exists())
        self.assertEqual(service.list_runs(), [])
        self.assertFalse((self.tmp / "runs" / "lt16a-real-noallow-001" / "candidate_keep.json").exists())

    def test_run_service_real_http_error_fail_closed_and_redacted(self) -> None:
        fake = FakeTransport(status=500, body=f"upstream {FAKE_SECRET} {FAKE_PROVIDER_LABEL} {FAKE_META}".encode("utf-8"))
        service = self._service(self._real_adapter(fake), allow=True)
        detail = service.create_run(CreateRunInput(run_id="lt16a-real-http500-001", reduction_adapter="real-model"))
        self.assertEqual(detail["state"], "REDUCED")
        self.assertEqual(detail["status"], "validation_failed")
        self.assertTrue(detail["real_model_called"])
        self.assertEqual(len(fake.calls), 1)  # no retry
        run_dir = self.tmp / "runs" / "lt16a-real-http500-001"
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        validation = json.loads((run_dir / "validation.json").read_text(encoding="utf-8"))
        call_file = json.loads((run_dir / reducer.MODEL_CALL_ARTIFACT).read_text(encoding="utf-8"))
        self.assertEqual(manifest["errors"][-1]["code"], "MODEL_CALL_FAILED")
        self.assertFalse(validation["valid"])
        self.assertIn("MODEL_CALL_FAILED", [error["code"] for error in validation["errors"]])
        self.assertEqual((run_dir / reducer.RAW_RESPONSE_ARTIFACT).read_text(encoding="utf-8"), "")
        self.assertEqual(call_file["status"], "error")
        self.assertEqual(call_file["http_status"], 500)
        self.assertEqual(call_file["error"]["code"], "MODEL_HTTP_ERROR")
        self.assertFalse(call_file["outcome"]["parse_ok"])
        self.assertFalse(call_file["outcome"]["validation_valid"])
        self.assertIn("MODEL_CALL_FAILED", call_file["outcome"]["error_codes"])
        for name in EXPECTED_ARTIFACTS:
            self.assertTrue((run_dir / name).is_file(), name)
        self.assert_no_forbidden("\n".join(self.read_artifacts(run_dir).values()))


if __name__ == "__main__":
    unittest.main()
