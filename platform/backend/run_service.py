"""Run service for the local LLM-TR FastAPI backend (LT-WO-08 / 08B / 11A).

Responsibilities (pure standard library + existing backend modules, no FastAPI
import here so it also works under the bundled Python 3.12 runtime):

* persist runs under ``runs/<run_id>/`` (request, manifest, graph, reducer and
  validation artifacts);
* execute the offline pipeline serially: graph builder (skipped for the
  raw-trace no-graph ablation) -> explicitly selected reducer (real-model /
  real-model-raw / K2R, LT-WO-16A/21/30/31; no default method) -> deterministic
  validation;
* advance the state machine strictly through
  ``UPLOADED -> NORMALIZED -> REDUCED -> VALIDATED`` and, only for replay
  jobs accepted after VALIDATED, ``VALIDATED -> QUEUED -> REPLAYING -> VERDICT``;
* run at most one replay job at a time in a single-process daemon worker,
  delegating to a pluggable ReplayAdapter boundary (LT-WO-11A ships no real
  adapter; the default server refuses replay with
  ``REPLAY_ADAPTER_NOT_CONFIGURED``);
* validate replay outcomes against ``replay-result-1`` (schema + evidence /
  hash / invariant business rules) before exposing them;
* recover interrupted QUEUED/REPLAYING jobs fail-closed on startup;
* serve run listings/details/results/replay results and resolve artifact paths
  safely inside the run directory.

Default runs have no reducer configured and fail closed with
``REDUCTION_METHOD_REQUIRED``; callers must explicitly select real-model,
real-model-raw or K2R.  The legacy offline mock implementation is test-only
and historical mock manifests remain read-only displayable.  LT-WO-16A adds an
explicit programmatic real-reducer opt-in; its call artifacts are retained
fail-closed when parsing or validation fails.
"""

from __future__ import annotations

import json
import os
import queue
import re
import secrets
import shutil
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, BinaryIO, Callable, Mapping, Optional, Sequence

try:  # script/import-path usage (platform/backend on sys.path)
    import graph_builder
    import package_store
    import reducer
    import replay_validation
    from package_store import PackageError, PackageLimits, PackageStore
    from replay_adapter import (
        REPLAY_RESULT_FILENAME,
        ReplayAdapter,
        ReplayAdapterResult,
        ReplayRequest,
        adapter_metadata,
        validate_adapter,
    )
    from runs_root_lock import RunsRootLock, RunsRootLockError, read_only_lock_info
except ImportError:  # pragma: no cover - package-style fallback
    from . import graph_builder, package_store, reducer, replay_validation
    from .package_store import PackageError, PackageLimits, PackageStore
    from .replay_adapter import (
        REPLAY_RESULT_FILENAME,
        ReplayAdapter,
        ReplayAdapterResult,
        ReplayRequest,
        adapter_metadata,
        validate_adapter,
    )
    from .runs_root_lock import RunsRootLock, RunsRootLockError, read_only_lock_info

ROOT = graph_builder.ROOT
SERVICE_NAME = "llm-tr-backend"
SERVICE_VERSION = "0.4.0"
API_SCHEMA = "llm-tr-api-1"
RUN_MANIFEST_SCHEMA = "llm-tr-run-manifest-1"
RUN_REQUEST_SCHEMA = "llm-tr-run-request-1"
RUN_DETAIL_SCHEMA = "llm-tr-run-detail-1"
RUN_SUMMARY_SCHEMA = "llm-tr-run-summary-1"
RUN_LIST_SCHEMA = "llm-tr-run-list-1"
OFFLINE_RESULT_SCHEMA = "llm-tr-offline-run-result-1"

RUN_STATES = ("UPLOADED", "NORMALIZED", "REDUCED", "VALIDATED", "QUEUED", "REPLAYING", "VERDICT")
OFFLINE_PROGRESS_STATES = ("UPLOADED", "NORMALIZED", "REDUCED", "VALIDATED")
REPLAY_STATES = ("QUEUED", "REPLAYING", "VERDICT")
# ``RESERVED_STATES`` is kept as the backward-compatible name used by older
# manifests/clients; since LT-WO-11A these states are entered only by replay jobs.
RESERVED_STATES = REPLAY_STATES
STATE_TRANSITIONS: dict[Optional[str], tuple[str, ...]] = {
    None: ("UPLOADED",),
    "UPLOADED": ("NORMALIZED",),
    "NORMALIZED": ("REDUCED",),
    "REDUCED": ("VALIDATED",),
    "VALIDATED": ("QUEUED",),
    "QUEUED": ("REPLAYING",),
    "REPLAYING": ("VERDICT",),
    "VERDICT": (),
}
REPLAY_TERMINAL_STATUSES = ("COMPLETED", "EXECUTION_FAILED", "INVALID_RESULT", "ADAPTER_ERROR", "INTERRUPTED")
REPLAY_ACTIVE_STATUSES = ("QUEUED", "REPLAYING")
# Evidence returned by an adapter may never overwrite these run artifacts.
REPLAY_PROTECTED_EVIDENCE_PATHS = frozenset(
    {
        "manifest.json",
        "request.json",
        "graph.json",
        "graph_build_report.json",
        "reducer_prompt.txt",
        "reducer_raw_response.txt",
        "candidate_keep.json",
        "validation.json",
        REPLAY_RESULT_FILENAME,
    }
)
RUN_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
# LT-WO-11C staging cleanup: must match local_replay_adapter._copy_child_evidence
# (".replay_staging_<backend_run_id>_<12 lowercase hex>.tmp" as a sibling of the
# backend run dir, i.e. directly under runs_root).  Keep both in sync.
REPLAY_STAGING_SCHEMA = "llm-tr-replay-staging-cleanup-1"
REPLAY_STAGING_PREFIX = ".replay_staging_"
REPLAY_STAGING_SUFFIX = ".tmp"
REPLAY_STAGING_RE = re.compile(r"^\.replay_staging_(?P<run_id>[A-Za-z0-9][A-Za-z0-9._-]{0,127})_(?P<token>[0-9a-f]{12})\.tmp$")
REPLAY_CHILD_REQUEST_EVIDENCE_PATH = "replay/request.json"
REPLAY_ROOT_REQUEST_POLICY = (
    "backend root request.json is recorded at run creation (manifest.request.sha256) and re-recorded at replay "
    "enqueue (manifest.replay.root_request_sha256) and validated against the actual file; device child request is a "
    "separate binding (adapter-backed evidence.request must be replay/request.json, hash-bound by hashes.request_sha256)"
)
REQUIRED_RUN_FILES = (
    "request.json",
    "manifest.json",
    "graph.json",
    "graph_build_report.json",
    "reducer_prompt.txt",
    "reducer_raw_response.txt",
    "candidate_keep.json",
    "validation.json",
)
ARTIFACT_MEDIA_TYPES = {
    ".json": "application/json; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".log": "text/plain; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".jsonl": "application/x-ndjson; charset=utf-8",
    ".xml": "application/xml; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}
WINDOWS_RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
DEFAULT_RUNS_ROOT = ROOT / "runs"
DEFAULT_UPLOADS_ROOT = ROOT / "uploads"
DEFAULT_WEB_DIST = ROOT / "web" / "dist"
PACKAGE_ID_PATTERN = package_store.PACKAGE_ID_PATTERN
_URL_UNRESERVED = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._~-")


def _quote_segment(value: str) -> str:
    """Percent-encode one URL path segment without importing urllib (keeps the backend import guard clean)."""

    parts: list[str] = []
    for character in value:
        if character in _URL_UNRESERVED:
            parts.append(character)
        else:
            parts.extend(f"%{byte:02X}" for byte in character.encode("utf-8"))
    return "".join(parts)


class RunServiceError(RuntimeError):
    """Structured error mapped to an HTTP response by api.py."""

    def __init__(
        self,
        message: str,
        *,
        code: str,
        status_code: int = 400,
        details: Any = None,
        run_id: Optional[str] = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code
        self.details = details
        self.run_id = run_id


class RunsRootLockedError(RunServiceError):
    """LT-WO-15C: another live writable backend already owns this runs_root."""

    def __init__(self, message: str, *, details: Any = None) -> None:
        super().__init__(message, code="RUNS_ROOT_LOCKED", status_code=503, details=details)


@dataclass(frozen=True)
class CreateRunInput:
    run_id: Optional[str] = None
    trace_id: Optional[str] = None
    anchors: Optional[Sequence[str]] = None
    note: Optional[str] = None
    package_id: Optional[str] = None
    reduction_adapter: Optional[str] = None
    ablation: Optional[str] = None


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def sha256_file(path: Path) -> str:
    return graph_builder.sha256_file(path)


def _display_path(path: Path) -> str:
    try:
        return path.resolve().relative_to(ROOT.resolve()).as_posix()
    except ValueError:
        return str(path.resolve())


def _replace_with_retry(source: Path, target: Path, *, attempts: int = 40, delay: float = 0.01) -> None:
    """Replace target atomically, retrying transient Windows sharing violations.

    The API serves GETs while the replay worker rewrites manifest/evidence files;
    on Windows a reader holding the destination open can briefly make os.replace
    fail with PermissionError.  Retrying keeps the write atomic and the worker
    reliable without weakening read consistency.
    """

    last_error: Optional[OSError] = None
    for _ in range(attempts):
        try:
            source.replace(target)
            return
        except OSError as exc:  # PermissionError / sharing violation on Windows
            last_error = exc
            time.sleep(delay)
    if last_error is not None:
        raise last_error


def _write_json_lf(path: Path, value: Any) -> str:
    """Atomic UTF-8/LF JSON write that works on Python 3.9 (no write_text newline=)."""

    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(text)
    _replace_with_retry(temporary, path)
    return graph_builder.sha256_bytes(text.encode("utf-8"))


def _read_json(path: Path) -> Any:
    last_error: Optional[OSError] = None
    for _ in range(20):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except OSError as exc:  # transient sharing/missing during an atomic replace
            last_error = exc
            time.sleep(0.01)
        except json.JSONDecodeError:
            raise
    if last_error is not None:
        raise last_error
    raise OSError(f"cannot read {path}")


def _media_type_for(path: Path) -> str:
    return ARTIFACT_MEDIA_TYPES.get(path.suffix.lower(), "application/octet-stream")


def reduction_view_from_manifest(manifest: Mapping[str, Any]) -> dict[str, Any]:
    """LT-22: describe the reducer mode for a run without leaking provider details.

    Works for both per-run selection manifests (manifest["reduction"]) and
    legacy LT-21 manifests which only recorded candidate.adapter / mock flags.
    """

    recorded = manifest.get("reduction") if isinstance(manifest.get("reduction"), Mapping) else None
    candidate = manifest.get("candidate") if isinstance(manifest.get("candidate"), Mapping) else {}
    adapter = candidate.get("adapter") if isinstance(candidate.get("adapter"), Mapping) else {}
    if recorded:
        effective = str(recorded.get("effective") or ("real-model" if not manifest.get("mock", True) else "mock"))
        requested = str(recorded.get("requested") or effective)
        selection = str(recorded.get("selection") or "explicit")
        model = recorded.get("model") or candidate.get("model") or adapter.get("model")
    else:
        real = (
            manifest.get("mock") is False
            or adapter.get("mock") is False
            or str(adapter.get("kind") or "") in ("real-model", "k2r")
            or bool(manifest.get("real_model_called"))
        )
        effective = "k2r" if str(adapter.get("kind") or "") == "k2r" else ("real-model" if real else "mock")
        requested = effective
        selection = "legacy"
        model = candidate.get("model") or adapter.get("model")
    is_mock = effective == "mock"
    is_k2r = effective == "k2r" or str(adapter.get("kind") or "") == "k2r"
    is_raw = (
        effective == "real-model-raw"
        or (isinstance(recorded, Mapping) and recorded.get("ablation") == "raw_trace_no_graph")
        or manifest.get("graph_generated") is False
    )
    if not is_mock and not model:
        model = adapter.get("model")
    if is_mock:
        model = None
    if is_k2r:
        label = "k2r · %s (no LLM)" % (model or "Kea2Reducer")
    elif is_raw:
        label = "消融：无图直喂 (raw-trace, %s)" % (model or "real-model")
    else:
        label = "mock" if is_mock else ("real-model · %s" % model if model else "real-model")
    base = {
        "requested": requested,
        "effective": effective,
        "selection": selection,
        "mock": is_mock,
        "model": model,
        "label": label,
    }
    # Preserve the legacy six-key shape for mock / graph real-model runs.
    if is_mock or (effective == "real-model" and not is_k2r and not is_raw):
        return base
    recorded_map = recorded if isinstance(recorded, Mapping) else {}
    if is_k2r:
        base.update(
            {
                "kind": "k2r",
                "method": "k2r",
                "mode": "k2r",
                "ablation": None,
                "graph_generated": True,
                "llm_called": False,
                "version": recorded_map.get("version") or (adapter.get("version") if isinstance(adapter, Mapping) else None),
                "source_script": recorded_map.get("source_script") or (adapter.get("source_script") if isinstance(adapter, Mapping) else None),
                "source_script_sha256": recorded_map.get("source_script_sha256") or (adapter.get("source_script_sha256") if isinstance(adapter, Mapping) else None),
            }
        )
    elif is_raw:
        base.update(
            {
                "kind": "real-model",
                "method": "real-model-raw",
                "mode": "raw-trace",
                "ablation": "raw_trace_no_graph",
                "graph_generated": False,
                "llm_called": True,
                "raw_trace_sha256": manifest.get("raw_trace_sha256") or (recorded_map.get("raw_trace_sha256") if isinstance(recorded_map, Mapping) else None),
            }
        )
    return base


class RunService:
    """Persistent, serial local run/replay service (no FastAPI dependency)."""

    def __init__(
        self,
        *,
        runs_root: Optional[str | Path] = None,
        repo_root: Optional[str | Path] = None,
        normalized_path: Optional[str | Path] = None,
        source_map_path: Optional[str | Path] = None,
        canonical_path: Optional[str | Path] = None,
        contract_path: Optional[str | Path] = None,
        web_dist: Optional[str | Path] = None,
        uploads_root: Optional[str | Path] = None,
        package_limits: Optional[PackageLimits] = None,
        package_store_override: Optional[PackageStore] = None,
        clock: Optional[Callable[[], str]] = None,
        reduction_adapter: Optional[Any] = None,
        replay_adapter: Optional[ReplayAdapter] = None,
        allow_oracle_verdict: bool = False,
        auto_recover_replay: bool = True,
        read_only: bool = False,
        allow_real_reduction: bool = False,
        allow_k2r_reduction: bool = False,
        k2r_adapter: Optional[Any] = None,
    ) -> None:
        self.repo_root = Path(repo_root).resolve() if repo_root is not None else ROOT.resolve()
        self.runs_root = Path(runs_root).resolve() if runs_root is not None else self.repo_root / "runs"
        self.uploads_root = Path(uploads_root).resolve() if uploads_root is not None else self.repo_root / "uploads"
        self.read_only = bool(read_only)
        # LT-WO-15C: read-only observers never wire replay/adapter capabilities.
        if self.read_only and (replay_adapter is not None or allow_oracle_verdict):
            raise RunServiceError(
                "--read-only observer mode is mutually exclusive with replay adapters and allow_real_device/allow_oracle_verdict",
                code="READ_ONLY_OPTIONS_CONFLICT",
                status_code=400,
                details={"read_only": True, "replay_adapter": replay_adapter is not None, "allow_oracle_verdict": bool(allow_oracle_verdict)},
            )
        self.auto_recover_replay = bool(auto_recover_replay) and not self.read_only
        # LT-WO-16A / LT-31: reducer adapters are never configured by default.
        self.allow_real_reduction = bool(allow_real_reduction) and not self.read_only
        self.allow_k2r_reduction = bool(allow_k2r_reduction) and not self.read_only
        self.normalized_path = Path(normalized_path) if normalized_path is not None else graph_builder.DEFAULT_NORMALIZED
        self.source_map_path = Path(source_map_path) if source_map_path is not None else graph_builder.DEFAULT_SOURCE_MAP
        self.canonical_path = Path(canonical_path) if canonical_path is not None else graph_builder.DEFAULT_CANONICAL
        self.contract_path = Path(contract_path) if contract_path is not None else graph_builder.DEFAULT_CONTRACT
        self.web_dist = Path(web_dist).resolve() if web_dist is not None else self.repo_root / "web" / "dist"
        self.device_profile_contract_path = self.repo_root / "contracts" / "device-profile-1.schema.json"
        self.packages = package_store_override or PackageStore(
            uploads_root=self.uploads_root,
            graph_contract_path=self.contract_path,
            device_profile_contract_path=self.device_profile_contract_path,
            limits=package_limits,
        )
        self._clock = clock or utc_now
        self._lock = threading.Lock()
        self._canonical_cache: Optional[dict[str, Any]] = None
        # Reduction adapter injection point.  Default None -> no reducer configured
        # (fail-closed).  A real-model adapter (LT-WO-16A) is only accepted when
        # constructed with allow_real_reduction=True; mock is test-only and never
        # selectable through the platform API/UI.
        self._reduction_adapter = reduction_adapter
        # LT-30: an optional separate K2R adapter lets a hybrid backend expose
        # real-model / real-model-raw / k2r side by side; never active in read-only mode.
        self._k2r_adapter = None if self.read_only else k2r_adapter
        # Replay adapter boundary (LT-WO-11A): default None -> replay requests are
        # refused with REPLAY_ADAPTER_NOT_CONFIGURED; tests / LT-WO-11B inject one.
        self.replay_adapter: Optional[ReplayAdapter] = (
            None if self.read_only else (validate_adapter(replay_adapter) if replay_adapter is not None else None)
        )
        # Independent Oracle is not implemented in LT-WO-11A.  Oracle verdicts
        # (TARGET_VIOLATION / NOT_REPRODUCED / PRECONDITION_MISSING) are denied by
        # default for every adapter, including non-mock ones.  LT-WO-11B/12 must
        # explicitly opt in (allow_oracle_verdict=True) once the independent Oracle
        # exists; a mock/stub adapter is never allowed to claim an Oracle verdict.
        self.allow_oracle_verdict = bool(allow_oracle_verdict) and not self.read_only
        self._replay_queue: "queue.Queue[Optional[str]]" = queue.Queue()
        self._replay_worker_thread: Optional[threading.Thread] = None
        self._replay_worker_lock = threading.Lock()
        self._replay_active_run_id: Optional[str] = None
        self._replay_active_job_id: Optional[str] = None
        self.recovered_interrupted_count: int = 0
        self._runs_root_lock: Optional[RunsRootLock] = None
        # LT-WO-15C: any potentially-writable backend instance must own the
        # process-level exclusive lock for its runs_root BEFORE staging cleanup,
        # replay recovery, worker start or serving.  A second writer fails here
        # with RUNS_ROOT_LOCKED without touching runs/staging/run files.  A
        # read-only observer never acquires the lock and never runs cleanup,
        # recovery or a replay worker.
        if not self.read_only:
            try:
                lock = RunsRootLock(self.runs_root, service=SERVICE_NAME, version=SERVICE_VERSION)
                lock.acquire()
            except RunsRootLockError as exc:
                if exc.code == "RUNS_ROOT_LOCKED":
                    raise RunsRootLockedError(str(exc), details=exc.details) from exc
                raise RunServiceError(str(exc), code=exc.code, status_code=503, details=exc.details) from exc
            self._runs_root_lock = lock
        # LT-WO-11C: startup cleanup of orphaned replay evidence staging dirs
        # (runs_root/.replay_staging_<run_id>_<12hex>.tmp).  Runs before replay
        # recovery and regardless of auto_recover_replay; the recorded result is
        # exposed via /api/health (describe()["replay_staging_cleanup"]).
        # LT-WO-15C: neither cleanup nor recovery runs in --read-only mode.
        if self.read_only:
            self.staging_cleanup_result: dict[str, Any] = self._skipped_staging_cleanup_result()
        else:
            self.staging_cleanup_result = self._cleanup_orphan_replay_staging()
            if self.auto_recover_replay:
                self.recovered_interrupted_count = self._recover_interrupted_replay_jobs()

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #

    def _now(self) -> str:
        return self._clock()

    # ------------------------------------------------------------------ #
    # LT-WO-15C: shared runs_root lock + read-only observer helpers
    # ------------------------------------------------------------------ #

    def _skipped_staging_cleanup_result(self) -> dict[str, Any]:
        """Read-only observer: record that startup staging cleanup was skipped (no scan, no delete)."""

        return {
            "schema": REPLAY_STAGING_SCHEMA,
            "runs_root": _display_path(self.runs_root),
            "pattern": ".replay_staging_<run_id>_<12 lowercase hex>.tmp",
            "skipped": True,
            "skipped_reason": "read_only",
            "scanned_matching": 0,
            "cleaned": [],
            "refused": [],
            "errors": [],
            "cleaned_count": 0,
            "refused_count": 0,
            "error_count": 0,
            "at": self._now(),
        }

    def _reject_write(self, operation: str) -> None:
        """Fail-closed guard for direct write calls on a read-only observer."""

        if self.read_only:
            raise RunServiceError(
                f"read-only observer: {operation} is not allowed (only GET/HEAD are served; auto_recover_replay=false and no replay worker exists)",
                code="READ_ONLY",
                status_code=403,
                details={
                    "read_only": True,
                    "operation": operation,
                    "auto_recover_replay": False,
                    "runs_root": str(self.runs_root),
                },
            )

    def runs_root_lock_info(self) -> dict[str, Any]:
        """Truthful lock state for health/describe output."""

        if self.read_only:
            info = read_only_lock_info(self.runs_root)
            info["runs_root"] = str(self.runs_root)
            return info
        if self._runs_root_lock is not None:
            return self._runs_root_lock.info()
        fallback = RunsRootLock(self.runs_root, service=SERVICE_NAME, version=SERVICE_VERSION)
        info = fallback.info()
        info["held"] = False
        info["released"] = True
        info["note"] = "writer lock is not held by this instance (released for handoff/shutdown)"
        return info

    def acquire_runs_root_lock(self) -> bool:
        """Acquire (or re-acquire) the exclusive writer lock for this runs_root.

        Normal construction acquires automatically.  This helper exists for
        explicit handoff/restart scenarios (e.g. tests restoring the original
        service after a simulated restart) and never runs cleanup/recovery.
        """

        if self.read_only:
            raise RunServiceError(
                "read-only observer never acquires the runs_root writer lock",
                code="READ_ONLY",
                status_code=403,
                details={"read_only": True, "runs_root": str(self.runs_root)},
            )
        if self._runs_root_lock is not None:
            return False
        try:
            lock = RunsRootLock(self.runs_root, service=SERVICE_NAME, version=SERVICE_VERSION)
            lock.acquire()
        except RunsRootLockError as exc:
            if exc.code == "RUNS_ROOT_LOCKED":
                raise RunsRootLockedError(str(exc), details=exc.details) from exc
            raise RunServiceError(str(exc), code=exc.code, status_code=503, details=exc.details) from exc
        self._runs_root_lock = lock
        return True

    def release_runs_root_lock(self) -> bool:
        """Release this instance's writer lock without stopping a possibly-active worker.

        Production code releases through ``close()`` or process exit.  Tests that
        simulate a process crash while a stale worker thread is still alive use
        this explicit handoff; a real crash relies on the OS releasing the lock.
        """

        lock = self._runs_root_lock
        self._runs_root_lock = None
        if lock is None:
            return False
        lock.release()
        return True

    def close(self, timeout: float = 5.0) -> None:
        """Graceful shutdown: stop the replay worker (if any) and release the writer lock."""

        if self.read_only:
            return
        try:
            self.shutdown_replay_worker(timeout=timeout)
        finally:
            self.release_runs_root_lock()

    # ------------------------------------------------------------------ #
    # Startup cleanup: orphaned replay evidence staging dirs (LT-WO-11C)
    # ------------------------------------------------------------------ #

    @staticmethod
    def is_replay_staging_name(name: str) -> bool:
        """True only for this service's exact staging directory naming rule."""

        return isinstance(name, str) and bool(REPLAY_STAGING_RE.fullmatch(name))

    def _cleanup_orphan_replay_staging(self) -> dict[str, Any]:
        """Remove orphaned ``.replay_staging_<run_id>_<12hex>.tmp`` dirs at startup.

        Safety rules (fail-closed):
        * only direct children of the resolved runs root whose *exact* name matches
          ``REPLAY_STAGING_RE`` are considered; foreign names are untouched;
        * symlinks are refused and never followed/deleted;
        * the entry must resolve inside runs_root and be a real directory;
        * any symlink anywhere inside the staging tree refuses the whole cleanup
          (no recursive following);
        * deletion happens only after re-checking the path and symlink state.
        The returned result is recorded in memory (``staging_cleanup_result``) and
        reported by ``describe()`` / ``GET /api/health``.
        """

        if self.read_only:
            return self._skipped_staging_cleanup_result()
        result: dict[str, Any] = {
            "schema": REPLAY_STAGING_SCHEMA,
            "runs_root": _display_path(self.runs_root),
            "pattern": ".replay_staging_<run_id>_<12 lowercase hex>.tmp",
            "scanned_matching": 0,
            "cleaned": [],
            "refused": [],
            "errors": [],
            "cleaned_count": 0,
            "refused_count": 0,
            "error_count": 0,
            "at": self._now(),
        }
        try:
            runs_root = self.runs_root.resolve()
            if not runs_root.is_dir():
                return result
            entries = sorted(self.runs_root.iterdir(), key=lambda path: path.name)
        except OSError as exc:
            result["errors"].append({"name": None, "message": f"cannot scan runs_root: {exc}"})
            result["error_count"] = 1
            return result
        for entry in entries:
            name = entry.name
            if not self.is_replay_staging_name(name):
                continue
            result["scanned_matching"] += 1
            if entry.is_symlink():
                result["refused"].append({"name": name, "reason": "symlink"})
                continue
            try:
                resolved = entry.resolve()
            except OSError as exc:
                result["errors"].append({"name": name, "message": f"cannot resolve path: {exc}"})
                continue
            if resolved.parent != runs_root:
                result["refused"].append({"name": name, "reason": "outside_runs_root"})
                continue
            if not entry.is_dir():
                result["refused"].append({"name": name, "reason": "not_directory"})
                continue
            contains_symlink = False
            try:
                for dirpath, dirnames, filenames in os.walk(entry, topdown=True, followlinks=False):
                    for candidate_name in list(dirnames) + list(filenames):
                        candidate = Path(dirpath) / candidate_name
                        if candidate.is_symlink():
                            contains_symlink = True
                            break
                    if contains_symlink:
                        break
            except OSError as exc:
                result["errors"].append({"name": name, "message": f"cannot inspect staging tree: {exc}"})
                continue
            if contains_symlink:
                result["refused"].append({"name": name, "reason": "contains_symlink"})
                continue
            try:
                # Re-check immediately before deletion to avoid following a
                # racing symlink; the entry itself and every child were verified.
                if entry.is_symlink() or entry.resolve().parent != runs_root:
                    result["refused"].append({"name": name, "reason": "path_changed_before_delete"})
                    continue
                shutil.rmtree(entry)
            except OSError as exc:
                result["errors"].append({"name": name, "message": f"cleanup failed: {exc}"})
                continue
            result["cleaned"].append(name)
        result["cleaned_count"] = len(result["cleaned"])
        result["refused_count"] = len(result["refused"])
        result["error_count"] = len(result["errors"])
        return result

    def _canonical(self) -> dict[str, Any]:
        if self._canonical_cache is None:
            try:
                raw = _read_json(self.canonical_path)
            except (OSError, json.JSONDecodeError) as exc:
                raise RunServiceError(
                    f"cannot read server-side canonical registration {self.canonical_path}: {exc}",
                    code="RUN_INPUT_UNAVAILABLE",
                    status_code=500,
                ) from exc
            if not isinstance(raw, dict):
                raise RunServiceError("canonical registration is not a JSON object", code="RUN_INPUT_UNAVAILABLE", status_code=500)
            self._canonical_cache = raw
        return self._canonical_cache

    def supported_traces(self) -> list[str]:
        traces: list[str] = []
        try:
            trace_id = self._canonical().get("trace_id")
        except RunServiceError:
            trace_id = None
        if trace_id:
            traces.append(str(trace_id))
        for uploaded in self.packages.supported_trace_ids():
            if uploaded not in traces:
                traces.append(uploaded)
        return traces

    def _check_inputs_exist(self) -> None:
        missing = [
            str(path)
            for path in (self.normalized_path, self.source_map_path, self.canonical_path, self.contract_path)
            if not Path(path).is_file()
        ]
        if missing:
            raise RunServiceError(
                f"server-side input files missing: {missing}",
                code="RUN_INPUT_UNAVAILABLE",
                status_code=500,
                details={"missing": missing},
            )

    def _resolve_run_id(self, requested: Optional[str]) -> str:
        if requested is None:
            for _ in range(10):
                stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                candidate = f"run-{stamp}-{secrets.token_hex(3)}"
                if not (self.runs_root / candidate).exists():
                    return candidate
            raise RunServiceError("could not allocate a unique run_id", code="RUN_ID_ALLOCATION_FAILED", status_code=500)
        if not isinstance(requested, str) or not RUN_ID_PATTERN.fullmatch(requested):
            raise RunServiceError(
                "run_id must match ^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$ (no slashes, spaces or path components)",
                code="INVALID_RUN_ID",
                status_code=422,
                details={"run_id": requested, "pattern": RUN_ID_PATTERN.pattern},
            )
        # Windows treats "NUL", "NUL.txt", "con.tar.gz" etc. (and trailing dots) as
        # device aliases; reject them so run directories stay ordinary directories.
        stem = requested.split(".", 1)[0].upper()
        if stem in WINDOWS_RESERVED_NAMES or requested.endswith("."):
            raise RunServiceError(
                "run_id is a reserved Windows device alias or ends with a dot",
                code="INVALID_RUN_ID",
                status_code=422,
                details={"run_id": requested, "reserved_stems": sorted(WINDOWS_RESERVED_NAMES)},
            )
        return requested

    def _resolve_trace(self, requested_trace: Optional[str]) -> str:
        canonical_trace = str(self._canonical().get("trace_id") or "")
        if not canonical_trace:
            raise RunServiceError("canonical registration has no trace_id", code="RUN_INPUT_UNAVAILABLE", status_code=500)
        if requested_trace is not None and requested_trace != canonical_trace:
            raise RunServiceError(
                f"trace_id {requested_trace!r} is not supported by this server; supported: {[canonical_trace]}",
                code="TRACE_NOT_SUPPORTED",
                status_code=400,
                details={"requested": requested_trace, "supported": [canonical_trace]},
            )
        return canonical_trace

    def _server_sample_config(self, requested_trace: Optional[str]) -> dict[str, Any]:
        trace_id = self._resolve_trace(requested_trace)
        canonical = self._canonical()
        package = canonical.get("package") if isinstance(canonical.get("package"), dict) else {}
        return {
            "source": "server_sample",
            "trace_id": trace_id,
            "package_id": None,
            "package_sha256": package.get("zip_sha256"),
            "device_profile_hash": None,
            "normalized_path": self.normalized_path,
            "source_map_path": self.source_map_path,
            "canonical_path": self.canonical_path,
            "source_package": package.get("directory"),
            "normalized_sha256": sha256_file(self.normalized_path),
            "source_map_sha256": sha256_file(self.source_map_path),
            "organized_dir": None,
            "extracted_dir": None,
        }

    def _package_config(self, package_id: str, requested_trace: Optional[str]) -> dict[str, Any]:
        if not isinstance(package_id, str) or not PACKAGE_ID_PATTERN.fullmatch(package_id):
            raise RunServiceError(
                "package_id must match ^pkg_[0-9a-f]{16}$",
                code="INVALID_PACKAGE_ID",
                status_code=422,
                details={"package_id": package_id, "pattern": PACKAGE_ID_PATTERN.pattern},
            )
        paths = self.packages.package_paths(package_id)  # PackageError (404/409) is mapped by api.py
        trace_id = str(paths["trace_id"])
        if requested_trace is not None and requested_trace != trace_id:
            raise RunServiceError(
                f"trace_id {requested_trace!r} does not match uploaded package trace_id {trace_id!r}",
                code="TRACE_ID_MISMATCH",
                status_code=400,
                details={"requested": requested_trace, "package_id": package_id, "package_trace_id": trace_id},
            )
        return {
            "source": "uploaded_package",
            "trace_id": trace_id,
            "package_id": package_id,
            "package_sha256": paths["package_sha256"],
            "device_profile_hash": paths["device_profile_hash"],
            "normalized_path": paths["normalized_path"],
            "source_map_path": paths["source_map_path"],
            "canonical_path": paths["canonical_path"],
            "source_package": str(paths["extracted_dir"]),
            "normalized_sha256": paths["normalized_sha256"],
            "source_map_sha256": paths["source_map_sha256"],
            "organized_dir": str(paths["organized_dir"]),
            "extracted_dir": str(paths["extracted_dir"]),
        }

    @staticmethod
    def _manifest_flags(manifest: Mapping[str, Any]) -> dict[str, bool]:
        """Read run flags from the manifest; old manifests fall back to offline defaults."""

        return {
            "offline_only": bool(manifest.get("offline_only", True)),
            "mock": bool(manifest.get("mock", True)),
            "real_model_called": bool(manifest.get("real_model_called", False)),
            "device_started": bool(manifest.get("device_started", False)),
            "replay_started": bool(manifest.get("replay_started", False)),
            "reserved_states_entered": bool(manifest.get("reserved_states_entered", False)),
        }

    @staticmethod
    def _manifest_reserved_states(manifest: Mapping[str, Any]) -> list[str]:
        value = manifest.get("reserved_states")
        if isinstance(value, list) and value:
            return [str(item) for item in value]
        return list(RESERVED_STATES)

    @staticmethod
    def _manifest_source(manifest: Mapping[str, Any]) -> dict[str, Any]:
        """Read source/provenance fields from the manifest; old manifests default to server_sample."""

        package = manifest.get("package") if isinstance(manifest.get("package"), dict) else {}
        return {
            "source": str(manifest.get("source") or package.get("source") or "server_sample"),
            "package_id": manifest.get("package_id", package.get("package_id")),
            "package_sha256": manifest.get("package_sha256", package.get("package_sha256")),
            "device_profile_hash": manifest.get("device_profile_hash", package.get("device_profile_hash")),
            "normalized_sha256": manifest.get("normalized_sha256", package.get("normalized_sha256")),
            "source_map_sha256": manifest.get("source_map_sha256", package.get("source_map_sha256")),
            "source_package": manifest.get("source_package", package.get("source_package")),
        }

    def _normalize_anchors(self, requested: Optional[Sequence[str]], *, normalized_path: Optional[Path] = None) -> Optional[list[str]]:
        if requested is None:
            return None
        if isinstance(requested, str) or not isinstance(requested, (list, tuple)):
            raise RunServiceError("anchors must be a list of event_id strings", code="INVALID_ANCHORS", status_code=422)
        cleaned: list[str] = []
        for item in requested:
            if not isinstance(item, str):
                raise RunServiceError("anchors must be a list of event_id strings", code="INVALID_ANCHORS", status_code=422)
            value = item.strip()
            if value and value not in cleaned:
                cleaned.append(value)
        if not cleaned:
            return None
        try:
            events = graph_builder.read_jsonl(normalized_path or self.normalized_path)
        except Exception as exc:  # GraphBuildError / OSError
            raise RunServiceError(f"cannot read normalized trace for anchor validation: {exc}", code="RUN_INPUT_UNAVAILABLE", status_code=500) from exc
        known = {event.get("event_id") for event in events if isinstance(event, dict)}
        unknown = [anchor for anchor in cleaned if anchor not in known]
        if unknown:
            raise RunServiceError(
                f"unknown anchor event id(s): {unknown}",
                code="ANCHOR_UNKNOWN",
                status_code=422,
                details={"unknown_ids": unknown},
            )
        return cleaned

    def _replay_block(self) -> dict[str, Any]:
        return {
            "status": "NOT_STARTED",
            "adapter": None,
            "job_id": None,
            "attempt": 0,
            "queued_at": None,
            "started_at": None,
            "finished_at": None,
            "progress": None,
            "execution_status": None,
            "oracle_status": "NOT_EVALUABLE",
            "target_reproduced": None,
            "root_request_sha256": None,
            "request_binding": None,
            "verdict": None,
            "result_path": None,
            "result_sha256": None,
            "result_bytes": None,
            "validation": None,
            "errors": [],
            "reserved_states": list(REPLAY_STATES),
            "reason": (
                "Replay not started. Configure a replay adapter (explicit opt-in: --replay-adapter local-device; "
                "tests inject adapters) and POST /api/runs/{run_id}/replay; the default server refuses replay with "
                "503 and never performs device operations implicitly."
            ),
        }

    @staticmethod
    def _new_manifest(run_id: str, trace_id: str, created_at: str) -> dict[str, Any]:
        return {
            "schema": RUN_MANIFEST_SCHEMA,
            "run_id": run_id,
            "trace_id": trace_id,
            "source": None,
            "package_id": None,
            "package_sha256": None,
            "device_profile_hash": None,
            "normalized_sha256": None,
            "source_map_sha256": None,
            "source_package": None,
            "package": {},
            "state": None,
            "status": "running",
            "offline_only": True,
            "mock": False,
            "real_model_called": False,
            "device_started": False,
            "replay_started": False,
            "reserved_states": list(RESERVED_STATES),
            "reserved_states_entered": False,
            "replay_result_path": None,
            "state_history": [],
            "created_at": created_at,
            "updated_at": created_at,
            "request": None,
            "inputs": {},
            "graph": None,
            "candidate": None,
            "validation": None,
            "artifacts": {},
            "replay": None,
            "errors": [],
            "notes": [
                "Offline precondition: graph build (unless raw-trace ablation) + explicitly selected reducer + deterministic keep-list validation only.",
                "No device, no replay and no Oracle verdict are started by run creation; candidate_keep.json is a reducer output, not a replay verdict.",
                "Replay is not started by the offline pipeline; QUEUED / REPLAYING / VERDICT are only entered by accepted replay jobs.",
            ],
        }

    def _advance(
        self,
        manifest: dict[str, Any],
        target_state: str,
        detail: str,
        *,
        extra: Optional[Mapping[str, Any]] = None,
    ) -> None:
        """Advance one strict state-machine step and record it in state_history.

        Allowed edges: UPLOADED→NORMALIZED→REDUCED→VALIDATED→QUEUED→REPLAYING→VERDICT
        (plus initial None→UPLOADED).  Skips, rollbacks and unknown states raise.
        Recovery from a crash is handled separately by ``_recover_interrupted_replay_jobs``.
        """

        current = manifest.get("state")
        allowed = STATE_TRANSITIONS.get(current, ())
        if target_state not in allowed:
            raise RunServiceError(
                f"invalid state transition: {current!r} -> {target_state!r}; allowed from {current!r}: {list(allowed)}",
                code="INVALID_STATE_TRANSITION",
                status_code=500,
                details={"from": current, "to": target_state, "allowed": list(allowed), "history": [item["state"] for item in manifest.get("state_history", [])]},
            )
        now = self._now()
        manifest["state"] = target_state
        manifest["updated_at"] = now
        entry: dict[str, Any] = {"state": target_state, "at": now, "detail": detail}
        if extra:
            entry.update({key: value for key, value in extra.items() if value is not None})
        manifest["state_history"].append(entry)
        manifest["reserved_states_entered"] = any(item["state"] in REPLAY_STATES for item in manifest["state_history"])

    def _write_manifest(self, run_dir: Path, manifest: dict[str, Any]) -> None:
        self._reject_write("write run manifest")
        _write_json_lf(run_dir / "manifest.json", manifest)

    def _run_dir(self, run_id: str, *, require_manifest: bool = True) -> Path:
        if not isinstance(run_id, str) or not RUN_ID_PATTERN.fullmatch(run_id):
            raise RunServiceError("run not found (invalid run_id)", code="RUN_NOT_FOUND", status_code=404, details={"run_id": run_id})
        run_dir = (self.runs_root / run_id).resolve()
        try:
            run_dir.relative_to(self.runs_root.resolve())
        except ValueError as exc:
            raise RunServiceError("run not found (path escapes runs root)", code="RUN_NOT_FOUND", status_code=404, run_id=run_id) from exc
        if not run_dir.is_dir():
            raise RunServiceError(f"run {run_id!r} not found", code="RUN_NOT_FOUND", status_code=404, run_id=run_id)
        if require_manifest and not (run_dir / "manifest.json").is_file():
            raise RunServiceError(f"run {run_id!r} has no managed manifest", code="RUN_NOT_FOUND", status_code=404, run_id=run_id)
        return run_dir

    def _load_manifest(self, run_id: str) -> tuple[Path, dict[str, Any]]:
        run_dir = self._run_dir(run_id, require_manifest=True)
        try:
            manifest = _read_json(run_dir / "manifest.json")
        except (OSError, json.JSONDecodeError) as exc:
            raise RunServiceError(f"run {run_id!r} manifest is unreadable: {exc}", code="RUN_CORRUPT", status_code=500, run_id=run_id) from exc
        if not isinstance(manifest, dict) or manifest.get("schema") != RUN_MANIFEST_SCHEMA:
            raise RunServiceError(f"run {run_id!r} is not a managed LLM-TR API run", code="RUN_NOT_FOUND", status_code=404, run_id=run_id)
        return run_dir, manifest

    def _artifact_url(self, run_id: str, relative_path: str) -> str:
        quoted_path = "/".join(_quote_segment(part) for part in relative_path.split("/"))
        return f"/api/runs/{_quote_segment(run_id)}/artifacts/{quoted_path}"

    def _artifact_entries(self, run_dir: Path, run_id: str) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        for path in sorted(run_dir.rglob("*")):
            # Replay workers write evidence/manifest atomically via *.tmp; concurrent
            # readers must ignore temporary files and tolerate a replace racing rglob.
            if not path.is_file() or path.is_symlink() or path.name.endswith(".tmp"):
                continue
            try:
                relative = path.relative_to(run_dir).as_posix()
                size = path.stat().st_size
                digest = sha256_file(path)
            except (FileNotFoundError, OSError):
                continue
            entries.append(
                {
                    "path": relative,
                    "name": path.name,
                    "bytes": size,
                    "sha256": digest,
                    "media_type": _media_type_for(path),
                    "url": self._artifact_url(run_id, relative),
                }
            )
        return entries

    def _artifact_map(self, run_dir: Path, run_id: str) -> dict[str, dict[str, Any]]:
        mapping: dict[str, dict[str, Any]] = {}
        for entry in self._artifact_entries(run_dir, run_id):
            if entry["path"] == "manifest.json":
                continue
            mapping[entry["path"]] = {"sha256": entry["sha256"], "bytes": entry["bytes"], "url": entry["url"], "media_type": entry["media_type"]}
        return mapping

    def _links(self, run_id: str) -> dict[str, str]:
        base = f"/api/runs/{_quote_segment(run_id)}"
        return {
            "self": base,
            "result": f"{base}/result",
            "artifacts": f"{base}/artifacts",
            "replay": f"{base}/replay",
            "replay_result": f"{base}/replay-result",
            "web": "/",
        }

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #

    def describe(self) -> dict[str, Any]:
        """Truthful capability report for /api/health (LT-WO-11C).

        With the default launcher (no ``--replay-adapter``) no adapter is
        configured -> replay requests return 503 and all real-device/Oracle
        capability flags are false.  ``--replay-adapter local-device`` reports
        a non-mock device adapter while keeping ``replay_real_device_enabled``
        false until ``--allow-real-device`` is also passed; mock/stub adapters
        never enable Oracle verdicts regardless of ``allow_oracle_verdict``.
        """

        adapter = self.replay_adapter
        adapter_info = adapter_metadata(adapter) if adapter is not None else None
        adapter_is_mock = True if adapter is None else bool(getattr(adapter, "is_mock", True))
        adapter_kind = getattr(adapter, "kind", None) if adapter is not None else None
        adapter_non_mock = adapter is not None and not adapter_is_mock
        # LT-WO-21 reducer side: expose only generic booleans + the model name.
        # The provider entry label, credential and endpoint are never reported.
        red_adapter = self._reduction_adapter
        red_is_mock = None if red_adapter is None else bool(getattr(red_adapter, "is_mock", False))
        red_is_real = red_adapter is not None and not red_is_mock
        red_kind = str(getattr(red_adapter, "kind", "none")) if red_adapter is not None else "none"
        red_is_real_model = bool(red_is_real and red_kind == "real-model")
        red_is_k2r = bool(red_is_real and red_kind == "k2r")
        k2r_adapter = self._k2r_adapter if self._k2r_adapter is not None else (red_adapter if red_is_k2r else None)
        k2r_is_real = bool(k2r_adapter is not None and not bool(getattr(k2r_adapter, "is_mock", True)) and str(getattr(k2r_adapter, "kind", "")) == "k2r")
        k2r_info: Optional[dict[str, Any]] = None
        if k2r_is_real:
            info_getter = getattr(k2r_adapter, "info", None)
            info = info_getter() if callable(info_getter) else {}
            k2r_info = {
                "name": str(getattr(k2r_adapter, "name", type(k2r_adapter).__name__)),
                "kind": "k2r",
                "provider": str(getattr(k2r_adapter, "provider", "local-k2r")),
                "model": str(getattr(k2r_adapter, "model", "")) or None,
                "mock": False,
                "llm_called": False,
            }
            if isinstance(info, Mapping):
                for key in ("version", "algorithm", "source_script", "source_script_sha256", "source_workspace", "device_serial"):
                    if key in info:
                        k2r_info[key] = info[key]
        red_model = getattr(red_adapter, "model", None) if red_adapter is not None else None
        red_info: Optional[dict[str, Any]] = None
        if red_adapter is not None:
            red_info = {
                "name": str(getattr(red_adapter, "name", type(red_adapter).__name__)),
                "kind": red_kind,
                "provider": str(getattr(red_adapter, "provider", "offline")),
                "model": str(red_model) if red_model is not None else None,
                "mock": red_is_mock,
            }
            if red_is_k2r:
                info_getter = getattr(red_adapter, "info", None)
                info = info_getter() if callable(info_getter) else {}
                if isinstance(info, Mapping):
                    for key in (
                        "version",
                        "algorithm",
                        "source_script",
                        "source_script_sha256",
                        "source_workspace",
                        "device_serial",
                    ):
                        if key in info:
                            red_info[key] = info[key]
                red_info["llm_called"] = False
        real_model_available = bool(red_is_real_model and self.allow_real_reduction)
        k2r_available = bool(k2r_is_real and self.allow_k2r_reduction)
        real_device_enabled = bool(adapter is not None and getattr(adapter, "allow_real_device", False) is True)
        device_adapter_configured = bool(adapter_non_mock and adapter_kind == "device-subprocess")
        oracle_enabled = bool(self.allow_oracle_verdict and adapter_non_mock)
        if oracle_enabled:
            oracle_policy = (
                "enabled: explicit allow_oracle_verdict=True with a non-mock adapter; "
                "mock/stub adapters are never allowed an Oracle verdict"
            )
        elif self.allow_oracle_verdict:
            oracle_policy = (
                "disabled: allow_oracle_verdict=True but no non-mock adapter is configured; "
                "mock/stub adapters are never allowed an Oracle verdict (mock never accepts Oracle)"
            )
        else:
            oracle_policy = (
                "disabled: allow_oracle_verdict=False (default); requires allow_oracle_verdict=True and a non-mock "
                "adapter; mock/stub adapters are never allowed an Oracle verdict"
            )
        return {
            "service": SERVICE_NAME,
            "service_version": SERVICE_VERSION,
            "api_schema": API_SCHEMA,
            "supported_traces": self.supported_traces(),
            "run_states": list(RUN_STATES),
            "offline_progress_states": list(OFFLINE_PROGRESS_STATES),
            "replay_states": list(REPLAY_STATES),
            "reserved_states": list(RESERVED_STATES),
            "state_transitions": {str(key): list(value) for key, value in STATE_TRANSITIONS.items()},
            "read_only": self.read_only,
            "auto_recover_replay": bool(self.auto_recover_replay),
            "runs_root_lock": self.runs_root_lock_info(),
            "write_policy": (
                "read-only observer: only GET/HEAD are allowed; all write operations return 403 READ_ONLY; "
                "no staging cleanup, no replay recovery, no replay worker"
                if self.read_only
                else "writable: process-level exclusive OS file lock on runs_root; second writable backend fails with RUNS_ROOT_LOCKED"
            ),
            "replay_supported": not self.read_only,
            "replay_adapter_configured": adapter is not None,
            "replay_adapter": adapter_info,
            "replay_adapter_default": (
                "not-configured by default (503 REPLAY_ADAPTER_NOT_CONFIGURED); explicit CLI opt-in "
                "--replay-adapter local-device (real execution also requires --allow-real-device); tests inject adapters"
            ),
            "replay_adapter_is_mock": None if adapter is None else adapter_is_mock,
            "replay_device_adapter_configured": device_adapter_configured,
            "replay_real_device_enabled": real_device_enabled,
            "replay_real_device_policy": (
                "default disabled: allow_real_device=False; explicit --replay-adapter local-device --allow-real-device "
                "required for real device execution (this stage does not run a device)"
            ),
            "replay_result_contract": "contracts/replay-result-1.schema.json",
            "replay_device_profile_required": True,
            "replay_root_request_binding": True,
            "replay_root_request_binding_policy": REPLAY_ROOT_REQUEST_POLICY,
            "replay_staging_cleanup": self.staging_cleanup_result,
            "reduction_adapter_configured": red_adapter is not None,
            "reduction_adapter": red_info,
            "reduction_adapter_is_mock": None if red_adapter is None else red_is_mock,
            "reduction_adapter_kind": red_kind,
            "reduction_real_model_enabled": red_is_real_model,
            "reduction_adapter_model": red_model,
            "allow_real_reduction": self.allow_real_reduction,
            "allow_k2r_reduction": self.allow_k2r_reduction,
            "reduction_adapter_default": (
                "none (no reducer configured by default; fail-closed); explicit CLI opt-in "
                "--reduction-adapter real-model --allow-real-reduction with an external configuration, "
                "--reduction-adapter k2r --allow-k2r-reduction (existing Kea2Reducer script, no LLM), or "
                "real-model-raw raw-trace ablation (requires --reduction-adapter real-model --allow-real-reduction); "
                "'mock' is removed from platform methods and remains test-only"
            ),
            "reduction_mode_default": None,
            "reduction_real_model_available": real_model_available,
            "reduction_k2r_available": k2r_available,
            "reduction_modes_available": (
                (["real-model"] if real_model_available else []) + (["k2r"] if k2r_available else [])
            ),
            "reduction_ablation_modes_available": ["real-model-raw"] if real_model_available else [],
            "reduction_ablation_modes_policy": (
                "raw-trace ablation ('real-model-raw' or ablation='raw_trace_no_graph') requires an explicitly opted-in "
                "real-model backend; it skips graph building/graph.json entirely and validates with raw_trace_sha256"
            ),
            "reduction_k2r_info": k2r_info,
            "reduction_per_run_selectable": True,
            "reduction_selection_policy": (
                "per-run POST /api/runs reduction_adapter is REQUIRED and explicit: allowed values are "
                "'real-model', 'real-model-raw' and 'k2r'; omitted => 400 REDUCTION_METHOD_REQUIRED; "
                "'mock' is not a platform method and is rejected; "
                "'real-model' => allowed only when the backend was explicitly opted in (--reduction-adapter real-model "
                "--allow-real-reduction), otherwise 400 REAL_REDUCTION_NOT_AUTHORIZED fail-closed with no run directory; "
                "'real-model-raw' / ablation='raw_trace_no_graph' => raw-trace no-graph ablation on the same real-model opt-in; "
                "'k2r' => existing Kea2Reducer script (no LLM) only when opted in with --reduction-adapter k2r "
                "--allow-k2r-reduction, otherwise 400 K2R_REDUCTION_NOT_AUTHORIZED fail-closed with no run directory; "
                "no method ever silently falls back to another method or mock"
            ),
            "oracle_verdict_capability": oracle_enabled,
            "oracle_verdict_enabled": oracle_enabled,
            "oracle_verdict_policy": oracle_policy,
            "mock_accepts_oracle_verdict": False,
            "offline_only": not real_device_enabled,
            "adapter": "mock" if adapter is None or adapter_is_mock else str(adapter_kind or "replay-adapter"),
            "mock_only": not adapter_non_mock,
            "real_model_called": False,
            "device_adapter": device_adapter_configured,
            "runs_root": str(self.runs_root),
            "uploads_root": str(self.uploads_root),
            "max_upload_bytes": self.packages.limits.max_upload_bytes,
            "max_extracted_bytes": self.packages.limits.max_extracted_bytes,
            "max_entries": self.packages.limits.max_entries,
            "max_entry_bytes": self.packages.limits.max_entry_bytes,
            "max_full_path_chars": self.packages.limits.max_full_path_chars,
            "max_compression_ratio": self.packages.limits.max_compression_ratio,
            "package_id_format": "pkg_<sha256[:16]>",
            "web_dist": _display_path(self.web_dist),
            "web_dist_mounted": self.web_dist.is_dir() and (self.web_dist / "index.html").is_file(),
            "required_run_files": list(REQUIRED_RUN_FILES),
        }

    def ingest_package(self, filename: Optional[str], stream: BinaryIO) -> dict[str, Any]:
        """Validate and persist an uploaded trace package (serialized with run creation)."""

        self._reject_write("ingest package")
        with self._lock:
            package = self.packages.ingest(filename, stream)
        package_id = package["package_id"]
        return {
            "package_id": package_id,
            "trace_id": package["trace_id"],
            "sha256": package["sha256"],
            "bytes": package["bytes"],
            "source_filename": package["source_filename"],
            "created_at": package["created_at"],
            "validation": package["validation"],
            "package": package,
            "links": {
                "self": f"/api/packages/{_quote_segment(package_id)}",
                "runs": "/api/runs",
                "upload": "/api/packages",
            },
        }

    def get_package(self, package_id: str) -> dict[str, Any]:
        """Return the stored package.json for a package (404/400 via PackageError)."""

        return self.packages.get_package(package_id)

    # ------------------------------------------------------------------ #
    # Replay jobs / adapter boundary (LT-WO-11A)
    # ------------------------------------------------------------------ #

    @staticmethod
    def _replay_defaults() -> dict[str, Any]:
        return {
            "status": "NOT_STARTED",
            "adapter": None,
            "job_id": None,
            "attempt": 0,
            "queued_at": None,
            "started_at": None,
            "finished_at": None,
            "progress": None,
            "execution_status": None,
            "oracle_status": "NOT_EVALUABLE",
            "target_reproduced": None,
            "root_request_sha256": None,
            "request_binding": None,
            "verdict": None,
            "result_path": None,
            "result_sha256": None,
            "result_bytes": None,
            "validation": None,
            "errors": [],
            "oracle_verdict_allowed": False,
            "require_device_profile": False,
            "reserved_states": list(REPLAY_STATES),
        }

    @staticmethod
    def _effective_run_status(manifest: Mapping[str, Any], view: Optional[Mapping[str, Any]] = None) -> Any:
        """Overall run status; a read-time invalid replay result always reads as invalid.

        If the run reached VERDICT and the read-side re-validation rejects the
        at-rest replay-result-1 (tampered result or evidence), the response status
        must be ``replay_invalid_result`` even when the recorded status was
        ``replay_failed`` (a previously valid execution-failure result).  Genuine
        validated execution failures keep ``status=replay_failed`` because
        ``view["is_replay_result"]`` is true for them.
        """

        status = manifest.get("status")
        if isinstance(view, Mapping) and manifest.get("state") == "VERDICT":
            summary = view.get("summary") or {}
            if summary.get("status") == "INVALID_RESULT" and not view.get("is_replay_result"):
                if status not in ("replay_invalid_result", "replay_interrupted", "replay_adapter_error"):
                    return "replay_invalid_result"
        return status

    @staticmethod
    def _derive_verdict(
        replay_status: Optional[str],
        execution_status: Optional[str] = None,
        oracle_status: Optional[str] = None,
        target_reproduced: Optional[bool] = None,
        is_replay_result: bool = False,
    ) -> Optional[dict[str, Any]]:
        """Derive the human/machine verdict summary; never conflates failure with a target verdict."""

        if replay_status in (None, "NOT_STARTED"):
            return None
        if replay_status == "INVALID_RESULT":
            return {
                "kind": "invalid_result",
                "execution_status": None,
                "oracle_status": None,
                "target_reproduced": None,
                "is_replay_result": False,
                "is_oracle_verdict": False,
            }
        if replay_status == "ADAPTER_ERROR":
            return {
                "kind": "adapter_error",
                "execution_status": None,
                "oracle_status": "NOT_EVALUABLE",
                "target_reproduced": None,
                "is_replay_result": False,
                "is_oracle_verdict": False,
            }
        if replay_status == "INTERRUPTED":
            return {
                "kind": "interrupted",
                "execution_status": execution_status,
                "oracle_status": "NOT_EVALUABLE",
                "target_reproduced": None,
                "is_replay_result": False,
                "is_oracle_verdict": False,
            }
        if replay_status in ("QUEUED", "REPLAYING"):
            return {
                "kind": "in_progress",
                "execution_status": None,
                "oracle_status": "NOT_EVALUABLE",
                "target_reproduced": None,
                "is_replay_result": False,
                "is_oracle_verdict": False,
            }
        # Terminal verdict backed by a validated replay-result-1.
        if execution_status == "COMPLETED":
            if oracle_status in replay_validation.ORACLE_VERDICT_STATUSES:
                kind = "oracle_verdict"
            else:
                kind = "not_evaluated"
        else:
            kind = "execution_failed"
        return {
            "kind": kind,
            "execution_status": execution_status,
            "oracle_status": oracle_status,
            "target_reproduced": target_reproduced,
            "is_replay_result": bool(is_replay_result),
            "is_oracle_verdict": kind == "oracle_verdict",
        }

    def _adapter_is_mock(self, manifest: Mapping[str, Any]) -> bool:
        block = manifest.get("replay") if isinstance(manifest.get("replay"), Mapping) else {}
        adapter = block.get("adapter") if isinstance(block.get("adapter"), Mapping) else None
        if adapter is not None and "is_mock" in adapter:
            return bool(adapter.get("is_mock"))
        if self.replay_adapter is not None:
            return bool(getattr(self.replay_adapter, "is_mock", True))
        return True

    def _replay_request_binding(self, run_dir: Path, manifest: Mapping[str, Any], *, evidence_request: Any = None) -> dict[str, Any]:
        """Record root-request vs child-request binding for audit (LT-WO-11C).

        Root request: backend run ``request.json`` + manifest.request.sha256 +
        manifest.replay.root_request_sha256.
        Child request: adapter-copied ``replay/request.json`` + result
        evidence.request + hashes.request_sha256 (validated separately by
        ``replay_validation``; this helper records the current file hashes).
        """

        recorded = manifest.get("request") if isinstance(manifest.get("request"), Mapping) else {}
        block = manifest.get("replay") if isinstance(manifest.get("replay"), Mapping) else {}
        root_path = run_dir / "request.json"
        child_path = run_dir / "replay" / "request.json"
        root_symlink = root_path.is_symlink()
        child_symlink = child_path.is_symlink()
        try:
            root_actual = sha256_file(root_path) if root_path.is_file() and not root_symlink else None
        except OSError:
            root_actual = None
        try:
            child_actual = sha256_file(child_path) if child_path.is_file() and not child_symlink else None
        except OSError:
            child_actual = None
        recorded_root = recorded.get("sha256") if isinstance(recorded.get("sha256"), str) else None
        replay_root = block.get("root_request_sha256") if isinstance(block.get("root_request_sha256"), str) else None
        return {
            "schema": "llm-tr-replay-request-binding-1",
            "root_request_path": "request.json",
            "root_request_sha256": root_actual,
            "root_request_recorded_sha256": recorded_root,
            "root_request_replay_recorded_sha256": replay_root,
            "root_request_matches_record": bool(root_actual and recorded_root and root_actual == recorded_root),
            "root_request_is_symlink": root_symlink,
            "evidence_request_path": evidence_request if isinstance(evidence_request, str) else None,
            "child_request_path": REPLAY_CHILD_REQUEST_EVIDENCE_PATH,
            "child_request_sha256": child_actual,
            "child_request_is_symlink": child_symlink,
            "bindings_separate": bool(root_actual and child_actual and root_actual != child_actual),
            "at": self._now(),
        }

    def _require_root_request_for_enqueue(self, run_dir: Path, manifest: Mapping[str, Any]) -> str:
        """Fail-closed root-request binding check before a replay may be enqueued."""

        recorded = manifest.get("request") if isinstance(manifest.get("request"), Mapping) else None
        recorded_sha = recorded.get("sha256") if isinstance(recorded, Mapping) else None
        recorded_file = recorded.get("file", "request.json") if isinstance(recorded, Mapping) else None
        root_path = run_dir / "request.json"
        if recorded is None or recorded_file != "request.json" or not isinstance(recorded_sha, str) or not replay_validation.SHA256_RE.fullmatch(recorded_sha):
            raise RunServiceError(
                "run manifest has no valid recorded root request hash (manifest.request.file=request.json, .sha256); "
                "cannot bind the backend root request for replay",
                code="REPLAY_ROOT_REQUEST_HASH_MISSING",
                status_code=409,
                run_id=run_dir.name,
                details={"recorded": dict(recorded) if isinstance(recorded, Mapping) else recorded},
            )
        if root_path.is_symlink():
            raise RunServiceError(
                "run request.json is a symlink; refusing to bind it as the backend root request",
                code="REPLAY_ROOT_REQUEST_HASH_MISMATCH",
                status_code=409,
                run_id=run_dir.name,
                details={"recorded_sha256": recorded_sha, "actual": "symlink"},
            )
        if not root_path.is_file():
            raise RunServiceError(
                "run request.json is missing; replay root-request binding fails closed",
                code="REPLAY_ROOT_REQUEST_HASH_MISMATCH",
                status_code=409,
                run_id=run_dir.name,
                details={"recorded_sha256": recorded_sha, "actual": None},
            )
        try:
            actual_sha = sha256_file(root_path)
        except OSError as exc:
            raise RunServiceError(
                f"cannot read run request.json for root-request binding: {exc}",
                code="REPLAY_ROOT_REQUEST_HASH_MISMATCH",
                status_code=409,
                run_id=run_dir.name,
                details={"recorded_sha256": recorded_sha, "actual": None},
            ) from exc
        if actual_sha != recorded_sha:
            raise RunServiceError(
                "run request.json was modified after run creation; the recorded root request hash no longer matches. "
                "Refusing to enqueue replay for a tampered root request",
                code="REPLAY_ROOT_REQUEST_HASH_MISMATCH",
                status_code=409,
                run_id=run_dir.name,
                details={"recorded_sha256": recorded_sha, "actual_sha256": actual_sha, "path": "request.json"},
            )
        return actual_sha

    def _replay_view(self, run_dir: Path, manifest: Mapping[str, Any], run_id: str) -> dict[str, Any]:
        """Read manifest replay state + any replay-result-1 and validate it at read time.

        ``is_replay_result`` is true only when a replay-result-1.json exists at the
        manifest-recorded path, stays inside the run directory, and passes the full
        schema + business validation.  A tampered/invalid result flips the read-side
        summary to INVALID_RESULT and is never exposed as a valid result.
        """

        block = self._replay_defaults()
        stored = manifest.get("replay")
        if isinstance(stored, Mapping):
            block.update({key: value for key, value in stored.items()})
        block["status"] = str(block.get("status") or "NOT_STARTED")
        block["errors"] = list(block.get("errors") or []) if isinstance(block.get("errors"), list) else []
        block["reserved_states"] = list(REPLAY_STATES)

        raw_path = manifest.get("replay_result_path") or block.get("result_path")
        validation: Optional[dict[str, Any]] = None
        result_obj: Optional[dict[str, Any]] = None
        result_errors: list[dict[str, Any]] = []
        result_sha: Optional[str] = None
        result_valid: Optional[bool] = None
        result_path_display: Optional[str] = None
        is_replay_result = False

        if isinstance(raw_path, str) and raw_path:
            result_path_display = raw_path
            path_ok = True
            candidate: Optional[Path] = None
            if raw_path.startswith("/") or "\\" in raw_path or ":" in raw_path or "\r" in raw_path or "\n" in raw_path:
                path_ok = False
            else:
                parts = raw_path.split("/")
                if any(part in ("", ".", "..") for part in parts):
                    path_ok = False
                else:
                    candidate = (run_dir / Path(*parts)).resolve()
                    try:
                        candidate.relative_to(run_dir.resolve())
                    except ValueError:
                        path_ok = False
            if not path_ok or candidate is None:
                result_valid = False
                result_errors = [{"code": "REPLAY_RESULT_PATH_OUTSIDE_RUN", "message": f"manifest replay_result_path {raw_path!r} is outside the run directory"}]
            elif not candidate.is_file():
                result_valid = False
                result_errors = [{"code": "REPLAY_RESULT_FILE_MISSING", "message": f"manifest points at {raw_path!r} but the file does not exist"}]
            else:
                try:
                    result_sha = sha256_file(candidate)
                    loaded = _read_json(candidate)
                except (OSError, json.JSONDecodeError) as exc:
                    result_valid = False
                    result_errors = [{"code": "REPLAY_RESULT_CORRUPT", "message": f"replay-result-1.json is unreadable: {exc}"}]
                    loaded = None
                if loaded is not None:
                    try:
                        oracle_allowed = bool((stored if isinstance(stored, Mapping) else {}).get("oracle_verdict_allowed", False)) and not self._adapter_is_mock(manifest)
                        require_profile = bool((stored if isinstance(stored, Mapping) else {}).get("require_device_profile", False))
                        validation = replay_validation.validate_replay_result(
                            loaded,
                            run_dir=run_dir,
                            manifest=manifest,
                            run_id=run_id,
                            expected_device_profile_hash=manifest.get("device_profile_hash"),
                            allow_oracle_verdict=oracle_allowed,
                            require_device_profile=require_profile,
                        )
                    except Exception as exc:  # pragma: no cover - validator is fail-closed
                        validation = {"valid": False, "status": "FAIL", "errors": [{"code": "REPLAY_RESULT_VALIDATION_ERROR", "message": str(exc)}], "checks": []}
                    result_valid = bool(validation.get("valid"))
                    if result_valid:
                        result_obj = loaded
                        is_replay_result = True
                        result_errors = []
                        block["status"] = "COMPLETED" if loaded.get("execution_status") == "COMPLETED" else "EXECUTION_FAILED"
                        block["execution_status"] = loaded.get("execution_status")
                        block["oracle_status"] = loaded.get("oracle_status")
                        block["target_reproduced"] = loaded.get("target_reproduced")
                        block["result_path"] = result_path_display
                        block["result_sha256"] = result_sha
                        block["verdict"] = self._derive_verdict(
                            block["status"], block["execution_status"], block["oracle_status"], block["target_reproduced"], True
                        )
                    else:
                        result_errors = list((validation or {}).get("errors") or [])
                        result_obj = None
                        is_replay_result = False
        if is_replay_result:
            block["is_replay_result"] = True
            block["result_valid"] = True
            block["result_errors"] = []
        else:
            block["is_replay_result"] = False
            if result_valid is False:
                block["result_valid"] = False
                block["result_errors"] = result_errors
                block["result_path"] = result_path_display
                block["result_sha256"] = result_sha
                if block["status"] in ("COMPLETED", "EXECUTION_FAILED"):
                    block["status"] = "INVALID_RESULT"
                    block["verdict"] = self._derive_verdict("INVALID_RESULT")
            else:
                block["result_valid"] = None
                block["result_errors"] = []
                if block.get("verdict") is None:
                    block["verdict"] = self._derive_verdict(
                        block["status"], block.get("execution_status"), block.get("oracle_status"), block.get("target_reproduced"), False
                    )
        # LT-WO-11C: report the *current* root/child request binding on read, so
        # tampering is visible even when the stored replay block is stale.
        evidence_request_value: Any = None
        if isinstance(result_obj, Mapping):
            evidence_obj = result_obj.get("evidence")
            if isinstance(evidence_obj, Mapping):
                evidence_request_value = evidence_obj.get("request")
        elif isinstance(stored, Mapping) and isinstance(stored.get("request_binding"), Mapping):
            evidence_request_value = stored["request_binding"].get("evidence_request_path")
        block["request_binding_current"] = self._replay_request_binding(run_dir, manifest, evidence_request=evidence_request_value)
        return {
            "summary": block,
            "is_replay_result": is_replay_result,
            "result": result_obj,
            "validation": validation,
            "result_path": result_path_display if is_replay_result else None,
            "result_errors": result_errors,
            "result_sha256": result_sha if is_replay_result else None,
        }

    def _resolve_recorded_path(self, value: Any, run_dir: Path) -> Optional[Path]:
        if not isinstance(value, str) or not value:
            return None
        path = Path(value)
        candidates = [path] if path.is_absolute() else [ROOT / path, run_dir.parent.parent / path, run_dir.parent / path, run_dir / path]
        for candidate in candidates:
            try:
                if candidate.exists():
                    return candidate.resolve()
            except OSError:
                continue
        return None

    def _build_replay_request(self, run_id: str, run_dir: Path, manifest: Mapping[str, Any], job_id: str) -> ReplayRequest:
        inputs = manifest.get("inputs") if isinstance(manifest.get("inputs"), Mapping) else {}
        normalized_value = ((inputs.get("normalized_trace") or {}) if isinstance(inputs.get("normalized_trace"), Mapping) else {}).get("path")
        normalized_path = self._resolve_recorded_path(normalized_value, run_dir)
        source_map_value = ((inputs.get("source_map") or {}) if isinstance(inputs.get("source_map"), Mapping) else {}).get("path")
        source_map_path = self._resolve_recorded_path(source_map_value, run_dir)
        package_id = manifest.get("package_id")
        extracted_package_dir: Optional[Path] = None
        organized_dir: Optional[Path] = None
        if isinstance(package_id, str) and package_id:
            package_organized = self.uploads_root / package_id / "organized"
            package_extracted = self.uploads_root / package_id / "extracted"
            if package_organized.is_dir():
                organized_dir = package_organized.resolve()
            if package_extracted.is_dir():
                extracted_package_dir = package_extracted.resolve()
            if normalized_path is None and organized_dir is not None:
                normalized_path = (organized_dir / "normalized.jsonl").resolve()
            if source_map_path is None and organized_dir is not None:
                source_map_path = (organized_dir / "source_map.jsonl").resolve()
        source_package_value = manifest.get("source_package") or ((inputs.get("source_package") or {}) if isinstance(inputs.get("source_package"), Mapping) else {}).get("path")
        source_package: Optional[Path] = None
        if isinstance(source_package_value, str) and source_package_value:
            source_package = self._resolve_recorded_path(source_package_value, run_dir) or Path(source_package_value)
        device_profile_path: Optional[Path] = None
        if extracted_package_dir is not None:
            candidate_profile = extracted_package_dir / "device_profile.json"
            if candidate_profile.is_file():
                device_profile_path = candidate_profile
        candidate_keep_path = run_dir / "candidate_keep.json"
        if not candidate_keep_path.is_file():
            candidate_keep_path = None  # type: ignore[assignment]
        graph_path = run_dir / "graph.json"
        request_path = run_dir / "request.json"
        candidate_ids: tuple[str, ...] = ()
        if isinstance(manifest.get("candidate"), Mapping) and isinstance(manifest["candidate"].get("keep_event_ids"), list):
            candidate_ids = tuple(str(item) for item in manifest["candidate"]["keep_event_ids"])
        elif candidate_keep_path is not None:
            try:
                candidate_obj = _read_json(candidate_keep_path)
                if isinstance(candidate_obj, Mapping) and isinstance(candidate_obj.get("keep"), list):
                    candidate_ids = tuple(str(item) for item in candidate_obj["keep"])
            except (OSError, json.JSONDecodeError):
                candidate_ids = ()
        normalized_sha = manifest.get("normalized_sha256") or (
            ((inputs.get("normalized_trace") or {}) if isinstance(inputs.get("normalized_trace"), Mapping) else {}).get("sha256")
        )
        source_trace_sha = ((inputs.get("source_package") or {}) if isinstance(inputs.get("source_package"), Mapping) else {}).get("steps_log_sha256")
        request_sha = sha256_file(request_path) if request_path.is_file() else None
        return ReplayRequest(
            run_id=run_id,
            trace_id=str(manifest.get("trace_id") or ""),
            run_dir=run_dir,
            manifest=manifest,
            graph_path=graph_path,
            normalized_path=normalized_path,
            source_map_path=source_map_path,
            candidate_keep_path=candidate_keep_path,
            source_package=source_package,
            extracted_package_dir=extracted_package_dir,
            device_profile_path=device_profile_path,
            device_profile_hash=manifest.get("device_profile_hash"),
            package_id=package_id if isinstance(package_id, str) else None,
            package_sha256=manifest.get("package_sha256"),
            source_trace_sha256=source_trace_sha,
            normalized_trace_sha256=normalized_sha,
            request_sha256=request_sha,
            candidate_event_ids=candidate_ids,
            progress_callback=lambda progress: self._update_replay_progress(run_id, job_id, progress),
        )

    def _write_replay_evidence(self, run_dir: Path, evidence_files: Any) -> list[str]:
        if evidence_files is None:
            return []
        if not isinstance(evidence_files, Mapping):
            raise RunServiceError("adapter evidence_files must be a mapping of relative path -> bytes/str", code="REPLAY_EVIDENCE_INVALID", status_code=400)
        written: list[str] = []
        run_resolved = run_dir.resolve()
        for relative, content in evidence_files.items():
            if not isinstance(relative, str) or not relative:
                raise RunServiceError("adapter evidence path must be a non-empty string", code="REPLAY_EVIDENCE_OUTSIDE_RUN", status_code=400, details={"path": relative})
            if "\r" in relative or "\n" in relative or "\\" in relative or ":" in relative or relative.startswith("/"):
                raise RunServiceError(f"adapter evidence path {relative!r} is unsafe", code="REPLAY_EVIDENCE_OUTSIDE_RUN", status_code=400, details={"path": relative})
            parts = relative.split("/")
            if any(part in ("", ".", "..") for part in parts):
                raise RunServiceError(f"adapter evidence path {relative!r} contains an empty/dot/dotdot segment", code="REPLAY_EVIDENCE_OUTSIDE_RUN", status_code=400, details={"path": relative})
            if relative in REPLAY_PROTECTED_EVIDENCE_PATHS or parts[-1] == REPLAY_RESULT_FILENAME:
                raise RunServiceError(f"adapter evidence path {relative!r} may not overwrite a protected run artifact", code="REPLAY_EVIDENCE_PROTECTED_PATH", status_code=400, details={"path": relative})
            target = (run_dir / Path(*parts)).resolve()
            try:
                target.relative_to(run_resolved)
            except ValueError as exc:
                raise RunServiceError(f"adapter evidence path {relative!r} escapes the run directory", code="REPLAY_EVIDENCE_OUTSIDE_RUN", status_code=400, details={"path": relative}) from exc
            if target.is_dir():
                raise RunServiceError(f"adapter evidence path {relative!r} is a directory", code="REPLAY_EVIDENCE_INVALID", status_code=400, details={"path": relative})
            if isinstance(content, str):
                data = content.encode("utf-8")
            elif isinstance(content, (bytes, bytearray)):
                data = bytes(content)
            else:
                raise RunServiceError(f"adapter evidence {relative!r} must be bytes or str", code="REPLAY_EVIDENCE_INVALID", status_code=400, details={"path": relative})
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                temporary = target.with_name(target.name + ".tmp")
                with temporary.open("wb") as stream:
                    stream.write(data)
                _replace_with_retry(temporary, target)
            except OSError as exc:
                raise RunServiceError(f"cannot write adapter evidence {relative!r}: {exc}", code="REPLAY_EVIDENCE_WRITE_FAILED", status_code=500, details={"path": relative}) from exc
            written.append(relative)
        return written

    def _replay_still_active(self, run_id: str, job_id: Optional[str]) -> bool:
        with self._lock:
            try:
                _run_dir, manifest = self._load_manifest(run_id)
            except RunServiceError:
                return False
            block = manifest.get("replay") if isinstance(manifest.get("replay"), Mapping) else {}
            return manifest.get("state") == "REPLAYING" and block.get("job_id") == job_id

    def _update_replay_progress(self, run_id: str, job_id: Optional[str], progress: Any) -> None:
        try:
            if isinstance(progress, Mapping):
                payload = json.loads(json.dumps(dict(progress), ensure_ascii=False, default=str))
            else:
                payload = {"detail": str(progress)}
        except Exception:
            payload = {"detail": str(progress)}
        with self._lock:
            try:
                run_dir, manifest = self._load_manifest(run_id)
            except RunServiceError:
                return
            block = manifest.get("replay") if isinstance(manifest.get("replay"), Mapping) else {}
            if manifest.get("state") != "REPLAYING" or block.get("job_id") != job_id:
                return
            new_block = dict(block)
            new_block["progress"] = payload
            manifest["replay"] = new_block
            manifest["updated_at"] = self._now()
            try:
                self._write_manifest(run_dir, manifest)
            except OSError:
                return

    def _ensure_replay_worker(self) -> None:
        self._reject_write("start replay worker")
        with self._replay_worker_lock:
            thread = self._replay_worker_thread
            if thread is None or not thread.is_alive():
                thread = threading.Thread(target=self._replay_worker_loop, name="llm-tr-replay-worker", daemon=True)
                self._replay_worker_thread = thread
                thread.start()

    def _replay_worker_loop(self) -> None:
        while True:
            run_id = self._replay_queue.get()
            try:
                if run_id is None:
                    return
                try:
                    self._run_replay_job(run_id)
                except Exception as exc:  # noqa: BLE001 - fail closed, never leave a job silently "successful"
                    try:
                        self._record_replay_worker_error(run_id, exc)
                    except Exception:
                        pass
            finally:
                self._replay_queue.task_done()

    def shutdown_replay_worker(self, timeout: float = 5.0) -> None:
        """Best-effort stop for tests/embedded use; the worker thread is a daemon."""

        with self._replay_worker_lock:
            thread = self._replay_worker_thread
            if thread is None or not thread.is_alive():
                self._replay_worker_thread = None
                return
        self._replay_queue.put(None)
        thread.join(timeout=timeout)
        with self._replay_worker_lock:
            if self._replay_worker_thread is thread:
                self._replay_worker_thread = None

    def _run_replay_job(self, run_id: str) -> None:
        with self._lock:
            run_dir, manifest = self._load_manifest(run_id)
            block = manifest.get("replay") if isinstance(manifest.get("replay"), Mapping) else {}
            if manifest.get("state") != "QUEUED" or block.get("status") != "QUEUED":
                return
            job_id = block.get("job_id")
            adapter = self.replay_adapter
            if adapter is None:
                # Cannot call finalizer while holding the non-reentrant lock; handled below.
                adapter_missing = True
            else:
                adapter_missing = False
        if adapter_missing:
            self._finalize_replay_adapter_error(
                run_id,
                job_id,
                RunServiceError("replay adapter is not configured", code="REPLAY_ADAPTER_NOT_CONFIGURED", status_code=503, run_id=run_id),
            )
            return

        with self._lock:
            run_dir, manifest = self._load_manifest(run_id)
            block = manifest.get("replay") if isinstance(manifest.get("replay"), Mapping) else {}
            if manifest.get("state") != "QUEUED" or block.get("status") != "QUEUED" or block.get("job_id") != job_id:
                return
            self._advance(
                manifest,
                "REPLAYING",
                f"replay worker started job {job_id} with adapter {adapter.name} (kind={adapter.kind}, is_mock={adapter.is_mock})",
                extra={"job_id": job_id, "adapter": adapter.name},
            )
            manifest["replay_started"] = True
            manifest["offline_only"] = False
            manifest["status"] = "replay_running"
            new_block = dict(block)
            new_block.update(
                {
                    "status": "REPLAYING",
                    "started_at": self._now(),
                    "progress": {"stage": "starting", "job_id": job_id},
                }
            )
            manifest["replay"] = new_block
            manifest["updated_at"] = self._now()
            self._write_manifest(run_dir, manifest)
            manifest_snapshot = json.loads(json.dumps(manifest))

        try:
            request = self._build_replay_request(run_id, run_dir, manifest_snapshot, job_id)
            adapter_result = adapter.replay(request)
        except Exception as exc:  # noqa: BLE001 - adapter failure must be recorded, not faked
            self._finalize_replay_adapter_error(run_id, job_id, exc)
            return

        raw_result: Any = None
        evidence_files: Any = {}
        metadata: dict[str, Any] = {}
        if isinstance(adapter_result, ReplayAdapterResult):
            raw_result = adapter_result.result
            evidence_files = adapter_result.evidence_files
            metadata = dict(adapter_result.metadata or {})
        elif isinstance(adapter_result, Mapping) and "result" in adapter_result and "schema_version" not in adapter_result:
            raw_result = adapter_result.get("result")
            evidence_files = adapter_result.get("evidence_files") or {}
            metadata = dict(adapter_result.get("metadata") or {})
        elif isinstance(adapter_result, Mapping):
            raw_result = adapter_result
        elif hasattr(adapter_result, "result"):
            raw_result = getattr(adapter_result, "result")
            evidence_files = getattr(adapter_result, "evidence_files", {}) or {}
            metadata = dict(getattr(adapter_result, "metadata", {}) or {})
        else:
            self._finalize_replay_invalid(
                run_id,
                job_id,
                errors=[
                    {
                        "code": "REPLAY_ADAPTER_RESULT_INVALID",
                        "message": f"adapter returned unsupported result object of type {type(adapter_result).__name__}",
                    }
                ],
                metadata=metadata,
            )
            return

        if not self._replay_still_active(run_id, job_id):
            return
        try:
            self._write_replay_evidence(run_dir, evidence_files)
        except RunServiceError as exc:
            self._finalize_replay_invalid(
                run_id,
                job_id,
                errors=[{"code": exc.code, "message": str(exc), "details": exc.details}],
                metadata=metadata,
                raw_result=raw_result,
            )
            return

        if not self._replay_still_active(run_id, job_id):
            return
        with self._lock:
            _run_dir, current_manifest = self._load_manifest(run_id)
            current_block = current_manifest.get("replay") if isinstance(current_manifest.get("replay"), Mapping) else {}
            if current_manifest.get("state") != "REPLAYING" or current_block.get("job_id") != job_id:
                return
            manifest_for_validation = json.loads(json.dumps(current_manifest))
        oracle_allowed = bool((manifest_for_validation.get("replay") or {}).get("oracle_verdict_allowed", False)) and not self._adapter_is_mock(manifest_for_validation)
        require_profile = bool((manifest_for_validation.get("replay") or {}).get("require_device_profile", False))
        validation = replay_validation.validate_replay_result(
            raw_result,
            run_dir=run_dir,
            manifest=manifest_for_validation,
            run_id=run_id,
            expected_device_profile_hash=manifest_for_validation.get("device_profile_hash"),
            allow_oracle_verdict=oracle_allowed,
            require_device_profile=require_profile,
        )
        if not validation.get("valid"):
            self._finalize_replay_invalid(run_id, job_id, validation=validation, metadata=metadata, raw_result=raw_result)
            return
        self._finalize_replay_success(run_id, job_id, raw_result=raw_result, validation=validation, metadata=metadata)

    def _finalize_replay_success(self, run_id: str, job_id: Optional[str], *, raw_result: Mapping[str, Any], validation: Mapping[str, Any], metadata: Mapping[str, Any]) -> None:
        with self._lock:
            run_dir, manifest = self._load_manifest(run_id)
            block = manifest.get("replay") if isinstance(manifest.get("replay"), Mapping) else {}
            if manifest.get("state") != "REPLAYING" or block.get("job_id") != job_id:
                return  # recovered/interrupted by another process: discard stale result
            evidence_request_value: Any = None
            evidence_obj = raw_result.get("evidence") if isinstance(raw_result, Mapping) else None
            if isinstance(evidence_obj, Mapping):
                evidence_request_value = evidence_obj.get("request")
            try:
                result_sha = _write_json_lf(run_dir / REPLAY_RESULT_FILENAME, raw_result)
                result_bytes = (run_dir / REPLAY_RESULT_FILENAME).stat().st_size
            except OSError as exc:
                self._apply_replay_invalid_locked(
                    run_dir,
                    manifest,
                    job_id,
                    errors=[{"code": "REPLAY_RESULT_WRITE_FAILED", "message": f"cannot write replay-result-1.json: {exc}"}],
                    metadata=metadata,
                    evidence_request=evidence_request_value,
                )
                return
            execution_status = raw_result.get("execution_status")
            oracle_status = raw_result.get("oracle_status")
            target_reproduced = raw_result.get("target_reproduced")
            replay_status = "COMPLETED" if execution_status == "COMPLETED" else "EXECUTION_FAILED"
            device_started = bool(metadata.get("device_started", False))
            real_model_called = bool(metadata.get("real_model_called", False))
            self._advance(
                manifest,
                "VERDICT",
                f"replay finished: execution_status={execution_status}, oracle_status={oracle_status}, target_reproduced={target_reproduced}, replay.status={replay_status}",
                extra={"job_id": job_id, "execution_status": execution_status, "oracle_status": oracle_status, "target_reproduced": target_reproduced},
            )
            manifest["replay_started"] = True
            manifest["offline_only"] = False
            manifest["status"] = "ok" if replay_status == "COMPLETED" and execution_status == "COMPLETED" else "replay_failed"
            manifest["device_started"] = device_started
            # LT-WO-21B: the replay stage must not overwrite the reducer-stage
            # real_model_called flag; merge (OR) so an already-recorded real
            # reducer call survives a successful replay backfill.
            manifest["real_model_called"] = bool(manifest.get("real_model_called", False)) or real_model_called
            manifest["replay_result_path"] = REPLAY_RESULT_FILENAME
            new_block = dict(block)
            progress = metadata.get("progress")
            new_block.update(
                {
                    "status": replay_status,
                    "execution_status": execution_status,
                    "oracle_status": oracle_status,
                    "target_reproduced": target_reproduced,
                    "verdict": self._derive_verdict(replay_status, execution_status, oracle_status, target_reproduced, True),
                    "result_path": REPLAY_RESULT_FILENAME,
                    "result_sha256": result_sha,
                    "result_bytes": result_bytes,
                    "validation": {
                        "valid": True,
                        "status": "PASS",
                        "checks": validation.get("checks", []),
                        "errors": [],
                        "warnings": validation.get("warnings", []),
                        "evidence_checked": validation.get("evidence_checked", []),
                        "contract": validation.get("contract"),
                    },
                    "errors": [],
                    "finished_at": self._now(),
                    "progress": progress if isinstance(progress, Mapping) else {"stage": "finished", "execution_status": execution_status},
                    "adapter_metadata": dict(metadata),
                }
            )
            manifest["replay"] = new_block
            new_block["request_binding"] = self._replay_request_binding(run_dir, manifest, evidence_request=evidence_request_value)
            manifest["updated_at"] = self._now()
            manifest["artifacts"] = self._artifact_map(run_dir, run_id)
            self._write_manifest(run_dir, manifest)

    def _apply_replay_invalid_locked(
        self,
        run_dir: Path,
        manifest: dict[str, Any],
        job_id: Optional[str],
        *,
        errors: list[dict[str, Any]],
        metadata: Mapping[str, Any],
        validation: Optional[Mapping[str, Any]] = None,
        evidence_request: Any = None,
    ) -> None:
        block = manifest.get("replay") if isinstance(manifest.get("replay"), Mapping) else {}
        if manifest.get("state") != "REPLAYING" or block.get("job_id") != job_id:
            return
        stale = run_dir / REPLAY_RESULT_FILENAME
        if stale.is_file():
            try:
                stale.unlink()
            except OSError:
                pass
        codes = [str(error.get("code")) for error in errors if isinstance(error, Mapping) and error.get("code")]
        self._advance(
            manifest,
            "VERDICT",
            f"replay result rejected (replay.status=INVALID_RESULT; no replay-result-1.json written): {', '.join(codes[:6]) or 'invalid result'}",
            extra={"job_id": job_id, "execution_status": None, "oracle_status": "NOT_EVALUABLE", "target_reproduced": None},
        )
        manifest["replay_started"] = True
        manifest["offline_only"] = False
        manifest["status"] = "replay_invalid_result"
        manifest["device_started"] = bool(metadata.get("device_started", False))
        # LT-WO-21B: preserve the reducer-stage real_model_called flag through an
        # invalid replay result; merge (OR) instead of replacing it with the
        # replay metadata value.
        manifest["real_model_called"] = bool(manifest.get("real_model_called", False)) or bool(metadata.get("real_model_called", False))
        manifest["replay_result_path"] = None
        new_block = dict(block)
        validation_payload = dict(validation) if isinstance(validation, Mapping) else {
            "valid": False,
            "status": "FAIL",
            "errors": errors,
            "checks": [],
            "warnings": [],
            "contract": {"schema": "contracts/replay-result-1.schema.json", "schema_version": "replay-result-1"},
        }
        new_block.update(
            {
                "status": "INVALID_RESULT",
                "execution_status": None,
                "oracle_status": "NOT_EVALUABLE",
                "target_reproduced": None,
                "verdict": self._derive_verdict("INVALID_RESULT"),
                "result_path": None,
                "result_sha256": None,
                "result_bytes": None,
                "validation": validation_payload,
                "errors": errors,
                "finished_at": self._now(),
                "progress": {"stage": "finished", "execution_status": "INVALID_RESULT"},
                "adapter_metadata": dict(metadata),
            }
        )
        manifest["replay"] = new_block
        new_block["request_binding"] = self._replay_request_binding(run_dir, manifest, evidence_request=evidence_request)
        manifest["errors"].append(
            {
                "stage": "replay_validation",
                "code": "REPLAY_RESULT_INVALID",
                "message": "adapter result failed replay-result-1 validation; replay.status=INVALID_RESULT and no replay-result-1.json was written",
                "details": {"error_codes": codes, "errors": errors},
            }
        )
        manifest["updated_at"] = self._now()
        manifest["artifacts"] = self._artifact_map(run_dir, run_id=run_dir.name)
        self._write_manifest(run_dir, manifest)

    def _finalize_replay_invalid(
        self,
        run_id: str,
        job_id: Optional[str],
        *,
        validation: Optional[Mapping[str, Any]] = None,
        errors: Optional[list[dict[str, Any]]] = None,
        metadata: Optional[Mapping[str, Any]] = None,
        raw_result: Any = None,
    ) -> None:
        evidence_request: Any = None
        if isinstance(raw_result, Mapping):
            evidence_obj = raw_result.get("evidence")
            if isinstance(evidence_obj, Mapping):
                evidence_request = evidence_obj.get("request")
        with self._lock:
            run_dir, manifest = self._load_manifest(run_id)
            effective_errors = list(errors or (validation or {}).get("errors") or [])
            if not effective_errors:
                effective_errors = [{"code": "REPLAY_RESULT_INVALID", "message": "adapter result failed replay-result-1 validation"}]
            self._apply_replay_invalid_locked(
                run_dir,
                manifest,
                job_id,
                errors=effective_errors,
                metadata=metadata or {},
                validation=validation,
                evidence_request=evidence_request,
            )

    def _finalize_replay_adapter_error(self, run_id: str, job_id: Optional[str], exc: Exception) -> None:
        with self._lock:
            try:
                run_dir, manifest = self._load_manifest(run_id)
            except RunServiceError:
                return
            block = manifest.get("replay") if isinstance(manifest.get("replay"), Mapping) else {}
            if manifest.get("state") != "REPLAYING" or block.get("job_id") != job_id:
                return
            code = str(getattr(exc, "code", "REPLAY_ADAPTER_ERROR") or "REPLAY_ADAPTER_ERROR")
            cause_details = getattr(exc, "details", None)
            if not isinstance(cause_details, Mapping):
                cause_details = None
            # A real LocalReplayAdapter can report that the device child process
            # had already been started before failing; keep that flag truthful.
            device_started = bool(getattr(exc, "device_started", False))
            error = {
                "code": "REPLAY_ADAPTER_ERROR",
                "message": f"replay adapter raised {type(exc).__name__}: {exc}",
                "error_type": type(exc).__name__,
                "cause_code": code,
                "device_started": device_started,
            }
            if cause_details:
                error["cause_details"] = dict(cause_details)
            self._advance(
                manifest,
                "VERDICT",
                f"replay adapter error: {type(exc).__name__} ({code}); replay.status=ADAPTER_ERROR (no replay-result-1.json)",
                extra={"job_id": job_id, "execution_status": None, "oracle_status": "NOT_EVALUABLE", "target_reproduced": None},
            )
            manifest["replay_started"] = True
            manifest["offline_only"] = False
            manifest["status"] = "replay_adapter_error"
            manifest["device_started"] = device_started
            # LT-WO-21B: an adapter error must not reset an already-recorded
            # real reducer call to false; keep the existing reducer-stage flag.
            manifest["real_model_called"] = bool(manifest.get("real_model_called", False))
            manifest["replay_result_path"] = None
            stale = run_dir / REPLAY_RESULT_FILENAME
            if stale.is_file():
                try:
                    stale.unlink()
                except OSError:
                    pass
            new_block = dict(block)
            new_block.update(
                {
                    "status": "ADAPTER_ERROR",
                    "execution_status": None,
                    "oracle_status": "NOT_EVALUABLE",
                    "target_reproduced": None,
                    "verdict": self._derive_verdict("ADAPTER_ERROR"),
                    "result_path": None,
                    "result_sha256": None,
                    "result_bytes": None,
                    "validation": {"valid": False, "status": "FAIL", "errors": [error], "checks": [], "warnings": []},
                    "errors": [error],
                    "finished_at": self._now(),
                    "progress": {"stage": "finished", "execution_status": "ADAPTER_ERROR", "cause_code": code},
                    "adapter_metadata": {
                        "device_started": device_started,
                        "real_model_called": False,
                        "error_type": type(exc).__name__,
                        "cause_code": code,
                        "details": dict(cause_details) if cause_details else {},
                    },
                }
            )
            manifest["replay"] = new_block
            new_block["request_binding"] = self._replay_request_binding(run_dir, manifest)
            manifest["errors"].append(
                {
                    "stage": "replay",
                    "code": "REPLAY_ADAPTER_ERROR",
                    "message": error["message"],
                    "details": {"error_type": type(exc).__name__, "cause_code": code, "device_started": device_started},
                }
            )
            manifest["updated_at"] = self._now()
            manifest["artifacts"] = self._artifact_map(run_dir, run_id)
            self._write_manifest(run_dir, manifest)

    def _record_replay_worker_error(self, run_id: str, exc: Exception) -> None:
        """Last-resort fail-closed handler for unexpected worker errors.

        Handles both states a dequeued job can be in: REPLAYING (normal transition
        QUEUED→REPLAYING already happened) and the rare QUEUED case where the
        worker raised before it could start the job.  In the QUEUED case the job
        is terminalized directly as ``ADAPTER_ERROR`` with ``failed_from=QUEUED``
        (no fake REPLAYING / replay_started, no replay-result-1.json), so it can
        never remain silently stuck in QUEUED while the process keeps running.
        """

        with self._lock:
            try:
                run_dir, manifest = self._load_manifest(run_id)
            except RunServiceError:
                return
            block = manifest.get("replay") if isinstance(manifest.get("replay"), Mapping) else {}
            state = manifest.get("state")
            if state not in ("QUEUED", "REPLAYING"):
                return
            job_id = block.get("job_id")
            if not job_id:
                return
            now = self._now()
            error = {
                "code": "REPLAY_ADAPTER_ERROR",
                "message": f"unexpected replay worker error {type(exc).__name__}: {exc}",
                "error_type": type(exc).__name__,
                "failed_from": state,
            }
            if state == "QUEUED":
                # The job was dequeued but failed before REPLAYING; record a
                # fail-closed terminal state without inventing a REPLAYING step.
                manifest["state"] = "VERDICT"
                manifest["state_history"].append(
                    {
                        "state": "VERDICT",
                        "at": now,
                        "detail": "replay worker error before job start; QUEUED → VERDICT fail-closed (replay.status=ADAPTER_ERROR; no replay-result-1.json)",
                        "failed_from": "QUEUED",
                        "job_id": job_id,
                    }
                )
                manifest["reserved_states_entered"] = True
                manifest["replay_started"] = False
            else:
                self._advance(
                    manifest,
                    "VERDICT",
                    f"replay worker error: {type(exc).__name__}; replay.status=ADAPTER_ERROR",
                    extra={"job_id": job_id, "execution_status": None, "oracle_status": "NOT_EVALUABLE", "target_reproduced": None},
                )
                manifest["replay_started"] = True
            manifest["offline_only"] = False
            manifest["status"] = "replay_adapter_error"
            manifest["replay_result_path"] = None
            stale_result = run_dir / REPLAY_RESULT_FILENAME
            if stale_result.is_file():
                try:
                    stale_result.unlink()
                except OSError:
                    pass
            new_block = dict(block)
            new_block.update(
                {
                    "status": "ADAPTER_ERROR",
                    "execution_status": None,
                    "oracle_status": "NOT_EVALUABLE",
                    "target_reproduced": None,
                    "verdict": self._derive_verdict("ADAPTER_ERROR"),
                    "result_path": None,
                    "result_sha256": None,
                    "result_bytes": None,
                    "validation": {"valid": False, "status": "FAIL", "errors": [error], "checks": [], "warnings": []},
                    "errors": [error],
                    "finished_at": now,
                    "progress": {"stage": "finished", "execution_status": "ADAPTER_ERROR", "failed_from": state},
                }
            )
            manifest["replay"] = new_block
            manifest["errors"].append(
                {"stage": "replay", "code": "REPLAY_ADAPTER_ERROR", "message": error["message"], "details": {"error_type": type(exc).__name__, "failed_from": state}}
            )
            manifest["updated_at"] = now
            manifest["artifacts"] = self._artifact_map(run_dir, run_id)
            self._write_manifest(run_dir, manifest)

    def _mark_replay_interrupted(self, run_dir: Path, manifest: dict[str, Any], *, recovered_from: str) -> None:
        """Fail-closed recovery for a job left QUEUED/REPLAYING by a previous process."""

        run_id = str(manifest.get("run_id") or run_dir.name)
        now = self._now()
        block = manifest.get("replay") if isinstance(manifest.get("replay"), Mapping) else {}
        job_id = block.get("job_id")
        was_replaying = recovered_from == "REPLAYING"
        execution_status = "INFRA_ERROR" if was_replaying else None
        error = {
            "code": "REPLAY_INTERRUPTED",
            "message": f"process restarted while replay job was {recovered_from}; job marked interrupted (fail-closed) and is never treated as success",
            "recovered_from": recovered_from,
            "job_id": job_id,
        }
        entry: dict[str, Any] = {
            "state": "VERDICT",
            "at": now,
            "detail": f"recovered interrupted replay job after process restart (was {recovered_from}); replay.status=INTERRUPTED; no replay-result-1.json",
            "recovered_from": recovered_from,
            "job_id": job_id,
        }
        manifest["state"] = "VERDICT"
        manifest["updated_at"] = now
        manifest["state_history"].append(entry)
        manifest["reserved_states_entered"] = True
        manifest["offline_only"] = False
        manifest["status"] = "replay_interrupted"
        manifest["replay_started"] = bool(was_replaying or manifest.get("replay_started", False))
        manifest["replay_result_path"] = None
        orphan = (run_dir / REPLAY_RESULT_FILENAME).is_file()
        new_block = dict(block)
        new_block.update(
            {
                "status": "INTERRUPTED",
                "execution_status": execution_status,
                "oracle_status": "NOT_EVALUABLE",
                "target_reproduced": None,
                "verdict": self._derive_verdict("INTERRUPTED", execution_status, "NOT_EVALUABLE", None, False),
                "result_path": None,
                "result_sha256": None,
                "result_bytes": None,
                "validation": {"valid": False, "status": "FAIL", "errors": [error], "checks": [], "warnings": []},
                "errors": [error],
                "finished_at": now,
                "progress": {"stage": "interrupted", "recovered_from": recovered_from, "job_id": job_id},
                "orphan_result_file": orphan,
            }
        )
        manifest["replay"] = new_block
        new_block["request_binding"] = self._replay_request_binding(run_dir, manifest)
        manifest.setdefault("errors", []).append(
            {"stage": "replay_recovery", "code": "REPLAY_INTERRUPTED", "message": error["message"], "details": {"recovered_from": recovered_from, "job_id": job_id}}
        )
        manifest["artifacts"] = self._artifact_map(run_dir, run_id)
        self._write_manifest(run_dir, manifest)

    def _recover_interrupted_replay_jobs(self) -> int:
        """Mark QUEUED/REPLAYING jobs from an earlier process as interrupted (fail-closed)."""

        if self.read_only:
            return 0
        if not self.runs_root.is_dir():
            return 0
        recovered = 0
        for child in sorted(self.runs_root.iterdir(), key=lambda path: path.name):
            if not child.is_dir():
                continue
            try:
                manifest = _read_json(child / "manifest.json")
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(manifest, Mapping) or manifest.get("schema") != RUN_MANIFEST_SCHEMA:
                continue
            state = manifest.get("state")
            if state not in ("QUEUED", "REPLAYING"):
                continue
            with self._lock:
                try:
                    run_dir, current = self._load_manifest(child.name)
                except RunServiceError:
                    continue
                if current.get("state") not in ("QUEUED", "REPLAYING"):
                    continue
                self._mark_replay_interrupted(run_dir, current, recovered_from=str(current.get("state")))
                recovered += 1
        return recovered

    def enqueue_replay(self, run_id: str) -> dict[str, Any]:
        """Accept a replay job only for a VALIDATED run; 202-style payload."""

        self._reject_write("enqueue replay")
        with self._lock:
            run_dir, manifest = self._load_manifest(run_id)
            state = manifest.get("state")
            block = manifest.get("replay") if isinstance(manifest.get("replay"), Mapping) else {}
            if state == "VALIDATED":
                if manifest.get("graph_generated") is False:
                    raise RunServiceError(
                        "raw-trace ablation runs have no graph.json; device replay is fail-closed for this ablation mode",
                        code="RAW_TRACE_REPLAY_UNSUPPORTED",
                        status_code=409,
                        run_id=run_id,
                    )
                if self.replay_adapter is None:
                    raise RunServiceError(
                        "no replay adapter is configured; LT-WO-11A never performs device operations implicitly and requires a replay adapter (LT-WO-11B hook)",
                        code="REPLAY_ADAPTER_NOT_CONFIGURED",
                        status_code=503,
                        run_id=run_id,
                    )
                if not manifest.get("device_profile_hash"):
                    raise RunServiceError(
                        "replay requires a frozen device_profile_hash on the run; server-sample runs have no device profile (use a validated uploaded-package run)",
                        code="REPLAY_DEVICE_PROFILE_REQUIRED",
                        status_code=409,
                        run_id=run_id,
                        details={"device_profile_hash": manifest.get("device_profile_hash")},
                    )
                # LT-WO-11C: fail closed on a tampered/missing backend root
                # request before enqueue, and record its hash separately from
                # the device child request (evidence.request -> replay/request.json).
                root_request_sha = self._require_root_request_for_enqueue(run_dir, manifest)
                adapter_info = adapter_metadata(self.replay_adapter)
                oracle_allowed = bool(self.allow_oracle_verdict) and not bool(getattr(self.replay_adapter, "is_mock", True))
                require_profile = bool(getattr(self.replay_adapter, "requires_device_profile_evidence", False))
                job_id = "replay-" + secrets.token_hex(6)
                attempt = int(block.get("attempt") or 0) + 1
                self._advance(
                    manifest,
                    "QUEUED",
                    f"replay enqueued: adapter={adapter_info['name']} (kind={adapter_info['kind']}, is_mock={adapter_info['is_mock']}), job_id={job_id}",
                    extra={"job_id": job_id, "adapter": adapter_info["name"]},
                )
                manifest["offline_only"] = False
                manifest["replay_started"] = False
                manifest["offline_pipeline_status"] = manifest.get("status")
                manifest["status"] = "replay_queued"
                manifest["replay_result_path"] = None
                new_block = self._replay_block()
                new_block.update(
                    {
                        "status": "QUEUED",
                        "adapter": adapter_info,
                        "job_id": job_id,
                        "attempt": attempt,
                        "queued_at": self._now(),
                        "oracle_verdict_allowed": oracle_allowed,
                        "require_device_profile": require_profile,
                        "root_request_sha256": root_request_sha,
                        "progress": {"stage": "queued", "job_id": job_id},
                    }
                )
                manifest["replay"] = new_block
                new_block["request_binding"] = self._replay_request_binding(run_dir, manifest)
                manifest["updated_at"] = self._now()
                self._write_manifest(run_dir, manifest)
                self._ensure_replay_worker()
                self._replay_queue.put(run_id)
                return {
                    "accepted": True,
                    "queued": True,
                    "run_id": run_id,
                    "state": "QUEUED",
                    "job_id": job_id,
                    "adapter": adapter_info,
                    "replay": json.loads(json.dumps(new_block)),
                    "links": self._links(run_id),
                }
            if state in ("QUEUED", "REPLAYING"):
                raise RunServiceError(
                    f"replay job is already {state}; duplicate enqueue rejected",
                    code="REPLAY_ALREADY_ACTIVE",
                    status_code=409,
                    run_id=run_id,
                    details={"state": state, "job_id": block.get("job_id"), "replay_status": block.get("status")},
                )
            if state == "VERDICT":
                raise RunServiceError(
                    "replay already finished for this run; create a new run to replay again",
                    code="REPLAY_ALREADY_FINISHED",
                    status_code=409,
                    run_id=run_id,
                    details={"state": state, "replay_status": block.get("status"), "verdict": block.get("verdict")},
                )
            raise RunServiceError(
                f"run state {state!r} is not VALIDATED; replay can only be enqueued after deterministic validation",
                code="RUN_NOT_VALIDATED",
                status_code=409,
                run_id=run_id,
                details={"state": state, "required_state": "VALIDATED"},
            )

    def get_replay_result(self, run_id: str) -> dict[str, Any]:
        """Return a validated replay-result-1, or a precise 409 error when unavailable."""

        run_dir, manifest = self._load_manifest(run_id)
        view = self._replay_view(run_dir, manifest, run_id)
        if view["is_replay_result"] and view["result"] is not None:
            return view["result"]
        summary = view["summary"]
        state = manifest.get("state")
        result_file = run_dir / REPLAY_RESULT_FILENAME
        details: dict[str, Any] = {
            "run_id": run_id,
            "state": state,
            "replay_status": summary.get("status"),
            "verdict": summary.get("verdict"),
            "errors": view.get("result_errors") or summary.get("errors") or [],
            "validation": view.get("validation"),
        }
        if isinstance(manifest.get("replay_result_path"), str) and result_file.is_file():
            raise RunServiceError(
                "replay-result-1.json exists but failed validation; it is not exposed",
                code="REPLAY_RESULT_INVALID",
                status_code=409,
                run_id=run_id,
                details=details,
            )
        if state in OFFLINE_PROGRESS_STATES or state in ("QUEUED", "REPLAYING"):
            raise RunServiceError(
                f"replay-result-1 is not ready (state={state}, replay_status={summary.get('status')})",
                code="REPLAY_NOT_COMPLETED",
                status_code=409,
                run_id=run_id,
                details=details,
            )
        raise RunServiceError(
            f"no valid replay-result-1 is available (state={state}, replay_status={summary.get('status')})",
            code="REPLAY_RESULT_UNAVAILABLE",
            status_code=409,
            run_id=run_id,
            details=details,
        )

    def create_run(self, payload: CreateRunInput) -> dict[str, Any]:
        """Validate the request, create the run directory and execute the offline pipeline serially."""

        self._reject_write("create run")
        configured_adapter = self._reduction_adapter
        configured_k2r = self._k2r_adapter
        if configured_k2r is None and configured_adapter is not None and str(getattr(configured_adapter, "kind", "")) == "k2r":
            configured_k2r = configured_adapter
        configured_kind = str(getattr(configured_adapter, "kind", "none")) if configured_adapter is not None else "none"
        configured_real = configured_adapter is not None and not bool(getattr(configured_adapter, "is_mock", True))
        real_available = bool(configured_real and configured_kind == "real-model" and self.allow_real_reduction)
        k2r_available = bool(
            configured_k2r is not None
            and not bool(getattr(configured_k2r, "is_mock", True))
            and str(getattr(configured_k2r, "kind", "")) == "k2r"
            and self.allow_k2r_reduction
        )
        # Test-only dependency injection compatibility: a mock/stub adapter
        # injected directly into RunService can serve direct-service callers that
        # omit reduction_adapter (legacy tests).  It is never reachable through
        # the platform API/CLI/UI: those reject omitted/mock methods before a run
        # is created, and a production app injects no mock adapter.
        legacy_test_mock_injected = bool(
            configured_adapter is not None
            and bool(getattr(configured_adapter, "is_mock", False)) is True
            and not self.allow_real_reduction
            and not self.allow_k2r_reduction
        )
        with self._lock:
            note = payload.note.strip() if isinstance(payload.note, str) and payload.note.strip() else None
            run_id = self._resolve_run_id(payload.run_id)
            if (self.runs_root / run_id).exists():
                raise RunServiceError(
                    f"run_id {run_id!r} already exists; choose another run_id",
                    code="RUN_ID_EXISTS",
                    status_code=409,
                    run_id=run_id,
                )

            if payload.package_id is not None:
                config = self._package_config(payload.package_id, payload.trace_id)
                anchors = self._normalize_anchors(payload.anchors, normalized_path=Path(config["normalized_path"]))
            else:
                self._check_inputs_exist()
                config = self._server_sample_config(payload.trace_id)
                anchors = self._normalize_anchors(payload.anchors)
            trace_id = config["trace_id"]
            source = config["source"]

            requested_raw = payload.reduction_adapter
            ablation_raw = payload.ablation
            ablation_requested = ablation_raw is not None
            if ablation_requested:
                ablation_norm = str(ablation_raw).strip().lower()
                if ablation_norm != reducer.RAW_ABLATION_NAME:
                    raise RunServiceError(
                        f"ablation must be {reducer.RAW_ABLATION_NAME!r} when provided",
                        code="INVALID_ABLATION",
                        status_code=400,
                        details={"allowed_ablations": [reducer.RAW_ABLATION_NAME]},
                    )
            allowed_reduction_adapters = ["real-model", "k2r", "real-model-raw"]
            reduction_selection = "explicit"
            if requested_raw is None and not ablation_requested:
                if legacy_test_mock_injected:
                    requested_raw = "mock"
                    reduction_selection = "legacy_test_stub"
                else:
                    raise RunServiceError(
                        "reduction_adapter is required for every run; select 'real-model', 'real-model-raw' or 'k2r' explicitly (mock is removed from platform methods)",
                        code="REDUCTION_METHOD_REQUIRED",
                        status_code=400,
                        details={
                            "allowed": allowed_reduction_adapters,
                            "default_reduction_adapter": None,
                            "mock_removed": True,
                        },
                    )
            requested_reduction = str(requested_raw).strip().lower() if requested_raw is not None else "real-model-raw"
            if requested_reduction == "mock":
                if legacy_test_mock_injected and payload.reduction_adapter is None:
                    pass
                else:
                    raise RunServiceError(
                        "reduction_adapter='mock' has been removed from platform methods; use 'real-model', 'real-model-raw' or 'k2r'",
                        code="INVALID_REDUCTION_ADAPTER",
                        status_code=400,
                        details={
                            "allowed": allowed_reduction_adapters,
                            "default_reduction_adapter": None,
                            "mock_removed": True,
                        },
                    )
            if ablation_requested:
                if requested_raw is not None and requested_reduction not in ("real-model", "real-model-raw"):
                    raise RunServiceError(
                        "ablation='raw_trace_no_graph' requires reduction_adapter 'real-model' or 'real-model-raw'",
                        code="INVALID_ABLATION",
                        status_code=400,
                        details={"ablation": reducer.RAW_ABLATION_NAME, "requested_reduction_adapter": requested_reduction},
                    )
                requested_reduction = "real-model-raw"
            if requested_reduction not in allowed_reduction_adapters and requested_reduction != "mock":
                raise RunServiceError(
                    "reduction_adapter must be one of 'real-model', 'k2r' or 'real-model-raw'",
                    code="INVALID_REDUCTION_ADAPTER",
                    status_code=400,
                    details={"allowed": allowed_reduction_adapters, "default_reduction_adapter": None},
                )
            real_reduction = requested_reduction in ("real-model", "real-model-raw")
            raw_ablation = requested_reduction == "real-model-raw"
            k2r_reduction = requested_reduction == "k2r"
            legacy_mock_reduction = requested_reduction == "mock"
            if real_reduction and not real_available:
                # LT-22/LT-30/LT-31: per-run real-model or raw-trace ablation selection
                # is fail-closed unless the backend was explicitly opted in; refused
                # before any run directory/artifact exists.
                raise RunServiceError(
                    "real-model reduction requested but this backend is not opted in for real-model reduction; refusing (fail-closed, no fallback)",
                    code="REAL_REDUCTION_NOT_AUTHORIZED",
                    status_code=400,
                    details={
                        "requested_reduction_adapter": requested_reduction,
                        "ablation": reducer.RAW_ABLATION_NAME if raw_ablation else None,
                        "real_reduction_available": False,
                        "default_reduction_adapter": None,
                        "hint": "start backend with explicit --reduction-adapter real-model --allow-real-reduction",
                    },
                )
            if k2r_reduction and not k2r_available:
                raise RunServiceError(
                    "K2R reduction requested but this backend is not opted in for the K2R reducer; refusing (fail-closed, no fallback)",
                    code="K2R_REDUCTION_NOT_AUTHORIZED",
                    status_code=400,
                    details={
                        "requested_reduction_adapter": "k2r",
                        "k2r_available": False,
                        "default_reduction_adapter": None,
                        "hint": "start backend with explicit --reduction-adapter k2r --allow-k2r-reduction (existing Kea2Reducer script, no LLM)",
                    },
                )
            reduction_adapter = (
                configured_adapter if (real_reduction or legacy_mock_reduction) else configured_k2r
            )
            reduction_model = getattr(reduction_adapter, "model", None) if reduction_adapter is not None else None
            k2r_info: Optional[dict[str, Any]] = None
            if k2r_reduction and reduction_adapter is not None:
                info_getter = getattr(reduction_adapter, "info", None)
                raw_info = info_getter() if callable(info_getter) else {}
                if isinstance(raw_info, Mapping):
                    k2r_info = {key: raw_info.get(key) for key in ("name", "kind", "provider", "model", "version", "algorithm", "source_script", "source_script_sha256", "device_serial")}

            provenance = {
                "source": source,
                "package_id": config["package_id"],
                "package_sha256": config["package_sha256"],
                "device_profile_hash": config["device_profile_hash"],
                "normalized_sha256": config["normalized_sha256"],
                "source_map_sha256": config["source_map_sha256"],
                "source_package": config["source_package"],
            }

            self.runs_root.mkdir(parents=True, exist_ok=True)
            run_dir = self.runs_root / run_id
            try:
                run_dir.mkdir(exist_ok=False)
            except FileExistsError as exc:
                raise RunServiceError(
                    f"run_id {run_id!r} already exists; choose another run_id",
                    code="RUN_ID_EXISTS",
                    status_code=409,
                    run_id=run_id,
                ) from exc

            created_at = self._now()
            request_obj = {
                "schema": RUN_REQUEST_SCHEMA,
                "run_id": run_id,
                "trace_id": trace_id,
                "source": source,
                "package_id": config["package_id"],
                "package_sha256": config["package_sha256"],
                "device_profile_hash": config["device_profile_hash"],
                "normalized_sha256": config["normalized_sha256"],
                "source_map_sha256": config["source_map_sha256"],
                "anchors": anchors,
                "note": note,
                "reduction_adapter": requested_reduction,
                "ablation": reducer.RAW_ABLATION_NAME if raw_ablation else None,
                "server_resolved": {
                    "source": source,
                    "package_id": config["package_id"],
                    "package_sha256": config["package_sha256"],
                    "device_profile_hash": config["device_profile_hash"],
                    "normalized_trace": _display_path(Path(config["normalized_path"])),
                    "normalized_sha256": config["normalized_sha256"],
                    "source_map": _display_path(Path(config["source_map_path"])),
                    "source_map_sha256": config["source_map_sha256"],
                    "canonical": _display_path(Path(config["canonical_path"])),
                    "contract": _display_path(self.contract_path),
                    "source_package": str(config["source_package"] or ""),
                    "organized_dir": config["organized_dir"],
                    "adapter": (
                        "k2r" if k2r_reduction else ("real-model-raw" if raw_ablation else ("real-model" if real_reduction else "mock"))
                    ),
                    "reduction_adapter": requested_reduction,
                    "reduction_selection": reduction_selection,
                    "reduction_default": None,
                    "reduction_model": reduction_model,
                    "ablation": reducer.RAW_ABLATION_NAME if raw_ablation else None,
                    "graph_generated": not raw_ablation,
                    "llm_called": bool(real_reduction),
                    "offline_only": True,
                    "device_adapter": False,
                    "real_model": bool(real_reduction),
                },
                "received_at": created_at,
            }
            manifest = self._new_manifest(run_id, trace_id, created_at)
            manifest["reduction"] = {
                "requested": requested_reduction,
                "effective": requested_reduction,
                "selection": reduction_selection,
                "default": None,
                "model": reduction_model,
                "mock": bool(legacy_mock_reduction),
                "real_reduction_available": real_available,
                "k2r_available": k2r_available,
                "ablation": reducer.RAW_ABLATION_NAME if raw_ablation else None,
                "mode": "raw-trace" if raw_ablation else ("k2r" if k2r_reduction else "graph"),
                "graph_generated": not raw_ablation,
                "llm_called": bool(real_reduction),
                "real_model_called": bool(real_reduction),
            }
            if k2r_reduction and k2r_info:
                manifest["reduction"].update(
                    {
                        "kind": "k2r",
                        "version": k2r_info.get("version"),
                        "algorithm": k2r_info.get("algorithm"),
                        "source_script": k2r_info.get("source_script"),
                        "source_script_sha256": k2r_info.get("source_script_sha256"),
                        "device_serial": k2r_info.get("device_serial"),
                    }
                )
            manifest["replay"] = self._replay_block()
            manifest.update(provenance)
            manifest["package"] = {
                "source": source,
                "package_id": config["package_id"],
                "package_sha256": config["package_sha256"],
                "device_profile_hash": config["device_profile_hash"],
                "normalized_sha256": config["normalized_sha256"],
                "source_map_sha256": config["source_map_sha256"],
                "source_package": config["source_package"],
                "organized_dir": config["organized_dir"],
                "extracted_dir": config["extracted_dir"],
            }
            stage = "UPLOADED"
            try:
                _write_json_lf(run_dir / "request.json", request_obj)
                self._advance(manifest, "UPLOADED", "run directory created; request accepted and persisted as request.json")
                manifest["request"] = {"file": "request.json", "sha256": sha256_file(run_dir / "request.json"), "bytes": (run_dir / "request.json").stat().st_size}
                self._write_manifest(run_dir, manifest)

                # ---- NORMALIZED: offline graph builder (skipped in raw-trace ablation) ---- #
                stage = "NORMALIZED"
                raw_base: Optional[Path] = None
                if config.get("extracted_dir"):
                    raw_base = Path(str(config["extracted_dir"]))
                elif config.get("source_package"):
                    raw_base = Path(str(config["source_package"]))
                steps_log_candidate = (raw_base / "steps.log") if raw_base is not None else None
                xml_dir_candidate = (raw_base / "xml") if raw_base is not None else None
                canonical_obj: dict[str, Any] = {}
                try:
                    loaded_canonical = _read_json(Path(config["canonical_path"]))
                    if isinstance(loaded_canonical, dict):
                        canonical_obj = loaded_canonical
                except (OSError, json.JSONDecodeError):
                    canonical_obj = {}
                canonical_target = canonical_obj.get("target") if isinstance(canonical_obj.get("target"), Mapping) else {}
                raw_trace_paths = {
                    "steps_log": str(steps_log_candidate) if steps_log_candidate is not None and steps_log_candidate.is_file() else None,
                    "xml_dir": str(xml_dir_candidate) if xml_dir_candidate is not None and xml_dir_candidate.is_dir() else None,
                    "package_metadata": {
                        "trace_id": trace_id,
                        "source": source,
                        "package_id": config["package_id"],
                        "app_package": canonical_target.get("app_package"),
                        "bug_id": canonical_target.get("bug_id"),
                    },
                }
                if raw_ablation:
                    manifest["inputs"] = {
                        "normalized_trace": {
                            "path": _display_path(Path(config["normalized_path"])),
                            "sha256": config["normalized_sha256"],
                        },
                        "source_map": {
                            "path": _display_path(Path(config["source_map_path"])),
                            "sha256": config["source_map_sha256"],
                        },
                        "canonical": {
                            "path": _display_path(Path(config["canonical_path"])),
                            "sha256": sha256_file(Path(config["canonical_path"])),
                        },
                        "source_package": {"path": str(config["source_package"] or "")},
                    }
                    manifest["graph"] = {
                        "generated": False,
                        "mode": "raw-trace",
                        "ablation": reducer.RAW_ABLATION_NAME,
                        "sha256": None,
                        "report_sha256": None,
                        "schema_valid": None,
                        "business_assertions_total": None,
                        "business_assertions_passed": None,
                        "summary": None,
                    }
                    manifest["graph_generated"] = False
                    self._advance(
                        manifest,
                        "NORMALIZED",
                        "raw-trace ablation (raw_trace_no_graph): graph builder skipped; graph.json and graph_build_report.json NOT generated",
                    )
                    self._write_manifest(run_dir, manifest)
                else:
                    graph_kwargs: dict[str, Any] = {
                        "normalized_path": config["normalized_path"],
                        "source_map_path": config["source_map_path"],
                        "canonical_path": config["canonical_path"],
                        "contract_path": self.contract_path,
                        "output_path": run_dir / "graph.json",
                        "report_path": run_dir / "graph_build_report.json",
                        "trace_id": trace_id,
                        "write": True,
                    }
                    if source == "uploaded_package":
                        # Explicitly use the extracted upload directory; never reuse canonical.package.directory.
                        graph_kwargs["source_package"] = config["source_package"]
                    graph_outcome = graph_builder.build_from_paths(**graph_kwargs)
                    graph_report = graph_outcome.report
                    summary = graph_report["summary"]
                    manifest["inputs"] = graph_report.get("inputs", {})
                    report_source_package = (manifest["inputs"].get("source_package") or {}).get("path")
                    if report_source_package:
                        manifest["source_package"] = report_source_package
                        manifest["package"]["source_package"] = report_source_package
                    manifest["graph"] = {
                        "sha256": graph_outcome.graph_sha256,
                        "report_sha256": graph_outcome.report_sha256,
                        "schema_valid": bool(graph_report["schema_validation"]["valid"]),
                        "business_assertions_total": len(graph_report["business_assertions"]),
                        "business_assertions_passed": sum(1 for item in graph_report["business_assertions"] if item["status"] == "PASS"),
                        "summary": summary,
                    }
                    manifest["graph_generated"] = True
                    self._advance(
                        manifest,
                        "NORMALIZED",
                        f"graph.json + graph_build_report.json built: {summary['node_count']} nodes, {summary['edge_count']} edges, "
                        f"{summary['self_loop_count']} self-loops, coverage {summary['coverage']['all_events']}; "
                        f"{manifest['graph']['business_assertions_passed']}/{manifest['graph']['business_assertions_total']} business assertions passed",
                    )
                    self._write_manifest(run_dir, manifest)

                # ---- REDUCED: reducer (real-model / K2R / raw-trace ablation) + deterministic validation #
                stage = "REDUCED"
                reducer_outcome = reducer.run_reducer(
                    graph_path=run_dir / "graph.json",
                    normalized_path=config["normalized_path"],
                    canonical_path=config["canonical_path"],
                    contract_path=self.contract_path,
                    out_dir=run_dir,
                    anchors=anchors,
                    adapter=reduction_adapter,
                    adapter_name=requested_reduction,
                    write=True,
                    allow_real_model=bool(real_reduction),
                    allow_k2r_reduction=bool(k2r_reduction),
                    ablation=reducer.RAW_ABLATION_NAME if raw_ablation else None,
                    raw_trace_paths=raw_trace_paths,
                    source_map_path=config["source_map_path"],
                    trace_id=trace_id,
                )
                evaluation = reducer_outcome.evaluation
                candidate = evaluation.candidate
                validation = evaluation.validation
                keep_ids = list(candidate.get("keep") or [])
                adapter_meta = candidate.get("adapter") or {}
                adapter_kind = str(adapter_meta.get("kind") or "")
                is_non_mock_reduction = not bool(adapter_meta.get("mock", True))
                is_real_reduction = bool(is_non_mock_reduction and adapter_kind == "real-model")
                is_k2r_reduction = bool(is_non_mock_reduction and adapter_kind == "k2r")
                call_meta = evaluation.call_metadata if isinstance(evaluation.call_metadata, Mapping) else {}
                manifest["mock"] = bool(not (is_real_reduction or is_k2r_reduction) and adapter_meta.get("mock") is True)
                manifest["real_model_called"] = bool(is_real_reduction)
                manifest["llm_called"] = bool(is_real_reduction)
                manifest["graph_generated"] = not raw_ablation
                if raw_ablation:
                    manifest["raw_trace_sha256"] = evaluation.raw_trace_sha256
                    manifest["ablation"] = reducer.RAW_ABLATION_NAME
                    manifest["mode"] = "raw-trace"
                elif is_k2r_reduction:
                    manifest["k2r"] = {
                        "call_status": call_meta.get("status"),
                        "version": adapter_meta.get("version"),
                        "source_script": adapter_meta.get("source_script"),
                        "source_script_sha256": adapter_meta.get("source_script_sha256"),
                        "kept_count": call_meta.get("kept_count"),
                        "stats_summary": call_meta.get("stats_summary"),
                        "error": call_meta.get("error"),
                        "llm_called": False,
                    }
                if is_real_reduction and raw_ablation:
                    # LT-30C: the real call is recorded even when parsing or
                    # deterministic validation fails (fail-closed REDUCED, call trace kept, no graph.json).
                    manifest["reduction"]["effective"] = "real-model-raw"
                    manifest["reduction"]["mode"] = "raw-trace"
                    manifest["reduction"]["ablation"] = reducer.RAW_ABLATION_NAME
                    manifest["reduction"]["graph_generated"] = False
                    manifest["reduction"]["raw_trace_sha256"] = evaluation.raw_trace_sha256
                manifest["candidate"] = {
                    "mock": bool(candidate.get("mock_run", True)),
                    "adapter": candidate.get("adapter"),
                    "prompt_version": candidate.get("prompt_version"),
                    "prompt_sha256": candidate.get("prompt_sha256"),
                    "keep_count": len(keep_ids),
                    "keep_event_ids": keep_ids,
                    "dropped_count": (validation.get("keep") or {}).get("dropped_count"),
                    "rationale": candidate.get("rationale"),
                    "note": candidate.get("note"),
                    "file": "candidate_keep.json",
                    "graph_generated": bool(evaluation.graph_generated),
                    "llm_called": bool(is_real_reduction),
                }
                if is_real_reduction:
                    manifest["candidate"].update(
                        {
                            "model": adapter_meta.get("model"),
                            "model_call_file": candidate.get("model_call_file"),
                            "model_call": candidate.get("model_call"),
                            "usage": call_meta.get("usage"),
                            "latency_ms": call_meta.get("latency_ms"),
                            "finish_reason": call_meta.get("finish_reason"),
                            "call_status": call_meta.get("status"),
                            "call_sha256": reducer_outcome.model_call_sha256,
                        }
                    )
                    if raw_ablation:
                        manifest["candidate"].update(
                            {
                                "raw_trace_sha256": evaluation.raw_trace_sha256,
                                "mode": "raw-trace",
                                "ablation": reducer.RAW_ABLATION_NAME,
                            }
                        )
                elif is_k2r_reduction:
                    manifest["candidate"].update(
                        {
                            "reduction_method": "k2r",
                            "k2r_run_file": candidate.get("k2r_run_file"),
                            "k2r_run": candidate.get("k2r_run"),
                            "version": adapter_meta.get("version"),
                            "source_script": adapter_meta.get("source_script"),
                            "source_script_sha256": adapter_meta.get("source_script_sha256"),
                            "call_status": call_meta.get("status"),
                            "latency_ms": call_meta.get("latency_ms"),
                            "call_sha256": reducer_outcome.k2r_run_sha256,
                        }
                    )
                manifest["validation"] = {
                    "valid": bool(validation["valid"]),
                    "status": validation["status"],
                    "checks": {check["id"]: check["status"] for check in validation["checks"]},
                    "error_codes": [error["code"] for error in validation["errors"]],
                    "anchor_source": evaluation.anchor_source,
                    "anchors": [anchor.to_dict() for anchor in evaluation.anchors],
                    "keep_count": (validation.get("keep") or {}).get("count"),
                    "file": "validation.json",
                    "graph_generated": bool(evaluation.graph_generated),
                    "llm_called": bool(is_real_reduction),
                }
                if raw_ablation:
                    manifest["validation"].update(
                        {
                            "raw_trace_sha256": evaluation.raw_trace_sha256,
                            "mode": "raw-trace",
                            "ablation": reducer.RAW_ABLATION_NAME,
                        }
                    )
                if is_real_reduction:
                    manifest["validation"]["model_call_file"] = validation.get("model_call_file")
                if is_k2r_reduction:
                    manifest["validation"]["k2r_run_file"] = validation.get("k2r_run_file")
                if raw_ablation:
                    self._advance(
                        manifest,
                        "REDUCED",
                        "raw-trace ablation reducer produced reducer_prompt.txt, reducer_raw_response.txt, reducer_model_call.json, "
                        f"candidate_keep.json, validation.json (graph_generated=false, ablation={reducer.RAW_ABLATION_NAME}, "
                        f"raw_trace_sha256={evaluation.raw_trace_sha256}, keep={len(keep_ids)}, mock=false, llm_called=true, "
                        f"model={adapter_meta.get('model')}, call_status={call_meta.get('status')}, usage={call_meta.get('usage')}, "
                        f"latency_ms={call_meta.get('latency_ms')})",
                    )
                elif is_k2r_reduction:
                    self._advance(
                        manifest,
                        "REDUCED",
                        "K2R reducer produced reducer_prompt.txt, reducer_raw_response.txt, reducer_k2r_run.json, candidate_keep.json, "
                        f"validation.json (keep={len(keep_ids)}, mock=false, llm_called=false, method=k2r, "
                        f"version={adapter_meta.get('version')}, source_sha256={adapter_meta.get('source_script_sha256')}, "
                        f"call_status={call_meta.get('status')})",
                    )
                elif is_real_reduction:
                    self._advance(
                        manifest,
                        "REDUCED",
                        "real-model reducer produced reducer_prompt.txt, reducer_raw_response.txt, reducer_model_call.json, "
                        f"candidate_keep.json, validation.json (keep={len(keep_ids)}, mock=false, model={adapter_meta.get('model')}, "
                        f"call_status={call_meta.get('status')}, usage={call_meta.get('usage')}, latency_ms={call_meta.get('latency_ms')})",
                    )
                else:
                    self._advance(
                        manifest,
                        "REDUCED",
                        "legacy test-stub reducer produced reducer_prompt.txt, reducer_raw_response.txt, candidate_keep.json, validation.json "
                        f"(keep={len(keep_ids)}, mock=true; test-only path, never selected by platform methods)",
                    )

                if validation["valid"]:
                    self._advance(
                        manifest,
                        "VALIDATED",
                        f"deterministic keep-list validation passed ({len(validation['checks'])}/{len(validation['checks'])} checks)",
                    )
                    manifest["status"] = "ok"
                else:
                    manifest["status"] = "validation_failed"
                    manifest["errors"].append(
                        {
                            "stage": "validation",
                            "code": validation["errors"][0]["code"] if validation["errors"] else "VALIDATION_FAILED",
                            "message": "candidate keep list failed deterministic validation; run stays at REDUCED",
                            "details": {"error_codes": [error["code"] for error in validation["errors"]]},
                        }
                    )
                if raw_ablation:
                    manifest["notes"] = [
                        "Raw-trace ablation (raw_trace_no_graph): no graph.json/graph_build_report.json was generated and no graph summary was given to the model.",
                        "Real-model reducer received raw steps.log + raw XML/package metadata directly (real_model_called=true; see reducer_model_call.json; candidate mock=false, graph_generated=false).",
                        "Deterministic validation ran without graph_sha256 using raw_trace_sha256 plus trace_id/context/bounds/order/anchors/action/PBT-boundary guards.",
                        "Replay is not started by the offline pipeline; QUEUED / REPLAYING / VERDICT are only entered by accepted replay jobs.",
                    ]
                elif is_k2r_reduction:
                    manifest["notes"] = [
                        "K2R (Kea2Reducer) reduction used the existing Kea2Reducer script; no LLM call was made (llm_called=false; see reducer_k2r_run.json).",
                        "Candidate keep list was mapped from K2R's verified step_result.log/stats.json and then deterministically validated by the platform.",
                        "Replay is not started by the offline pipeline; QUEUED / REPLAYING / VERDICT are only entered by accepted replay jobs.",
                    ]
                elif is_real_reduction:
                    manifest["notes"] = [
                        "Offline graph build + real-model reducer + deterministic keep-list validation only.",
                        "A real model reducer call was recorded (real_model_called=true; see reducer_model_call.json; candidate mock=false).",
                        "Replay is not started by the offline pipeline; QUEUED / REPLAYING / VERDICT are only entered by accepted replay jobs.",
                    ]
                self._write_manifest(run_dir, manifest)

                # Finalize artifact map and manifest.
                manifest["artifacts"] = self._artifact_map(run_dir, run_id)
                manifest["updated_at"] = self._now()
                self._write_manifest(run_dir, manifest)
            except Exception as exc:  # noqa: BLE001 - record and surface as structured 500
                if isinstance(exc, RunServiceError):
                    code = exc.code
                    message = str(exc)
                else:
                    code = str(getattr(exc, "code", "RUN_PIPELINE_ERROR"))
                    message = str(exc)
                if real_reduction:
                    # Defense in depth: a real-call exception must never persist a
                    # credential-like value into manifest errors.
                    try:
                        from llm_model_adapter import redact_text
                    except ImportError:  # pragma: no cover - package fallback
                        from .llm_model_adapter import redact_text
                    message = redact_text(message)[0]
                manifest["status"] = "error"
                manifest["errors"].append({"stage": stage, "code": code, "message": message})
                manifest["updated_at"] = self._now()
                try:
                    manifest["artifacts"] = self._artifact_map(run_dir, run_id)
                    self._write_manifest(run_dir, manifest)
                except Exception:  # pragma: no cover - best-effort audit persistence
                    pass
                if isinstance(exc, RunServiceError):
                    exc.run_id = run_id
                    raise
                raise RunServiceError(
                    f"run pipeline failed at stage {stage}: {message}",
                    code="RUN_PIPELINE_ERROR",
                    status_code=500,
                    details={"run_id": run_id, "stage": stage, "cause_code": code},
                    run_id=run_id,
                ) from exc

            return self.get_run(run_id)

    def list_runs(self) -> list[dict[str, Any]]:
        if not self.runs_root.is_dir():
            return []
        summaries: list[dict[str, Any]] = []
        for child in sorted(self.runs_root.iterdir(), key=lambda path: path.name):
            if not child.is_dir():
                continue
            try:
                manifest = _read_json(child / "manifest.json")
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(manifest, dict) or manifest.get("schema") != RUN_MANIFEST_SCHEMA:
                continue
            summaries.append(self._summary(manifest, child.resolve()))
        summaries.sort(key=lambda item: (item.get("created_at") or "", item.get("run_id") or ""), reverse=True)
        return summaries

    def _summary(self, manifest: Mapping[str, Any], run_dir: Optional[Path] = None) -> dict[str, Any]:
        run_id = str(manifest.get("run_id"))
        graph = manifest.get("graph") or {}
        summary = graph.get("summary") or {}
        candidate = manifest.get("candidate") or {}
        validation = manifest.get("validation") or {}
        flags = self._manifest_flags(manifest)
        source = self._manifest_source(manifest)
        if run_dir is not None:
            view = self._replay_view(run_dir, manifest, run_id)
            replay_summary = view["summary"]
            is_replay_result = view["is_replay_result"]
            result_path = view["result_path"]
        else:
            view = None
            replay_summary = dict(self._replay_defaults())
            stored = manifest.get("replay")
            if isinstance(stored, Mapping):
                replay_summary.update({key: value for key, value in stored.items()})
            replay_summary["is_replay_result"] = False
            is_replay_result = False
            result_path = None
        return {
            "schema": RUN_SUMMARY_SCHEMA,
            "run_id": run_id,
            "trace_id": manifest.get("trace_id"),
            "state": manifest.get("state"),
            "status": self._effective_run_status(manifest, view),
            "offline_pipeline_status": manifest.get("offline_pipeline_status"),
            **flags,
            **source,
            "reserved_states": self._manifest_reserved_states(manifest),
            "created_at": manifest.get("created_at"),
            "updated_at": manifest.get("updated_at"),
            "graph": {
                "sha256": graph.get("sha256"),
                "schema_valid": graph.get("schema_valid"),
                "node_count": summary.get("node_count"),
                "edge_count": summary.get("edge_count"),
                "self_loop_count": summary.get("self_loop_count"),
                "transition_count": summary.get("transition_count"),
                "coverage_all": summary.get("coverage", {}).get("all_events"),
                "coverage_actions": summary.get("coverage", {}).get("action_events"),
                "signature_collision_groups": summary.get("signature_collision_groups"),
            }
            if summary
            else None,
            "candidate": {
                "mock": bool(candidate.get("mock", True)),
                "adapter": candidate.get("adapter"),
                "keep_count": candidate.get("keep_count"),
            }
            if candidate
            else None,
            "validation": {
                "valid": validation.get("valid"),
                "status": validation.get("status"),
                "error_codes": validation.get("error_codes", []),
            }
            if validation
            else None,
            "reduction": reduction_view_from_manifest(manifest),
            "replay": replay_summary,
            "replay_status": replay_summary.get("status"),
            "replay_result_path": result_path,
            "is_replay_result": is_replay_result,
            "verdict": replay_summary.get("verdict"),
            "links": self._links(run_id),
        }

    def get_run(self, run_id: str) -> dict[str, Any]:
        run_dir, manifest = self._load_manifest(run_id)
        request_obj = None
        try:
            request_obj = _read_json(run_dir / "request.json")
        except (OSError, json.JSONDecodeError):
            request_obj = None
        artifacts = self._artifact_entries(run_dir, run_id)
        flags = self._manifest_flags(manifest)
        source = self._manifest_source(manifest)
        manifest_package = manifest.get("package") if isinstance(manifest.get("package"), dict) else {}
        view = self._replay_view(run_dir, manifest, run_id)
        reduction_view = reduction_view_from_manifest(manifest)
        detail_notes = self._result_notes(flags, view)
        if manifest.get("graph_generated") is False or reduction_view.get("graph_generated") is False:
            detail_notes.insert(
                0,
                "消融：无图直喂 (raw_trace_no_graph) — graph.json 未生成（graph_generated=false）；模型直接读取原始 steps.log/XML。",
            )
        if reduction_view.get("method") == "k2r":
            detail_notes.insert(0, "K2R (Kea2Reducer) 外部脚本缩减：未调用 LLM（llm_called=false，见 reducer_k2r_run.json）。")
        return {
            "schema": RUN_DETAIL_SCHEMA,
            "run_id": manifest.get("run_id"),
            "trace_id": manifest.get("trace_id"),
            "state": manifest.get("state"),
            "status": self._effective_run_status(manifest, view),
            "offline_pipeline_status": manifest.get("offline_pipeline_status"),
            **flags,
            **source,
            "reserved_states": self._manifest_reserved_states(manifest),
            "created_at": manifest.get("created_at"),
            "updated_at": manifest.get("updated_at"),
            "state_history": manifest.get("state_history", []),
            "request": {
                "file": "request.json",
                "anchors": request_obj.get("anchors") if isinstance(request_obj, dict) else None,
                "note": request_obj.get("note") if isinstance(request_obj, dict) else None,
                "server_resolved": request_obj.get("server_resolved") if isinstance(request_obj, dict) else None,
            },
            "inputs": manifest.get("inputs", {}),
            "organized_dir": manifest_package.get("organized_dir"),
            "extracted_dir": manifest_package.get("extracted_dir"),
            "graph": manifest.get("graph"),
            "candidate": manifest.get("candidate"),
            "validation": manifest.get("validation"),
            "reduction": reduction_view,
            "graph_generated": bool(manifest.get("graph_generated", True)),
            "replay": view["summary"],
            "replay_status": view["summary"].get("status"),
            "is_replay_result": view["is_replay_result"],
            "replay_result_path": view["result_path"],
            "replay_result_sha256": view["result_sha256"],
            "verdict": view["summary"].get("verdict"),
            "errors": manifest.get("errors", []),
            "artifacts": artifacts,
            "artifacts_file_count": len(artifacts),
            "notes": detail_notes,
            "links": self._links(str(manifest.get("run_id"))),
        }

    def _result_notes(self, flags: Mapping[str, bool], view: Mapping[str, Any]) -> list[str]:
        summary = view["summary"]
        status = summary.get("status")
        verdict = summary.get("verdict") or {}
        is_replay_result = bool(view["is_replay_result"])
        notes = ["Result generated by the local LLM-TR run pipeline; the offline reduction stage is always present."]
        if flags.get("mock"):
            notes.append("candidate_keep.json was produced by a legacy offline mock/test stub (historical run), not by a real LLM.")
        if not flags.get("real_model_called"):
            notes.append("No real model was called (real_model_called=false).")
        else:
            notes.append("A real model reducer call was recorded (real_model_called=true; see reducer_model_call.json; candidate mock=false).")
        if status == "NOT_STARTED":
            notes.append("No replay was executed; this is NOT a replay-result-1 and no Oracle verdict exists.")
        elif status in ("QUEUED", "REPLAYING"):
            notes.append(f"Replay job is in progress (replay.status={status}); no replay-result-1 exists yet.")
        elif is_replay_result:
            execution_status = summary.get("execution_status")
            oracle_status = summary.get("oracle_status")
            target = summary.get("target_reproduced")
            notes.append(
                f"A validated replay-result-1 exists (replay.status={status}; execution_status={execution_status}; "
                f"oracle_status={oracle_status}; target_reproduced={target})."
            )
            kind = verdict.get("kind")
            if kind == "not_evaluated":
                notes.append(
                    "Execution completed but the independent Oracle is not evaluated (NOT_EVALUABLE); target_reproduced=null. "
                    "This is not a target-violation verdict and must not be shown as NOT_REPRODUCED."
                )
            elif kind == "execution_failed":
                notes.append(
                    f"Replay execution failed ({execution_status}); oracle_status=NOT_EVALUABLE and target_reproduced=null. "
                    "This is not a success and not a target verdict."
                )
            elif kind == "oracle_verdict":
                notes.append(
                    "The independent Oracle reported a verdict; use execution_status/oracle_status/evidence from replay-result-1. "
                    "target_reproduced is never the sole verdict."
                )
        else:
            kind = verdict.get("kind")
            notes.append(
                f"No valid replay-result-1 is available (replay.status={status}; verdict.kind={kind}); the replay attempt did not succeed."
            )
        if not flags.get("reserved_states_entered"):
            notes.append("QUEUED / REPLAYING / VERDICT states were not entered (replay not started).")
        else:
            notes.append("Replay states QUEUED / REPLAYING / VERDICT were entered according to state_history.")
        if not is_replay_result:
            notes.append("is_replay_result=false because no validated replay-result-1.json exists.")
        return notes

    def get_result(self, run_id: str) -> dict[str, Any]:
        run_dir, manifest = self._load_manifest(run_id)
        candidate_file = None
        validation_file = None
        try:
            candidate_file = _read_json(run_dir / "candidate_keep.json")
        except (OSError, json.JSONDecodeError):
            candidate_file = None
        try:
            validation_file = _read_json(run_dir / "validation.json")
        except (OSError, json.JSONDecodeError):
            validation_file = None
        flags = self._manifest_flags(manifest)
        source = self._manifest_source(manifest)
        view = self._replay_view(run_dir, manifest, run_id)
        is_replay_result = bool(view["is_replay_result"])
        state = manifest.get("state")
        return {
            "schema": OFFLINE_RESULT_SCHEMA,
            "run_id": manifest.get("run_id"),
            "trace_id": manifest.get("trace_id"),
            "state": state,
            "status": self._effective_run_status(manifest, view),
            "offline_pipeline_status": manifest.get("offline_pipeline_status"),
            **flags,
            **source,
            "reserved_states": self._manifest_reserved_states(manifest),
            "result_kind": "replay-result" if is_replay_result else "offline-reduction-only",
            "is_replay_result": is_replay_result,
            "result_ready": state in ("VALIDATED", "QUEUED", "REPLAYING", "VERDICT"),
            "replay_ready": is_replay_result,
            "replay_result_path": view["result_path"],
            "replay_result_sha256": view["result_sha256"],
            "replay": view["summary"],
            "replay_status": view["summary"].get("status"),
            "verdict": view["summary"].get("verdict"),
            "graph": manifest.get("graph"),
            "candidate_keep": candidate_file if candidate_file is not None else manifest.get("candidate"),
            "validation": validation_file if validation_file is not None else manifest.get("validation"),
            "errors": manifest.get("errors", []),
            "state_history": manifest.get("state_history", []),
            "artifacts": self._artifact_entries(run_dir, run_id),
            "notes": self._result_notes(flags, view),
            "links": self._links(str(manifest.get("run_id"))),
        }

    def resolve_artifact_path(self, run_id: str, relative_path: str) -> Path:
        run_dir = self._run_dir(run_id, require_manifest=True)
        if not isinstance(relative_path, str) or not relative_path:
            raise RunServiceError("artifact path is empty", code="INVALID_ARTIFACT_PATH", status_code=400, run_id=run_id)
        if "\x00" in relative_path or "\\" in relative_path or ":" in relative_path or relative_path.startswith("/"):
            raise RunServiceError("artifact path must be a relative POSIX path inside the run directory", code="INVALID_ARTIFACT_PATH", status_code=400, run_id=run_id)
        parts = relative_path.split("/")
        if any(part in ("", ".", "..") for part in parts):
            raise RunServiceError("artifact path contains an empty or traversal segment", code="INVALID_ARTIFACT_PATH", status_code=400, run_id=run_id)
        candidate = (run_dir / Path(*parts)).resolve()
        try:
            candidate.relative_to(run_dir)
        except ValueError as exc:
            raise RunServiceError("artifact path escapes the run directory", code="INVALID_ARTIFACT_PATH", status_code=400, run_id=run_id) from exc
        if not candidate.is_file():
            raise RunServiceError(f"artifact {relative_path!r} not found", code="ARTIFACT_NOT_FOUND", status_code=404, run_id=run_id, details={"path": relative_path})
        return candidate


# --------------------------------------------------------------------------- #
# Module-level convenience helpers (used by tests/tools without FastAPI)
# --------------------------------------------------------------------------- #


def _static_bind() -> tuple[str, int]:
    return ("127.0.0.1", 8000)
