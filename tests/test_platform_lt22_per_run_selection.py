"""LT-22 offline tests: per-run reducer selection (mock <-> real-model) and UI-facing fields.

Offline only: temporary provider config lives outside the repository and the
"real-model" path talks to a 127.0.0.1 loopback fake; repository runs/ is never
written. No real provider/credential is read and no device/Replayer is used.
"""

from __future__ import annotations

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

from run_service import CreateRunInput, RunServiceError  # noqa: E402

try:
    from fastapi.testclient import TestClient

    import api as api_module

    FASTAPI_AVAILABLE = True
except Exception:  # pragma: no cover
    TestClient = None  # type: ignore[assignment]
    api_module = None  # type: ignore[assignment]
    FASTAPI_AVAILABLE = False

try:
    from tests.test_platform_lt21_real_reduction import (  # noqa: E402
        FAKE_MODEL,
        FAKE_PROVIDER_LABEL,
        FAKE_SECRET,
        LT21OfflineBase,
        LocalFakeProvider,
        keep_json,
        make_namespace,
        openai_response,
    )
except ImportError:  # pragma: no cover - direct discovery import
    from test_platform_lt21_real_reduction import (  # type: ignore[no-redef]
        FAKE_MODEL,
        FAKE_PROVIDER_LABEL,
        FAKE_SECRET,
        LT21OfflineBase,
        LocalFakeProvider,
        keep_json,
        make_namespace,
        openai_response,
    )


class LT22Base(LT21OfflineBase):
    def _build_default_app(self):
        app = api_module.build_app_from_args(
            make_namespace(),
            runs_root=self.runs_root,
            uploads_root=self.uploads_root,
        )
        self.addCleanup(app.state.service.close)
        return app

    def _build_opt_in_app(self, responder):
        provider = LocalFakeProvider(responder)
        provider.__enter__()
        self.addCleanup(provider.__exit__)
        cfg = self.tmp / "providers.json"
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
                        "project": "fake-provider-meta-lt22",
                    }
                }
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
        self.addCleanup(app.state.service.close)
        return app, provider


@unittest.skipUnless(FASTAPI_AVAILABLE, "FastAPI/TestClient not available in this interpreter")
class PerRunSelectionTests(LT22Base):
    def test_omitted_selection_defaults_to_mock_even_on_opt_in_backend(self) -> None:
        app, provider = self._build_opt_in_app(lambda _r: (200, openai_response(keep_json())))
        client = TestClient(app)
        response = client.post("/api/runs", json={"run_id": "lt22-default-mock-001"})
        self.assertEqual(response.status_code, 201, response.text)
        detail = response.json()
        self.assertEqual(detail["state"], "VALIDATED")
        self.assertTrue(detail["mock"])
        self.assertFalse(detail["real_model_called"])
        self.assertEqual(provider.requests, [])  # zero real-model calls
        self.assertEqual(
            detail["reduction"],
            {
                "requested": "mock",
                "effective": "mock",
                "selection": "default",
                "mock": True,
                "model": None,
                "label": "mock",
            },
        )
        run_dir = self.runs_root / "lt22-default-mock-001"
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        request = json.loads((run_dir / "request.json").read_text(encoding="utf-8"))
        self.assertTrue(manifest["mock"])
        self.assertEqual(manifest["reduction"]["effective"], "mock")
        self.assertEqual(manifest["reduction"]["selection"], "default")
        self.assertEqual(request["reduction_adapter"], "mock")
        self.assertEqual(request["server_resolved"]["adapter"], "mock")
        self.assertEqual(request["server_resolved"]["reduction_selection"], "default")
        self.assertFalse(request["server_resolved"]["real_model"])
        self.assertFalse((run_dir / "reducer_model_call.json").exists())
        self.assert_no_forbidden(json.dumps(client.get("/api/runs/lt22-default-mock-001").json(), ensure_ascii=False))
        self.assert_no_forbidden(json.dumps(client.get("/api/health").json(), ensure_ascii=False))

    def test_explicit_mock_on_opt_in_backend_never_calls_model(self) -> None:
        app, provider = self._build_opt_in_app(lambda _r: (200, openai_response(keep_json())))
        client = TestClient(app)
        response = client.post(
            "/api/runs", json={"run_id": "lt22-explicit-mock-001", "reduction_adapter": "mock"}
        )
        self.assertEqual(response.status_code, 201, response.text)
        detail = response.json()
        self.assertTrue(detail["mock"])
        self.assertFalse(detail["real_model_called"])
        self.assertEqual(detail["reduction"]["selection"], "explicit")
        self.assertEqual(detail["reduction"]["effective"], "mock")
        self.assertEqual(provider.requests, [])
        request = json.loads((self.runs_root / "lt22-explicit-mock-001" / "request.json").read_text(encoding="utf-8"))
        self.assertEqual(request["reduction_adapter"], "mock")
        self.assertEqual(request["server_resolved"]["reduction_selection"], "explicit")

    def test_explicit_real_model_on_opt_in_backend_uses_loopback_and_records_selection(self) -> None:
        app, provider = self._build_opt_in_app(lambda _r: (200, openai_response(keep_json())))
        client = TestClient(app)
        response = client.post(
            "/api/runs", json={"run_id": "lt22-explicit-real-001", "reduction_adapter": "real-model"}
        )
        self.assertEqual(response.status_code, 201, response.text)
        detail = response.json()
        self.assertEqual(detail["state"], "VALIDATED")
        self.assertFalse(detail["mock"])
        self.assertTrue(detail["real_model_called"])
        self.assertEqual(len(provider.requests), 1)
        self.assertEqual(
            detail["reduction"],
            {
                "requested": "real-model",
                "effective": "real-model",
                "selection": "explicit",
                "mock": False,
                "model": FAKE_MODEL,
                "label": f"real-model · {FAKE_MODEL}",
            },
        )
        run_dir = self.runs_root / "lt22-explicit-real-001"
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        request = json.loads((run_dir / "request.json").read_text(encoding="utf-8"))
        self.assertFalse(manifest["mock"])
        self.assertTrue(manifest["real_model_called"])
        self.assertEqual(manifest["candidate"]["model"], FAKE_MODEL)
        self.assertEqual(manifest["reduction"]["requested"], "real-model")
        self.assertEqual(manifest["reduction"]["selection"], "explicit")
        self.assertEqual(manifest["reduction"]["effective"], "real-model")
        self.assertEqual(request["reduction_adapter"], "real-model")
        self.assertEqual(request["server_resolved"]["adapter"], "real-model")
        self.assertEqual(request["server_resolved"]["reduction_selection"], "explicit")
        self.assertTrue(request["server_resolved"]["real_model"])
        self.assertEqual(request["server_resolved"]["reduction_model"], FAKE_MODEL)
        self.assertTrue((run_dir / "reducer_model_call.json").is_file())
        blob = "\n".join(self.read_artifacts(run_dir).values())
        blob += json.dumps(detail, ensure_ascii=False)
        blob += json.dumps(client.get("/api/health").json(), ensure_ascii=False)
        self.assert_no_forbidden(blob)
        # The run list summary also exposes the reducer mode label.
        summaries = client.get("/api/runs").json()["runs"]
        target = next(item for item in summaries if item["run_id"] == "lt22-explicit-real-001")
        self.assertEqual(target["reduction"]["label"], f"real-model · {FAKE_MODEL}")

    def test_explicit_real_model_on_default_backend_fails_closed_before_run_dir(self) -> None:
        app = self._build_default_app()
        client = TestClient(app)
        response = client.post(
            "/api/runs", json={"run_id": "lt22-real-denied-001", "reduction_adapter": "real-model"}
        )
        self.assertEqual(response.status_code, 400, response.text)
        payload = response.json()
        detail = payload["detail"]
        self.assertEqual(detail["code"], "REAL_REDUCTION_NOT_AUTHORIZED")
        details = detail["details"]
        self.assertEqual(details["requested_reduction_adapter"], "real-model")
        self.assertFalse(details["real_reduction_available"])
        self.assertEqual(details["default_reduction_adapter"], "mock")
        self.assertNotIn("api_key", response.text.lower())
        self.assertNotIn("base_url", response.text.lower())
        self.assertNotIn("authorization", response.text.lower())
        self.assertFalse((self.runs_root / "lt22-real-denied-001").exists())
        self.assertEqual(client.get("/api/runs").json()["runs"], [])
        # Same backend still accepts the default mock request.
        ok = client.post("/api/runs", json={"run_id": "lt22-denied-then-mock-001"})
        self.assertEqual(ok.status_code, 201, ok.text)
        self.assertTrue(ok.json()["mock"])

    def test_service_real_adapter_without_allow_fails_closed_for_explicit_real_but_mock_still_works(self) -> None:
        class _FakeRealAdapter:
            is_mock = False
            kind = "real-model"
            name = "fake-real-adapter"
            provider = "external-config"
            model = FAKE_MODEL

            def generate(self, prompt: str, *, context: Any) -> str:  # pragma: no cover - must not be called
                raise AssertionError("real adapter must not be called when unauthorized")

        service = api_module.RunService(
            runs_root=self.runs_root,
            uploads_root=self.uploads_root,
            reduction_adapter=_FakeRealAdapter(),
            allow_real_reduction=False,
            auto_recover_replay=False,
        )
        self.addCleanup(service.close)
        with self.assertRaises(RunServiceError) as caught:
            service.create_run(CreateRunInput(run_id="lt22-unauth-001", reduction_adapter="real-model"))
        self.assertEqual(caught.exception.code, "REAL_REDUCTION_NOT_AUTHORIZED")
        self.assertEqual(caught.exception.status_code, 400)
        self.assertFalse((self.runs_root / "lt22-unauth-001").exists())
        self.assertEqual(service.list_runs(), [])
        # Default selection on the same service stays mock (never touches the real adapter).
        detail = service.create_run(CreateRunInput(run_id="lt22-unauth-default-mock-001"))
        self.assertEqual(detail["state"], "VALIDATED")
        self.assertTrue(detail["mock"])
        self.assertFalse(detail["real_model_called"])
        self.assertEqual(detail["reduction"]["effective"], "mock")

    def test_explicit_real_model_http_500_fails_closed_without_mock_fallback(self) -> None:
        app, provider = self._build_opt_in_app(lambda _r: (500, {"error": "upstream down"}))
        client = TestClient(app)
        response = client.post(
            "/api/runs", json={"run_id": "lt22-real-http500-001", "reduction_adapter": "real-model"}
        )
        self.assertEqual(response.status_code, 201, response.text)
        detail = response.json()
        self.assertEqual(detail["state"], "REDUCED")
        self.assertEqual(detail["status"], "validation_failed")
        self.assertFalse(detail["mock"])
        self.assertTrue(detail["real_model_called"])
        self.assertEqual(len(provider.requests), 1)
        run_dir = self.runs_root / "lt22-real-http500-001"
        candidate = json.loads((run_dir / "candidate_keep.json").read_text(encoding="utf-8"))
        self.assertFalse(candidate["mock_run"])
        self.assertTrue(candidate["adapter"]["mock"] is False)
        self.assertEqual(candidate["adapter"]["kind"], "real-model")
        self.assertEqual(detail["reduction"]["effective"], "real-model")
        self.assertFalse(detail["reduction"]["mock"])

    def test_invalid_reduction_value_is_rejected_by_api_and_service(self) -> None:
        app = self._build_default_app()
        client = TestClient(app)
        response = client.post(
            "/api/runs", json={"run_id": "lt22-bad-value-001", "reduction_adapter": "qwen-max"}
        )
        self.assertEqual(response.status_code, 422, response.text)
        self.assertFalse((self.runs_root / "lt22-bad-value-001").exists())
        service = app.state.service
        with self.assertRaises(RunServiceError) as caught:
            service.create_run(CreateRunInput(run_id="lt22-bad-value-002", reduction_adapter="qwen-max"))
        self.assertEqual(caught.exception.code, "INVALID_REDUCTION_ADAPTER")
        self.assertEqual(caught.exception.status_code, 400)
        self.assertFalse((self.runs_root / "lt22-bad-value-002").exists())
        self.assertEqual(service.list_runs(), [])

    def test_health_exposes_reducer_mode_availability_and_model(self) -> None:
        default_app = self._build_default_app()
        default_health = TestClient(default_app).get("/api/health").json()
        self.assertEqual(default_health["reduction_mode_default"], "mock")
        self.assertEqual(default_health["reduction_modes_available"], ["mock"])
        self.assertFalse(default_health["reduction_real_model_available"])
        self.assertTrue(default_health["reduction_per_run_selectable"])
        self.assertIn("reduction_selection_policy", default_health)
        self.assertIsNone(default_health["reduction_adapter_model"])
        # Release the runs_root lock so the opt-in app can open a new writer on the same temp root.
        default_app.state.service.close()
        opt_app, _ = self._build_opt_in_app(lambda _r: (200, openai_response(keep_json())))
        opt_health = TestClient(opt_app).get("/api/health").json()
        self.assertEqual(opt_health["reduction_mode_default"], "mock")
        self.assertEqual(opt_health["reduction_modes_available"], ["mock", "real-model"])
        self.assertTrue(opt_health["reduction_real_model_available"])
        self.assertTrue(opt_health["reduction_per_run_selectable"])
        self.assertEqual(opt_health["reduction_adapter_model"], FAKE_MODEL)
        self.assertEqual(opt_health["reduction_adapter"]["provider"], "external-config")
        self.assert_no_forbidden(json.dumps(opt_health, ensure_ascii=False))

    def test_legacy_manifest_without_reduction_block_gets_derived_view(self) -> None:
        app, _ = self._build_opt_in_app(lambda _r: (200, openai_response(keep_json())))
        client = TestClient(app)
        created = client.post(
            "/api/runs", json={"run_id": "lt22-legacy-real-001", "reduction_adapter": "real-model"}
        )
        self.assertEqual(created.status_code, 201, created.text)
        manifest_path = self.runs_root / "lt22-legacy-real-001" / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest.pop("reduction", None)  # simulate an LT-21 era manifest
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        detail = client.get("/api/runs/lt22-legacy-real-001").json()
        self.assertEqual(
            detail["reduction"],
            {
                "requested": "real-model",
                "effective": "real-model",
                "selection": "legacy",
                "mock": False,
                "model": FAKE_MODEL,
                "label": f"real-model · {FAKE_MODEL}",
            },
        )
        mock_run = client.post("/api/runs", json={"run_id": "lt22-legacy-mock-001"}).json()
        self.assertEqual(mock_run["reduction"]["label"], "mock")
        self.assertEqual(mock_run["reduction"]["selection"], "default")
        self.assert_no_forbidden(json.dumps(detail, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()