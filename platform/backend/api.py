"""Local FastAPI backend for LLM-TR (LT-WO-08 / 08B / 11A / 11B / 11C-A / 15C).

Start (the only supported launcher; binds 127.0.0.1 and nothing else):

    py -3.9 platform\\backend\\api.py
    py -3.9 platform\\backend\\api.py --replay-adapter local-device [--allow-real-device] [--allow-oracle-verdict]
    py -3.9 platform\\backend\\api.py --runs-root PATH              # writable, locked isolated runs_root
    py -3.9 platform\\backend\\api.py --read-only [--runs-root PATH] # GET/HEAD observer, no lock, no cleanup/recovery/worker

What it does
------------
* ``POST /api/runs`` creates a run, then executes serially:
  graph builder (unless raw-trace ablation) -> explicitly selected reducer
  (real-model / real-model-raw / k2r) -> deterministic keep-list validation.
  The run directory ``runs/<run_id>/`` receives request.json, manifest.json,
  graph.json, graph_build_report.json, reducer_prompt.txt,
  reducer_raw_response.txt, candidate_keep.json and validation.json.
* The offline pipeline advances ``UPLOADED -> NORMALIZED -> REDUCED -> VALIDATED``.
  LT-WO-11A adds replay orchestration (``VALIDATED -> QUEUED -> REPLAYING -> VERDICT``)
  through ``POST /api/runs/{run_id}/replay`` and ``GET /api/runs/{run_id}/replay-result``.
  The default launcher has **no** replay adapter, so replay requests are refused
  with 503 ``REPLAY_ADAPTER_NOT_CONFIGURED`` (LT-WO-11C default stays fail-closed).
* LT-WO-11C adds explicit production opt-in flags (never implicit):
  ``--replay-adapter local-device`` wires ``LocalReplayAdapter``; real
  ``device_replay.py`` subprocess execution still requires ``--allow-real-device``;
  Oracle verdicts require ``--allow-oracle-verdict`` together with local-device +
  allow-real-device.  Mock/stub adapters never accept Oracle verdicts.
* LT-WO-11C also binds the backend root ``request.json`` hash separately from the
  device child request (``evidence.request`` -> ``replay/request.json``) and cleans
  orphaned ``.replay_staging_*.tmp`` directories on startup (recorded in health).
* Static ``web/dist`` is mounted read-only at ``/`` (the UI is served from the
  same origin as the API).
* LT-WO-15C adds shared-``runs_root`` isolation: every writable backend instance
  takes a process-level OS file lock (``runs_root_lock.py``) on a hidden sibling
  lock file **before** staging cleanup, replay recovery, worker start or
  serving.  A second writable backend for the same root fails startup with
  ``RUNS_ROOT_LOCKED`` (CLI exit 3) and never touches runs/staging.  The lock is
  released by the OS on exit/crash, so a leftover lock file never blocks a
  legitimate restart.  ``--runs-root PATH`` selects an isolated root;
  ``--read-only`` is a GET/HEAD-only observer (writes -> 403 ``READ_ONLY``) that
  skips cleanup/recovery/worker, does not take the writer lock, and reports
  ``read_only=true``, ``auto_recover_replay=false`` and ``runs_root`` in health.
  ``--read-only`` is mutually exclusive with local-device / allow-real-device /
  allow-oracle-verdict.
* LT-WO-21 adds an explicit reducer opt-in: ``--reduction-adapter real-model``
  must be paired with ``--allow-real-reduction``; the real reducer adapter is
  constructed only on this explicit path.  The provider entry label, credential
  and endpoint are CLI-only and never appear in health, launch_options,
  artifacts, logs or error messages.
* LT-22/LT-31 per-run reducer selection on POST /api/runs: ``reduction_adapter``
  is explicit and must be one of ``real-model``, ``real-model-raw`` or ``k2r``.
  Omitted or ``mock`` requests fail closed before any run directory is created.
  The platform no longer exposes or defaults to the offline mock reducer; a
  legacy mock implementation remains test-only and historical mock runs stay
  read-only displayable.

No real model, device, or network access is performed by the default server
(it has no reducer adapter configured).  A selected method never silently
falls back to another method; candidate output is not a replay/Oracle verdict.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

from fastapi import FastAPI, File, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

try:  # script/import-path usage (platform/backend on sys.path)
    import run_service
    from local_replay_adapter import LocalReplayAdapter
    from package_store import PackageError, PackageLimits
    from run_service import (
        API_SCHEMA,
        OFFLINE_PROGRESS_STATES,
        RESERVED_STATES,
        RUN_STATES,
        SERVICE_NAME,
        SERVICE_VERSION,
        CreateRunInput,
        RunsRootLockedError,
        RunService,
        RunServiceError,
        utc_now,
    )
except ImportError:  # pragma: no cover - package-style fallback
    from . import run_service
    from .local_replay_adapter import LocalReplayAdapter
    from .package_store import PackageError, PackageLimits
    from .run_service import (
        API_SCHEMA,
        OFFLINE_PROGRESS_STATES,
        RESERVED_STATES,
        RUN_STATES,
        SERVICE_NAME,
        SERVICE_VERSION,
        CreateRunInput,
        RunsRootLockedError,
        RunService,
        RunServiceError,
        utc_now,
    )

# Binding is deliberately fixed to loopback.  There is no --host option and
# 0.0.0.0 is never accepted.
BIND_HOST = "127.0.0.1"
BIND_PORT = 8000
# LT-WO-11C explicit production replay wiring.  Default is "none": no adapter is
# configured and replay requests stay 503 / fail-closed.  "local-device" wires
# LocalReplayAdapter, whose real subprocess execution remains disabled until
# --allow-real-device is ALSO passed explicitly.
REPLAY_ADAPTER_CHOICES = ("none", "local-device")
# LT-WO-21 / LT-31 explicit reducer adapter opt-in.  Default "none" configures
# no reducer adapter (fail-closed); mock is no longer a platform method.
REDUCTION_ADAPTER_CHOICES = ("none", "real-model", "k2r", "real-model-raw")
REDUCTION_METHOD_CHOICES = ("real-model", "k2r", "real-model-raw")
ABLATION_CHOICES = ("raw_trace_no_graph",)
REDUCTION_CONFIG_SOURCES = ("auto", "providers-file", "env")

ENDPOINTS = [
    "GET /api/health",
    "POST /api/packages",
    "GET /api/packages/{package_id}",
    "POST /api/runs",
    "GET /api/runs",
    "GET /api/runs/{run_id}",
    "GET /api/runs/{run_id}/result",
    "POST /api/runs/{run_id}/replay",
    "GET /api/runs/{run_id}/replay-result",
    "GET /api/runs/{run_id}/artifacts/{path}",
    "GET /api/docs",
    "GET /api/openapi.json",
    "GET / (web/dist static UI)",
]


class CreateRunRequest(BaseModel):
    """Minimal JSON body for POST /api/runs (server-side package path is used)."""

    model_config = ConfigDict(extra="forbid")

    run_id: Optional[str] = Field(
        default=None,
        max_length=128,
        description="Optional run id matching ^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$; generated when omitted.",
    )
    trace_id: Optional[str] = Field(
        default=None,
        description="Optional trace id; defaults to the server-side canonical trace (wiki_rename102_v2).",
    )
    anchors: Optional[List[str]] = Field(
        default=None,
        description="Optional required anchor event ids for the reducer; defaults to the package/server canonical third-round anchors.",
    )
    note: Optional[str] = Field(default=None, max_length=2000, description="Optional operator note stored in request.json.")
    package_id: Optional[str] = Field(
        default=None,
        max_length=64,
        description="Uploaded package id (from POST /api/packages). When omitted the server-side fixed sample (source=server_sample) is used.",
    )
    reduction_adapter: Optional[Literal["real-model", "k2r", "real-model-raw"]] = Field(
        default=None,
        description=(
            "Required per-run reducer method (explicit selection): 'real-model', 'real-model-raw' or 'k2r'. "
            "Omitted values fail closed with 400 REDUCTION_METHOD_REQUIRED; 'mock' is not a platform method and "
            "is rejected by schema validation. 'real-model' and 'real-model-raw' require explicit backend opt-in "
            "(--reduction-adapter real-model --allow-real-reduction), otherwise 400 REAL_REDUCTION_NOT_AUTHORIZED "
            "(no run directory, no silent fallback). 'k2r' selects the existing Kea2Reducer script (no LLM call) "
            "and requires --reduction-adapter k2r --allow-k2r-reduction (otherwise 400 K2R_REDUCTION_NOT_AUTHORIZED)."
        ),
    )
    ablation: Optional[Literal["raw_trace_no_graph"]] = Field(
        default=None,
        description=(
            "Explicit ablation selector: 'raw_trace_no_graph' is equivalent to reduction_adapter='real-model-raw'; "
            "graph.json is NOT generated and the raw steps.log/XML are fed to the real model directly."
        ),
    )


def _dist_version(name: str, fallback: str = "unknown") -> str:
    try:
        return importlib.metadata.version(name)
    except Exception:  # pragma: no cover - metadata may be absent in stripped runtimes
        try:
            module = __import__(name)
            return str(getattr(module, "__version__", fallback))
        except Exception:
            return fallback


def _error_payload(exc: Any) -> Dict[str, Any]:
    return {
        "detail": {
            "code": exc.code,
            "message": str(exc),
            "run_id": getattr(exc, "run_id", None),
            "package_id": getattr(exc, "package_id", None),
            "details": exc.details,
        }
    }


class _ReadOnlyGuardMiddleware:
    """LT-WO-15C ASGI middleware for --read-only observers.

    * non-GET/HEAD requests get 403 ``READ_ONLY`` before any route runs;
    * HEAD is served by dispatching the GET handler and suppressing the response
      body (Starlette does not add HEAD automatically for FastAPI routes);
    * GET passes through untouched.  Read-only observers never mutate runs.
    """

    def __init__(self, app: Any, *, read_only: bool = False, runs_root: str = "") -> None:
        self.app = app
        self.read_only = bool(read_only)
        self.runs_root = runs_root

    async def __call__(self, scope: Dict[str, Any], receive: Any, send: Any) -> None:
        if not self.read_only or scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        method = str(scope.get("method", "GET")).upper()
        if method not in ("GET", "HEAD"):
            response = JSONResponse(
                status_code=403,
                content={
                    "detail": {
                        "code": "READ_ONLY",
                        "message": (
                            "backend is running in --read-only observer mode; only GET/HEAD are allowed "
                            "(no writes, no staging cleanup, no replay recovery, no replay worker)"
                        ),
                        "run_id": None,
                        "package_id": None,
                        "details": {
                            "read_only": True,
                            "method": method,
                            "path": scope.get("path", ""),
                            "auto_recover_replay": False,
                            "runs_root": self.runs_root,
                        },
                    }
                },
                headers={"Allow": "GET, HEAD"},
            )
            await response(scope, receive, send)
            return
        if method == "HEAD":
            head_scope = dict(scope)
            head_scope["method"] = "GET"

            async def send_no_body(message: Dict[str, Any]) -> None:
                if message.get("type") == "http.response.body":
                    await send({"type": "http.response.body", "body": b"", "more_body": False})
                else:
                    await send(message)

            await self.app(head_scope, receive, send_no_body)
            return
        await self.app(scope, receive, send)


def create_app(
    *,
    runs_root: Optional[str | Path] = None,
    web_dist: Optional[str | Path] = None,
    uploads_root: Optional[str | Path] = None,
    package_limits: Optional[PackageLimits] = None,
    replay_adapter: Optional[Any] = None,
    allow_oracle_verdict: bool = False,
    service: Optional[RunService] = None,
    read_only: bool = False,
    reduction_adapter: Optional[Any] = None,
    allow_real_reduction: bool = False,
    allow_k2r_reduction: bool = False,
    k2r_adapter: Optional[Any] = None,
) -> FastAPI:
    """Create the FastAPI application (tests inject temporary roots and a replay adapter).

    ``replay_adapter`` is the LT-WO-11B integration hook.  When omitted (the
    default launcher), replay requests are refused with 503
    ``REPLAY_ADAPTER_NOT_CONFIGURED`` and no device operation occurs.
    LT-WO-11C adds explicit CLI opt-in in ``main``/``build_app_from_args``:
    ``--replay-adapter local-device`` wires ``LocalReplayAdapter``, while real
    subprocess execution still requires ``--allow-real-device`` and Oracle
    verdicts require ``--allow-oracle-verdict`` (never for mock/stub adapters).
    ``allow_oracle_verdict`` defaults to False; mock/stub adapters are never
    accepted as Oracle verdicts even when the flag is true.

    LT-WO-15C additions:
    * writable apps take a process-level OS file lock on ``runs_root`` inside
      ``RunService`` (second writer -> startup failure ``RUNS_ROOT_LOCKED``);
    * ``read_only=True`` builds an observer that never locks, never runs
      staging cleanup/replay recovery, never starts a replay worker and rejects
      every non-GET/HEAD request with 403 ``READ_ONLY``.
    LT-WO-21/LT-31 additions:
    * ``reduction_adapter`` / ``allow_real_reduction`` wire the reducer side
      mirroring the replay adapter boundary; the default configures no reducer
      adapter (fail-closed, mock removed).  A reducer adapter is accepted only
      when the matching explicit opt-in flag is supplied.
    """

    resolved_service = service or RunService(
        runs_root=runs_root,
        web_dist=web_dist,
        uploads_root=uploads_root,
        package_limits=package_limits,
        replay_adapter=replay_adapter,
        allow_oracle_verdict=allow_oracle_verdict,
        read_only=read_only,
        reduction_adapter=reduction_adapter,
        allow_real_reduction=allow_real_reduction,
        allow_k2r_reduction=allow_k2r_reduction,
        k2r_adapter=k2r_adapter,
    )
    effective_read_only = bool(getattr(resolved_service, "read_only", read_only))
    if read_only and not effective_read_only:
        raise ValueError("read_only=True requires a read-only RunService (an injected writable service cannot observe read-only mode)")

    @asynccontextmanager
    async def _lifespan(_app: FastAPI) -> Any:
        # LT-WO-15C: graceful shutdown stops the replay worker and releases the
        # runs_root writer lock.  Abrupt process death is covered by the OS lock.
        try:
            yield
        finally:
            resolved_service.close()

    application = FastAPI(
        title="LLM-TR Local Backend",
        lifespan=_lifespan,
        description=(
            "Local LLM-TR backend: graph builder + explicitly selected reducer + deterministic validation, plus "
            "LT-WO-11A/B/C replay job orchestration (POST /api/runs/{run_id}/replay, "
            "GET /api/runs/{run_id}/replay-result; states UPLOADED → NORMALIZED → REDUCED → VALIDATED → QUEUED → "
            "REPLAYING → VERDICT). The default launcher has no replay adapter and no reducer adapter configured; "
            "replay requests return 503 REPLAY_ADAPTER_NOT_CONFIGURED and run creation requires an explicit, "
            "opted-in reducer method (real-model / real-model-raw / k2r). Mock is not a platform reducer method."
        ),
        version=SERVICE_VERSION,
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    application.state.service = resolved_service
    application.state.bind_host = BIND_HOST
    application.state.bind_port = BIND_PORT
    application.state.launch_options = None
    application.state.read_only = effective_read_only
    application.add_middleware(_ReadOnlyGuardMiddleware, read_only=effective_read_only, runs_root=str(resolved_service.runs_root))

    @application.exception_handler(RunServiceError)
    async def handle_run_service_error(request: Request, exc: RunServiceError) -> JSONResponse:  # noqa: ARG001
        return JSONResponse(status_code=exc.status_code, content=_error_payload(exc))

    @application.exception_handler(PackageError)
    async def handle_package_error(request: Request, exc: PackageError) -> JSONResponse:  # noqa: ARG001
        return JSONResponse(status_code=exc.status_code, content=_error_payload(exc))

    @application.get("/api/health")
    def health(request: Request) -> Dict[str, Any]:
        info = resolved_service.describe()
        bind_host = getattr(request.app.state, "bind_host", BIND_HOST)
        bind_port = getattr(request.app.state, "bind_port", BIND_PORT)
        info.update(
            {
                "status": "ok",
                "api_version": SERVICE_VERSION,
                "bind": {
                    "host": bind_host,
                    "port": bind_port,
                    "host_locked": True,
                    "policy": "loopback only; 0.0.0.0 is intentionally unsupported",
                },
                "python": sys.version.split()[0],
                "fastapi": _dist_version("fastapi"),
                "pydantic": _dist_version("pydantic"),
                "starlette": _dist_version("starlette"),
                "uvicorn": _dist_version("uvicorn"),
                "launch_options": getattr(request.app.state, "launch_options", None),
                "endpoints": list(ENDPOINTS),
                "time": utc_now(),
            }
        )
        return info

    @application.post("/api/packages", status_code=201)
    def upload_package(response: Response, file: UploadFile = File(...)) -> Dict[str, Any]:
        detail = resolved_service.ingest_package(file.filename, file.file)
        response.headers["Location"] = str(detail["links"]["self"])
        response.headers["X-Package-Id"] = str(detail["package_id"])
        response.headers["X-Package-Trace-Id"] = str(detail["trace_id"])
        return detail

    @application.get("/api/packages/{package_id}")
    def get_package(package_id: str) -> Dict[str, Any]:
        return resolved_service.get_package(package_id)

    @application.post("/api/runs", status_code=201)
    def create_run(payload: CreateRunRequest, response: Response) -> Dict[str, Any]:
        detail = resolved_service.create_run(
            CreateRunInput(
                run_id=payload.run_id,
                trace_id=payload.trace_id,
                anchors=payload.anchors,
                note=payload.note,
                package_id=payload.package_id,
                reduction_adapter=payload.reduction_adapter,
                ablation=payload.ablation,
            )
        )
        run_id = str(detail["run_id"])
        response.headers["Location"] = f"/api/runs/{run_id}"
        response.headers["X-Run-State"] = str(detail["state"])
        response.headers["X-Run-Status"] = str(detail["status"])
        return detail

    @application.get("/api/runs")
    def list_runs() -> Dict[str, Any]:
        runs = resolved_service.list_runs()
        return {
            "schema": run_service.RUN_LIST_SCHEMA,
            "count": len(runs),
            "runs": runs,
            "states": {
                "progress": list(OFFLINE_PROGRESS_STATES),
                "reserved": list(RESERVED_STATES),
                "all": list(RUN_STATES),
            },
            "links": {"self": "/api/runs", "health": "/api/health", "web": "/"},
        }

    @application.get("/api/runs/{run_id}")
    def get_run(run_id: str) -> Dict[str, Any]:
        return resolved_service.get_run(run_id)

    @application.get("/api/runs/{run_id}/result")
    def get_result(run_id: str) -> Dict[str, Any]:
        return resolved_service.get_result(run_id)

    @application.post("/api/runs/{run_id}/replay", status_code=202)
    def enqueue_replay(run_id: str, response: Response) -> Dict[str, Any]:
        payload = resolved_service.enqueue_replay(run_id)
        response.headers["Location"] = f"/api/runs/{run_id}/replay-result"
        response.headers["X-Run-State"] = str(payload.get("state") or "QUEUED")
        return payload

    @application.get("/api/runs/{run_id}/replay-result")
    def get_replay_result(run_id: str) -> Dict[str, Any]:
        return resolved_service.get_replay_result(run_id)

    @application.get("/api/runs/{run_id}/artifacts/{artifact_path:path}")
    def get_artifact(run_id: str, artifact_path: str) -> FileResponse:
        path = resolved_service.resolve_artifact_path(run_id, artifact_path)
        return FileResponse(
            path,
            media_type=run_service._media_type_for(path),
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        )

    @application.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"], include_in_schema=False)
    def api_not_found(rest: str) -> JSONResponse:
        return JSONResponse(
            status_code=404,
            content={"detail": {"code": "API_NOT_FOUND", "message": f"API endpoint not found: /api/{rest}", "available": list(ENDPOINTS)}},
        )

    # Static web UI (read-only mount, added after all API routes so /api/* is never shadowed).
    if resolved_service.web_dist.is_dir() and (resolved_service.web_dist / "index.html").is_file():
        application.mount(
            "/",
            StaticFiles(directory=str(resolved_service.web_dist), html=True, check_dir=True),
            name="web",
        )
    else:

        @application.get("/", include_in_schema=False)
        def web_dist_missing() -> JSONResponse:
            return JSONResponse(
                status_code=503,
                content={
                    "detail": {
                        "code": "WEB_DIST_MISSING",
                        "message": "web/dist is not built; static UI is unavailable",
                        "web_dist": str(resolved_service.web_dist),
                    }
                },
            )

    return application


class _LazyDefaultApp:
    """Lazy module-level ``app`` proxy (LT-WO-15C).

    Importing ``api.py`` (including for ``--read-only`` / ``--runs-root`` CLI
    runs) must not acquire the default ``runs/`` writer lock or run startup
    cleanup/recovery as a side effect.  The default writable app is built on
    first attribute access/ASGI call, e.g. ``uvicorn api:app`` or
    ``api_module.app.routes``.  The supported launcher remains
    ``platform/backend/api.py``.
    """

    def __init__(self) -> None:
        self._app: Optional[FastAPI] = None

    def _get(self) -> FastAPI:
        if self._app is None:
            self._app = create_app()
        return self._app

    def __getattr__(self, name: str) -> Any:
        return getattr(self._get(), name)

    async def __call__(self, scope: Any, receive: Any, send: Any) -> Any:
        return await self._get()(scope, receive, send)


# Module-level lazy default app for ``uvicorn api:app`` compatibility (default
# runs/ + web/dist, writable).  No lock/cleanup/recovery happens at import time;
# CLI runs should use main()/build_app_from_args with explicit options.
app = _LazyDefaultApp()


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "LLM-TR local backend. Binds 127.0.0.1 only (0.0.0.0 is intentionally unsupported). "
            "Replay is NOT configured by default (503 REPLAY_ADAPTER_NOT_CONFIGURED); explicit opt-in flags "
            "wire the local device replay adapter, and real device execution remains off unless --allow-real-device "
            "is also passed. Mock/stub adapters never accept Oracle verdicts. "
            "LT-WO-15C: writable instances hold a process-level OS lock on runs_root (a second writer fails with "
            "RUNS_ROOT_LOCKED); use --runs-root for an isolated copy and --read-only for a GET/HEAD-only observer."
        )
    )
    parser.add_argument("--port", type=int, default=BIND_PORT, help="TCP port on 127.0.0.1 (default 8000)")
    parser.add_argument(
        "--runs-root",
        default=None,
        metavar="PATH",
        help=(
            "runs_root directory (default: repository runs/). Writable instances take a process-level OS file lock "
            "for this root; --read-only observers read it without locking. Use an isolated copy for compare/demo "
            "services instead of the shared active runs/ directory."
        ),
    )
    parser.add_argument(
        "--read-only",
        action="store_true",
        help=(
            "Read-only observer mode: only GET/HEAD are served (writes return 403 READ_ONLY); startup skips staging "
            "cleanup, replay recovery and the replay worker; health reports read_only=true, "
            "auto_recover_replay=false and runs_root. Mutually exclusive with --replay-adapter local-device, "
            "--allow-real-device and --allow-oracle-verdict."
        ),
    )
    parser.add_argument(
        "--replay-adapter",
        choices=list(REPLAY_ADAPTER_CHOICES),
        default="none",
        help=(
            "Replay adapter wiring. 'none' (default) keeps replay requests 503/fail-closed. "
            "'local-device' wires LocalReplayAdapter (device_replay.py subprocess; real execution still off "
            "until --allow-real-device)."
        ),
    )
    parser.add_argument(
        "--allow-real-device",
        action="store_true",
        help=(
            "Explicitly allow LocalReplayAdapter to spawn the real device_replay.py subprocess. "
            "Requires --replay-adapter local-device; default off (fail-closed)."
        ),
    )
    parser.add_argument(
        "--allow-oracle-verdict",
        action="store_true",
        help=(
            "Accept Oracle verdicts (TARGET_VIOLATION/NOT_REPRODUCED/PRECONDITION_MISSING) from a non-mock adapter. "
            "Requires --replay-adapter local-device --allow-real-device; mock/stub adapters are never accepted."
        ),
    )
    parser.add_argument(
        "--reduction-adapter",
        choices=list(REDUCTION_ADAPTER_CHOICES),
        default="none",
        help=(
            "Reducer adapter wiring. 'none' (default) configures no reducer method (fail-closed; mock removed). "
            "'real-model' requires the explicit --allow-real-reduction flag and an external configuration; "
            "'k2r' requires --allow-k2r-reduction and runs the existing Kea2Reducer script (no LLM call); "
            "'real-model-raw' wires the real-model adapter for raw-trace no-graph ablation runs. "
            "The provider entry label, credential and endpoint are never exposed in health/artifacts."
        ),
    )
    parser.add_argument(
        "--allow-real-reduction",
        action="store_true",
        help=(
            "Explicitly authorize the real-model reducer adapter (and real-model-raw ablation runs). "
            "Must be passed together with --reduction-adapter real-model (or real-model-raw); "
            "default off (fail-closed, no configuration read, no model call)."
        ),
    )
    parser.add_argument(
        "--allow-k2r-reduction",
        action="store_true",
        help=(
            "Explicitly authorize the K2R reducer (existing Kea2Reducer script, no LLM call). "
            "Must be passed together with --reduction-adapter k2r; default off (fail-closed)."
        ),
    )
    parser.add_argument(
        "--k2r-script",
        default=None,
        metavar="PATH",
        help="Existing K2R implementation script (default: D:\\KEA\\v1.0.3\\Kea2\\Reducer_kea\\version_9.0\\pruneStepsLog_v8.py).",
    )
    parser.add_argument("--k2r-python", default=None, metavar="EXE", help="Python executable used to invoke the K2R script.")
    parser.add_argument(
        "--k2r-device-serial",
        default=None,
        metavar="SERIAL",
        help="Device serial for K2R replay; 5554/emulator-5554 is forbidden (default: emulator-5556).",
    )
    parser.add_argument("--k2r-adb-path", default=None, metavar="PATH", help="Optional adb executable path for K2R (KEA_ADB_PATH).")
    parser.add_argument("--k2r-timeout-seconds", type=float, default=None, metavar="SEC", help="K2R subprocess timeout in seconds.")
    parser.add_argument(
        "--reduction-provider",
        default=None,
        metavar="ENTRY",
        help=(
            "Provider entry label to select from the external providers file. CLI-only: the label is never "
            "written to health, launch_options, artifacts, logs or error messages."
        ),
    )
    parser.add_argument(
        "--reduction-model",
        default=None,
        metavar="MODEL",
        help="Optional model-name override for the real-model reducer (the model name may be recorded in call metadata).",
    )
    parser.add_argument(
        "--reduction-providers-config",
        default=None,
        metavar="PATH",
        help="External providers file path outside the repository (default: platform/user-profile default location).",
    )
    parser.add_argument(
        "--reduction-config-source",
        choices=list(REDUCTION_CONFIG_SOURCES),
        default="auto",
        help="Real-model reducer configuration source: auto (environment when present, else file), providers-file, or env.",
    )
    return parser


def _validate_launch_options(
    replay_adapter_name: str,
    allow_real_device: bool,
    allow_oracle_verdict: bool,
    read_only: bool = False,
    *,
    reduction_adapter_name: str = "none",
    allow_real_reduction: bool = False,
    allow_k2r_reduction: bool = False,
) -> Optional[str]:
    """Return a human-readable error for unsafe/incomplete opt-in combinations, else None."""

    if replay_adapter_name not in REPLAY_ADAPTER_CHOICES:
        return f"--replay-adapter must be one of {list(REPLAY_ADAPTER_CHOICES)}"
    if reduction_adapter_name not in REDUCTION_ADAPTER_CHOICES:
        return f"--reduction-adapter must be one of {list(REDUCTION_ADAPTER_CHOICES)}"
    if read_only:
        if replay_adapter_name != "none":
            return "--read-only is mutually exclusive with --replay-adapter local-device (read-only observers never wire a replay adapter)"
        if allow_real_device:
            return "--read-only is mutually exclusive with --allow-real-device"
        if allow_oracle_verdict:
            return "--read-only is mutually exclusive with --allow-oracle-verdict"
        if reduction_adapter_name != "none":
            if reduction_adapter_name == "real-model":
                return "--read-only is mutually exclusive with --reduction-adapter real-model (read-only observers never wire a real reducer)"
            return f"--read-only is mutually exclusive with --reduction-adapter {reduction_adapter_name} (read-only observers never wire a reducer adapter)"
        if allow_real_reduction:
            return "--read-only is mutually exclusive with --allow-real-reduction"
        if allow_k2r_reduction:
            return "--read-only is mutually exclusive with --allow-k2r-reduction"
        return None
    if allow_real_device and replay_adapter_name != "local-device":
        return "--allow-real-device requires --replay-adapter local-device"
    if allow_oracle_verdict and replay_adapter_name != "local-device":
        return "--allow-oracle-verdict requires --replay-adapter local-device"
    if allow_oracle_verdict and not allow_real_device:
        return "--allow-oracle-verdict requires --allow-real-device (explicit real-device opt-in)"
    if reduction_adapter_name in ("real-model", "real-model-raw") and not allow_real_reduction:
        return f"--reduction-adapter {reduction_adapter_name} requires --allow-real-reduction (explicit real-model reducer opt-in)"
    if allow_real_reduction and reduction_adapter_name not in ("real-model", "real-model-raw"):
        return "--allow-real-reduction requires --reduction-adapter real-model or real-model-raw"
    if reduction_adapter_name == "k2r" and not allow_k2r_reduction:
        return "--reduction-adapter k2r requires --allow-k2r-reduction (explicit K2R reducer opt-in, no LLM call)"
    if allow_k2r_reduction and reduction_adapter_name not in ("k2r", "real-model", "real-model-raw"):
        return "--allow-k2r-reduction requires --reduction-adapter real-model, real-model-raw or k2r"
    return None


def _build_real_reduction_adapter(args: Any) -> Any:
    """Lazily construct the real-model reducer adapter (LT-WO-21).

    The reducer factory module is imported only on the explicit real-model +
    allow path; the default no-reducer launcher never imports the network-capable
    adapter module or reads provider configuration.  Construction failures are
    fail-closed: a ``ValueError`` is raised and the launcher must NOT fall back
    to any other reducer.  The returned error message carries only a generic
    adapter code; provider entry labels, credentials and endpoints are never
    echoed here.
    """

    # Lazy import: the reducer package itself does not import the network-capable
    # adapter module at module load time.
    import reducer as reducer_module

    provider = getattr(args, "reduction_provider", None)
    providers_config = getattr(args, "reduction_providers_config", None)
    config_source = getattr(args, "reduction_config_source", "auto")
    model = getattr(args, "reduction_model", None)
    try:
        return reducer_module.build_real_adapter(
            provider=provider,
            providers_config=providers_config,
            config_source=config_source,
            model=model,
        )
    except reducer_module.ReducerError as exc:
        raise ValueError(f"real reduction adapter construction failed: {exc.code}") from exc


def _build_k2r_reduction_adapter(args: Any) -> Any:
    """Lazily construct the K2R reducer adapter (LT-30B, no LLM call).

    Wraps the existing Kea2Reducer script; construction is fail-closed (missing
    script / forbidden 5554 serial -> startup ValueError, never a mock fallback).
    """

    import k2r_reducer as k2r_module

    try:
        return k2r_module.build_k2r_adapter(
            script_path=getattr(args, "k2r_script", None),
            python_executable=getattr(args, "k2r_python", None),
            device_serial=getattr(args, "k2r_device_serial", None),
            adb_path=getattr(args, "k2r_adb_path", None),
            timeout_seconds=getattr(args, "k2r_timeout_seconds", None),
        )
    except k2r_module.K2RAdapterError as exc:
        raise ValueError(f"K2R reduction adapter construction failed: {exc.code}") from exc


def build_app_from_args(
    args: Any,
    *,
    runs_root: Optional[str | Path] = None,
    web_dist: Optional[str | Path] = None,
    uploads_root: Optional[str | Path] = None,
    package_limits: Optional[PackageLimits] = None,
) -> FastAPI:
    """Build the FastAPI app from parsed CLI args (used by ``main`` and tests).

    Defaults (``--replay-adapter none``) leave ``replay_adapter=None`` -> 503.
    ``local-device`` constructs ``LocalReplayAdapter(allow_real_device=<flag>)``;
    no device is started while building the app or serving health.
    LT-WO-15C: supports ``args.runs_root`` and ``args.read_only``; a second
    writable app for the same runs_root raises ``RunsRootLockedError``
    (``RUNS_ROOT_LOCKED``) before cleanup/recovery/serving.
    LT-WO-21: ``--reduction-adapter real-model --allow-real-reduction`` wires the
    real-model reducer; the adapter is constructed only on this explicit path.
    """

    replay_adapter_name = str(getattr(args, "replay_adapter", "none") or "none")
    allow_real_device = bool(getattr(args, "allow_real_device", False))
    allow_oracle_verdict = bool(getattr(args, "allow_oracle_verdict", False))
    read_only = bool(getattr(args, "read_only", False))
    reduction_adapter_name = str(getattr(args, "reduction_adapter", "none") or "none")
    allow_real_reduction = bool(getattr(args, "allow_real_reduction", False))
    allow_k2r_reduction = bool(getattr(args, "allow_k2r_reduction", False))
    effective_runs_root = runs_root if runs_root is not None else getattr(args, "runs_root", None)
    error = _validate_launch_options(
        replay_adapter_name,
        allow_real_device,
        allow_oracle_verdict,
        read_only,
        reduction_adapter_name=reduction_adapter_name,
        allow_real_reduction=allow_real_reduction,
        allow_k2r_reduction=allow_k2r_reduction,
    )
    if error is not None:
        raise ValueError(error)
    replay_adapter = (
        None
        if read_only
        else (LocalReplayAdapter(allow_real_device=allow_real_device) if replay_adapter_name == "local-device" else None)
    )
    reduction_adapter: Any = None
    k2r_adapter: Any = None
    if reduction_adapter_name in ("real-model", "real-model-raw"):
        # Explicit opt-in only: the real reducer adapter is constructed here;
        # any construction failure propagates as a startup failure (no mock
        # fallback).
        reduction_adapter = _build_real_reduction_adapter(args)
        if allow_k2r_reduction:
            # LT-30: expose K2R side by side with real-model (no LLM call).
            k2r_adapter = _build_k2r_reduction_adapter(args)
    elif reduction_adapter_name == "k2r":
        # Explicit opt-in only: wraps the existing K2R script (no LLM call).
        reduction_adapter = _build_k2r_reduction_adapter(args)
        k2r_adapter = reduction_adapter
    application = create_app(
        runs_root=effective_runs_root,
        web_dist=web_dist,
        uploads_root=uploads_root,
        package_limits=package_limits,
        replay_adapter=replay_adapter,
        allow_oracle_verdict=allow_oracle_verdict,
        read_only=read_only,
        reduction_adapter=reduction_adapter,
        allow_real_reduction=allow_real_reduction,
        allow_k2r_reduction=allow_k2r_reduction,
        k2r_adapter=k2r_adapter,
    )
    application.state.launch_options = {
        "replay_adapter": replay_adapter_name,
        "allow_real_device": allow_real_device,
        "allow_oracle_verdict": allow_oracle_verdict,
        "reduction_adapter": reduction_adapter_name,
        "allow_real_reduction": allow_real_reduction,
    }
    # LT-30: keep the legacy launch_options shape unchanged unless K2R is opted in.
    if allow_k2r_reduction:
        application.state.launch_options["allow_k2r_reduction"] = True
    return application


def run_server(
    *,
    port: int = BIND_PORT,
    replay_adapter_name: str = "none",
    allow_real_device: bool = False,
    allow_oracle_verdict: bool = False,
    read_only: bool = False,
    app_override: Optional[FastAPI] = None,
    runs_root: Optional[str | Path] = None,
    web_dist: Optional[str | Path] = None,
    uploads_root: Optional[str | Path] = None,
    reduction_adapter_name: str = "none",
    allow_real_reduction: bool = False,
    allow_k2r_reduction: bool = False,
    reduction_provider: Optional[str] = None,
    reduction_model: Optional[str] = None,
    reduction_providers_config: Optional[str | Path] = None,
    reduction_config_source: str = "auto",
    k2r_script: Optional[str] = None,
    k2r_python: Optional[str] = None,
    k2r_device_serial: Optional[str] = None,
    k2r_adb_path: Optional[str] = None,
    k2r_timeout_seconds: Optional[float] = None,
) -> int:
    """Run uvicorn on 127.0.0.1:<port>; loopback binding is not configurable.

    Returns 0 on clean exit; 2 for invalid options/bind failure; 3 when the
    runs_root writer lock is already held (``RUNS_ROOT_LOCKED``).
    """

    if isinstance(port, bool) or not isinstance(port, int) or not (1 <= port <= 65535):
        print(
            json.dumps({"status": "error", "code": "INVALID_PORT", "message": f"invalid port: {port!r}"}, ensure_ascii=False),
            file=sys.stderr,
        )
        return 2
    option_error = _validate_launch_options(
        replay_adapter_name,
        allow_real_device,
        allow_oracle_verdict,
        read_only,
        reduction_adapter_name=reduction_adapter_name,
        allow_real_reduction=allow_real_reduction,
        allow_k2r_reduction=allow_k2r_reduction,
    )
    if option_error is not None:
        code = "READ_ONLY_OPTIONS_CONFLICT" if (read_only and "--read-only" in option_error) else "LAUNCH_OPTIONS_INVALID"
        print(
            json.dumps({"status": "error", "code": code, "message": option_error}, ensure_ascii=False),
            file=sys.stderr,
        )
        return 2
    try:
        import uvicorn
    except ImportError:
        print(
            json.dumps(
                {
                    "status": "error",
                    "code": "UVICORN_MISSING",
                    "message": "uvicorn is required to start the server; run with the Python 3.9 interpreter that has FastAPI/uvicorn installed",
                },
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 2
    if app_override is not None:
        target_app = app_override
    else:
        try:
            target_app = build_app_from_args(
                argparse.Namespace(
                    replay_adapter=replay_adapter_name,
                    allow_real_device=allow_real_device,
                    allow_oracle_verdict=allow_oracle_verdict,
                    read_only=read_only,
                    runs_root=runs_root,
                    reduction_adapter=reduction_adapter_name,
                    allow_real_reduction=allow_real_reduction,
                    allow_k2r_reduction=allow_k2r_reduction,
                    reduction_provider=reduction_provider,
                    reduction_model=reduction_model,
                    reduction_providers_config=reduction_providers_config,
                    reduction_config_source=reduction_config_source,
                    k2r_script=k2r_script,
                    k2r_python=k2r_python,
                    k2r_device_serial=k2r_device_serial,
                    k2r_adb_path=k2r_adb_path,
                    k2r_timeout_seconds=k2r_timeout_seconds,
                ),
                runs_root=runs_root,
                web_dist=web_dist,
                uploads_root=uploads_root,
            )
        except RunsRootLockedError as exc:
            # LT-WO-15C fail-closed startup: no cleanup/recovery/serving happened.
            print(
                json.dumps(
                    {"status": "error", "code": exc.code, "message": str(exc), "details": exc.details},
                    ensure_ascii=False,
                ),
                file=sys.stderr,
            )
            return 3
        except RunServiceError as exc:
            print(
                json.dumps(
                    {"status": "error", "code": exc.code, "message": str(exc), "details": exc.details},
                    ensure_ascii=False,
                ),
                file=sys.stderr,
            )
            return 2
        except ValueError as exc:
            print(
                json.dumps({"status": "error", "code": "LAUNCH_OPTIONS_INVALID", "message": str(exc)}, ensure_ascii=False),
                file=sys.stderr,
            )
            return 2
    if target_app.state.launch_options is None:
        target_app.state.launch_options = {
            "replay_adapter": replay_adapter_name,
            "allow_real_device": bool(allow_real_device),
            "allow_oracle_verdict": bool(allow_oracle_verdict),
            "reduction_adapter": reduction_adapter_name,
            "allow_real_reduction": bool(allow_real_reduction),
        }
        if allow_k2r_reduction:
            target_app.state.launch_options["allow_k2r_reduction"] = True
    target_app.state.bind_host = BIND_HOST
    target_app.state.bind_port = port
    print(
        f"LLM-TR local backend starting on http://{BIND_HOST}:{port} "
        f"(loopback only; read_only={bool(read_only)}; runs_root={target_app.state.service.runs_root}; "
        f"replay_adapter={replay_adapter_name}; allow_real_device={bool(allow_real_device)}; "
        f"allow_oracle_verdict={bool(allow_oracle_verdict)}; "
        f"reduction_adapter={reduction_adapter_name}; allow_real_reduction={bool(allow_real_reduction)}; "
        f"allow_k2r_reduction={bool(allow_k2r_reduction)}; mock/stub never accept Oracle verdicts)",
        flush=True,
    )
    try:
        uvicorn.run(target_app, host=BIND_HOST, port=port, log_level="info")
    except OSError as exc:
        print(json.dumps({"status": "error", "code": "BIND_FAILED", "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    finally:
        # LT-WO-15C: release the writer lock on normal shutdown/errors; an abrupt
        # process death is covered by the OS releasing the file lock.
        try:
            target_app.state.service.close()
        except Exception:  # noqa: BLE001 - never mask the server result on cleanup
            pass
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)
    option_error = _validate_launch_options(
        args.replay_adapter,
        bool(args.allow_real_device),
        bool(args.allow_oracle_verdict),
        bool(args.read_only),
        reduction_adapter_name=args.reduction_adapter,
        allow_real_reduction=bool(args.allow_real_reduction),
        allow_k2r_reduction=bool(args.allow_k2r_reduction),
    )
    if option_error is not None:
        parser.error(option_error)
    return run_server(
        port=args.port,
        replay_adapter_name=args.replay_adapter,
        allow_real_device=bool(args.allow_real_device),
        allow_oracle_verdict=bool(args.allow_oracle_verdict),
        read_only=bool(args.read_only),
        runs_root=args.runs_root,
        reduction_adapter_name=args.reduction_adapter,
        allow_real_reduction=bool(args.allow_real_reduction),
        allow_k2r_reduction=bool(args.allow_k2r_reduction),
        reduction_provider=args.reduction_provider,
        reduction_model=args.reduction_model,
        reduction_providers_config=args.reduction_providers_config,
        reduction_config_source=args.reduction_config_source,
        k2r_script=args.k2r_script,
        k2r_python=args.k2r_python,
        k2r_device_serial=args.k2r_device_serial,
        k2r_adb_path=args.k2r_adb_path,
        k2r_timeout_seconds=args.k2r_timeout_seconds,
    )


if __name__ == "__main__":
    raise SystemExit(main())
