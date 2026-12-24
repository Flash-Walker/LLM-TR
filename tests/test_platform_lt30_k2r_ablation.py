"""LT-30 offline tests: K2R reducer option and raw-trace no-graph ablation.

No device is touched and no real provider is contacted.  K2R is exercised
through (a) the adapter's subprocess I/O contract using a temporary fake
script and (b) an injected fake K2R adapter in the service/API.  The raw-trace
ablation is exercised through the real-model adapter against a local 127.0.0.1
loopback fake provider using the synthetic test package.  Repository ``runs/``
is never written.
"""

from __future__ import annotations

import copy
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "platform" / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import reducer  # noqa: E402
import k2r_reducer  # noqa: E402
from run_service import CreateRunInput, RunService, RunServiceError  # noqa: E402

try:
    from fastapi.testclient import TestClient

    import api as api_module

    FASTAPI_AVAILABLE = True
except Exception:  # pragma: no cover - depends on interpreter
    TestClient = None  # type: ignore[assignment]
    api_module = None  # type: ignore[assignment]
    FASTAPI_AVAILABLE = False

try:
    from tests.test_platform_lt21_real_reduction import (
        FAKE_MODEL,
        FAKE_PROVIDER_LABEL,
        FAKE_SECRET,
        LocalFakeProvider,
        keep_json,
        make_namespace,
        openai_response,
    )
    from tests.test_platform_api import _synthetic_package_files, _zip_from_files
except ImportError:  # unittest discover -s tests imports modules as top-level
    from test_platform_lt21_real_reduction import (  # type: ignore[no-redef]
        FAKE_MODEL,
        FAKE_PROVIDER_LABEL,
        FAKE_SECRET,
        LocalFakeProvider,
        keep_json,
        make_namespace,
        openai_response,
    )
    from test_platform_api import _synthetic_package_files, _zip_from_files  # type: ignore[no-redef]

SYNTH_KEEP = [f"pkg_synth_v1-line-{line:06d}" for line in range(2, 6)]
REAL_K2R_SCRIPT = k2r_reducer.DEFAULT_K2R_SCRIPT


class FakeK2RAdapter:
    """Injected K2R stand-in for service/API tests (no subprocess/device/LLM)."""

    name = "k2r-fake-lt30"
    kind = "k2r"
    provider = "local-k2r"
    model = k2r_reducer.K2R_MODEL
    is_mock = False
    llm_called = False
    version = k2r_reducer.K2R_VERSION

    def __init__(self, *, keep_override: list[str] | None = None) -> None:
        self.keep_override = keep_override
        self.last_call: dict[str, Any] | None = None
        self.calls = 0

    def info(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "provider": self.provider,
            "model": self.model,
            "mock": False,
            "llm_called": False,
            "version": self.version,
            "algorithm": k2r_reducer.K2R_ALGORITHM,
            "source_script": r"D:\KEA\v1.0.3\Kea2\Reducer_kea\version_9.0\pruneStepsLog_v8.py",
            "source_script_sha256": "fake-sha256-for-test",
            "source_workspace": "Reducer_kea/version_9.0",
            "device_serial": "emulator-5556",
        }

    def generate(self, prompt: str, *, context: Any = None) -> str:  # noqa: ARG002
        self.calls += 1
        context = context or {}
        rows = context.get("events") or []
        anchors = context.get("anchors") or []
        if self.keep_override is not None:
            keep = list(self.keep_override)
        else:
            anchor_ids = {anchor.event_id for anchor in anchors}
            rounds = []
            for anchor in anchors:
                if anchor.pbt_id and anchor.pbt_id not in rounds:
                    rounds.append(anchor.pbt_id)
            if rounds:
                keep_ids = {row["event_id"] for row in rows if row.get("pbt_id") in rounds}
            else:
                keep_ids = set()
            keep_ids |= anchor_ids
            keep = [row["event_id"] for row in rows if row["event_id"] in keep_ids]
        self.last_call = {
            "call_id": "k2rrun-fake-lt30",
            "adapter": self.info(),
            "method": "k2r",
            "llm_called": False,
            "mock": False,
            "status": "ok",
            "exit_code": 0,
            "kept_count": len(keep),
            "stats_summary": {
                "original": len(rows),
                "tail_prune_events": 0,
                "script_prune_events": 0,
                "monkey_prune_events": len(keep),
                "total_deleted": max(0, len(rows) - len(keep)),
                "reduction_rate": 0.0,
                "final_verify_status": "passed",
                "final_verify_bug_reproduced": True,
                "bug_fails": 1,
            },
            "error": None,
        }
        return json.dumps({"keep": keep, "rationale": "fake K2R output for LT-30 tests"}, ensure_ascii=False)

    def get_last_call(self) -> dict[str, Any] | None:
        return copy.deepcopy(self.last_call)


def _write_fake_k2r_script(path: Path, *, final_status: str = "passed", kept_lines: tuple[int, ...] = (1, 4)) -> Path:
    source = f"""import json, sys
from pathlib import Path
steps = Path(sys.argv[1])
out = Path(sys.argv[3])
out.mkdir(parents=True, exist_ok=True)
lines = steps.read_text(encoding="utf-8").splitlines()
kept = [lines[i - 1] for i in {kept_lines!r}]
(out / "step_result.log").write_text("\\n".join(kept) + "\\n", encoding="utf-8")
stats = {{"reduce": {{"original": len(lines), "tail_prune": {{"events": 1}}, "script_prune": {{"events": 0}},
         "monkey_prune": {{"events": len(kept)}}, "total_deleted": len(lines) - len(kept),
         "reduction_rate": round((len(lines) - len(kept)) / len(lines), 4),
         "final_verify": {{"status": "{final_status}", "bug_reproduced": True}}}}, "bug_fails": 1}}
(out / "stats.json").write_text(json.dumps(stats), encoding="utf-8")
"""
    path.write_text(source, encoding="utf-8")
    return path


class K2RAdapterUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.steps = self.tmp / "steps.log"
        self.lines = [json.dumps({"Type": "Script", "i": i}, ensure_ascii=False) for i in range(1, 6)]
        self.steps.write_text("\n".join(self.lines) + "\n", encoding="utf-8")
        self.normalized = self.tmp / "normalized.jsonl"
        self.normalized.write_text(
            "\n".join(
                json.dumps({"event_id": f"ev-{i}", "source_line_1based": i}, ensure_ascii=False)
                for i in range(1, 6)
            )
            + "\n",
            encoding="utf-8",
        )
        self.source_map = self.tmp / "source_map.jsonl"
        self.source_map.write_text("", encoding="utf-8")

    def _context(self) -> dict[str, Any]:
        return {
            "trace_source": {
                "steps_log": str(self.steps),
                "normalized_path": str(self.normalized),
                "source_map_path": str(self.source_map),
                "run_dir": str(self.tmp / "run"),
                "app_package": "net.example.app",
            }
        }

    def test_default_serial_is_5556_and_5554_is_refused(self) -> None:
        script = _write_fake_k2r_script(self.tmp / "fake_k2r.py")
        adapter = k2r_reducer.K2RReducerAdapter(script_path=script)
        self.assertEqual(adapter.device_serial, "emulator-5556")
        self.assertFalse(adapter.is_mock)
        self.assertFalse(adapter.llm_called)
        for bad in ("5554", "emulator-5554"):
            with self.assertRaises(k2r_reducer.K2RAdapterError) as caught:
                k2r_reducer.K2RReducerAdapter(script_path=script, device_serial=bad)
            self.assertEqual(caught.exception.code, "K2R_DEVICE_SERIAL_FORBIDDEN")

    def test_existing_k2r_script_metadata_is_verified_without_execution(self) -> None:
        if not REAL_K2R_SCRIPT.is_file():
            self.skipTest("existing K2R script not present in this environment")
        adapter = k2r_reducer.K2RReducerAdapter()
        info = adapter.info()
        self.assertEqual(info["kind"], "k2r")
        self.assertFalse(info["llm_called"])
        self.assertEqual(info["version"], k2r_reducer.K2R_VERSION)
        self.assertEqual(info["source_script"], str(REAL_K2R_SCRIPT.resolve()))
        self.assertEqual(
            info["source_script_sha256"],
            hashlib.sha256(REAL_K2R_SCRIPT.read_bytes()).hexdigest(),
        )
        self.assertEqual(info["device_serial"], "emulator-5556")
        self.assertEqual(adapter.call_count, 0)

    def test_fake_script_success_maps_kept_lines_and_records_no_llm(self) -> None:
        script = _write_fake_k2r_script(self.tmp / "fake_k2r.py")
        adapter = k2r_reducer.K2RReducerAdapter(script_path=script, python_executable=sys.executable)
        raw = adapter.generate("ignored prompt", context=self._context())
        payload = json.loads(raw)
        self.assertEqual(payload["keep"], ["ev-1", "ev-4"])
        call = adapter.get_last_call()
        self.assertEqual(call["status"], "ok")
        self.assertEqual(call["kept_count"], 2)
        self.assertEqual(call["stats_summary"]["final_verify_status"], "passed")
        self.assertFalse(call["llm_called"])
        self.assertTrue((Path(call["output_dir"]) / "stats.json").is_file())
        self.assertTrue((Path(call["output_dir"]) / "step_result.log").is_file())

    def test_failed_final_verify_fails_closed(self) -> None:
        script = _write_fake_k2r_script(self.tmp / "fake_k2r_fail.py", final_status="failed")
        adapter = k2r_reducer.K2RReducerAdapter(script_path=script, python_executable=sys.executable)
        payload = json.loads(adapter.generate("ignored", context=self._context()))
        self.assertIn("error", payload)
        call = adapter.get_last_call()
        self.assertEqual(call["status"], "error")
        self.assertEqual(call["error"]["code"], "K2R_FINAL_VERIFY_NOT_PASSED")

    def test_unmappable_kept_line_fails_closed(self) -> None:
        script = _write_fake_k2r_script(self.tmp / "fake_k2r_bad.py", kept_lines=(1, 4))
        original = script.read_text(encoding="utf-8")
        script.write_text(original.replace('kept = [lines[i - 1] for i in (1, 4)]', 'kept = ["not-a-trace-line"]'), encoding="utf-8")
        adapter = k2r_reducer.K2RReducerAdapter(script_path=script, python_executable=sys.executable)
        payload = json.loads(adapter.generate("ignored", context=self._context()))
        self.assertEqual(payload["error"]["code"], "K2R_OUTPUT_UNMAPPABLE")

    def test_map_kept_lines_rejects_order_and_duplicate_mapping(self) -> None:
        events = [{"event_id": f"ev-{i}", "source_line_1based": i} for i in range(1, 6)]
        with self.assertRaises(k2r_reducer.K2RAdapterError) as caught:
            k2r_reducer.map_kept_lines_to_event_ids(self.lines, [self.lines[3], self.lines[0]], events)
        self.assertEqual(caught.exception.code, "K2R_OUTPUT_UNMAPPABLE")


class K2RServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.runs_root = self.tmp / "runs"
        self.uploads_root = self.tmp / "uploads"

    def test_k2r_request_without_opt_in_is_rejected_before_run_dir(self) -> None:
        service = RunService(runs_root=self.runs_root, uploads_root=self.uploads_root)
        self.addCleanup(service.close)
        with self.assertRaises(RunServiceError) as caught:
            service.create_run(CreateRunInput(run_id="lt30-k2r-denied", reduction_adapter="k2r"))
        self.assertEqual(caught.exception.code, "K2R_REDUCTION_NOT_AUTHORIZED")
        self.assertEqual(caught.exception.status_code, 400)
        self.assertFalse((self.runs_root / "lt30-k2r-denied").exists())

    def test_injected_k2r_adapter_requires_explicit_flag_and_validates_without_llm(self) -> None:
        adapter = FakeK2RAdapter()
        denied = RunService(runs_root=self.runs_root, uploads_root=self.uploads_root, reduction_adapter=adapter)
        self.addCleanup(denied.close)
        with self.assertRaises(RunServiceError) as caught:
            denied.create_run(CreateRunInput(run_id="lt30-k2r-denied-2", reduction_adapter="k2r"))
        self.assertEqual(caught.exception.code, "K2R_REDUCTION_NOT_AUTHORIZED")
        self.assertFalse((self.runs_root / "lt30-k2r-denied-2").exists())
        self.assertEqual(adapter.calls, 0)

    def test_injected_k2r_run_reaches_validated_with_k2r_markers(self) -> None:
        adapter = FakeK2RAdapter()
        service = RunService(
            runs_root=self.runs_root,
            uploads_root=self.uploads_root,
            reduction_adapter=adapter,
            allow_k2r_reduction=True,
        )
        self.addCleanup(service.close)
        detail = service.create_run(CreateRunInput(run_id="lt30-k2r-ok", reduction_adapter="k2r"))
        self.assertEqual(detail["state"], "VALIDATED")
        self.assertFalse(detail["mock"])
        self.assertFalse(detail["real_model_called"])
        self.assertEqual(adapter.calls, 1)
        run_dir = self.runs_root / "lt30-k2r-ok"
        files = {p.name for p in run_dir.iterdir() if p.is_file()}
        self.assertIn(reducer.K2R_RUN_ARTIFACT, files)
        self.assertNotIn(reducer.MODEL_CALL_ARTIFACT, files)
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["reduction"]["effective"], "k2r")
        self.assertFalse(manifest["mock"])
        self.assertFalse(manifest["real_model_called"])
        self.assertFalse(manifest["llm_called"])
        self.assertEqual(manifest["candidate"]["reduction_method"], "k2r")
        self.assertFalse(manifest["candidate"]["llm_called"])
        self.assertEqual(manifest["candidate"]["adapter"]["kind"], "k2r")
        self.assertEqual(manifest["candidate"]["adapter"]["source_script_sha256"], "fake-sha256-for-test")
        candidate = json.loads((run_dir / "candidate_keep.json").read_text(encoding="utf-8"))
        validation = json.loads((run_dir / "validation.json").read_text(encoding="utf-8"))
        k2r_run = json.loads((run_dir / reducer.K2R_RUN_ARTIFACT).read_text(encoding="utf-8"))
        self.assertEqual(candidate["reduction_method"], "k2r")
        self.assertEqual(candidate["adapter"]["kind"], "k2r")
        self.assertFalse(candidate["llm_called"])
        self.assertEqual(candidate["k2r_run_file"], reducer.K2R_RUN_ARTIFACT)
        self.assertTrue(validation["valid"])
        self.assertEqual(validation["k2r_run_file"], reducer.K2R_RUN_ARTIFACT)
        self.assertFalse(validation["llm_called"])
        self.assertEqual(k2r_run["method"], "k2r")
        self.assertFalse(k2r_run["llm_called"])
        self.assertEqual(k2r_run["outcome"]["llm_called"], False)
        self.assertTrue(k2r_run["outcome"]["validation_valid"])

    def test_k2r_config_with_failed_validation_fails_closed(self) -> None:
        adapter = FakeK2RAdapter(keep_override=["pkg_not_exist-line-999999"])
        service = RunService(
            runs_root=self.runs_root,
            uploads_root=self.uploads_root,
            reduction_adapter=adapter,
            allow_k2r_reduction=True,
        )
        self.addCleanup(service.close)
        detail = service.create_run(CreateRunInput(run_id="lt30-k2r-badkeep", reduction_adapter="k2r"))
        self.assertEqual(detail["state"], "REDUCED")
        self.assertEqual(detail["status"], "validation_failed")
        self.assertFalse(detail["mock"])
        run_dir = self.runs_root / "lt30-k2r-badkeep"
        self.assertTrue((run_dir / reducer.K2R_RUN_ARTIFACT).is_file())
        validation = json.loads((run_dir / "validation.json").read_text(encoding="utf-8"))
        self.assertFalse(validation["valid"])
        self.assertIn("KEEP_OUT_OF_BOUNDS", [error["code"] for error in validation["errors"]])


@unittest.skipUnless(FASTAPI_AVAILABLE, "FastAPI/TestClient not available in this interpreter")
class LT30APITests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.runs_root = self.tmp / "runs"
        self.uploads_root = self.tmp / "uploads"

    def _write_provider_config(self, base_url: str) -> Path:
        path = self.tmp / "providers.json"
        path.write_text(
            json.dumps(
                {
                    FAKE_PROVIDER_LABEL: {
                        "base_url": base_url,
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
        return path

    def _build_real_app(self, responder):
        provider = LocalFakeProvider(responder)
        provider.__enter__()
        self.addCleanup(provider.__exit__)
        cfg = self._write_provider_config(provider.base_url)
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
        self.addCleanup(app.state.service.close)
        return app, provider

    def _upload_synthetic_package(self, client: Any) -> str:
        resp = client.post(
            "/api/packages",
            files={"file": ("lt30_pkg.zip", _zip_from_files(_synthetic_package_files()), "application/zip")},
        )
        self.assertEqual(resp.status_code, 201, resp.text)
        return resp.json()["package_id"]

    def test_default_backend_has_no_reducer_and_rejects_k2r_raw_and_mock(self) -> None:
        app = api_module.build_app_from_args(make_namespace(), runs_root=self.runs_root, uploads_root=self.uploads_root)
        self.addCleanup(app.state.service.close)
        client = TestClient(app)
        health = client.get("/api/health").json()
        self.assertEqual(health["reduction_modes_available"], [])
        self.assertFalse(health["reduction_k2r_available"])
        self.assertEqual(health["reduction_ablation_modes_available"], [])
        self.assertFalse(health["allow_k2r_reduction"])
        omitted = client.post("/api/runs", json={"run_id": "lt30-denied-omitted"})
        self.assertEqual(omitted.status_code, 400, omitted.text)
        self.assertEqual(omitted.json()["detail"]["code"], "REDUCTION_METHOD_REQUIRED")
        self.assertFalse((self.runs_root / "lt30-denied-omitted").exists())
        mock_rejected = client.post(
            "/api/runs", json={"run_id": "lt30-denied-mock", "reduction_adapter": "mock"}
        )
        self.assertEqual(mock_rejected.status_code, 422, mock_rejected.text)
        self.assertFalse((self.runs_root / "lt30-denied-mock").exists())
        for body, expected_code in (
            ({"run_id": "lt30-denied-k2r", "reduction_adapter": "k2r"}, "K2R_REDUCTION_NOT_AUTHORIZED"),
            ({"run_id": "lt30-denied-raw", "reduction_adapter": "real-model-raw"}, "REAL_REDUCTION_NOT_AUTHORIZED"),
            (
                {"run_id": "lt30-denied-abl", "reduction_adapter": "real-model", "ablation": "raw_trace_no_graph"},
                "REAL_REDUCTION_NOT_AUTHORIZED",
            ),
        ):
            resp = client.post("/api/runs", json=body)
            self.assertEqual(resp.status_code, 400, resp.text)
            payload = resp.json()
            err = payload.get("detail") if isinstance(payload.get("detail"), dict) else payload
            self.assertEqual(err["code"], expected_code)
            self.assertFalse((self.runs_root / body["run_id"]).exists())

    def test_k2r_backend_health_and_launch_option_validation(self) -> None:
        if not REAL_K2R_SCRIPT.is_file():
            self.skipTest("existing K2R script not present in this environment")
        app = api_module.build_app_from_args(
            make_namespace(reduction_adapter="k2r", allow_k2r_reduction=True),
            runs_root=self.runs_root,
            uploads_root=self.uploads_root,
        )
        self.addCleanup(app.state.service.close)
        health = TestClient(app).get("/api/health").json()
        self.assertTrue(health["reduction_k2r_available"])
        self.assertFalse(health["reduction_real_model_enabled"])
        self.assertFalse(health["reduction_real_model_available"])
        self.assertEqual(health["reduction_modes_available"], ["k2r"])
        self.assertEqual(health["reduction_ablation_modes_available"], [])
        self.assertEqual(health["reduction_adapter_kind"], "k2r")
        self.assertEqual(health["reduction_adapter"]["kind"], "k2r")
        self.assertFalse(health["reduction_adapter"]["llm_called"])
        info = health["reduction_k2r_info"]
        self.assertEqual(info["version"], k2r_reducer.K2R_VERSION)
        self.assertEqual(info["source_script_sha256"], hashlib.sha256(REAL_K2R_SCRIPT.read_bytes()).hexdigest())
        self.assertEqual(info["device_serial"], "emulator-5556")
        self.assertTrue(health["launch_options"]["allow_k2r_reduction"])

        for kwargs in (
            {"reduction_adapter": "k2r", "allow_k2r_reduction": False},
            {"reduction_adapter": "mock", "allow_k2r_reduction": True},
            {"reduction_adapter": "k2r", "allow_k2r_reduction": True, "read_only": True},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    api_module.build_app_from_args(
                        make_namespace(**kwargs),
                        runs_root=self.tmp / "bad-runs",
                        uploads_root=self.tmp / "bad-uploads",
                    )

    def test_real_backend_with_k2r_opt_in_exposes_all_modes_side_by_side(self) -> None:
        if not REAL_K2R_SCRIPT.is_file():
            self.skipTest("existing K2R script not present in this environment")
        provider = LocalFakeProvider(lambda _record: (200, openai_response(keep_json(SYNTH_KEEP))))
        provider.__enter__()
        self.addCleanup(provider.__exit__)
        cfg = self._write_provider_config(provider.base_url)
        app = api_module.build_app_from_args(
            make_namespace(
                reduction_adapter="real-model",
                allow_real_reduction=True,
                reduction_provider=FAKE_PROVIDER_LABEL,
                reduction_providers_config=str(cfg),
                reduction_config_source="providers-file",
                reduction_model=FAKE_MODEL,
                allow_k2r_reduction=True,
            ),
            runs_root=self.runs_root,
            uploads_root=self.uploads_root,
        )
        self.addCleanup(app.state.service.close)
        health = TestClient(app).get("/api/health").json()
        self.assertTrue(health["reduction_real_model_available"])
        self.assertTrue(health["reduction_k2r_available"])
        self.assertEqual(health["reduction_modes_available"], ["real-model", "k2r"])
        self.assertEqual(health["reduction_ablation_modes_available"], ["real-model-raw"])
        self.assertEqual(health["reduction_adapter_kind"], "real-model")
        self.assertEqual(health["reduction_k2r_info"]["kind"], "k2r")
        self.assertFalse(health["reduction_k2r_info"]["llm_called"])
        self.assertTrue(health["launch_options"]["allow_k2r_reduction"])

    def test_k2r_api_run_with_injected_adapter_marks_all_artifacts(self) -> None:
        adapter = FakeK2RAdapter()
        app = api_module.create_app(
            runs_root=self.runs_root,
            uploads_root=self.uploads_root,
            reduction_adapter=adapter,
            allow_k2r_reduction=True,
        )
        self.addCleanup(app.state.service.close)
        client = TestClient(app)
        package_id = self._upload_synthetic_package(client)
        resp = client.post("/api/runs", json={"run_id": "lt30-api-k2r", "package_id": package_id, "reduction_adapter": "k2r"})
        self.assertIn(resp.status_code, (200, 201), resp.text)
        detail = resp.json()
        self.assertEqual(detail["state"], "VALIDATED")
        self.assertFalse(detail["mock"])
        self.assertFalse(detail["real_model_called"])
        self.assertEqual(detail["reduction"]["effective"], "k2r")
        self.assertEqual(detail["reduction"]["method"], "k2r")
        self.assertFalse(detail["reduction"]["llm_called"])
        get_detail = client.get("/api/runs/lt30-api-k2r").json()
        self.assertEqual(get_detail["reduction"]["kind"], "k2r")
        self.assertFalse(get_detail["real_model_called"])

    def test_raw_trace_ablation_loopback_no_graph_artifacts(self) -> None:
        app, provider = self._build_real_app(lambda _record: (200, openai_response(keep_json(SYNTH_KEEP))))

        def upload(client: Any) -> str:
            return self._upload_synthetic_package(client)

        client = TestClient(app)
        package_id = upload(client)
        resp = client.post(
            "/api/runs",
            json={
                "run_id": "lt30-api-raw-ok",
                "package_id": package_id,
                "reduction_adapter": "real-model-raw",
                "ablation": "raw_trace_no_graph",
            },
        )
        self.assertIn(resp.status_code, (200, 201), resp.text)
        detail = resp.json()
        self.assertEqual(detail["state"], "VALIDATED", detail)
        self.assertEqual(detail["status"], "ok")
        self.assertFalse(detail["mock"])
        self.assertTrue(detail["real_model_called"])
        self.assertFalse(detail["graph_generated"])
        run_dir = self.runs_root / "lt30-api-raw-ok"
        self.assertFalse((run_dir / "graph.json").exists())
        self.assertFalse((run_dir / "graph_build_report.json").exists())
        for name in (
            reducer.PROMPT_ARTIFACT,
            reducer.RAW_RESPONSE_ARTIFACT,
            reducer.CANDIDATE_ARTIFACT,
            reducer.VALIDATION_ARTIFACT,
            reducer.MODEL_CALL_ARTIFACT,
        ):
            self.assertTrue((run_dir / name).is_file(), name)
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["reduction"]["effective"], "real-model-raw")
        self.assertEqual(manifest["reduction"]["ablation"], "raw_trace_no_graph")
        self.assertFalse(manifest["reduction"]["graph_generated"])
        self.assertFalse(manifest["reduction"]["mock"])
        self.assertTrue(manifest["reduction"]["real_model_called"])
        self.assertFalse(manifest["graph_generated"])
        self.assertFalse(manifest["graph"]["generated"])
        self.assertIsNone(manifest["graph"]["sha256"])
        self.assertIsNone(manifest["graph"]["summary"])
        self.assertEqual(manifest["ablation"], "raw_trace_no_graph")
        self.assertFalse(manifest["mock"])
        self.assertTrue(manifest["real_model_called"])
        self.assertTrue(manifest["llm_called"])
        candidate = json.loads((run_dir / "candidate_keep.json").read_text(encoding="utf-8"))
        validation = json.loads((run_dir / "validation.json").read_text(encoding="utf-8"))
        model_call = json.loads((run_dir / reducer.MODEL_CALL_ARTIFACT).read_text(encoding="utf-8"))
        steps_sha = hashlib.sha256((self.uploads_root / package_id / "extracted" / "steps.log").read_bytes()).hexdigest()
        self.assertFalse(candidate["mock_run"])
        self.assertEqual(candidate["keep"], SYNTH_KEEP)
        self.assertIsNone(candidate["graph_sha256"])
        self.assertFalse(candidate["graph_generated"])
        self.assertEqual(candidate["ablation"], "raw_trace_no_graph")
        self.assertEqual(candidate["mode"], "raw-trace")
        self.assertEqual(candidate["raw_trace_sha256"], steps_sha)
        self.assertTrue(candidate["llm_called"])
        self.assertEqual(candidate["adapter"]["mode"], "raw-trace")
        self.assertFalse(candidate["adapter"]["graph_generated"])
        self.assertTrue(validation["valid"])
        self.assertEqual(validation["scope"], reducer.RAW_MODEL_SCOPE)
        self.assertIsNone(validation["graph_sha256"])
        self.assertFalse(validation["graph_generated"])
        self.assertEqual(validation["raw_trace_sha256"], steps_sha)
        self.assertEqual(
            [check["id"] for check in validation["checks"]],
            ["parse", "context", "non_empty", "out_of_bounds", "duplicates", "order", "anchors", "action_guard", "pbt_boundary_guard"],
        )
        self.assertTrue(all(check["status"] == "PASS" for check in validation["checks"]))
        self.assertFalse(model_call["adapter"]["mock"])
        self.assertFalse(model_call["graph_generated"])
        self.assertIsNone(model_call["graph_sha256"])
        self.assertEqual(model_call["mode"], "raw-trace")
        self.assertEqual(model_call["ablation"], "raw_trace_no_graph")

        # Model request was a real loopback HTTP call and carried the raw-trace prompt (no graph summary).
        self.assertEqual(len(provider.requests), 1)
        request_payload = provider.requests[0]["payload"]
        user_content = "\n".join(str(msg.get("content") or "") for msg in request_payload.get("messages", []))
        self.assertIn("ABLATION MODE: raw_trace_no_graph", user_content)
        self.assertIn("graph_generated: false", user_content)
        self.assertIn("Raw steps.log", user_content)
        self.assertNotIn("State graph summary", user_content)
        self.assertNotIn("graph_sha256", user_content)
        prompt_text = (run_dir / reducer.PROMPT_ARTIFACT).read_text(encoding="utf-8")
        self.assertEqual(prompt_text, user_content)

        get_detail = client.get("/api/runs/lt30-api-raw-ok").json()
        self.assertFalse(get_detail["graph_generated"])
        self.assertEqual(get_detail["graph"]["generated"], False)
        self.assertIn("消融：无图直喂", "\n".join(get_detail.get("notes", [])))
        result = client.get("/api/runs/lt30-api-raw-ok/result").json()
        self.assertTrue(result["validation"]["valid"])
        replay = client.post("/api/runs/lt30-api-raw-ok/replay")
        self.assertEqual(replay.status_code, 409, replay.text)
        replay_payload = replay.json()
        replay_err = replay_payload.get("detail") if isinstance(replay_payload.get("detail"), dict) else replay_payload
        self.assertEqual(replay_err["code"], "RAW_TRACE_REPLAY_UNSUPPORTED")

    def test_raw_trace_ablation_validation_failure_is_fail_closed(self) -> None:
        bad_keep = ["pkg_synth_v1-line-999999"]
        app, provider = self._build_real_app(lambda _record: (200, openai_response(keep_json(bad_keep))))
        client = TestClient(app)
        package_id = self._upload_synthetic_package(client)
        resp = client.post(
            "/api/runs",
            json={
                "run_id": "lt30-api-raw-bad",
                "package_id": package_id,
                "reduction_adapter": "real-model-raw",
            },
        )
        self.assertIn(resp.status_code, (200, 201), resp.text)
        detail = resp.json()
        self.assertEqual(detail["state"], "REDUCED")
        self.assertEqual(detail["status"], "validation_failed")
        self.assertFalse(detail["mock"])
        self.assertTrue(detail["real_model_called"])
        run_dir = self.runs_root / "lt30-api-raw-bad"
        self.assertFalse((run_dir / "graph.json").exists())
        validation = json.loads((run_dir / "validation.json").read_text(encoding="utf-8"))
        self.assertFalse(validation["valid"])
        codes = [error["code"] for error in validation["errors"]]
        self.assertIn("KEEP_OUT_OF_BOUNDS", codes)
        self.assertEqual(len(provider.requests), 1)
        self.assertEqual(len(validation["checks"]), 9)

    def test_raw_trace_requires_steps_log_fail_closed(self) -> None:
        self.assertFalse((REAL_K2R_SCRIPT.parent / "does-not-exist").exists())
        with self.assertRaises(reducer.ReducerError) as caught:
            reducer.discover_raw_trace_material(
                self.tmp / "organize" / "normalized.jsonl",
                self.tmp / "organize" / "source_map.jsonl",
                {"steps_log": str(self.tmp / "missing_steps.log")},
            )
        self.assertEqual(caught.exception.code, "RAW_TRACE_MISSING")


if __name__ == "__main__":
    unittest.main()