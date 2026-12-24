"""LT-31 offline regression tests: mock removed from platform methods.

Mock is no longer a user-selectable reducer method.  It survives only as a
test-only dependency-injected stub (``MockTargetRoundAdapter``); historical
mock runs remain read-only displayable with explicit mock flags.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "platform" / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from reducer import MockTargetRoundAdapter  # noqa: E402
from run_service import CreateRunInput, RunService, RunServiceError  # noqa: E402

try:
    from fastapi.testclient import TestClient

    import api as api_module

    FASTAPI_AVAILABLE = True
except Exception:  # pragma: no cover
    TestClient = None  # type: ignore[assignment]
    api_module = None  # type: ignore[assignment]
    FASTAPI_AVAILABLE = False


class MockRemovedContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        self.tmp = Path(self._tmpdir.name)
        self.runs_root = self.tmp / "runs"
        self.uploads_root = self.tmp / "uploads"

    def test_cli_parser_defaults_none_and_rejects_mock_choice(self) -> None:
        parser = api_module._build_arg_parser()
        args = parser.parse_args([])
        self.assertEqual(args.reduction_adapter, "none")
        self.assertFalse(args.allow_real_reduction)
        self.assertFalse(args.allow_k2r_reduction)
        self.assertNotIn("mock", parser._option_string_actions["--reduction-adapter"].choices)
        with self.assertRaises(SystemExit) as caught:
            parser.parse_args(["--reduction-adapter", "mock"])
        self.assertEqual(caught.exception.code, 2)

    def test_service_omitted_and_explicit_mock_fail_closed_before_run_dir(self) -> None:
        service = RunService(
            runs_root=self.runs_root,
            uploads_root=self.uploads_root,
            auto_recover_replay=False,
        )
        self.addCleanup(service.close)
        with self.assertRaises(RunServiceError) as omitted:
            service.create_run(CreateRunInput(run_id="lt31-omitted-001"))
        self.assertEqual(omitted.exception.code, "REDUCTION_METHOD_REQUIRED")
        self.assertEqual(omitted.exception.status_code, 400)
        self.assertIsNone(omitted.exception.details["default_reduction_adapter"])
        self.assertTrue(omitted.exception.details["mock_removed"])
        self.assertFalse((self.runs_root / "lt31-omitted-001").exists())
        with self.assertRaises(RunServiceError) as explicit:
            service.create_run(CreateRunInput(run_id="lt31-explicit-mock-001", reduction_adapter="mock"))
        self.assertEqual(explicit.exception.code, "INVALID_REDUCTION_ADAPTER")
        self.assertEqual(explicit.exception.status_code, 400)
        self.assertFalse((self.runs_root / "lt31-explicit-mock-001").exists())
        self.assertEqual(service.list_runs(), [])

    def test_test_stub_injection_is_explicit_and_marks_legacy_stub_selection(self) -> None:
        service = RunService(
            runs_root=self.runs_root,
            uploads_root=self.uploads_root,
            reduction_adapter=MockTargetRoundAdapter(),
            auto_recover_replay=False,
        )
        self.addCleanup(service.close)
        detail = service.create_run(CreateRunInput(run_id="lt31-stub-001"))
        self.assertEqual(detail["state"], "VALIDATED")
        self.assertTrue(detail["mock"])
        self.assertFalse(detail["real_model_called"])
        self.assertEqual(detail["reduction"]["effective"], "mock")
        self.assertEqual(detail["reduction"]["selection"], "legacy_test_stub")
        manifest = json.loads((self.runs_root / "lt31-stub-001" / "manifest.json").read_text(encoding="utf-8"))
        self.assertTrue(manifest["mock"])
        self.assertEqual(manifest["reduction"]["selection"], "legacy_test_stub")
        self.assertFalse((self.runs_root / "lt31-stub-001" / "reducer_model_call.json").exists())


@unittest.skipUnless(FASTAPI_AVAILABLE, "FastAPI/TestClient not available in this interpreter")
class MockRemovedHttpTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        self.tmp = Path(self._tmpdir.name)
        self.runs_root = self.tmp / "runs"
        self.uploads_root = self.tmp / "uploads"

    def test_default_health_has_no_mock_and_rejects_mock_or_omitted_requests(self) -> None:
        app = api_module.build_app_from_args(
            api_module._build_arg_parser().parse_args([]),
            runs_root=self.runs_root,
            uploads_root=self.uploads_root,
        )
        self.addCleanup(app.state.service.close)
        client = TestClient(app)
        health = client.get("/api/health").json()
        self.assertIsNone(health["reduction_mode_default"])
        self.assertEqual(health["reduction_modes_available"], [])
        self.assertEqual(health["launch_options"]["reduction_adapter"], "none")
        self.assertTrue(health["reduction_adapter_default"].startswith("none "))
        self.assertIn("fail-closed", health["reduction_adapter_default"])
        self.assertIn("'mock' is removed", health["reduction_adapter_default"])
        self.assertIn("test-only", health["reduction_adapter_default"])

        omitted = client.post("/api/runs", json={"run_id": "lt31-http-omitted-001"})
        self.assertEqual(omitted.status_code, 400, omitted.text)
        self.assertEqual(omitted.json()["detail"]["code"], "REDUCTION_METHOD_REQUIRED")
        self.assertFalse((self.runs_root / "lt31-http-omitted-001").exists())

        mock_resp = client.post(
            "/api/runs", json={"run_id": "lt31-http-mock-001", "reduction_adapter": "mock"}
        )
        self.assertEqual(mock_resp.status_code, 422, mock_resp.text)
        self.assertFalse((self.runs_root / "lt31-http-mock-001").exists())

    def test_historical_mock_run_remains_read_only_displayable_after_restart(self) -> None:
        seed = RunService(
            runs_root=self.runs_root,
            uploads_root=self.uploads_root,
            reduction_adapter=MockTargetRoundAdapter(),
            auto_recover_replay=False,
        )
        seed.create_run(CreateRunInput(run_id="lt31-history-mock-001"))
        seed.close()

        app = api_module.create_app(runs_root=self.runs_root, uploads_root=self.uploads_root)
        self.addCleanup(app.state.service.close)
        client = TestClient(app)
        summaries = client.get("/api/runs").json()["runs"]
        self.assertEqual([item["run_id"] for item in summaries], ["lt31-history-mock-001"])
        self.assertTrue(summaries[0]["mock"])
        detail = client.get("/api/runs/lt31-history-mock-001").json()
        self.assertTrue(detail["mock"])
        self.assertFalse(detail["real_model_called"])
        self.assertEqual(detail["reduction"]["effective"], "mock")
        self.assertEqual(detail["reduction"]["label"], "mock")
        # The historical run is readable, but the restarted default backend
        # still cannot create a new mock run.
        again = client.post("/api/runs", json={"run_id": "lt31-history-mock-002"})
        self.assertEqual(again.status_code, 400, again.text)
        self.assertEqual(again.json()["detail"]["code"], "REDUCTION_METHOD_REQUIRED")
        self.assertFalse((self.runs_root / "lt31-history-mock-002").exists())


if __name__ == "__main__":
    unittest.main()