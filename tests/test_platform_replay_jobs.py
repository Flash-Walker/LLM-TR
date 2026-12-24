"""Tests for LT-WO-11A: replay state machine, serial worker, adapter boundary,
replay-result-1 validation, enqueue guards, concurrency and restart recovery.

The only adapter used here is a **test-only stub** (``StubReplayAdapter``).  It
never starts a device, never runs the Replayer, never calls a model, and never
claims an independent Oracle verdict (``oracle_status=NOT_EVALUABLE``,
``target_reproduced=null``).  ``platform/device`` is not imported anywhere.

HTTP tests need FastAPI/httpx and therefore run under py -3.9; the pure
replay-result-1 validator and boundary-scan tests run under both interpreters.
"""

from __future__ import annotations

import ast
import hashlib
import io
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock
from typing import Any, Mapping, Optional

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "platform" / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import contract_validation  # noqa: E402
import replay_validation  # noqa: E402
import run_service  # noqa: E402
from reducer import MockTargetRoundAdapter, StubAdapter  # noqa: E402
from replay_adapter import REPLAY_RESULT_FILENAME, ReplayAdapterResult, ReplayRequest  # noqa: E402
from run_service import RunService, RunServiceError  # noqa: E402

try:
    from fastapi.testclient import TestClient

    import api as api_module

    FASTAPI_AVAILABLE = True
    FASTAPI_IMPORT_ERROR = None
except Exception as exc:  # pragma: no cover - depends on interpreter
    TestClient = None  # type: ignore[assignment]
    api_module = None  # type: ignore[assignment]
    FASTAPI_AVAILABLE = False
    FASTAPI_IMPORT_ERROR = exc

try:
    from tests.test_platform_api import (
        SYNTH_TRACE_ID,
        _snapshot_web_dist,
        _synthetic_package_files,
        _zip_from_files,
        _http_detail,
    )
except ImportError:  # unittest discover -s tests imports modules as top-level
    from test_platform_api import (  # type: ignore[no-redef]
        SYNTH_TRACE_ID,
        _snapshot_web_dist,
        _synthetic_package_files,
        _zip_from_files,
        _http_detail,
    )

REQUIRED_RUN_FILES = run_service.REQUIRED_RUN_FILES
OFFLINE_STATES = ["UPLOADED", "NORMALIZED", "REDUCED", "VALIDATED"]
REPLAY_STATES = ["QUEUED", "REPLAYING", "VERDICT"]
FULL_STATES = OFFLINE_STATES + REPLAY_STATES
MODE_EXECUTION = {
    "completed": "COMPLETED",
    "invalid_trace": "INVALID_TRACE",
    "precondition_missing": "PRECONDITION_MISSING",
    "execution_unresolved": "EXECUTION_UNRESOLVED",
    "infra_error": "INFRA_ERROR",
    "device_mismatch": "DEVICE_MISMATCH",
}


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while True:
            chunk = stream.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _run_dir_reference(run_dir: Path) -> str:
    """Reference the run directory as 'runs/<run_id>' when it lives under a runs root."""

    resolved = run_dir.resolve()
    if resolved.parent.name == "runs":
        return f"runs/{resolved.name}"
    try:
        return resolved.relative_to(ROOT.resolve()).as_posix()
    except ValueError:
        return str(resolved)


def _load_jsonl(path: Optional[Path]) -> list[dict[str, Any]]:
    if path is None or not Path(path).is_file():
        return []
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def _build_stub_result(request: ReplayRequest, *, mode: str = "completed", oracle_verdict: bool = False) -> tuple[dict[str, Any], dict[str, bytes]]:
    """Build a contract-shaped replay-result-1 + evidence bytes for the stub adapter.

    The stub simulates the candidate keep set; it never touches a device and never
    reports a real Oracle verdict unless ``oracle_verdict=True`` (used only to test
    that the validator rejects Oracle claims from mock adapters).
    """

    run_dir = Path(request.run_dir)
    run_id = request.run_id
    mode = mode.lower()
    if mode not in MODE_EXECUTION:
        raise ValueError(f"unknown stub mode: {mode}")
    execution_status = MODE_EXECUTION[mode]
    all_events = _load_jsonl(request.normalized_path)
    keep_ids = set(request.candidate_event_ids or ())
    kept = [event for event in all_events if not keep_ids or event.get("event_id") in keep_ids]
    actions = [event for event in kept if event.get("action") is not None]
    boundaries = [event for event in kept if event.get("action") is None]

    candidate_bytes = ("\n".join(json.dumps(event, ensure_ascii=False, separators=(",", ":")) for event in kept) + ("\n" if kept else "")).encode("utf-8")

    executed_ids: set[str] = set()
    unresolved_ids: list[str] = []
    skipped: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    if mode == "completed":
        executed_ids = {event["event_id"] for event in actions}
        skipped = [{"event_id": event["event_id"], "reason": "PBT_BOUNDARY_ONLY", "after_event_id": None} for event in boundaries]
    elif mode == "execution_unresolved":
        if len(actions) >= 2:
            executed_ids = {actions[0]["event_id"]}
            unresolved_ids = [actions[1]["event_id"]]
            skipped_actions = actions[2:]
        elif actions:
            unresolved_ids = [actions[0]["event_id"]]
            skipped_actions = []
        else:
            skipped_actions = []
        unresolved_event_id = unresolved_ids[0] if unresolved_ids else None
        skipped = [{"event_id": event["event_id"], "reason": "PBT_BOUNDARY_ONLY", "after_event_id": None} for event in boundaries]
        skipped += [{"event_id": event["event_id"], "reason": "STOPPED_AFTER_EXECUTION_UNRESOLVED", "after_event_id": unresolved_event_id} for event in skipped_actions]
    else:
        stop_reason = {
            "invalid_trace": "STOPPED_AFTER_INVALID_TRACE",
            "precondition_missing": "STOPPED_AFTER_PRECONDITION_MISSING",
            "infra_error": "STOPPED_AFTER_INFRA_ERROR",
            "device_mismatch": "STOPPED_AFTER_DEVICE_MISMATCH",
        }[mode]
        skipped = [{"event_id": event["event_id"], "reason": stop_reason, "after_event_id": None} for event in kept]
        if mode == "invalid_trace":
            errors = [{"code": "UNSUPPORTED_ACTION", "message": "stub fixture: trace failed compile/validation before execution (e.g. scroll_left_right unsupported)"}]
        elif mode == "infra_error":
            errors = [{"code": "INFRA_ERROR", "message": "stub fixture: simulated infrastructure failure (no device was touched)"}]
        elif mode == "device_mismatch":
            errors = [{"code": "DEVICE_MISMATCH", "message": "stub fixture: simulated frozen device profile mismatch (no device was touched)"}]

    actual_actions = len(executed_ids)
    unresolved_event_id = unresolved_ids[0] if unresolved_ids else None
    ledger: list[dict[str, Any]] = []
    for event in kept:
        event_id = event["event_id"]
        if event_id in executed_ids:
            outcome = "EXECUTED_STUB_SIMULATED"
        elif event_id in unresolved_ids:
            outcome = "UNRESOLVED"
        else:
            reason = next((item["reason"] for item in skipped if item["event_id"] == event_id), "SKIPPED")
            outcome = f"SKIPPED_{reason}"
        ledger.append(
            {
                "event_id": event_id,
                "source_line_1based": event.get("source_line_1based"),
                "action": event.get("action"),
                "outcome": outcome,
            }
        )
    events_bytes = ("\n".join(json.dumps(row, ensure_ascii=False, sort_keys=True) for row in ledger) + ("\n" if ledger else "")).encode("utf-8")

    oracle_status = "TARGET_VIOLATION" if (oracle_verdict and mode == "completed") else "NOT_EVALUABLE"
    target_reproduced: Optional[bool] = True if oracle_status == "TARGET_VIOLATION" else None
    violations: list[dict[str, Any]] = []
    if oracle_status == "TARGET_VIOLATION":
        anchor = (actions or kept or [{}])[0]
        violations = [
            {
                "observed": "initial",
                "expected": "expected",
                "step": int(anchor.get("source_line_1based", 1) or 1),
                "context": "stub independent-oracle fixture (must be rejected from a mock adapter)",
                "evidence_path": "candidate.jsonl",
                "code": "STUB_ORACLE",
            }
        ]
    oracle_doc = {
        "oracle_status": oracle_status,
        "oracle_version": "independent-oracle-not-implemented",
        "reason": "stub adapter: independent Oracle not implemented; legacy bug_reproduced is not promoted",
        "run_id": run_id,
    }
    oracle_bytes = (json.dumps(oracle_doc, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    stdout_text = "\n".join(
        [
            "LLM-TR stub replay adapter (TEST/RESERVED): no device started, no Replayer executed, no real model called.",
            f"run_id={run_id}",
            f"mode={mode}",
            f"execution_status={execution_status}",
            f"oracle_status={oracle_status}",
            f"candidate_events={len(kept)} actions={len(actions)} boundaries={len(boundaries)}",
            "not a real replay result; evidence is synthetic stub output.",
        ]
    ) + "\n"
    stdout_bytes = stdout_text.encode("utf-8")

    evidence_files = {
        "candidate.jsonl": candidate_bytes,
        "events.jsonl": events_bytes,
        "oracle_result.json": oracle_bytes,
        "stdout.log": stdout_bytes,
    }
    files_list = [
        {"path": "candidate.jsonl", "sha256": _sha256_bytes(candidate_bytes), "bytes": len(candidate_bytes), "kind": "candidate_trace"},
        {"path": "events.jsonl", "sha256": _sha256_bytes(events_bytes), "bytes": len(events_bytes), "kind": "events"},
        {"path": "oracle_result.json", "sha256": _sha256_bytes(oracle_bytes), "bytes": len(oracle_bytes), "kind": "oracle_result"},
        {"path": "stdout.log", "sha256": _sha256_bytes(stdout_bytes), "bytes": len(stdout_bytes), "kind": "replay_log"},
    ]
    if request.request_sha256:
        files_list.append({"path": "request.json", "sha256": request.request_sha256, "kind": "request"})

    hashes: dict[str, str] = {
        "candidate_trace_sha256": _sha256_bytes(candidate_bytes),
        "device_profile_hash": request.device_profile_hash or "",
    }
    if request.source_trace_sha256:
        hashes["source_trace_sha256"] = request.source_trace_sha256
    if request.normalized_trace_sha256:
        hashes["normalized_trace_sha256"] = request.normalized_trace_sha256
    if request.request_sha256:
        hashes["request_sha256"] = request.request_sha256
    if request.extracted_package_dir is not None and request.extracted_package_dir.is_dir():
        apks = sorted((request.extracted_package_dir / "app").glob("*.apk")) if (request.extracted_package_dir / "app").is_dir() else []
        if apks:
            hashes["app_apk_sha256"] = _sha256_file(apks[0])
        preset = request.extracted_package_dir / "restart" / "preset_3lists.db"
        if preset.is_file():
            hashes["reset_preset_sha256"] = _sha256_file(preset)
        vc_file = request.extracted_package_dir / "vc" / "violation_checks.py"
        if vc_file.is_file():
            hashes["vc_sha256"] = _sha256_file(vc_file)

    result: dict[str, Any] = {
        "schema_version": "replay-result-1",
        "run_id": run_id,
        "execution_status": execution_status,
        "oracle_status": oracle_status,
        "target_reproduced": target_reproduced,
        "violation_details": violations,
        "extra_violations": [],
        "unresolved_events": [
            {"event_id": event_id, "reason": {"code": "LOCATOR_UNRESOLVED", "message": "stub fixture: locator/action could not be resolved (no device was touched)"}}
            for event_id in unresolved_ids
        ],
        "skipped_events": skipped,
        "evidence": {
            "run_dir": _run_dir_reference(run_dir),
            "manifest": "manifest.json",
            "events": "events.jsonl",
            "oracle_result": "oracle_result.json",
            "replay_log": "stdout.log",
            "candidate_trace": "candidate.jsonl",
            "request": "request.json",
            "files": files_list,
        },
        "versions": {
            "replayer_version": "llm-tr-stub-replay-adapter/1.0",
            "oracle_version": "independent-oracle-not-implemented",
            "platform_version": "llm-tr-platform-0.4.0",
            "adapter_version": "stub-replay-adapter-1",
            "oracle_policy": "independent-oracle-not-implemented; legacy bug_reproduced not promoted",
            "reset_policy": "not-run (stub adapter; no device)",
            "agent_policy": "no-agent",
            "agent_model": None,
            "agent_prompt_version": None,
        },
        "hashes": hashes,
        "input_event_count": len(kept),
        "input_action_count": len(actions),
        "actual_action_count": actual_actions,
        "unauthorized_extra_actions": 0,
    }
    if errors:
        result["errors"] = errors
    if mode == "precondition_missing" and actions:
        result["precondition_missing_events"] = [
            {"event_id": actions[0]["event_id"], "reason": {"code": "TARGET_PRECONDITION_MISSING", "message": "stub fixture: target reading list absent"}}
        ]
    return result, evidence_files


class StubReplayAdapter:
    """Test-only ReplayAdapter implementation (no device, no Replayer, no model)."""

    name = "stub-replay-adapter"
    kind = "stub"
    is_mock = True
    version = "stub-replay-adapter-1"

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.behaviors: dict[str, dict[str, Any]] = {}
        self.calls: list[str] = []
        self.events: list[tuple[str, str]] = []
        self.active = 0
        self.max_active = 0
        self.last_requests: dict[str, ReplayRequest] = {}
        self.progress_seen: list[dict[str, Any]] = []

    def configure(self, run_id: str, **spec: Any) -> None:
        with self._lock:
            self.behaviors[run_id] = dict(spec)

    def replay(self, request: ReplayRequest) -> ReplayAdapterResult:
        with self._lock:
            spec = dict(self.behaviors.get(request.run_id, {}))
            self.calls.append(request.run_id)
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            self.events.append(("start", request.run_id))
            self.last_requests[request.run_id] = request
        try:
            progress_callback = request.progress_callback
            if callable(progress_callback):
                payload = {"stage": "stub_preparing", "events_total": 6, "events_done": 0}
                self.progress_seen.append(payload)
                progress_callback(payload)
            block_event = spec.get("block_event")
            if block_event is not None:
                block_event.wait(timeout=20)
            delay = float(spec.get("delay") or 0)
            if delay:
                time.sleep(delay)
            if spec.get("fail"):
                raise RuntimeError(str(spec.get("fail_message") or "stub adapter failure (no device was touched)"))
            result, evidence_files = _build_stub_result(
                request,
                mode=str(spec.get("mode", "completed")),
                oracle_verdict=bool(spec.get("oracle_verdict", False)),
            )
            mutate = spec.get("mutate")
            if callable(mutate):
                mutate(result, evidence_files)
            extra_evidence = spec.get("extra_evidence")
            if isinstance(extra_evidence, Mapping):
                evidence_files = dict(evidence_files)
                evidence_files.update(extra_evidence)
            if callable(progress_callback):
                done = {"stage": "stub_done", "events_total": 6, "events_done": 6}
                self.progress_seen.append(done)
                progress_callback(done)
            return ReplayAdapterResult(
                result=result,
                evidence_files=evidence_files,
                metadata={
                    "device_started": False,
                    "real_model_called": False,
                    "progress": {"stage": "stub_done", "events_total": 6, "events_done": 6},
                },
            )
        finally:
            with self._lock:
                self.active -= 1
                self.events.append(("end", request.run_id))


class NonMockStubAdapter(StubReplayAdapter):
    """Test double standing in for a future real adapter (is_mock=False).

    Used only to verify the Oracle-verdict capability gate: LT-WO-11A must deny
    Oracle verdicts by default even for non-mock adapters, and only allow them
    when the service explicitly opts in (LT-WO-11B/12 hook).
    """

    name = "nonmock-test-adapter"
    kind = "stub-nonmock"
    is_mock = False
    version = "nonmock-test-adapter-1"


# --------------------------------------------------------------------------- #
# Mutation helpers for invalid replay-result-1 tests
# --------------------------------------------------------------------------- #


def _set_hashes(**updates: Any):
    def mutate(result: dict[str, Any], evidence: dict[str, bytes]) -> None:
        result["hashes"].update(updates)

    return mutate


def _del_key(*path: str):
    def mutate(result: dict[str, Any], evidence: dict[str, bytes]) -> None:
        cursor: Any = result
        for key in path[:-1]:
            cursor = cursor[key]
        cursor.pop(path[-1], None)

    return mutate


def _set_value(path: tuple[str, ...], value: Any):
    def mutate(result: dict[str, Any], evidence: dict[str, bytes]) -> None:
        cursor: Any = result
        for key in path[:-1]:
            cursor = cursor[key]
        cursor[path[-1]] = value

    return mutate


def _combined(*mutators):
    def mutate(result: dict[str, Any], evidence: dict[str, bytes]) -> None:
        for mutator in mutators:
            mutator(result, evidence)

    return mutate


def _mutate_file_hash(result: dict[str, Any], evidence: dict[str, bytes]) -> None:
    result["evidence"]["files"][0]["sha256"] = "0" * 64


def _mutate_bad_legacy_bool(result: dict[str, Any], evidence: dict[str, bytes]) -> None:
    result["bug_reproduced"] = True


def _mutate_counts_conflict(result: dict[str, Any], evidence: dict[str, bytes]) -> None:
    result["actual_action_count"] = 0  # COMPLETED with 4 input actions / 0 actual actions
    result["skipped_events"] = []  # and no skipped accounting


# --------------------------------------------------------------------------- #
# Pure validator tests (run under both 3.9 and 3.12)
# --------------------------------------------------------------------------- #


class ReplayValidationUnitTests(unittest.TestCase):
    """Pure replay-result-1 validator tests (no FastAPI required)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.run_dir = self.tmp / "run_validator_001"
        self.run_dir.mkdir()
        (self.run_dir / "request.json").write_text(json.dumps({"schema": "llm-tr-run-request-1", "run_id": "run_validator_001"}, ensure_ascii=False) + "\n", encoding="utf-8")
        _write_json_lf(self.run_dir / "manifest.json", {"schema": run_service.RUN_MANIFEST_SCHEMA, "run_id": "run_validator_001"})
        # Minimal normalized trace: one PBT boundary + one action.
        self.events = [
            {"event_id": "trace-line-000001", "source_line_1based": 1, "boundary": "pbt_start", "action": None},
            {"event_id": "trace-line-000002", "source_line_1based": 2, "boundary": "action", "action": "click"},
        ]
        (self.run_dir / "normalized.jsonl").write_text("\n".join(json.dumps(event) for event in self.events) + "\n", encoding="utf-8")
        self.manifest = {
            "run_id": "run_validator_001",
            "device_profile_hash": "b" * 64,
            "normalized_sha256": _sha256_file(self.run_dir / "normalized.jsonl"),
            "replay": {"adapter": {"name": "stub-replay-adapter", "kind": "stub", "is_mock": True, "version": "1"}},
        }
        self.request = self._make_request()
        self.result, self.evidence_files = _build_stub_result(self.request)
        self._write_evidence()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _make_request(self) -> ReplayRequest:
        request_path = self.run_dir / "request.json"
        return ReplayRequest(
            run_id="run_validator_001",
            trace_id="trace",
            run_dir=self.run_dir,
            manifest=dict(self.manifest),
            graph_path=self.run_dir / "graph.json",
            normalized_path=self.run_dir / "normalized.jsonl",
            source_map_path=None,
            candidate_keep_path=None,
            source_package=None,
            extracted_package_dir=None,
            device_profile_path=None,
            device_profile_hash=self.manifest["device_profile_hash"],
            package_id=None,
            package_sha256=None,
            source_trace_sha256=None,
            normalized_trace_sha256=self.manifest["normalized_sha256"],
            request_sha256=_sha256_file(request_path),
            candidate_event_ids=("trace-line-000001", "trace-line-000002"),
            progress_callback=None,
        )

    def _write_evidence(self) -> None:
        for relative, data in self.evidence_files.items():
            path = self.run_dir / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

    def _validate(self, result: Any, **kwargs: Any) -> dict[str, Any]:
        options = {
            "run_dir": self.run_dir,
            "manifest": self.manifest,
            "run_id": "run_validator_001",
            "expected_device_profile_hash": self.manifest["device_profile_hash"],
            "allow_oracle_verdict": False,
            # LT-WO-11B: legacy 11A stub results are root-relative and carry no
            # device_profile file; device/LocalReplayAdapter results require it
            # (validator default and manifest.replay.require_device_profile).
            "require_device_profile": False,
        }
        options.update(kwargs)
        return replay_validation.validate_replay_result(result, **options)

    def _codes(self, validation: Mapping[str, Any]) -> list[str]:
        return replay_validation.validation_error_codes(validation)

    def test_valid_stub_result_passes_schema_and_business_rules(self) -> None:
        validation = self._validate(self.result)
        self.assertTrue(validation["valid"], validation["errors"])
        self.assertEqual(validation["errors"], [])
        self.assertTrue(all(check["status"] == "PASS" for check in validation["checks"]))
        schema = json.loads((ROOT / "contracts" / "replay-result-1.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(contract_validation.validate_instance(self.result, schema), [])
        self.assertEqual(self.result["execution_status"], "COMPLETED")
        self.assertEqual(self.result["oracle_status"], "NOT_EVALUABLE")
        self.assertIsNone(self.result["target_reproduced"])
        candidate_checks = [item for item in validation["evidence_checked"] if item.get("field") == "candidate_trace"]
        self.assertEqual(len(candidate_checks), 1)
        self.assertEqual(candidate_checks[0]["sha256"], self.result["hashes"]["candidate_trace_sha256"])

    def test_legacy_bug_reproduced_and_stub_oracle_verdict_are_rejected(self) -> None:
        legacy = json.loads(json.dumps(self.result))
        legacy["bug_reproduced"] = True
        validation = self._validate(legacy)
        self.assertFalse(validation["valid"])
        codes = self._codes(validation)
        self.assertIn("REPLAY_LEGACY_BUG_REPRODUCED_FORBIDDEN", codes)
        self.assertIn("REPLAY_SCHEMA_INVALID", codes)

        oracle_result, oracle_evidence = _build_stub_result(self.request, mode="completed", oracle_verdict=True)
        for relative, data in oracle_evidence.items():
            (self.run_dir / relative).write_bytes(data)
        validation = self._validate(oracle_result)
        self.assertFalse(validation["valid"])
        codes = self._codes(validation)
        self.assertIn("REPLAY_ORACLE_FORBIDDEN_FOR_STUB", codes)
        self.assertIn("REPLAY_STUB_TARGET_MUST_BE_NULL", codes)
        # A real (non-mock) adapter with an Oracle verdict is allowed by the validator.
        real_validation = self._validate(oracle_result, allow_oracle_verdict=True)
        self.assertTrue(real_validation["valid"], real_validation["errors"])

    def test_evidence_paths_must_stay_inside_run_dir_and_exist(self) -> None:
        outside = json.loads(json.dumps(self.result))
        outside["evidence"]["run_dir"] = "runs/some_other_run"
        validation = self._validate(outside)
        self.assertFalse(validation["valid"])
        self.assertIn("REPLAY_EVIDENCE_RUN_DIR_MISMATCH", self._codes(validation))

        traversal = json.loads(json.dumps(self.result))
        traversal["evidence"]["replay_log"] = "../outside.log"
        validation = self._validate(traversal)
        self.assertFalse(validation["valid"])
        self.assertIn("REPLAY_EVIDENCE_OUTSIDE_RUN", self._codes(validation))

        missing = json.loads(json.dumps(self.result))
        missing["evidence"]["replay_log"] = "missing.log"
        validation = self._validate(missing)
        self.assertFalse(validation["valid"])
        self.assertIn("REPLAY_EVIDENCE_MISSING", self._codes(validation))

        no_candidate = json.loads(json.dumps(self.result))
        no_candidate["evidence"].pop("candidate_trace")
        validation = self._validate(no_candidate)
        self.assertFalse(validation["valid"])
        self.assertIn("REPLAY_CANDIDATE_TRACE_REQUIRED", self._codes(validation))

    def test_bad_hashes_and_identity_are_rejected(self) -> None:
        bad_candidate = json.loads(json.dumps(self.result))
        bad_candidate["hashes"]["candidate_trace_sha256"] = "0" * 64
        validation = self._validate(bad_candidate)
        self.assertFalse(validation["valid"])
        self.assertIn("REPLAY_CANDIDATE_TRACE_HASH_MISMATCH", self._codes(validation))

        bad_file = json.loads(json.dumps(self.result))
        bad_file["evidence"]["files"][0]["sha256"] = "0" * 64
        validation = self._validate(bad_file)
        self.assertFalse(validation["valid"])
        self.assertIn("REPLAY_EVIDENCE_FILE_HASH_MISMATCH", self._codes(validation))

        bad_profile = json.loads(json.dumps(self.result))
        bad_profile["hashes"]["device_profile_hash"] = "f" * 64
        validation = self._validate(bad_profile)
        self.assertFalse(validation["valid"])
        self.assertIn("REPLAY_DEVICE_PROFILE_HASH_MISMATCH", self._codes(validation))

        bad_format = json.loads(json.dumps(self.result))
        bad_format["hashes"]["candidate_trace_sha256"] = "not-a-sha"
        validation = self._validate(bad_format)
        self.assertFalse(validation["valid"])
        self.assertTrue({"REPLAY_SCHEMA_INVALID", "REPLAY_HASH_FORMAT_INVALID"} & set(self._codes(validation)))

        bad_run = json.loads(json.dumps(self.result))
        bad_run["run_id"] = "some_other_run"
        validation = self._validate(bad_run)
        self.assertFalse(validation["valid"])
        self.assertIn("REPLAY_RUN_ID_MISMATCH", self._codes(validation))

    def test_schema_and_invariant_conflicts_are_rejected(self) -> None:
        schema_bad = json.loads(json.dumps(self.result))
        schema_bad.pop("hashes")
        validation = self._validate(schema_bad)
        self.assertFalse(validation["valid"])
        self.assertIn("REPLAY_SCHEMA_INVALID", self._codes(validation))

        non_completed_conflict = json.loads(json.dumps(self.result))
        non_completed_conflict.update({"execution_status": "INFRA_ERROR", "oracle_status": "TARGET_VIOLATION", "target_reproduced": True})
        validation = self._validate(non_completed_conflict)
        self.assertFalse(validation["valid"])
        self.assertTrue({"REPLAY_SCHEMA_INVALID", "REPLAY_INVARIANT_VIOLATION"} & set(self._codes(validation)))

        completed_unresolved = json.loads(json.dumps(self.result))
        completed_unresolved["unresolved_events"] = [{"event_id": "trace-line-000002", "reason": "stub"}]
        validation = self._validate(completed_unresolved)
        self.assertFalse(validation["valid"])
        self.assertTrue({"REPLAY_SCHEMA_INVALID", "REPLAY_INVARIANT_VIOLATION"} & set(self._codes(validation)))

        counts = json.loads(json.dumps(self.result))
        counts["actual_action_count"] = 0
        validation = self._validate(counts)
        self.assertFalse(validation["valid"])
        self.assertIn("REPLAY_INVARIANT_VIOLATION", self._codes(validation))

    def test_non_completed_execution_statuses_are_valid_without_oracle_verdict(self) -> None:
        for mode, expected_exec in MODE_EXECUTION.items():
            if mode == "completed":
                continue
            with self.subTest(mode=mode):
                result, evidence = _build_stub_result(self.request, mode=mode)
                for relative, data in evidence.items():
                    (self.run_dir / relative).write_bytes(data)
                validation = self._validate(result)
                self.assertTrue(validation["valid"], f"{mode}: {validation['errors']}")
                self.assertEqual(result["execution_status"], expected_exec)
                self.assertEqual(result["oracle_status"], "NOT_EVALUABLE")
                self.assertIsNone(result["target_reproduced"])
                self.assertEqual(result["violation_details"], [])

    def test_replay_modules_do_not_import_device_or_replayer_internals(self) -> None:
        forbidden_modules = {
            "platform.device",
            "platform_device",
            "uiautomator2",
            "adbutils",
            "adb",
            "subprocess",
            "socket",
            "agentic_replayer.executor",
            "agentic_replayer.runner",
            "agentic_replayer.oracle",
            "agentic_replayer.kea2_adapter",
        }
        for filename in (
            "platform/backend/replay_adapter.py",
            "platform/backend/replay_validation.py",
            "platform/backend/run_service.py",
            "platform/backend/api.py",
        ):
            source = (ROOT / filename).read_text(encoding="utf-8")
            tree = ast.parse(source, filename=filename)
            modules: set[str] = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    modules.update(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    modules.add(node.module)
            imported_forbidden = {module for module in modules if module in forbidden_modules or module.startswith("platform.device")}
            self.assertFalse(imported_forbidden, f"{filename} imports forbidden modules: {sorted(imported_forbidden)}")
        # The replay-specific modules must not import any agentic_replayer module at all.
        for filename in ("platform/backend/replay_adapter.py", "platform/backend/replay_validation.py"):
            source = (ROOT / filename).read_text(encoding="utf-8")
            tree = ast.parse(source, filename=filename)
            modules: set[str] = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    modules.update(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    modules.add(node.module)
            self.assertFalse([module for module in modules if module.startswith("agentic_replayer")], filename)
            self.assertFalse([module for module in modules if module == "platform" or module.startswith("platform.")], filename)


def _write_json_lf(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(text)


# --------------------------------------------------------------------------- #
# HTTP / worker tests (FastAPI + stub adapter; run under py -3.9)
# --------------------------------------------------------------------------- #


@unittest.skipUnless(FASTAPI_AVAILABLE, f"FastAPI/httpx not installed in this interpreter (use py -3.9): {FASTAPI_IMPORT_ERROR}")
class ReplayHttpTests(unittest.TestCase):
    """End-to-end replay job tests with the stub adapter (no device, no Replayer)."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.tmp = Path(cls._tmp.name)
        cls.runs_root = cls.tmp / "runs"
        cls.uploads_root = cls.tmp / "uploads"
        cls.web_snapshot = cls.tmp / "web_dist_snapshot"
        if not _snapshot_web_dist(cls.web_snapshot):
            raise RuntimeError("could not snapshot web/dist (missing index.html or referenced assets after retries)")
        cls.adapter = StubReplayAdapter()
        cls.app = api_module.create_app(
            runs_root=cls.runs_root,
            uploads_root=cls.uploads_root,
            web_dist=cls.web_snapshot,
            replay_adapter=cls.adapter,
            reduction_adapter=MockTargetRoundAdapter(),
        )
        cls.service: RunService = cls.app.state.service
        cls.client = TestClient(cls.app)
        package_files = _synthetic_package_files()
        cls.valid_zip = _zip_from_files(package_files)
        upload = cls.client.post("/api/packages", files={"file": ("replay_pkg.zip", cls.valid_zip, "application/zip")})
        if upload.status_code != 201:
            raise RuntimeError(f"package upload failed for replay tests: {upload.status_code} {upload.text}")
        cls.package_id = upload.json()["package_id"]
        cls.package_json = upload.json()["package"]
        cls.extra_services: list[RunService] = []

    @classmethod
    def tearDownClass(cls) -> None:
        # LT-WO-15C: close every service (stop workers and release OS locks)
        # before the temp directory is removed.
        for service in reversed(list(cls.extra_services) + [cls.service]):
            try:
                service.close(timeout=2.0)
            except Exception:
                pass
        cls._tmp.cleanup()

    def _fresh_client(self, *, replay_adapter: Any = None, use_adapter: bool = False, allow_oracle_verdict: bool = False) -> tuple[Any, RunService]:
        # LT-WO-15C: simulate a process restart on the same runs_root.  The class
        # service's writer lock is released (for the crash test its stale worker
        # thread stays alive, matching a dying process whose OS lock is gone); a
        # fresh writer then acquires the lock.  Cleanup restores the class writer.
        for service in getattr(self, "_lt15c_fresh_services", []):
            service.close(timeout=2.0)
        self.service.release_runs_root_lock()
        kwargs: dict[str, Any] = {
            "web_dist": self.web_snapshot,
            "uploads_root": self.uploads_root,
            "runs_root": self.runs_root,
            "reduction_adapter": MockTargetRoundAdapter(),
        }
        if use_adapter:
            kwargs["replay_adapter"] = replay_adapter if replay_adapter is not None else StubReplayAdapter()
        if allow_oracle_verdict:
            kwargs["allow_oracle_verdict"] = True
        app = api_module.create_app(**kwargs)
        service = app.state.service
        self.extra_services.append(service)
        services = getattr(self, "_lt15c_fresh_services", [])
        services.append(service)
        self._lt15c_fresh_services = services
        if not getattr(self, "_lt15c_restore_registered", False):
            self.addCleanup(self._restore_class_lock)
            self._lt15c_restore_registered = True
        return TestClient(app), service

    def _restore_class_lock(self) -> None:
        for service in reversed(getattr(self, "_lt15c_fresh_services", [])):
            try:
                service.close(timeout=2.0)
            except Exception:
                pass
        self._lt15c_fresh_services = []
        try:
            self.service.acquire_runs_root_lock()
        except RunServiceError as exc:  # pragma: no cover - fixture invariant
            self.fail(f"could not restore class runs_root writer lock: {exc}")

    def _restore_after_extra_service(self, service: RunService) -> None:
        try:
            service.close(timeout=2.0)
        finally:
            try:
                self.service.acquire_runs_root_lock()
            except RunServiceError as exc:  # pragma: no cover - fixture invariant
                self.fail(f"could not restore class runs_root writer lock: {exc}")

    def _new_run(self, run_id: str, *, client: Any = None) -> dict[str, Any]:
        response = (client or self.client).post(
            "/api/runs", json={"run_id": run_id, "package_id": self.package_id, "note": f"LT-WO-11A replay test {run_id}"}
        )
        self.assertEqual(response.status_code, 201, response.text)
        detail = response.json()
        self.assertEqual(detail["state"], "VALIDATED", detail.get("errors"))
        return detail

    def _wait_for(self, predicate, *, timeout: float = 12.0, interval: float = 0.02, description: str = "condition") -> Any:
        deadline = time.time() + timeout
        last: Any = None
        while time.time() < deadline:
            last = predicate()
            if last:
                return last
            time.sleep(interval)
        self.fail(f"timed out waiting for {description} (last={last!r})")

    def _wait_verdict(self, run_id: str, *, timeout: float = 12.0) -> dict[str, Any]:
        def check() -> Optional[dict[str, Any]]:
            response = self.client.get(f"/api/runs/{run_id}")
            if response.status_code == 200:
                detail = response.json()
                if detail.get("state") == "VERDICT":
                    return detail
            return None

        return self._wait_for(check, timeout=timeout, description=f"VERDICT for {run_id}")

    def _wait_adapter_event(self, event: tuple[str, str], *, timeout: float = 12.0) -> None:
        self._wait_for(lambda: event in list(self.adapter.events), timeout=timeout, description=f"adapter event {event}")

    # ---- happy path ------------------------------------------------------- #

    def test_completed_not_evaluable_flow_and_replay_result(self) -> None:
        run_id = "replay-stub-completed-001"
        detail = self._new_run(run_id)
        self.assertEqual(detail["replay"]["status"], "NOT_STARTED")
        self.assertFalse(detail["is_replay_result"])
        early = self.client.get(f"/api/runs/{run_id}/replay-result")
        self.assertEqual(early.status_code, 409, early.text)
        self.assertEqual(_http_detail(early)["code"], "REPLAY_NOT_COMPLETED")

        self.adapter.configure(run_id, mode="completed")
        enqueue = self.client.post(f"/api/runs/{run_id}/replay")
        self.assertEqual(enqueue.status_code, 202, enqueue.text)
        accepted = enqueue.json()
        self.assertTrue(accepted["accepted"])
        self.assertTrue(accepted["queued"])
        self.assertEqual(accepted["run_id"], run_id)
        self.assertEqual(accepted["state"], "QUEUED")
        self.assertEqual(enqueue.headers.get("x-run-state"), "QUEUED")
        self.assertEqual(enqueue.headers.get("location"), f"/api/runs/{run_id}/replay-result")
        self.assertEqual(accepted["adapter"]["name"], "stub-replay-adapter")
        self.assertTrue(accepted["adapter"]["is_mock"])

        final = self._wait_verdict(run_id)
        self.assertEqual([item["state"] for item in final["state_history"]], FULL_STATES)
        self.assertTrue(final["offline_only"] is False)
        self.assertEqual(final["status"], "ok")
        self.assertEqual(final["offline_pipeline_status"], "ok")
        self.assertTrue(final["mock"] is True)
        self.assertFalse(final["real_model_called"])
        self.assertFalse(final["device_started"])
        self.assertTrue(final["replay_started"])
        self.assertTrue(final["reserved_states_entered"])
        self.assertTrue(final["is_replay_result"])
        self.assertEqual(final["replay_status"], "COMPLETED")
        self.assertEqual(final["replay_result_path"], REPLAY_RESULT_FILENAME)
        self.assertEqual(final["replay_result_sha256"], _sha256_file(self.runs_root / run_id / REPLAY_RESULT_FILENAME))
        replay = final["replay"]
        self.assertEqual(replay["status"], "COMPLETED")
        self.assertEqual(replay["execution_status"], "COMPLETED")
        self.assertEqual(replay["oracle_status"], "NOT_EVALUABLE")
        self.assertIsNone(replay["target_reproduced"])
        self.assertEqual(replay["verdict"]["kind"], "not_evaluated")
        self.assertFalse(replay["verdict"]["is_oracle_verdict"])
        self.assertTrue(replay["verdict"]["is_replay_result"])
        self.assertEqual(replay["attempt"], 1)
        self.assertEqual(replay["adapter"]["name"], "stub-replay-adapter")
        self.assertTrue(replay["adapter"]["is_mock"])
        self.assertTrue(replay["queued_at"])
        self.assertTrue(replay["started_at"])
        self.assertTrue(replay["finished_at"])
        self.assertTrue(replay["job_id"])
        self.assertEqual(replay["progress"]["stage"], "stub_done")
        self.assertEqual(replay["validation"]["valid"], True)
        # LT-WO-11C adds the request_binding check (root request vs child request).
        self.assertEqual(len(replay["validation"]["checks"]), 7)
        self.assertIn("request_binding", [check["id"] for check in replay["validation"]["checks"]])
        self.assertEqual(final["errors"], [])

        replay_file = self.runs_root / run_id / REPLAY_RESULT_FILENAME
        self.assertTrue(replay_file.is_file())
        result = json.loads(replay_file.read_text(encoding="utf-8"))
        replay_response = self.client.get(f"/api/runs/{run_id}/replay-result")
        self.assertEqual(replay_response.status_code, 200, replay_response.text)
        self.assertEqual(replay_response.json(), result)
        self.assertEqual(result["schema_version"], "replay-result-1")
        self.assertEqual(result["run_id"], run_id)
        self.assertEqual(result["execution_status"], "COMPLETED")
        self.assertEqual(result["oracle_status"], "NOT_EVALUABLE")
        self.assertIsNone(result["target_reproduced"])
        self.assertEqual(result["violation_details"], [])
        self.assertEqual(result["unresolved_events"], [])
        # Synthetic candidate keeps the pbt-01 round: lines 2-5 (boundaries 2/5 + actions 3/4).
        self.assertEqual([item["event_id"] for item in result["skipped_events"]], [f"{SYNTH_TRACE_ID}-line-000002", f"{SYNTH_TRACE_ID}-line-000005"])
        self.assertTrue(all(item["reason"] == "PBT_BOUNDARY_ONLY" for item in result["skipped_events"]))
        self.assertEqual(result["input_event_count"], 4)
        self.assertEqual(result["input_action_count"], 2)
        self.assertEqual(result["actual_action_count"], 2)
        self.assertEqual(result["unauthorized_extra_actions"], 0)
        self.assertNotIn("bug_reproduced", result)
        self.assertEqual(result["evidence"]["run_dir"], f"runs/{run_id}")
        self.assertEqual(result["hashes"]["device_profile_hash"], self.package_json["validation"]["device_profile_hash"])
        self.assertEqual(result["hashes"]["candidate_trace_sha256"], _sha256_file(self.runs_root / run_id / "candidate.jsonl"))
        self.assertEqual(result["hashes"]["normalized_trace_sha256"], final["normalized_sha256"])
        self.assertEqual(result["hashes"]["request_sha256"], _sha256_file(self.runs_root / run_id / "request.json"))
        schema = json.loads((ROOT / "contracts" / "replay-result-1.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(contract_validation.validate_instance(result, schema), [])
        validator = replay_validation.validate_replay_result(
            result,
            run_dir=self.runs_root / run_id,
            manifest=json.loads((self.runs_root / run_id / "manifest.json").read_text(encoding="utf-8")),
            run_id=run_id,
            expected_device_profile_hash=final["device_profile_hash"],
            allow_oracle_verdict=False,
            require_device_profile=False,  # legacy 11A stub result (root-relative; no device_profile)
        )
        self.assertTrue(validator["valid"], validator["errors"])
        for evidence_name in ("candidate.jsonl", "events.jsonl", "oracle_result.json", "stdout.log"):
            self.assertTrue((self.runs_root / run_id / evidence_name).is_file(), evidence_name)

        manifest = json.loads((self.runs_root / run_id / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["state"], "VERDICT")
        self.assertEqual(manifest["status"], "ok")
        self.assertEqual(manifest["offline_pipeline_status"], "ok")
        self.assertEqual(manifest["replay_result_path"], REPLAY_RESULT_FILENAME)
        self.assertEqual(manifest["replay"]["status"], "COMPLETED")
        self.assertTrue(manifest["replay_started"])
        self.assertTrue(manifest["reserved_states_entered"])
        self.assertFalse(manifest["offline_only"])
        self.assertFalse(manifest["device_started"])
        self.assertFalse(manifest["real_model_called"])
        self.assertEqual(manifest["replay"]["verdict"]["kind"], "not_evaluated")

        result_payload = self.client.get(f"/api/runs/{run_id}/result").json()
        self.assertEqual(result_payload["state"], "VERDICT")
        self.assertTrue(result_payload["is_replay_result"])
        self.assertTrue(result_payload["replay_ready"])
        self.assertEqual(result_payload["result_kind"], "replay-result")
        self.assertEqual(result_payload["replay_result_path"], REPLAY_RESULT_FILENAME)
        self.assertEqual(result_payload["replay"]["execution_status"], "COMPLETED")
        self.assertEqual(result_payload["replay"]["oracle_status"], "NOT_EVALUABLE")
        self.assertIsNone(result_payload["replay"]["target_reproduced"])
        self.assertEqual(result_payload["replay"]["verdict"]["kind"], "not_evaluated")
        self.assertTrue(result_payload["replay_started"])
        self.assertTrue(result_payload["reserved_states_entered"])
        self.assertFalse(result_payload["replay_started"] is False)
        self.assertIsNone(result_payload["replay"].get("target_reproduced"))
        notes = " ".join(result_payload["notes"])
        self.assertIn("NOT_EVALUABLE", notes)
        self.assertIn("not a target-violation verdict", notes)
        self.assertNotIn("TARGET_VIOLATION", notes)
        artifact_names = {item["path"] for item in result_payload["artifacts"]}
        self.assertTrue({REPLAY_RESULT_FILENAME, "candidate.jsonl", "events.jsonl", "oracle_result.json", "stdout.log"} <= artifact_names)
        self.assertEqual(len(result_payload["artifacts"]), len(REQUIRED_RUN_FILES) + 5)

        listing = self.client.get("/api/runs").json()
        entry = next(item for item in listing["runs"] if item["run_id"] == run_id)
        self.assertEqual(entry["state"], "VERDICT")
        self.assertTrue(entry["is_replay_result"])
        self.assertEqual(entry["replay_status"], "COMPLETED")
        self.assertFalse(entry["offline_only"])
        self.assertTrue(entry["replay_started"])
        self.assertTrue(entry["reserved_states_entered"])
        self.assertEqual(entry["replay"]["execution_status"], "COMPLETED")
        self.assertEqual(entry["replay"]["verdict"]["kind"], "not_evaluated")

        artifact = self.client.get(f"/api/runs/{run_id}/artifacts/{REPLAY_RESULT_FILENAME}")
        self.assertEqual(artifact.status_code, 200)
        self.assertEqual(artifact.json(), result)
        self.assertEqual(artifact.headers.get("cache-control"), "no-store")

        health = self.client.get("/api/health").json()
        self.assertTrue(health["replay_supported"])
        self.assertTrue(health["replay_adapter_configured"])
        self.assertTrue(health["replay_adapter"]["is_mock"])
        self.assertEqual(health["replay_states"], REPLAY_STATES)
        self.assertEqual(health["state_transitions"]["VALIDATED"], ["QUEUED"])
        self.assertEqual(health["state_transitions"]["REPLAYING"], ["VERDICT"])
        self.assertEqual(self.adapter.last_requests[run_id].run_id, run_id)
        self.assertFalse(self.adapter.last_requests[run_id].extracted_package_dir is None)
        self.assertEqual(self.adapter.max_active, 1)

    # ---- execution failures: valid replay-result-1 but never a fake success #

    def test_execution_failure_statuses_never_fake_success(self) -> None:
        cases = [
            ("invalid_trace", "INVALID_TRACE"),
            ("execution_unresolved", "EXECUTION_UNRESOLVED"),
            ("infra_error", "INFRA_ERROR"),
            ("device_mismatch", "DEVICE_MISMATCH"),
            ("precondition_missing", "PRECONDITION_MISSING"),
        ]
        for mode, expected_exec in cases:
            with self.subTest(mode=mode):
                run_id = f"replay-stub-{mode.replace('_', '-')}-001"
                self._new_run(run_id)
                self.adapter.configure(run_id, mode=mode)
                enqueue = self.client.post(f"/api/runs/{run_id}/replay")
                self.assertEqual(enqueue.status_code, 202, enqueue.text)
                detail = self._wait_verdict(run_id)
                self.assertEqual([item["state"] for item in detail["state_history"]], FULL_STATES)
                replay = detail["replay"]
                self.assertEqual(replay["status"], "EXECUTION_FAILED")
                self.assertEqual(replay["execution_status"], expected_exec)
                self.assertEqual(replay["oracle_status"], "NOT_EVALUABLE")
                self.assertIsNone(replay["target_reproduced"])
                self.assertEqual(replay["verdict"]["kind"], "execution_failed")
                self.assertFalse(replay["verdict"]["is_oracle_verdict"])
                self.assertTrue(replay["verdict"]["is_replay_result"])
                self.assertTrue(detail["is_replay_result"])
                self.assertEqual(detail["status"], "replay_failed")
                self.assertEqual(detail["offline_pipeline_status"], "ok")
                self.assertTrue(detail["replay_started"])
                self.assertTrue(detail["reserved_states_entered"])
                self.assertFalse(detail["offline_only"])
                self.assertFalse(detail["device_started"])
                self.assertFalse(detail["real_model_called"])
                self.assertNotEqual(detail["replay_status"], "COMPLETED")
                manifest = json.loads((self.runs_root / run_id / "manifest.json").read_text(encoding="utf-8"))
                self.assertEqual(manifest["status"], "replay_failed")
                self.assertEqual(manifest["offline_pipeline_status"], "ok")

                replay_result = self.client.get(f"/api/runs/{run_id}/replay-result")
                self.assertEqual(replay_result.status_code, 200, replay_result.text)
                payload = replay_result.json()
                self.assertEqual(payload["schema_version"], "replay-result-1")
                self.assertEqual(payload["execution_status"], expected_exec)
                self.assertEqual(payload["oracle_status"], "NOT_EVALUABLE")
                self.assertIsNone(payload["target_reproduced"])
                self.assertEqual(payload["violation_details"], [])
                self.assertNotIn("bug_reproduced", payload)
                self.assertEqual((payload["execution_status"] == "COMPLETED"), False)
                if mode == "execution_unresolved":
                    self.assertTrue(payload["unresolved_events"])
                if mode == "invalid_trace":
                    self.assertEqual(payload["errors"][0]["code"], "UNSUPPORTED_ACTION")
                    self.assertTrue(all(item["reason"] == "STOPPED_AFTER_INVALID_TRACE" for item in payload["skipped_events"]))
                if mode in ("infra_error", "device_mismatch"):
                    self.assertEqual(payload["errors"][0]["code"], expected_exec)
                if mode == "precondition_missing":
                    self.assertTrue(payload.get("precondition_missing_events"))

                result_payload = self.client.get(f"/api/runs/{run_id}/result").json()
                self.assertTrue(result_payload["is_replay_result"])
                self.assertEqual(result_payload["result_kind"], "replay-result")
                self.assertEqual(result_payload["replay"]["execution_status"], expected_exec)
                self.assertEqual(result_payload["replay"]["verdict"]["kind"], "execution_failed")
                self.assertIsNone(result_payload["replay"]["target_reproduced"])
                notes = " ".join(result_payload["notes"])
                self.assertIn("not a success", notes)
                self.assertIn("NOT_EVALUABLE", notes)

                entry = next(item for item in self.client.get("/api/runs").json()["runs"] if item["run_id"] == run_id)
                self.assertEqual(entry["state"], "VERDICT")
                self.assertEqual(entry["replay_status"], "EXECUTION_FAILED")
                self.assertTrue(entry["is_replay_result"])
                self.assertEqual(entry["replay"]["execution_status"], expected_exec)
                self.assertIsNone(entry["replay"]["target_reproduced"])

    # ---- invalid adapter results are rejected, never exposed -------------- #

    def test_invalid_results_are_rejected_and_not_exposed(self) -> None:
        cases: list[tuple[str, dict[str, Any], set[str]]] = [
            ("schema-missing-hashes", {"mutate": _del_key("hashes")}, {"REPLAY_SCHEMA_INVALID"}),
            ("evidence-outside", {"mutate": _set_value(("evidence", "run_dir"), "runs/not_this_run")}, {"REPLAY_EVIDENCE_RUN_DIR_MISMATCH"}),
            ("evidence-traversal", {"mutate": _set_value(("evidence", "replay_log"), "../outside.log")}, {"REPLAY_EVIDENCE_OUTSIDE_RUN", "REPLAY_SCHEMA_INVALID"}),
            ("evidence-missing-file", {"mutate": _set_value(("evidence", "replay_log"), "missing.log")}, {"REPLAY_EVIDENCE_MISSING"}),
            ("candidate-trace-missing", {"mutate": _del_key("evidence", "candidate_trace")}, {"REPLAY_CANDIDATE_TRACE_REQUIRED"}),
            ("bad-candidate-hash", {"mutate": _set_hashes(candidate_trace_sha256="0" * 64)}, {"REPLAY_CANDIDATE_TRACE_HASH_MISMATCH"}),
            ("bad-evidence-file-hash", {"mutate": _mutate_file_hash}, {"REPLAY_EVIDENCE_FILE_HASH_MISMATCH"}),
            ("bad-device-profile-hash", {"mutate": _set_hashes(device_profile_hash="f" * 64)}, {"REPLAY_DEVICE_PROFILE_HASH_MISMATCH"}),
            ("malformed-hash", {"mutate": _set_hashes(candidate_trace_sha256="not-a-hash")}, {"REPLAY_SCHEMA_INVALID", "REPLAY_HASH_FORMAT_INVALID"}),
            ("stub-oracle-verdict", {"oracle_verdict": True}, {"REPLAY_ORACLE_FORBIDDEN_FOR_STUB"}),
            ("legacy-bug-reproduced", {"mutate": _mutate_bad_legacy_bool}, {"REPLAY_LEGACY_BUG_REPRODUCED_FORBIDDEN"}),
            ("invariant-conflict", {"mutate": _combined(_set_value(("execution_status",), "INFRA_ERROR"), _set_value(("oracle_status",), "TARGET_VIOLATION"), _set_value(("target_reproduced",), True))}, {"REPLAY_SCHEMA_INVALID", "REPLAY_INVARIANT_VIOLATION"}),
            ("wrong-run-id", {"mutate": _set_value(("run_id",), "some_other_run")}, {"REPLAY_RUN_ID_MISMATCH"}),
            ("count-conflict", {"mutate": _mutate_counts_conflict}, {"REPLAY_INVARIANT_VIOLATION"}),
        ]
        for label, spec, expected_codes in cases:
            with self.subTest(case=label):
                run_id = f"replay-invalid-{label}"
                self._new_run(run_id)
                self.adapter.configure(run_id, **spec)
                enqueue = self.client.post(f"/api/runs/{run_id}/replay")
                self.assertEqual(enqueue.status_code, 202, enqueue.text)
                detail = self._wait_verdict(run_id)
                self.assertEqual(detail["state"], "VERDICT")
                self.assertEqual(detail["status"], "replay_invalid_result")
                self.assertEqual(detail["offline_pipeline_status"], "ok")
                replay = detail["replay"]
                self.assertEqual(replay["status"], "INVALID_RESULT")
                self.assertEqual(replay["verdict"]["kind"], "invalid_result")
                self.assertFalse(replay["verdict"]["is_replay_result"])
                self.assertIsNone(replay["execution_status"])
                self.assertEqual(replay["oracle_status"], "NOT_EVALUABLE")
                self.assertIsNone(replay["target_reproduced"])
                self.assertFalse(replay["is_replay_result"])
                self.assertFalse(detail["is_replay_result"])
                self.assertIsNone(detail["replay_result_path"])
                self.assertTrue(detail["replay_started"])
                self.assertTrue(detail["reserved_states_entered"])
                self.assertFalse(detail["offline_only"])
                self.assertFalse(detail["device_started"])
                self.assertFalse(detail["real_model_called"])
                self.assertEqual(replay["result_path"], None)
                self.assertFalse(replay["validation"]["valid"])
                reported_codes = set(replay_validation.validation_error_codes(replay["validation"]))
                reported_codes |= {str(err.get("code")) for err in replay["errors"] if isinstance(err, dict)}
                self.assertTrue(expected_codes & reported_codes, f"{label}: expected one of {expected_codes}, got {reported_codes}")
                self.assertNotIn("TARGET_VIOLATION", {str(err.get("code")) for err in replay["errors"]})
                self.assertFalse((self.runs_root / run_id / REPLAY_RESULT_FILENAME).exists(), f"{label}: invalid result must not write replay-result-1.json")
                self.assertFalse(any(item["state"] == "VERDICT" for item in detail["state_history"][:-1]))
                self.assertEqual([item["state"] for item in detail["state_history"]], FULL_STATES)

                unavailable = self.client.get(f"/api/runs/{run_id}/replay-result")
                self.assertEqual(unavailable.status_code, 409, unavailable.text)
                self.assertEqual(_http_detail(unavailable)["code"], "REPLAY_RESULT_UNAVAILABLE")
                self.assertIn("INVALID_RESULT", json.dumps(_http_detail(unavailable)))

                result_payload = self.client.get(f"/api/runs/{run_id}/result").json()
                self.assertFalse(result_payload["is_replay_result"])
                self.assertFalse(result_payload["replay_ready"])
                self.assertEqual(result_payload["result_kind"], "offline-reduction-only")
                self.assertIsNone(result_payload["replay_result_path"])
                self.assertEqual(result_payload["replay_status"], "INVALID_RESULT")
                self.assertEqual(result_payload["replay"]["verdict"]["kind"], "invalid_result")
                self.assertIsNone(result_payload["replay"]["target_reproduced"])
                self.assertEqual(result_payload["replay"]["oracle_status"], "NOT_EVALUABLE")
                notes = " ".join(result_payload["notes"])
                self.assertIn("did not succeed", notes)
                self.assertIn("is_replay_result=false", notes)

                entry = next(item for item in self.client.get("/api/runs").json()["runs"] if item["run_id"] == run_id)
                self.assertEqual(entry["state"], "VERDICT")
                self.assertEqual(entry["replay_status"], "INVALID_RESULT")
                self.assertFalse(entry["is_replay_result"])
                self.assertEqual(entry["replay"]["verdict"]["kind"], "invalid_result")

                manifest = json.loads((self.runs_root / run_id / "manifest.json").read_text(encoding="utf-8"))
                self.assertIsNone(manifest["replay_result_path"])
                self.assertEqual(manifest["replay"]["status"], "INVALID_RESULT")
                self.assertEqual(manifest["replay"]["verdict"]["kind"], "invalid_result")
                self.assertTrue(any(err.get("code") == "REPLAY_RESULT_INVALID" for err in manifest["errors"]))

    def test_adapter_exception_records_adapter_error_without_result(self) -> None:
        run_id = "replay-stub-adapter-error-001"
        self._new_run(run_id)
        self.adapter.configure(run_id, fail=True, fail_message="stub adapter boom (no device was touched)")
        enqueue = self.client.post(f"/api/runs/{run_id}/replay")
        self.assertEqual(enqueue.status_code, 202, enqueue.text)
        detail = self._wait_verdict(run_id)
        replay = detail["replay"]
        self.assertEqual(detail["status"], "replay_adapter_error")
        self.assertEqual(detail["offline_pipeline_status"], "ok")
        self.assertEqual(replay["status"], "ADAPTER_ERROR")
        self.assertEqual(replay["verdict"]["kind"], "adapter_error")
        self.assertFalse(replay["verdict"]["is_replay_result"])
        self.assertIsNone(replay["execution_status"])
        self.assertEqual(replay["oracle_status"], "NOT_EVALUABLE")
        self.assertIsNone(replay["target_reproduced"])
        self.assertFalse(detail["is_replay_result"])
        self.assertIsNone(detail["replay_result_path"])
        self.assertTrue(detail["replay_started"])
        self.assertTrue(detail["reserved_states_entered"])
        self.assertTrue(any(err.get("code") == "REPLAY_ADAPTER_ERROR" for err in detail["errors"]))
        self.assertTrue(any(err.get("code") == "REPLAY_ADAPTER_ERROR" for err in replay["errors"]))
        self.assertFalse((self.runs_root / run_id / REPLAY_RESULT_FILENAME).exists())
        unavailable = self.client.get(f"/api/runs/{run_id}/replay-result")
        self.assertEqual(unavailable.status_code, 409)
        self.assertEqual(_http_detail(unavailable)["code"], "REPLAY_RESULT_UNAVAILABLE")
        result_payload = self.client.get(f"/api/runs/{run_id}/result").json()
        self.assertFalse(result_payload["is_replay_result"])
        self.assertEqual(result_payload["replay_status"], "ADAPTER_ERROR")
        self.assertEqual(result_payload["replay"]["verdict"]["kind"], "adapter_error")
        self.assertIn("did not succeed", " ".join(result_payload["notes"]))

    def test_oracle_verdicts_are_denied_by_default_and_require_capability(self) -> None:
        def wait_on(client: Any, run_id: str) -> dict[str, Any]:
            def check() -> Optional[dict[str, Any]]:
                response = client.get(f"/api/runs/{run_id}")
                if response.status_code == 200 and response.json().get("state") == "VERDICT":
                    return response.json()
                return None

            return self._wait_for(check, description=f"VERDICT for {run_id}")

        # 1) Non-mock adapter with default service (LT-WO-11A: independent Oracle not enabled) -> denied.
        default_client, _ = self._fresh_client(replay_adapter=NonMockStubAdapter(), use_adapter=True)
        self.assertFalse(default_client.get("/api/health").json()["oracle_verdict_capability"])
        run_default = "replay-oracle-default-001"
        self.assertEqual(
            default_client.post("/api/runs", json={"run_id": run_default, "package_id": self.package_id}).status_code, 201
        )
        default_adapter = default_client.app.state.service.replay_adapter
        default_adapter.configure(run_default, mode="completed", oracle_verdict=True)
        enqueue = default_client.post(f"/api/runs/{run_default}/replay")
        self.assertEqual(enqueue.status_code, 202, enqueue.text)
        self.assertFalse(enqueue.json()["replay"]["oracle_verdict_allowed"])
        detail = wait_on(default_client, run_default)
        self.assertEqual(detail["status"], "replay_invalid_result")
        self.assertEqual(detail["replay"]["status"], "INVALID_RESULT")
        self.assertEqual(detail["replay"]["verdict"]["kind"], "invalid_result")
        self.assertFalse(detail["is_replay_result"])
        self.assertIn("REPLAY_ORACLE_FORBIDDEN_FOR_STUB", [err.get("code") for err in detail["replay"]["errors"]])
        self.assertFalse((self.runs_root / run_default / REPLAY_RESULT_FILENAME).exists())
        self.assertFalse(detail["replay"]["oracle_verdict_allowed"])
        manifest = json.loads((self.runs_root / run_default / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["state"], "VERDICT")
        self.assertEqual(manifest["status"], "replay_invalid_result")
        self.assertEqual(manifest["replay"]["status"], "INVALID_RESULT")

        # 2) Mock/stub adapter is never allowed an Oracle verdict; LT-WO-11C health reports this
        #    truthfully (oracle_verdict_capability is false even when allow_oracle_verdict=True).
        mock_client, _ = self._fresh_client(replay_adapter=StubReplayAdapter(), use_adapter=True, allow_oracle_verdict=True)
        mock_health = mock_client.get("/api/health").json()
        self.assertFalse(mock_health["oracle_verdict_capability"], "mock/stub adapter must not count as Oracle-capable")
        self.assertFalse(mock_health["oracle_verdict_enabled"])
        self.assertFalse(mock_health["mock_accepts_oracle_verdict"])
        self.assertIn("never", mock_health["oracle_verdict_policy"])
        run_mock = "replay-oracle-mock-001"
        self.assertEqual(mock_client.post("/api/runs", json={"run_id": run_mock, "package_id": self.package_id}).status_code, 201)
        mock_adapter = mock_client.app.state.service.replay_adapter
        mock_adapter.configure(run_mock, mode="completed", oracle_verdict=True)
        enqueue = mock_client.post(f"/api/runs/{run_mock}/replay")
        self.assertEqual(enqueue.status_code, 202, enqueue.text)
        self.assertFalse(enqueue.json()["replay"]["oracle_verdict_allowed"], "mock adapter must never be oracle-enabled")
        detail = wait_on(mock_client, run_mock)
        self.assertEqual(detail["replay"]["status"], "INVALID_RESULT")
        self.assertIn("REPLAY_ORACLE_FORBIDDEN_FOR_STUB", [err.get("code") for err in detail["replay"]["errors"]])
        self.assertFalse(detail["is_replay_result"])
        self.assertFalse((self.runs_root / run_mock / REPLAY_RESULT_FILENAME).exists())

        # 3) Non-mock adapter + explicit allow_oracle_verdict=True -> accepted (future LT-WO-11B/12 Oracle hook).
        oracle_client, _ = self._fresh_client(replay_adapter=NonMockStubAdapter(), use_adapter=True, allow_oracle_verdict=True)
        health = oracle_client.get("/api/health").json()
        self.assertTrue(health["oracle_verdict_capability"])
        self.assertIn("allow_oracle_verdict=True", health["oracle_verdict_policy"])
        run_oracle = "replay-oracle-enabled-001"
        created = oracle_client.post("/api/runs", json={"run_id": run_oracle, "package_id": self.package_id})
        self.assertEqual(created.status_code, 201, created.text)
        oracle_adapter = oracle_client.app.state.service.replay_adapter
        oracle_adapter.configure(run_oracle, mode="completed", oracle_verdict=True)
        enqueue = oracle_client.post(f"/api/runs/{run_oracle}/replay")
        self.assertEqual(enqueue.status_code, 202, enqueue.text)
        self.assertTrue(enqueue.json()["replay"]["oracle_verdict_allowed"])
        detail = wait_on(oracle_client, run_oracle)
        self.assertEqual(detail["state"], "VERDICT")
        self.assertEqual(detail["status"], "ok")
        self.assertEqual(detail["replay"]["status"], "COMPLETED")
        self.assertEqual(detail["replay"]["execution_status"], "COMPLETED")
        self.assertEqual(detail["replay"]["oracle_status"], "TARGET_VIOLATION")
        self.assertIs(detail["replay"]["target_reproduced"], True)
        self.assertEqual(detail["replay"]["verdict"]["kind"], "oracle_verdict")
        self.assertTrue(detail["replay"]["verdict"]["is_oracle_verdict"])
        self.assertTrue(detail["replay"]["verdict"]["is_replay_result"])
        self.assertTrue(detail["is_replay_result"])
        self.assertFalse(detail["device_started"])
        self.assertFalse(detail["real_model_called"])
        self.assertEqual(detail["errors"], [])
        manifest = json.loads((self.runs_root / run_oracle / "manifest.json").read_text(encoding="utf-8"))
        self.assertTrue(manifest["replay"]["oracle_verdict_allowed"])
        replay_result = oracle_client.get(f"/api/runs/{run_oracle}/replay-result")
        self.assertEqual(replay_result.status_code, 200, replay_result.text)
        payload = replay_result.json()
        self.assertEqual(payload["oracle_status"], "TARGET_VIOLATION")
        self.assertIs(payload["target_reproduced"], True)
        self.assertTrue(payload["violation_details"])
        self.assertEqual(payload["violation_details"][0]["evidence_path"], "candidate.jsonl")
        schema = json.loads((ROOT / "contracts" / "replay-result-1.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(contract_validation.validate_instance(payload, schema), [])
        # Read-side re-validation honors the recorded capability and rejects if evidence is tampered.
        entry = next(item for item in oracle_client.get("/api/runs").json()["runs"] if item["run_id"] == run_oracle)
        self.assertTrue(entry["is_replay_result"])
        self.assertEqual(entry["replay"]["verdict"]["kind"], "oracle_verdict")
        self.assertIs(entry["replay"]["target_reproduced"], True)
        (self.runs_root / run_oracle / "candidate.jsonl").write_bytes(b"tampered oracle evidence\n")
        tampered = oracle_client.get(f"/api/runs/{run_oracle}").json()
        self.assertFalse(tampered["is_replay_result"])
        self.assertEqual(tampered["replay"]["verdict"]["kind"], "invalid_result")
        self.assertEqual(tampered["status"], "replay_invalid_result")
        self.assertEqual(oracle_client.get(f"/api/runs/{run_oracle}/replay-result").status_code, 409)

    def test_adapter_evidence_paths_are_confined_and_protected(self) -> None:
        protected_run = "replay-evidence-protected-001"
        self._new_run(protected_run)
        self.adapter.configure(
            protected_run,
            mode="completed",
            extra_evidence={"manifest.json": b'{"tampered_manifest": true}'},
        )
        self.assertEqual(self.client.post(f"/api/runs/{protected_run}/replay").status_code, 202)
        detail = self._wait_verdict(protected_run)
        self.assertEqual(detail["status"], "replay_invalid_result")
        self.assertEqual(detail["replay"]["status"], "INVALID_RESULT")
        self.assertEqual(detail["replay"]["verdict"]["kind"], "invalid_result")
        self.assertFalse(detail["is_replay_result"])
        self.assertIn("REPLAY_EVIDENCE_PROTECTED_PATH", [err.get("code") for err in detail["replay"]["errors"]])
        self.assertFalse((self.runs_root / protected_run / REPLAY_RESULT_FILENAME).exists())
        manifest = json.loads((self.runs_root / protected_run / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["state"], "VERDICT")
        self.assertEqual(manifest["replay"]["status"], "INVALID_RESULT")
        self.assertNotIn("tampered_manifest", manifest)
        self.assertEqual(self.client.get(f"/api/runs/{protected_run}").json()["state"], "VERDICT")

        escape_run = "replay-evidence-escape-001"
        self._new_run(escape_run)
        self.adapter.configure(escape_run, mode="completed", extra_evidence={"../escaped.txt": b"escaped"})
        self.assertEqual(self.client.post(f"/api/runs/{escape_run}/replay").status_code, 202)
        detail = self._wait_verdict(escape_run)
        self.assertEqual(detail["replay"]["status"], "INVALID_RESULT")
        self.assertIn("REPLAY_EVIDENCE_OUTSIDE_RUN", [err.get("code") for err in detail["replay"]["errors"]])
        self.assertFalse(detail["is_replay_result"])
        self.assertFalse((self.runs_root / "escaped.txt").exists())
        self.assertFalse((self.runs_root / escape_run / REPLAY_RESULT_FILENAME).exists())

        result_overwrite_run = "replay-evidence-result-overwrite-001"
        self._new_run(result_overwrite_run)
        self.adapter.configure(
            result_overwrite_run,
            mode="completed",
            extra_evidence={REPLAY_RESULT_FILENAME: b'{"fake": true}'},
        )
        self.assertEqual(self.client.post(f"/api/runs/{result_overwrite_run}/replay").status_code, 202)
        detail = self._wait_verdict(result_overwrite_run)
        self.assertEqual(detail["replay"]["status"], "INVALID_RESULT")
        self.assertIn("REPLAY_EVIDENCE_PROTECTED_PATH", [err.get("code") for err in detail["replay"]["errors"]])
        self.assertFalse((self.runs_root / result_overwrite_run / REPLAY_RESULT_FILENAME).exists())
        self.assertEqual(self.client.get(f"/api/runs/{result_overwrite_run}/replay-result").status_code, 409)

    # ---- enqueue guards / duplicates / default adapter -------------------- #

    def test_enqueue_guards_duplicates_and_default_no_adapter(self) -> None:
        # 1) Runs before VALIDATED must be rejected (REDUCED run created with an out-of-order reducer stub).
        bad_raw = json.dumps(
            {
                "keep": [
                    f"{SYNTH_TRACE_ID}-line-000005",
                    f"{SYNTH_TRACE_ID}-line-000004",
                    f"{SYNTH_TRACE_ID}-line-000002",
                ],
                "rationale": "stub out-of-order fixture",
            }
        )
        reduced_run_id = "replay-guard-reduced-001"
        # LT-WO-15C: hand the writer lock to the reduced-run service for this block,
        # then close it and restore the class writer before continuing.
        self.service.release_runs_root_lock()
        reduced_service = RunService(
            runs_root=self.runs_root,
            uploads_root=self.uploads_root,
            reduction_adapter=StubAdapter(bad_raw),
            auto_recover_replay=False,
        )
        self.extra_services.append(reduced_service)
        self.addCleanup(self._restore_after_extra_service, reduced_service)
        reduced_app = api_module.create_app(service=reduced_service, web_dist=self.web_snapshot)
        reduced_client = TestClient(reduced_app)
        created = reduced_client.post("/api/runs", json={"run_id": reduced_run_id, "package_id": self.package_id})
        self.assertEqual(created.status_code, 201, created.text)
        self.assertEqual(created.json()["state"], "REDUCED")
        rejected = reduced_client.post(f"/api/runs/{reduced_run_id}/replay")
        self.assertEqual(rejected.status_code, 409, rejected.text)
        self.assertEqual(_http_detail(rejected)["code"], "RUN_NOT_VALIDATED")
        reduced_detail = reduced_client.get(f"/api/runs/{reduced_run_id}").json()
        self.assertEqual(reduced_detail["state"], "REDUCED")
        self.assertEqual([item["state"] for item in reduced_detail["state_history"]], ["UPLOADED", "NORMALIZED", "REDUCED"])
        self.assertFalse(reduced_detail["reserved_states_entered"])
        self.assertEqual(reduced_client.get(f"/api/runs/{reduced_run_id}/replay-result").status_code, 409)
        self.assertEqual(_http_detail(reduced_client.get(f"/api/runs/{reduced_run_id}/replay-result"))["code"], "REPLAY_NOT_COMPLETED")
        reduced_service.close(timeout=2.0)
        self.service.acquire_runs_root_lock()

        # 2) Default (no replay adapter) rejects with 503 and changes nothing.
        run_id = "replay-guard-default-001"
        self._new_run(run_id)
        no_adapter_client, no_adapter_service = self._fresh_client(use_adapter=False)
        health = no_adapter_client.get("/api/health").json()
        self.assertFalse(health["replay_adapter_configured"])
        self.assertIsNone(health["replay_adapter"])
        refused = no_adapter_client.post(f"/api/runs/{run_id}/replay")
        self.assertEqual(refused.status_code, 503, refused.text)
        self.assertEqual(_http_detail(refused)["code"], "REPLAY_ADAPTER_NOT_CONFIGURED")
        after_refusal = no_adapter_client.get(f"/api/runs/{run_id}").json()
        self.assertEqual(after_refusal["state"], "VALIDATED")
        self.assertFalse(after_refusal["replay_started"])
        self.assertFalse(after_refusal["reserved_states_entered"])
        self.assertEqual([item["state"] for item in after_refusal["state_history"]], OFFLINE_STATES)
        self.assertFalse(self.adapter.calls.count(run_id))
        self.assertEqual(no_adapter_client.get(f"/api/runs/{run_id}/replay-result").status_code, 409)
        self.assertEqual(_http_detail(no_adapter_client.get(f"/api/runs/{run_id}/replay-result"))["code"], "REPLAY_NOT_COMPLETED")

        # 3) Server-sample runs have no frozen device profile -> explicit 409.
        sample_run_id = "replay-guard-sample-001"
        sample = self.client.post("/api/runs", json={"run_id": sample_run_id})
        self.assertEqual(sample.status_code, 201, sample.text)
        self.assertEqual(sample.json()["state"], "VALIDATED")
        self.assertIsNone(sample.json()["device_profile_hash"])
        sample_replay = self.client.post(f"/api/runs/{sample_run_id}/replay")
        self.assertEqual(sample_replay.status_code, 409, sample_replay.text)
        self.assertEqual(_http_detail(sample_replay)["code"], "REPLAY_DEVICE_PROFILE_REQUIRED")
        self.assertEqual(self.client.get(f"/api/runs/{sample_run_id}").json()["state"], "VALIDATED")
        self.assertFalse(self.client.get(f"/api/runs/{sample_run_id}").json()["reserved_states_entered"])

        # 4) Duplicate active enqueue -> 409; duplicate after VERDICT -> 409; only one adapter call.
        dup_run_id = "replay-guard-dup-001"
        self._new_run(dup_run_id)
        block = threading.Event()
        self.adapter.configure(dup_run_id, mode="completed", block_event=block)
        first = self.client.post(f"/api/runs/{dup_run_id}/replay")
        self.assertEqual(first.status_code, 202, first.text)
        self._wait_adapter_event(("start", dup_run_id))
        self._wait_for(lambda: self.client.get(f"/api/runs/{dup_run_id}").json()["state"] == "REPLAYING", description="REPLAYING state")
        second = self.client.post(f"/api/runs/{dup_run_id}/replay")
        self.assertEqual(second.status_code, 409, second.text)
        self.assertEqual(_http_detail(second)["code"], "REPLAY_ALREADY_ACTIVE")
        mid = self.client.get(f"/api/runs/{dup_run_id}").json()
        self.assertEqual(mid["state"], "REPLAYING")
        self.assertEqual(mid["status"], "replay_running")
        self.assertEqual(mid["replay"]["status"], "REPLAYING")
        self.assertEqual(self.client.get(f"/api/runs/{dup_run_id}/replay-result").status_code, 409)
        self.assertEqual(_http_detail(self.client.get(f"/api/runs/{dup_run_id}/replay-result"))["code"], "REPLAY_NOT_COMPLETED")
        block.set()
        self._wait_verdict(dup_run_id)
        third = self.client.post(f"/api/runs/{dup_run_id}/replay")
        self.assertEqual(third.status_code, 409, third.text)
        self.assertEqual(_http_detail(third)["code"], "REPLAY_ALREADY_FINISHED")
        self.assertEqual(self.adapter.calls.count(dup_run_id), 1)
        final = self.client.get(f"/api/runs/{dup_run_id}").json()
        self.assertEqual([item["state"] for item in final["state_history"]], FULL_STATES)
        self.assertEqual(final["replay"]["attempt"], 1)

        # 5) Unknown run ids -> 404.
        self.assertEqual(self.client.post("/api/runs/no-such-run/replay").status_code, 404)
        self.assertEqual(self.client.get("/api/runs/no-such-run/replay-result").status_code, 404)

    # ---- serial worker / concurrency -------------------------------------- #

    def test_serial_worker_concurrency(self) -> None:
        run_a = "replay-serial-a-001"
        run_b = "replay-serial-b-001"
        self._new_run(run_a)
        self._new_run(run_b)
        block_a = threading.Event()
        self.adapter.configure(run_a, mode="completed", block_event=block_a)
        self.adapter.configure(run_b, mode="completed")
        events_before = len(self.adapter.events)
        enqueue_a = self.client.post(f"/api/runs/{run_a}/replay")
        self.assertEqual(enqueue_a.status_code, 202, enqueue_a.text)
        self._wait_adapter_event(("start", run_a))
        self._wait_for(lambda: self.client.get(f"/api/runs/{run_a}").json()["state"] == "REPLAYING", description="A REPLAYING")
        enqueue_b = self.client.post(f"/api/runs/{run_b}/replay")
        self.assertEqual(enqueue_b.status_code, 202, enqueue_b.text)
        self.assertEqual(enqueue_b.json()["state"], "QUEUED")
        time.sleep(0.15)
        detail_a = self.client.get(f"/api/runs/{run_a}").json()
        detail_b = self.client.get(f"/api/runs/{run_b}").json()
        self.assertEqual(detail_a["state"], "REPLAYING")
        self.assertEqual(detail_a["status"], "replay_running")
        self.assertEqual(detail_b["state"], "QUEUED")
        self.assertEqual(detail_b["status"], "replay_queued")
        self.assertEqual(detail_b["offline_pipeline_status"], "ok")
        self.assertEqual(detail_b["replay"]["status"], "QUEUED")
        self.assertEqual(self.adapter.active, 1)
        self.assertEqual(self.adapter.max_active, 1)
        new_events = list(self.adapter.events[events_before:])
        self.assertIn(("start", run_a), new_events)
        self.assertNotIn(("start", run_b), new_events)
        block_a.set()
        final_a = self._wait_verdict(run_a)
        final_b = self._wait_verdict(run_b)
        self.assertEqual([item["state"] for item in final_a["state_history"]], FULL_STATES)
        self.assertEqual([item["state"] for item in final_b["state_history"]], FULL_STATES)
        new_events = list(self.adapter.events[events_before:])
        self.assertEqual(new_events, [("start", run_a), ("end", run_a), ("start", run_b), ("end", run_b)])
        self.assertEqual(self.adapter.max_active, 1)
        self.assertEqual(self.adapter.active, 0)
        self.assertEqual(self.adapter.calls.count(run_a), 1)
        self.assertEqual(self.adapter.calls.count(run_b), 1)
        self.assertLess(new_events.index(("end", run_a)), new_events.index(("start", run_b)))
        self.assertTrue(final_b["replay"]["queued_at"])
        self.assertTrue(final_b["replay"]["started_at"])
        self.assertNotEqual(final_a["replay"]["job_id"], final_b["replay"]["job_id"])

    # ---- restart recovery / stale worker discard -------------------------- #

    def test_restart_recovery_fail_closed_for_stale_jobs(self) -> None:
        queued_run = "replay-recover-queued-001"
        replaying_run = "replay-recover-replaying-001"
        self._new_run(queued_run)
        self._new_run(replaying_run)

        # Simulate a crash after QUEUED (job never started).
        queued_dir = self.runs_root / queued_run
        manifest = json.loads((queued_dir / "manifest.json").read_text(encoding="utf-8"))
        manifest["state"] = "QUEUED"
        manifest["offline_only"] = False
        manifest["offline_pipeline_status"] = "ok"
        manifest["status"] = "replay_queued"
        manifest["reserved_states_entered"] = True
        manifest["replay_started"] = False
        manifest["state_history"].append({"state": "QUEUED", "at": "2026-12-17T14:30:00.000Z", "detail": "simulated crash after enqueue", "job_id": "replay-stale-q"})
        manifest["replay"] = {
            **run_service.RunService._replay_defaults(),
            "status": "QUEUED",
            "adapter": {"name": "stub-replay-adapter", "kind": "stub", "is_mock": True, "version": "stub-replay-adapter-1"},
            "job_id": "replay-stale-q",
            "attempt": 1,
            "queued_at": "2026-12-17T14:30:00.000Z",
            "progress": {"stage": "queued", "job_id": "replay-stale-q"},
        }
        _write_json_lf(queued_dir / "manifest.json", manifest)

        # Simulate a crash during REPLAYING.
        replaying_dir = self.runs_root / replaying_run
        manifest = json.loads((replaying_dir / "manifest.json").read_text(encoding="utf-8"))
        manifest["state"] = "REPLAYING"
        manifest["offline_only"] = False
        manifest["offline_pipeline_status"] = "ok"
        manifest["status"] = "replay_running"
        manifest["reserved_states_entered"] = True
        manifest["replay_started"] = True
        manifest["state_history"].append({"state": "QUEUED", "at": "2026-12-17T14:30:01.000Z", "detail": "simulated crash after enqueue", "job_id": "replay-stale-r"})
        manifest["state_history"].append({"state": "REPLAYING", "at": "2026-12-17T14:30:02.000Z", "detail": "simulated crash during replay", "job_id": "replay-stale-r"})
        manifest["replay"] = {
            **run_service.RunService._replay_defaults(),
            "status": "REPLAYING",
            "adapter": {"name": "stub-replay-adapter", "kind": "stub", "is_mock": True, "version": "stub-replay-adapter-1"},
            "job_id": "replay-stale-r",
            "attempt": 1,
            "queued_at": "2026-12-17T14:30:01.000Z",
            "started_at": "2026-12-17T14:30:02.000Z",
            "progress": {"stage": "starting", "job_id": "replay-stale-r"},
        }
        _write_json_lf(replaying_dir / "manifest.json", manifest)

        # New service instance = process restart; recovery runs at init. No adapter job is started.
        recovery_adapter = StubReplayAdapter()
        recovered_client, recovered_service = self._fresh_client(replay_adapter=recovery_adapter, use_adapter=True)
        self.assertEqual(recovery_adapter.calls, [], "recovery must not execute replay jobs")
        self.assertEqual(recovered_service._recover_interrupted_replay_jobs(), 0, "second recovery pass must be a no-op")

        queued_detail = recovered_client.get(f"/api/runs/{queued_run}").json()
        self.assertEqual(queued_detail["state"], "VERDICT")
        self.assertEqual(queued_detail["status"], "replay_interrupted")
        self.assertEqual(queued_detail["offline_pipeline_status"], "ok")
        self.assertEqual(queued_detail["replay"]["status"], "INTERRUPTED")
        self.assertEqual(queued_detail["replay"]["verdict"]["kind"], "interrupted")
        self.assertFalse(queued_detail["replay"]["verdict"]["is_replay_result"])
        self.assertFalse(queued_detail["is_replay_result"])
        self.assertIsNone(queued_detail["replay_result_path"])
        self.assertFalse(queued_detail["replay_started"])
        self.assertFalse(queued_detail["replay"]["execution_status"])
        self.assertEqual(queued_detail["replay"]["oracle_status"], "NOT_EVALUABLE")
        self.assertIsNone(queued_detail["replay"]["target_reproduced"])
        self.assertTrue(queued_detail["reserved_states_entered"])
        self.assertFalse(queued_detail["offline_only"])
        self.assertTrue(any(err.get("code") == "REPLAY_INTERRUPTED" for err in queued_detail["errors"]))
        self.assertEqual(queued_detail["state_history"][-1]["state"], "VERDICT")
        self.assertEqual(queued_detail["state_history"][-1]["recovered_from"], "QUEUED")
        self.assertFalse((self.runs_root / queued_run / REPLAY_RESULT_FILENAME).exists())

        replaying_detail = recovered_client.get(f"/api/runs/{replaying_run}").json()
        self.assertEqual(replaying_detail["state"], "VERDICT")
        self.assertEqual(replaying_detail["replay"]["status"], "INTERRUPTED")
        self.assertEqual(replaying_detail["replay"]["verdict"]["kind"], "interrupted")
        self.assertFalse(replaying_detail["is_replay_result"])
        self.assertTrue(replaying_detail["replay_started"])
        self.assertTrue(replaying_detail["reserved_states_entered"])
        self.assertEqual(replaying_detail["replay"]["execution_status"], "INFRA_ERROR")
        self.assertEqual(replaying_detail["replay"]["oracle_status"], "NOT_EVALUABLE")
        self.assertIsNone(replaying_detail["replay"]["target_reproduced"])
        self.assertEqual(replaying_detail["state_history"][-1]["recovered_from"], "REPLAYING")
        self.assertTrue(any(err.get("code") == "REPLAY_INTERRUPTED" for err in replaying_detail["errors"]))
        self.assertFalse((self.runs_root / replaying_run / REPLAY_RESULT_FILENAME).exists())

        for run_id in (queued_run, replaying_run):
            unavailable = recovered_client.get(f"/api/runs/{run_id}/replay-result")
            self.assertEqual(unavailable.status_code, 409, unavailable.text)
            self.assertEqual(_http_detail(unavailable)["code"], "REPLAY_RESULT_UNAVAILABLE")
            result_payload = recovered_client.get(f"/api/runs/{run_id}/result").json()
            self.assertFalse(result_payload["is_replay_result"])
            self.assertEqual(result_payload["replay_status"], "INTERRUPTED")
            self.assertEqual(result_payload["replay"]["verdict"]["kind"], "interrupted")
            self.assertIsNone(result_payload["replay"]["target_reproduced"])
            self.assertEqual(result_payload["replay"]["oracle_status"], "NOT_EVALUABLE")
            notes = " ".join(result_payload["notes"])
            self.assertIn("did not succeed", notes)
            self.assertNotIn("TARGET_VIOLATION", notes)
            again = recovered_client.post(f"/api/runs/{run_id}/replay")
            self.assertEqual(again.status_code, 409, again.text)
            self.assertEqual(_http_detail(again)["code"], "REPLAY_ALREADY_FINISHED")
            entry = next(item for item in recovered_client.get("/api/runs").json()["runs"] if item["run_id"] == run_id)
            self.assertEqual(entry["state"], "VERDICT")
            self.assertEqual(entry["replay_status"], "INTERRUPTED")
            self.assertFalse(entry["is_replay_result"])

        # VALIDATED/offline runs must not be touched by recovery.
        clean_run = "replay-recover-clean-001"
        # LT-WO-15C: the recovery app owns the runs_root writer lock here; create
        # the clean run through that same writer instead of the paused class app.
        self._new_run(clean_run, client=recovered_client)
        clean_client, _ = self._fresh_client(use_adapter=True)
        clean_detail = clean_client.get(f"/api/runs/{clean_run}").json()
        self.assertEqual(clean_detail["state"], "VALIDATED")
        self.assertEqual(clean_detail["replay"]["status"], "NOT_STARTED")
        self.assertFalse(clean_detail["reserved_states_entered"])

    def test_crash_during_replay_recovers_interrupted_and_discards_stale_worker(self) -> None:
        run_id = "replay-crash-active-001"
        self._new_run(run_id)
        block = threading.Event()
        self.adapter.configure(run_id, mode="completed", block_event=block)
        enqueue = self.client.post(f"/api/runs/{run_id}/replay")
        self.assertEqual(enqueue.status_code, 202, enqueue.text)
        self._wait_adapter_event(("start", run_id))
        self._wait_for(lambda: self.client.get(f"/api/runs/{run_id}").json()["state"] == "REPLAYING", description="active REPLAYING")

        # "Process restart": a fresh service recovers the REPLAYING job fail-closed.
        recovery_adapter = StubReplayAdapter()
        recovered_client, _recovered_service = self._fresh_client(replay_adapter=recovery_adapter, use_adapter=True)
        self.assertEqual(recovery_adapter.calls, [])
        interrupted = recovered_client.get(f"/api/runs/{run_id}").json()
        self.assertEqual(interrupted["state"], "VERDICT")
        self.assertEqual(interrupted["replay"]["status"], "INTERRUPTED")
        self.assertEqual(interrupted["replay"]["verdict"]["kind"], "interrupted")
        self.assertFalse(interrupted["is_replay_result"])
        self.assertFalse((self.runs_root / run_id / REPLAY_RESULT_FILENAME).exists())

        # Let the old worker finish: it must discard its stale result and never overwrite the interruption.
        block.set()
        self._wait_for(lambda: ("end", run_id) in list(self.adapter.events), timeout=15.0, description="stale worker end")
        time.sleep(0.2)
        after = recovered_client.get(f"/api/runs/{run_id}").json()
        self.assertEqual(after["state"], "VERDICT")
        self.assertEqual(after["status"], "replay_interrupted")
        self.assertEqual(after["replay"]["status"], "INTERRUPTED")
        self.assertEqual(after["replay"]["verdict"]["kind"], "interrupted")
        self.assertFalse(after["is_replay_result"])
        self.assertIsNone(after["replay_result_path"])
        self.assertEqual(after["replay"]["execution_status"], "INFRA_ERROR")
        self.assertIsNone(after["replay"]["target_reproduced"])
        self.assertEqual(after["replay"]["oracle_status"], "NOT_EVALUABLE")
        self.assertFalse((self.runs_root / run_id / REPLAY_RESULT_FILENAME).exists())
        self.assertEqual([item["state"] for item in after["state_history"]], FULL_STATES)
        self.assertEqual(after["state_history"][-1]["recovered_from"], "REPLAYING")
        self.assertEqual(recovery_adapter.calls, [])
        unavailable = recovered_client.get(f"/api/runs/{run_id}/replay-result")
        self.assertEqual(unavailable.status_code, 409)
        self.assertEqual(_http_detail(unavailable)["code"], "REPLAY_RESULT_UNAVAILABLE")
        result_payload = recovered_client.get(f"/api/runs/{run_id}/result").json()
        self.assertFalse(result_payload["is_replay_result"])
        self.assertEqual(result_payload["replay_status"], "INTERRUPTED")
        self.assertIsNone(result_payload["replay"]["target_reproduced"])

    # ---- tamper detection / is_replay_result derivation ------------------- #

    def test_tampered_replay_result_is_not_is_replay_result(self) -> None:
        run_id = "replay-tamper-001"
        self._new_run(run_id)
        self.adapter.configure(run_id, mode="completed")
        self.assertEqual(self.client.post(f"/api/runs/{run_id}/replay").status_code, 202)
        final = self._wait_verdict(run_id)
        self.assertTrue(final["is_replay_result"])
        result_path = self.runs_root / run_id / REPLAY_RESULT_FILENAME
        original = result_path.read_bytes()

        # Tamper the result: claim an Oracle verdict / target reproduced without evidence.
        tampered = json.loads(original.decode("utf-8"))
        tampered["oracle_status"] = "TARGET_VIOLATION"
        tampered["target_reproduced"] = True
        tampered["violation_details"] = [
            {"observed": "x", "expected": "y", "step": 1, "context": "tampered", "evidence_path": "candidate.jsonl"}
        ]
        _write_json_lf(result_path, tampered)
        tampered_detail = self.client.get(f"/api/runs/{run_id}").json()
        self.assertEqual(tampered_detail["state"], "VERDICT")
        self.assertEqual(tampered_detail["status"], "replay_invalid_result")
        self.assertEqual(tampered_detail["offline_pipeline_status"], "ok")
        self.assertFalse(tampered_detail["is_replay_result"])
        self.assertEqual(tampered_detail["replay"]["status"], "INVALID_RESULT")
        self.assertEqual(tampered_detail["replay"]["verdict"]["kind"], "invalid_result")
        self.assertEqual(tampered_detail["replay"]["result_valid"], False)
        self.assertIsNone(tampered_detail["replay_result_path"])
        self.assertTrue(tampered_detail["replay"]["result_errors"])
        tampered_response = self.client.get(f"/api/runs/{run_id}/replay-result")
        self.assertEqual(tampered_response.status_code, 409, tampered_response.text)
        self.assertEqual(_http_detail(tampered_response)["code"], "REPLAY_RESULT_INVALID")
        tampered_result = self.client.get(f"/api/runs/{run_id}/result").json()
        self.assertFalse(tampered_result["is_replay_result"])
        self.assertEqual(tampered_result["result_kind"], "offline-reduction-only")
        self.assertEqual(tampered_result["replay_status"], "INVALID_RESULT")
        tampered_entry = next(item for item in self.client.get("/api/runs").json()["runs"] if item["run_id"] == run_id)
        self.assertFalse(tampered_entry["is_replay_result"])
        self.assertEqual(tampered_entry["replay_status"], "INVALID_RESULT")

        # Restore: valid again. Delete: result unavailable and is_replay_result false.
        result_path.write_bytes(original)
        self.assertTrue(self.client.get(f"/api/runs/{run_id}").json()["is_replay_result"])
        self.assertEqual(self.client.get(f"/api/runs/{run_id}/replay-result").status_code, 200)
        result_path.unlink()
        missing_detail = self.client.get(f"/api/runs/{run_id}").json()
        self.assertFalse(missing_detail["is_replay_result"])
        self.assertEqual(missing_detail["replay"]["status"], "INVALID_RESULT")
        missing_response = self.client.get(f"/api/runs/{run_id}/replay-result")
        self.assertEqual(missing_response.status_code, 409)
        self.assertEqual(_http_detail(missing_response)["code"], "REPLAY_RESULT_UNAVAILABLE")
        # A stale/tampered replay-result file must not be served as is_replay_result even if it looks valid
        # after the missing-file case: rewrite original then tamper evidence file bytes.
        result_path.write_bytes(original)
        (self.runs_root / run_id / "candidate.jsonl").write_bytes(b"tampered candidate trace\n")
        evidence_detail = self.client.get(f"/api/runs/{run_id}").json()
        self.assertFalse(evidence_detail["is_replay_result"])
        self.assertEqual(evidence_detail["replay"]["verdict"]["kind"], "invalid_result")
        self.assertEqual(evidence_detail["replay"]["status"], "INVALID_RESULT")

    def test_tampered_execution_failure_result_flips_status_to_invalid(self) -> None:
        """Read-side tamper of a valid EXECUTION_FAILED result must flip status too (not stay replay_failed)."""

        run_id = "replay-tamper-exec-failure-001"
        self._new_run(run_id)
        self.adapter.configure(run_id, mode="invalid_trace")
        self.assertEqual(self.client.post(f"/api/runs/{run_id}/replay").status_code, 202)
        final = self._wait_verdict(run_id)
        self.assertEqual(final["status"], "replay_failed")
        self.assertTrue(final["is_replay_result"])
        self.assertEqual(final["replay"]["execution_status"], "INVALID_TRACE")
        result_path = self.runs_root / run_id / REPLAY_RESULT_FILENAME
        original = result_path.read_bytes()

        tampered = json.loads(original.decode("utf-8"))
        tampered["oracle_status"] = "TARGET_VIOLATION"
        tampered["target_reproduced"] = True
        tampered["violation_details"] = [
            {"observed": "x", "expected": "y", "step": 1, "context": "tampered execution-failure result", "evidence_path": "candidate.jsonl"}
        ]
        _write_json_lf(result_path, tampered)
        detail = self.client.get(f"/api/runs/{run_id}").json()
        self.assertEqual(detail["state"], "VERDICT")
        self.assertEqual(detail["status"], "replay_invalid_result")
        self.assertEqual(detail["offline_pipeline_status"], "ok")
        self.assertFalse(detail["is_replay_result"])
        self.assertEqual(detail["replay"]["status"], "INVALID_RESULT")
        self.assertEqual(detail["replay"]["verdict"]["kind"], "invalid_result")
        self.assertIsNone(detail["replay_result_path"])
        response = self.client.get(f"/api/runs/{run_id}/replay-result")
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(_http_detail(response)["code"], "REPLAY_RESULT_INVALID")
        result_payload = self.client.get(f"/api/runs/{run_id}/result").json()
        self.assertEqual(result_payload["status"], "replay_invalid_result")
        self.assertFalse(result_payload["is_replay_result"])
        self.assertEqual(result_payload["replay_status"], "INVALID_RESULT")
        entry = next(item for item in self.client.get("/api/runs").json()["runs"] if item["run_id"] == run_id)
        self.assertEqual(entry["status"], "replay_invalid_result")
        self.assertFalse(entry["is_replay_result"])
        self.assertEqual(entry["replay_status"], "INVALID_RESULT")

        # Restoring the genuine execution-failure result restores replay_failed (never ok).
        result_path.write_bytes(original)
        restored = self.client.get(f"/api/runs/{run_id}").json()
        self.assertEqual(restored["status"], "replay_failed")
        self.assertTrue(restored["is_replay_result"])
        self.assertEqual(restored["replay"]["verdict"]["kind"], "execution_failed")
        self.assertEqual(self.client.get(f"/api/runs/{run_id}/replay-result").status_code, 200)

    def test_unexpected_worker_error_is_fail_closed_at_queued_and_replaying(self) -> None:
        # 1) Worker raises before transitioning QUEUED -> REPLAYING: must not stay stuck in QUEUED.
        queued_run = "replay-worker-error-queued-001"
        self._new_run(queued_run)
        self.adapter.configure(queued_run, mode="completed")
        with mock.patch.object(RunService, "_run_replay_job", side_effect=RuntimeError("synthetic worker error before job start")):
            enqueue = self.client.post(f"/api/runs/{queued_run}/replay")
            self.assertEqual(enqueue.status_code, 202, enqueue.text)
            detail = self._wait_for(
                lambda: (self.client.get(f"/api/runs/{queued_run}").json() if self.client.get(f"/api/runs/{queued_run}").json().get("state") == "VERDICT" else None),
                timeout=10.0,
                description="fail-closed VERDICT for QUEUED worker error",
            )
        self.assertEqual(detail["state"], "VERDICT")
        self.assertEqual(detail["status"], "replay_adapter_error")
        self.assertEqual(detail["offline_pipeline_status"], "ok")
        self.assertEqual(detail["replay"]["status"], "ADAPTER_ERROR")
        self.assertEqual(detail["replay"]["verdict"]["kind"], "adapter_error")
        self.assertFalse(detail["replay"]["verdict"]["is_replay_result"])
        self.assertFalse(detail["is_replay_result"])
        self.assertIsNone(detail["replay_result_path"])
        self.assertFalse(detail["replay_started"])
        self.assertTrue(detail["reserved_states_entered"])
        self.assertFalse(detail["offline_only"])
        self.assertIsNone(detail["replay"]["execution_status"])
        self.assertEqual(detail["replay"]["oracle_status"], "NOT_EVALUABLE")
        self.assertIsNone(detail["replay"]["target_reproduced"])
        self.assertEqual([item["state"] for item in detail["state_history"]], OFFLINE_STATES + ["QUEUED", "VERDICT"])
        self.assertEqual(detail["state_history"][-1].get("failed_from"), "QUEUED")
        self.assertTrue(any(err.get("code") == "REPLAY_ADAPTER_ERROR" for err in detail["replay"]["errors"]))
        self.assertTrue(any(err.get("code") == "REPLAY_ADAPTER_ERROR" and err.get("failed_from") == "QUEUED" for err in detail["replay"]["errors"]))
        self.assertFalse((self.runs_root / queued_run / REPLAY_RESULT_FILENAME).exists())
        self.assertEqual(self.adapter.calls.count(queued_run), 0, "adapter must not run when the worker fails before start")
        response = self.client.get(f"/api/runs/{queued_run}/replay-result")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(_http_detail(response)["code"], "REPLAY_RESULT_UNAVAILABLE")
        again = self.client.post(f"/api/runs/{queued_run}/replay")
        self.assertEqual(again.status_code, 409)
        self.assertEqual(_http_detail(again)["code"], "REPLAY_ALREADY_FINISHED")
        manifest = json.loads((self.runs_root / queued_run / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["state"], "VERDICT")
        self.assertEqual(manifest["status"], "replay_adapter_error")
        self.assertFalse(manifest["replay_started"])
        self.assertEqual(manifest["replay"]["status"], "ADAPTER_ERROR")

        # 2) Worker raises while REPLAYING (e.g. finalization bug): ADAPTER_ERROR, stale result removed.
        replaying_run = "replay-worker-error-replaying-001"
        self._new_run(replaying_run)
        self.adapter.configure(replaying_run, mode="completed")
        with mock.patch.object(RunService, "_finalize_replay_success", side_effect=RuntimeError("synthetic worker error during finalize")):
            enqueue = self.client.post(f"/api/runs/{replaying_run}/replay")
            self.assertEqual(enqueue.status_code, 202, enqueue.text)
            detail = self._wait_for(
                lambda: (self.client.get(f"/api/runs/{replaying_run}").json() if self.client.get(f"/api/runs/{replaying_run}").json().get("state") == "VERDICT" else None),
                timeout=10.0,
                description="fail-closed VERDICT for REPLAYING worker error",
            )
        self.assertEqual(detail["state"], "VERDICT")
        self.assertEqual(detail["status"], "replay_adapter_error")
        self.assertEqual(detail["replay"]["status"], "ADAPTER_ERROR")
        self.assertEqual(detail["replay"]["verdict"]["kind"], "adapter_error")
        self.assertFalse(detail["is_replay_result"])
        self.assertIsNone(detail["replay_result_path"])
        self.assertTrue(detail["replay_started"])
        self.assertTrue(detail["reserved_states_entered"])
        self.assertIsNone(detail["replay"]["execution_status"])
        self.assertEqual(detail["replay"]["oracle_status"], "NOT_EVALUABLE")
        self.assertIsNone(detail["replay"]["target_reproduced"])
        self.assertEqual([item["state"] for item in detail["state_history"]], FULL_STATES)
        self.assertTrue(any(err.get("code") == "REPLAY_ADAPTER_ERROR" for err in detail["replay"]["errors"]))
        self.assertFalse((self.runs_root / replaying_run / REPLAY_RESULT_FILENAME).exists())
        self.assertEqual(self.adapter.calls.count(replaying_run), 1)
        self.assertEqual(self.client.get(f"/api/runs/{replaying_run}/replay-result").status_code, 409)
        result_payload = self.client.get(f"/api/runs/{replaying_run}/result").json()
        self.assertFalse(result_payload["is_replay_result"])
        self.assertEqual(result_payload["status"], "replay_adapter_error")
        self.assertEqual(result_payload["replay"]["verdict"]["kind"], "adapter_error")


if __name__ == "__main__":
    unittest.main()
