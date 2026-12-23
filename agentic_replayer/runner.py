from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .agent_locator import AgentLocator
from .errors import ReplayError, RequestValidationError, TraceValidationError
from .executor import OfflineExecutor
from .ledger import EvidenceLedger, file_sha256
from .observer import SyntheticUI
from .oracle import OfflineOracle, validated_target_reproduced
from .trace_compiler import compile_trace_bytes, sha256_bytes
from .trace_schema import ReplayRequest


@dataclass(frozen=True)
class RunOutcome:
    result: dict[str, Any]
    run_dir: Path


class OfflineRunner:
    def __init__(self, runs_root: str | Path):
        self.runs_root = Path(runs_root)

    def run(
        self,
        request: ReplayRequest,
        *,
        candidate_path: str | Path,
        fixture_path: str | Path,
        agent_locator: AgentLocator | None = None,
    ) -> RunOutcome:
        self._check_offline_policies(request)
        candidate_path = Path(candidate_path)
        fixture_path = Path(fixture_path)
        candidate_bytes = candidate_path.read_bytes()
        actual_digest = sha256_bytes(candidate_bytes)
        if actual_digest != request.candidate_trace_sha256:
            raise RequestValidationError(
                "candidate trace sha256 does not match ReplayRequest",
                code="CANDIDATE_HASH_MISMATCH",
            )
        fixture_bytes = fixture_path.read_bytes()
        fixture = json.loads(fixture_bytes.decode("utf-8"))
        ui = SyntheticUI(fixture)
        manifest = {
            "schema_version": "ar-manifest-1",
            "run_id": request.run_id,
            "candidate_trace_sha256": actual_digest,
            "fixture_sha256": sha256_bytes(fixture_bytes),
            "app": request.app,
            "replayer_version": request.replayer_version,
            "reset_policy": request.reset_policy,
            "agent_policy": request.agent_policy,
            "requested_oracle_policy": request.oracle_policy,
            "oracle_version": OfflineOracle.version,
            "device_profile": request.device_profile,
            "agent_model": None,
            "agent_prompt_version": None,
            "offline_guards": {"device": False, "network": False, "model": False},
        }
        ledger = EvidenceLedger(self.runs_root, request, candidate_bytes, manifest)
        oracle = OfflineOracle()
        try:
            events = compile_trace_bytes(candidate_bytes)
        except TraceValidationError as exc:
            oracle_result = oracle.evaluate(run_id=request.run_id, events=[])
            result = self._result(
                request,
                execution_status="INVALID_TRACE",
                oracle_result=oracle_result,
                events=[],
                unresolved_events=[],
                precondition_missing_events=[],
                agent_interventions=[],
                skipped_events=[],
                errors=[{"code": exc.code, "message": str(exc)}],
                input_action_count=0,
                actual_action_count=0,
                unauthorized_extra_actions=0,
            )
            ledger.finalize(result, oracle_result)
            return RunOutcome(result, ledger.run_dir)

        ledger.write_reset(ui.observe(), request.reset_policy)
        outcome = OfflineExecutor(ui, ledger, request.agent_policy, agent_locator).execute(events)
        oracle_result = oracle.evaluate(run_id=request.run_id, events=outcome.events)
        result = self._result(
            request,
            execution_status=outcome.execution_status,
            oracle_result=oracle_result,
            events=outcome.events,
            unresolved_events=outcome.unresolved_events,
            precondition_missing_events=outcome.precondition_missing_events,
            agent_interventions=outcome.agent_interventions,
            skipped_events=outcome.skipped_events,
            errors=outcome.errors,
            input_action_count=outcome.input_action_count,
            actual_action_count=outcome.actual_action_count,
            unauthorized_extra_actions=outcome.unauthorized_extra_actions,
        )
        ledger.finalize(result, oracle_result)
        return RunOutcome(result, ledger.run_dir)

    @staticmethod
    def _check_offline_policies(request: ReplayRequest) -> None:
        expected = {
            "reset_policy": "synthetic-only",
            "oracle_policy": "offline-noop-v1",
            "device_profile": "synthetic-offline",
        }
        for name, value in expected.items():
            if getattr(request, name) != value:
                raise RequestValidationError(
                    f"P0 offline runner requires {name}={value!r}",
                    code="OFFLINE_POLICY_VIOLATION",
                )

    @staticmethod
    def _result(
        request: ReplayRequest,
        *,
        execution_status: str,
        oracle_result: dict[str, Any],
        events: list[dict[str, Any]],
        unresolved_events: list[dict[str, Any]],
        precondition_missing_events: list[dict[str, Any]],
        agent_interventions: list[dict[str, Any]],
        skipped_events: list[dict[str, Any]],
        errors: list[dict[str, Any]],
        input_action_count: int,
        actual_action_count: int,
        unauthorized_extra_actions: int,
    ) -> dict[str, Any]:
        target = validated_target_reproduced(execution_status, oracle_result)
        return {
            "schema_version": "ar-result-1",
            "run_id": request.run_id,
            "execution_status": execution_status,
            "oracle_status": oracle_result["oracle_status"],
            "target_reproduced": target,
            "extra_violations": oracle_result["extra_violations"],
            "violation_details": oracle_result["violation_details"],
            "unresolved_events": unresolved_events,
            "precondition_missing_events": precondition_missing_events,
            "agent_interventions": agent_interventions,
            "skipped_events": skipped_events,
            "errors": errors,
            "input_event_count": len(events),
            "input_action_count": input_action_count,
            "actual_action_count": actual_action_count,
            "unauthorized_extra_actions": unauthorized_extra_actions,
            "oracle_version": oracle_result["oracle_version"],
        }


def load_request(path: str | Path) -> ReplayRequest:
    request_path = Path(path)
    try:
        raw = json.loads(request_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RequestValidationError(f"cannot read ReplayRequest: {exc}") from exc
    return ReplayRequest.from_dict(raw)


def run_from_paths(
    request_path: str | Path,
    fixture_path: str | Path,
    runs_root: str | Path,
) -> RunOutcome:
    request_path = Path(request_path).resolve()
    request = load_request(request_path)
    candidate = Path(request.candidate_trace_path)
    if not candidate.is_absolute():
        candidate = request_path.parent / candidate
    return OfflineRunner(runs_root).run(
        request,
        candidate_path=candidate,
        fixture_path=fixture_path,
    )
