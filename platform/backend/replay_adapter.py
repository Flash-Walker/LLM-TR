"""Replay adapter boundary for the local LLM-TR backend (LT-WO-11A).

This module defines the *only* coupling point between the run/replay job
orchestrator and a replay implementation.  LT-WO-11A ships **no** real adapter:
the production server refuses replay requests with
``REPLAY_ADAPTER_NOT_CONFIGURED`` until LT-WO-11B injects a wrapper via
``RunService(replay_adapter=...)`` / ``create_app(replay_adapter=...)``.

Nothing here imports ``platform/device``, starts an emulator/AVD, runs the
Replayer, or calls a model.  A real LT-WO-11B adapter is expected to:

1. implement the :class:`ReplayAdapter` protocol (``name``, ``kind``,
   ``is_mock`` and ``replay(request) -> ReplayAdapterResult``);
2. build a contract-valid ``replay-result-1`` object (see
   ``contracts/replay-result-1.schema.json``) from the request inputs and its
   own real execution;
3. return evidence files (relative to the run directory) keyed in
   ``ReplayAdapterResult.evidence_files`` (or write them itself under the run
   directory) plus the result object;
4. report truthful execution/oracle conclusions.  LT-WO-11A has no
   independent Oracle and denies Oracle verdicts by default for **every**
   adapter (``allow_oracle_verdict=False``); only LT-WO-11B/12 may explicitly
   enable the capability with a non-mock adapter.  A mock/stub adapter is
   never allowed to emit ``oracle_status`` other than ``NOT_EVALUABLE`` or a
   non-null ``target_reproduced``.  The legacy single-boolean ``bug_reproduced``
   field is rejected outright.

The worker validates the result (schema + evidence containment + hashes +
invariants) before writing ``replay-result-1.json``.  Invalid results are
recorded as ``replay.status="INVALID_RESULT"`` and never exposed as a valid
``replay-result-1``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Protocol, runtime_checkable

REPLAY_RESULT_FILENAME = "replay-result-1.json"
REPLAY_RESULT_SCHEMA_VERSION = "replay-result-1"
STUB_ORACLE_POLICY = "independent-oracle-not-implemented"


@dataclass(frozen=True)
class ReplayRequest:
    """Everything an adapter may need to execute a replay for one run.

    Paths are absolute and read-only except the run directory, which the
    adapter may use for its own evidence files (or return them through
    :attr:`ReplayAdapterResult.evidence_files` instead).  ``manifest`` is a
    snapshot of the run manifest from the orchestrator; adapters must not
    mutate it.
    """

    run_id: str
    trace_id: str
    run_dir: Path
    manifest: Mapping[str, Any]
    graph_path: Path
    normalized_path: Optional[Path]
    source_map_path: Optional[Path]
    candidate_keep_path: Optional[Path]
    source_package: Optional[Path]
    extracted_package_dir: Optional[Path]
    device_profile_path: Optional[Path]
    device_profile_hash: Optional[str]
    package_id: Optional[str]
    package_sha256: Optional[str]
    source_trace_sha256: Optional[str]
    normalized_trace_sha256: Optional[str]
    request_sha256: Optional[str]
    candidate_event_ids: tuple[str, ...] = ()
    progress_callback: Optional[Callable[[Mapping[str, Any]], None]] = None


@dataclass
class ReplayAdapterResult:
    """What an adapter returns to the orchestrator.

    ``result`` is the (untrusted until validated) ``replay-result-1`` object.
    ``evidence_files`` are written by the worker into the run directory before
    validation (relative POSIX paths; reserved run artifacts are rejected).
    ``metadata`` may carry ``device_started`` (bool), ``real_model_called``
    (bool) and ``progress`` (dict); unknown keys are recorded for audit only.
    """

    result: Mapping[str, Any]
    evidence_files: Mapping[str, bytes | str] = field(default_factory=dict)
    metadata: Mapping[str, Any] = field(default_factory=dict)


@runtime_checkable
class ReplayAdapter(Protocol):
    """Protocol implemented by stub tests and by LT-WO-11B's real wrapper."""

    name: str
    kind: str
    is_mock: bool

    def replay(self, request: ReplayRequest) -> ReplayAdapterResult: ...


class ReplayAdapterConfigurationError(ValueError):
    """Raised when an injected adapter object does not satisfy the protocol."""


def adapter_metadata(adapter: ReplayAdapter) -> dict[str, Any]:
    """Return audit-safe metadata for an adapter instance."""

    return {
        "name": str(getattr(adapter, "name", "unknown")),
        "kind": str(getattr(adapter, "kind", "unknown")),
        "is_mock": bool(getattr(adapter, "is_mock", False)),
        "version": str(getattr(adapter, "version", "unknown")),
    }


def validate_adapter(adapter: Any) -> ReplayAdapter:
    """Fail fast when a caller injects an adapter that does not implement the protocol."""

    required_attributes = ("name", "kind", "is_mock")
    missing = [name for name in required_attributes if not hasattr(adapter, name)]
    if missing or not callable(getattr(adapter, "replay", None)):
        raise ReplayAdapterConfigurationError(
            "replay_adapter must implement the ReplayAdapter protocol "
            "(name, kind, is_mock attributes and a callable replay(request)); "
            f"missing: {missing or ['replay']}"
        )
    if not isinstance(getattr(adapter, "is_mock"), bool):
        raise ReplayAdapterConfigurationError("replay_adapter.is_mock must be a bool")
    return adapter
