"""LT-WO-15C regression tests: shared runs_root isolation and --read-only observers.

Run with either interpreter that has FastAPI/httpx for the HTTP/CLI classes:

    py -3.9 -B -m unittest tests.test_platform_lt15c_lock_readonly -v
    D:\\Anaconda\\python.exe -B -m unittest tests.test_platform_lt15c_lock_readonly -v

Pure lock/restart/observer tests run even without FastAPI.  No AVD, device,
Replayer, real LLM, network or default repository runs_root is touched here:
all fixtures live in temp directories and no replay adapter is configured.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "platform" / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import run_service  # noqa: E402
from reducer import MockTargetRoundAdapter  # noqa: E402
from run_service import CreateRunInput, RunsRootLockedError, RunService, RunServiceError  # noqa: E402
from runs_root_lock import (  # noqa: E402
    RunsRootLock,
    RunsRootLockedError as LockModuleLockedError,
    lock_path_for_runs_root,
    read_lock_metadata,
)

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


ACTIVE_SCHEMA = "llm-tr-run-manifest-1"


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(text)


def _tree(base: Path) -> Dict[str, bytes]:
    """Snapshot all files under base (relative posix path -> bytes)."""

    result: Dict[str, bytes] = {}
    if not base.is_dir():
        return result
    for path in sorted(base.rglob("*")):
        if path.is_file():
            result[path.relative_to(base).as_posix()] = path.read_bytes()
    return result


def _make_active_run(service: RunService, run_id: str, state: str) -> Tuple[Path, bytes]:
    """Create a real run via the writer, then put it into active QUEUED/REPLAYING state."""

    service.create_run(CreateRunInput(run_id=run_id, note="LT-WO-15C active-run fixture"))
    run_dir = service.runs_root / run_id
    manifest_path = run_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    now = "2026-12-18T03:00:00.000Z"
    manifest["state"] = state
    manifest["status"] = "replay_running" if state == "REPLAYING" else "replay_queued"
    manifest["offline_only"] = False
    manifest["replay_started"] = state == "REPLAYING"
    manifest["reserved_states_entered"] = True
    manifest["state_history"] = [entry for entry in manifest.get("state_history", []) if entry.get("state") in ("UPLOADED", "NORMALIZED", "REDUCED", "VALIDATED")]
    manifest["state_history"].append({"state": "QUEUED", "at": now, "detail": "LT-WO-15C active fixture queued", "job_id": "replay-lt15c-active"})
    if state == "REPLAYING":
        manifest["state_history"].append({"state": "REPLAYING", "at": now, "detail": "LT-WO-15C active fixture replaying", "job_id": "replay-lt15c-active"})
    replay = dict(manifest.get("replay") or {})
    replay.update(
        {
            "status": state,
            "job_id": "replay-lt15c-active",
            "attempt": 1,
            "queued_at": now,
            "started_at": now if state == "REPLAYING" else None,
            "progress": {"stage": "starting" if state == "REPLAYING" else "queued", "job_id": "replay-lt15c-active"},
            "execution_status": None,
            "oracle_status": "NOT_EVALUABLE",
            "target_reproduced": None,
        }
    )
    manifest["replay"] = replay
    manifest["updated_at"] = now
    _write_json(manifest_path, manifest)
    return run_dir, manifest_path.read_bytes()


def _make_staging(runs_root: Path, run_id: str, token: str = "abcdef012345") -> Path:
    staging = runs_root / f".replay_staging_{run_id}_{token}.tmp"
    staging.mkdir(parents=True, exist_ok=False)
    (staging / "device_manifest.json").write_bytes(b'{"partial": true}\n')
    nested = staging / "nested"
    nested.mkdir()
    (nested / "part.bin").write_bytes(b"partial-bytes")
    return staging


def _active_manifest_state(run_dir: Path) -> Dict[str, Any]:
    return json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))


class RunsRootSingleWriterTests(unittest.TestCase):
    """Pure RunService/lock regression tests (no FastAPI required)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.runs_root = self.tmp / "runs"
        self.uploads_root = self.tmp / "uploads"
        self.lock_path = lock_path_for_runs_root(self.runs_root)

    def _new_writer(self, runs_root: Optional[Path] = None, *, auto_recover: bool = False) -> RunService:
        service = RunService(
            runs_root=runs_root or self.runs_root,
            uploads_root=self.uploads_root,
            auto_recover_replay=auto_recover,
            reduction_adapter=MockTargetRoundAdapter(),
        )
        self.addCleanup(service.close)
        return service

    # ---- requirement 1: second writer must fail closed ------------------- #

    def test_second_writer_fails_closed_and_preserves_active_runs_and_staging(self) -> None:
        writer = self._new_writer(auto_recover=False)
        fixture: List[Tuple[Path, Path, bytes, Path]] = []
        for state, run_id, token in (("QUEUED", "lt15c-active-queued", "aaaaaaaaaaaa"), ("REPLAYING", "lt15c-active-replaying", "bbbbbbbbbbbb")):
            run_dir, manifest_before = _make_active_run(writer, run_id, state)
            staging = _make_staging(writer.runs_root, run_id, token)
            fixture.append((run_dir, staging, manifest_before, staging))
        runs_before = _tree(writer.runs_root)
        holder_before = read_lock_metadata(self.lock_path)
        self.assertIsNotNone(holder_before)
        self.assertEqual(holder_before.get("pid"), os.getpid())

        # 1) second pure RunService
        with self.assertRaises(RunsRootLockedError) as caught:
            RunService(runs_root=self.runs_root, uploads_root=self.uploads_root)
        self.assertEqual(caught.exception.code, "RUNS_ROOT_LOCKED")
        self.assertEqual(caught.exception.status_code, 503)
        details = caught.exception.details or {}
        self.assertEqual(details.get("lock_path"), str(self.lock_path))
        self.assertEqual((details.get("holder") or {}).get("pid"), os.getpid())
        self.assertIn("fail-closed", str(caught.exception))

        # 2) second FastAPI app (if FastAPI is available in this interpreter)
        if FASTAPI_AVAILABLE:
            with self.assertRaises(RunsRootLockedError) as caught_api:
                api_module.create_app(runs_root=self.runs_root, uploads_root=self.uploads_root, web_dist=self.tmp / "nodist")
            self.assertEqual(caught_api.exception.code, "RUNS_ROOT_LOCKED")

        # Fail-closed proof: nothing under runs_root changed, no cleanup/recovery.
        self.assertEqual(_tree(writer.runs_root), runs_before)
        for run_dir, staging, manifest_before, _ in fixture:
            state = "QUEUED" if "queued" in run_dir.name else "REPLAYING"
            self.assertEqual((run_dir / "manifest.json").read_bytes(), manifest_before)
            manifest = _active_manifest_state(run_dir)
            self.assertEqual(manifest["state"], state)
            self.assertEqual(manifest["replay"]["status"], state)
            self.assertTrue(staging.is_dir(), "second writer must not clean staging")
            self.assertTrue((staging / "device_manifest.json").is_file())
            self.assertFalse(any(err.get("code") == "REPLAY_INTERRUPTED" for err in manifest.get("errors", [])))
        holder_after = read_lock_metadata(self.lock_path)
        self.assertEqual(holder_after.get("pid"), holder_before.get("pid"))
        self.assertEqual(holder_after.get("acquired_at"), holder_before.get("acquired_at"))
        # First writer remains fully alive and owning the lock.
        self.assertTrue(writer.runs_root_lock_info()["held"])
        self.assertEqual(writer.get_run("lt15c-active-replaying")["state"], "REPLAYING")

    # ---- requirement 2: read-only observer has no side effects ----------- #

    def test_read_only_observer_coexists_and_never_cleans_recovers_or_writes(self) -> None:
        writer = self._new_writer(auto_recover=False)
        run_dir, manifest_before = _make_active_run(writer, "lt15c-observer-replaying", "REPLAYING")
        staging = _make_staging(writer.runs_root, "lt15c-observer-replaying", "cccccccccccc")
        runs_before = _tree(writer.runs_root)
        # A live writer holds the lock byte, so compare holder metadata (a whole-file
        # read can be blocked by Windows byte-range locking) rather than raw bytes.
        holder_before = read_lock_metadata(self.lock_path)

        observer = RunService(
            runs_root=self.runs_root,
            uploads_root=self.uploads_root,
            auto_recover_replay=True,  # must be forced off in read-only mode
            read_only=True,
        )
        self.addCleanup(observer.close)
        self.assertTrue(observer.read_only)
        self.assertFalse(observer.auto_recover_replay)
        self.assertIsNone(observer.replay_adapter)
        self.assertEqual(observer.recovered_interrupted_count, 0)
        self.assertIsNone(observer._replay_worker_thread, "read-only observer must not start a replay worker")
        cleanup = observer.staging_cleanup_result
        self.assertTrue(cleanup["skipped"])
        self.assertEqual(cleanup["skipped_reason"], "read_only")
        self.assertEqual(cleanup["cleaned"], [])
        self.assertEqual(cleanup["cleaned_count"], 0)
        info = observer.describe()
        self.assertTrue(info["read_only"])
        self.assertFalse(info["auto_recover_replay"])
        self.assertEqual(info["runs_root"], str(self.runs_root.resolve()))
        self.assertEqual(info["runs_root_lock"]["mode"], "read-only-observer")
        self.assertFalse(info["runs_root_lock"]["held"])
        self.assertFalse(info["replay_supported"])

        # Reads work and observe the active state unchanged.
        self.assertEqual([item["run_id"] for item in observer.list_runs()], ["lt15c-observer-replaying"])
        detail = observer.get_run("lt15c-observer-replaying")
        self.assertEqual(detail["state"], "REPLAYING")
        self.assertEqual(detail["status"], "replay_running")

        # Direct writes are rejected with READ_ONLY/403; worker start is rejected.
        with self.assertRaises(RunServiceError) as caught_create:
            observer.create_run(CreateRunInput(run_id="lt15c-should-not-exist"))
        self.assertEqual(caught_create.exception.code, "READ_ONLY")
        self.assertEqual(caught_create.exception.status_code, 403)
        with self.assertRaises(RunServiceError) as caught_ingest:
            observer.ingest_package("x.zip", io.BytesIO(b"not-a-zip"))
        self.assertEqual(caught_ingest.exception.code, "READ_ONLY")
        self.assertEqual(caught_ingest.exception.status_code, 403)
        with self.assertRaises(RunServiceError) as caught_enqueue:
            observer.enqueue_replay("lt15c-observer-replaying")
        self.assertEqual(caught_enqueue.exception.code, "READ_ONLY")
        self.assertEqual(caught_enqueue.exception.status_code, 403)
        with self.assertRaises(RunServiceError) as caught_worker:
            observer._ensure_replay_worker()
        self.assertEqual(caught_worker.exception.code, "READ_ONLY")
        self.assertIsNone(observer._replay_worker_thread)

        # No side effects: no cleanup, no recovery, no run writes, no lock change.
        self.assertEqual((run_dir / "manifest.json").read_bytes(), manifest_before)
        self.assertEqual(_active_manifest_state(run_dir)["state"], "REPLAYING")
        self.assertTrue(staging.is_dir())
        self.assertEqual(_tree(writer.runs_root), runs_before)
        holder_after = read_lock_metadata(self.lock_path)
        self.assertEqual(holder_after.get("pid"), (holder_before or {}).get("pid"))
        self.assertEqual(holder_after.get("acquired_at"), (holder_before or {}).get("acquired_at"))
        self.assertTrue(writer.runs_root_lock_info()["held"], "observer must not release/steal the writer lock")
        self.assertFalse((writer.runs_root / "lt15c-should-not-exist").exists())

    # ---- requirement 3: real restart still recovers + cleans staging ----- #

    def test_real_restart_recovers_queued_and_replaying_and_cleans_staging(self) -> None:
        first = self._new_writer(auto_recover=False)
        queued_dir, queued_before = _make_active_run(first, "lt15c-restart-queued", "QUEUED")
        replaying_dir, replaying_before = _make_active_run(first, "lt15c-restart-replaying", "REPLAYING")
        staging = _make_staging(first.runs_root, "lt15c-restart-replaying", "dddddddddddd")
        first_pid = os.getpid()
        first.close()
        self.assertFalse(first.runs_root_lock_info()["held"])
        # Process exit leaves the lock file behind; its PID metadata is stale and
        # must NOT block a legitimate restart (the OS lock is gone).
        stale = read_lock_metadata(self.lock_path)
        self.assertIsNotNone(stale)
        self.assertEqual(stale.get("pid"), first_pid)
        _write_json(self.lock_path, {"schema": "llm-tr-runs-root-lock-1", "pid": 999999, "runs_root": str(self.runs_root), "note": "stale metadata only"})

        second = self._new_writer(auto_recover=True)
        self.assertTrue(second.runs_root_lock_info()["held"])
        self.assertEqual((read_lock_metadata(self.lock_path) or {}).get("pid"), os.getpid())
        self.assertTrue(second.auto_recover_replay)
        # Single-instance startup staging cleanup still works.
        self.assertFalse(staging.exists(), "writable single-instance restart must clean its stale staging dir")
        self.assertEqual(second.staging_cleanup_result["cleaned"], [staging.name])
        self.assertEqual(second.staging_cleanup_result["cleaned_count"], 1)
        self.assertEqual(second.recovered_interrupted_count, 2)
        # Second recovery pass is a no-op.
        self.assertEqual(second._recover_interrupted_replay_jobs(), 0)

        queued = second.get_run("lt15c-restart-queued")
        replaying = second.get_run("lt15c-restart-replaying")
        for detail, run_dir, before, expected_state in (
            (queued, queued_dir, queued_before, "QUEUED"),
            (replaying, replaying_dir, replaying_before, "REPLAYING"),
        ):
            self.assertNotEqual((run_dir / "manifest.json").read_bytes(), before)
            self.assertEqual(detail["state"], "VERDICT")
            self.assertEqual(detail["status"], "replay_interrupted")
            self.assertEqual(detail["replay"]["status"], "INTERRUPTED")
            self.assertFalse(detail["is_replay_result"])
            self.assertFalse(detail["replay"]["verdict"]["is_replay_result"])
            self.assertEqual(detail["replay"]["verdict"]["kind"], "interrupted")
            self.assertEqual(detail["replay"]["oracle_status"], "NOT_EVALUABLE")
            self.assertIsNone(detail["replay"]["target_reproduced"])
            self.assertTrue(any(err.get("code") == "REPLAY_INTERRUPTED" for err in detail.get("errors", [])))
            self.assertTrue(any(err.get("code") == "REPLAY_INTERRUPTED" for err in detail["replay"].get("errors", [])))
            self.assertEqual(detail["state_history"][-1]["state"], "VERDICT")
            self.assertEqual(detail["state_history"][-1]["recovered_from"], expected_state)
            self.assertFalse((run_dir / "replay-result-1.json").exists())
        self.assertEqual(replaying["replay"]["execution_status"], "INFRA_ERROR")
        self.assertIsNone(queued["replay"]["execution_status"])
        self.assertEqual(queued["state_history"][-1]["recovered_from"], "QUEUED")
        self.assertEqual(replaying["state_history"][-1]["recovered_from"], "REPLAYING")

    # ---- requirement 2: isolated runs_root cannot see/affect first root -- #

    def test_isolated_runs_root_coexists_and_cannot_see_or_affect_first_root(self) -> None:
        root_a = self.tmp / "runs_a"
        root_b = self.tmp / "runs_b"
        writer_a = self._new_writer(root_a, auto_recover=False)
        run_a_dir, run_a_before = _make_active_run(writer_a, "lt15c-root-a-active", "REPLAYING")
        tree_a_before = _tree(root_a)

        writer_b = self._new_writer(root_b, auto_recover=False)
        self.assertEqual(writer_b.list_runs(), [], "isolated root B must not see root A runs")
        created_b = writer_b.create_run(CreateRunInput(run_id="lt15c-root-b-only"))
        self.assertEqual(created_b["run_id"], "lt15c-root-b-only")
        self.assertEqual([item["run_id"] for item in writer_b.list_runs()], ["lt15c-root-b-only"])
        self.assertEqual([item["run_id"] for item in writer_a.list_runs()], ["lt15c-root-a-active"])
        # Writes on B do not appear/modify A, and both writers hold independent locks.
        self.assertEqual(_tree(root_a), tree_a_before)
        self.assertEqual((run_a_dir / "manifest.json").read_bytes(), run_a_before)
        self.assertEqual(_active_manifest_state(run_a_dir)["state"], "REPLAYING")
        self.assertTrue(writer_a.runs_root_lock_info()["held"])
        self.assertTrue(writer_b.runs_root_lock_info()["held"])
        self.assertNotEqual(lock_path_for_runs_root(root_a), lock_path_for_runs_root(root_b))
        # A read-only observer on isolated root B cannot see A either.
        observer_b = RunService(runs_root=root_b, uploads_root=self.uploads_root, read_only=True)
        self.addCleanup(observer_b.close)
        self.assertEqual([item["run_id"] for item in observer_b.list_runs()], ["lt15c-root-b-only"])
        self.assertFalse((root_b / "lt15c-root-a-active").exists())

    # ---- stale lock + process exit/crash --------------------------------- #

    def test_stale_legacy_lock_file_does_not_block_a_new_writer(self) -> None:
        writer = self._new_writer(auto_recover=False)
        _make_active_run(writer, "lt15c-stale-holder", "REPLAYING")
        writer.close()
        # Legacy/stale metadata at byte 0 with a dead PID and no OS lock.
        self.lock_path.write_text(json.dumps({"pid": 424242, "runs_root": str(self.runs_root), "holder": "stale"}), encoding="utf-8")
        restarted = self._new_writer(auto_recover=True)
        self.assertTrue(restarted.runs_root_lock_info()["held"])
        self.assertEqual((read_lock_metadata(self.lock_path) or {}).get("pid"), os.getpid())
        # Restart command still runs the original fail-closed recovery.
        recovered = restarted.get_run("lt15c-stale-holder")
        self.assertEqual(recovered["state"], "VERDICT")
        self.assertEqual(recovered["status"], "replay_interrupted")
        self.assertEqual(recovered["replay"]["status"], "INTERRUPTED")

    def test_os_lock_is_released_after_child_process_exit_or_abnormal_kill(self) -> None:
        def spawn_holder(hold_seconds: float = 30.0) -> subprocess.Popen:
            code = (
                "import sys, time\n"
                f"sys.path.insert(0, {str(BACKEND)!r})\n"
                "from runs_root_lock import RunsRootLock\n"
                f"lock = RunsRootLock({str(self.runs_root)!r}).acquire()\n"
                "print('READY', flush=True)\n"
                f"time.sleep({hold_seconds!r})\n"
                "lock.release()\n"
            )
            return subprocess.Popen([sys.executable, "-B", "-c", code], cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

        # 1) live child -> parent blocked (OS lock, not PID text).
        child = spawn_holder(30.0)
        try:
            self.assertEqual(child.stdout.readline().strip(), "READY")
            with self.assertRaises(LockModuleLockedError) as caught:
                RunsRootLock(self.runs_root).acquire()
            self.assertEqual(caught.exception.code, "RUNS_ROOT_LOCKED")
            self.assertEqual((caught.exception.details.get("holder") or {}).get("pid"), child.pid)
        finally:
            child.kill()
            child.wait(timeout=10)
            for stream in (child.stdout, child.stderr):
                if stream is not None:
                    stream.close()
        # 2) abnormal termination -> OS lock gone; stale file/PID does not block.
        with RunsRootLock(self.runs_root) as lock:
            self.assertTrue(lock.is_held())
            self.assertEqual((read_lock_metadata(self.lock_path) or {}).get("pid"), os.getpid())

        # 3) graceful child exit -> parent blocked while alive, succeeds after exit.
        child2 = spawn_holder(1.2)
        try:
            self.assertEqual(child2.stdout.readline().strip(), "READY")
            with self.assertRaises(LockModuleLockedError):
                RunsRootLock(self.runs_root).acquire()
        finally:
            child2.wait(timeout=15)
            for stream in (child2.stdout, child2.stderr):
                if stream is not None:
                    stream.close()
        with RunsRootLock(self.runs_root) as lock2:
            self.assertTrue(lock2.is_held())
            self.assertEqual((read_lock_metadata(self.lock_path) or {}).get("pid"), os.getpid())


@unittest.skipUnless(FASTAPI_AVAILABLE, f"FastAPI/httpx not installed in this interpreter (use py -3.9): {FASTAPI_IMPORT_ERROR}")
class ReadOnlyObserverHttpAndCliTests(unittest.TestCase):
    """HTTP/CLI regression tests for LT-WO-15C (no replay/device adapter is ever wired)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.runs_root = self.tmp / "runs"
        self.uploads_root = self.tmp / "uploads"
        self.web_dist = self.tmp / "no_web_dist"  # avoids depending on a web build
        self.lock_path = lock_path_for_runs_root(self.runs_root)

    def _app(self, *, runs_root: Optional[Path] = None, read_only: bool = False, uploads_root: Optional[Path] = None) -> Any:
        app = api_module.create_app(
            runs_root=runs_root or self.runs_root,
            uploads_root=uploads_root or self.uploads_root,
            web_dist=self.web_dist,
            read_only=read_only,
            reduction_adapter=None if read_only else MockTargetRoundAdapter(),
        )
        self.addCleanup(app.state.service.close)
        return app

    def _seed_active_replaying(self) -> Tuple[Path, Path, bytes, Path]:
        writer_app = self._app()
        writer = writer_app.state.service
        run_dir, manifest_before = _make_active_run(writer, "lt15c-http-active", "REPLAYING")
        staging = _make_staging(writer.runs_root, "lt15c-http-active", "eeeeeeeeeeee")
        return writer_app, run_dir, staging, manifest_before

    # ---- dual launch failure + observer behavior -------------------------- #

    def test_second_writable_app_fails_and_read_only_observer_is_get_only_and_side_effect_free(self) -> None:
        writer_app, run_dir, staging, manifest_before = self._seed_active_replaying()
        writer = writer_app.state.service
        runs_before = _tree(self.runs_root)
        holder_before = read_lock_metadata(self.lock_path)

        # Second writable API app: direct startup failure, no cleanup/recovery/writes.
        with self.assertRaises(RunsRootLockedError) as caught:
            api_module.create_app(runs_root=self.runs_root, uploads_root=self.uploads_root, web_dist=self.web_dist)
        self.assertEqual(caught.exception.code, "RUNS_ROOT_LOCKED")
        self.assertEqual((caught.exception.details.get("holder") or {}).get("pid"), os.getpid())
        self.assertEqual((run_dir / "manifest.json").read_bytes(), manifest_before)
        self.assertEqual(_active_manifest_state(run_dir)["state"], "REPLAYING")
        self.assertTrue(staging.is_dir())
        self.assertEqual(_tree(self.runs_root), runs_before)
        self.assertEqual((read_lock_metadata(self.lock_path) or {}).get("acquired_at"), (holder_before or {}).get("acquired_at"))

        observer_app = self._app(read_only=True)
        observer = observer_app.state.service
        client = TestClient(observer_app)
        health = client.get("/api/health").json()
        self.assertEqual(health["status"], "ok")
        self.assertEqual(health["read_only"], True)
        self.assertEqual(health["auto_recover_replay"], False)
        self.assertEqual(health["runs_root"], str(self.runs_root.resolve()))
        self.assertEqual(health["runs_root_lock"]["mode"], "read-only-observer")
        self.assertFalse(health["runs_root_lock"]["held"])
        self.assertEqual(health["replay_staging_cleanup"]["skipped"], True)
        self.assertEqual(health["replay_staging_cleanup"]["skipped_reason"], "read_only")
        self.assertFalse(health["replay_adapter_configured"])
        self.assertFalse(health["replay_supported"])
        self.assertIsNone(observer._replay_worker_thread)

        # GET/HEAD are served and read the active run without recovering it.
        listing = client.get("/api/runs")
        self.assertEqual(listing.status_code, 200, listing.text)
        self.assertEqual([item["run_id"] for item in listing.json()["runs"]], ["lt15c-http-active"])
        self.assertEqual(listing.json()["runs"][0]["state"], "REPLAYING")
        detail = client.get("/api/runs/lt15c-http-active")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["state"], "REPLAYING")
        self.assertEqual(detail.json()["status"], "replay_running")
        self.assertEqual(client.get("/api/runs/lt15c-http-active/result").status_code, 200)
        self.assertEqual(client.get("/api/runs/lt15c-http-active/artifacts/graph.json").status_code, 200)
        head_health = client.head("/api/health")
        self.assertEqual(head_health.status_code, 200)
        self.assertEqual(head_health.content, b"")
        self.assertEqual(client.head("/api/runs/lt15c-http-active").status_code, 200)

        # Every non-GET/HEAD method is 403 READ_ONLY (before any route/body handling).
        write_calls = [
            ("post", "/api/runs", {"json": {"run_id": "lt15c-blocked"}}),
            ("post", "/api/runs/lt15c-http-active/replay", {}),
            ("post", "/api/packages", {"files": {"file": ("x.zip", b"x", "application/zip")}}),
            ("put", "/api/runs/lt15c-http-active", {"json": {}}),
            ("patch", "/api/runs/lt15c-http-active", {"json": {}}),
            ("delete", "/api/runs/lt15c-http-active", {}),
            ("options", "/api/runs", {}),
        ]
        for method, path, kwargs in write_calls:
            with self.subTest(method=method, path=path):
                response = getattr(client, method)(path, **kwargs)
                self.assertEqual(response.status_code, 403, response.text)
                payload = response.json()["detail"]
                self.assertEqual(payload["code"], "READ_ONLY")
                self.assertEqual(payload["details"]["read_only"], True)
                self.assertEqual(payload["details"]["method"], method.upper())
                self.assertEqual(response.headers.get("allow"), "GET, HEAD")

        # No side effects from the observer or rejected writes.
        self.assertEqual((run_dir / "manifest.json").read_bytes(), manifest_before)
        self.assertEqual(_active_manifest_state(run_dir)["state"], "REPLAYING")
        self.assertTrue(staging.is_dir())
        self.assertEqual(_tree(self.runs_root), runs_before)
        self.assertEqual((read_lock_metadata(self.lock_path) or {}).get("pid"), os.getpid())
        self.assertTrue(writer.runs_root_lock_info()["held"])
        self.assertFalse((self.runs_root / "lt15c-blocked").exists())
        self.assertFalse(observer.runs_root_lock_info()["held"])

    # ---- read-only CLI, no lock file, no recovery/cleanup ----------------- #

    def test_read_only_cli_observer_creates_no_lock_and_skips_cleanup_and_recovery(self) -> None:
        # Seed an active run + staging with a writer, then close it (no live writer).
        writer_app = self._app()
        writer = writer_app.state.service
        run_dir, manifest_before = _make_active_run(writer, "lt15c-readonly-cli-active", "REPLAYING")
        staging = _make_staging(self.runs_root, "lt15c-readonly-cli-active", "ffffffffffff")
        writer.close()
        runs_before = _tree(self.runs_root)
        self.lock_path.unlink()  # no lock file at all before the observer starts
        self.assertFalse(self.lock_path.exists())

        parser = api_module._build_arg_parser()
        args = parser.parse_args(["--read-only", "--runs-root", str(self.runs_root), "--port", "8131"])
        self.assertEqual(args.read_only, True)
        self.assertEqual(args.runs_root, str(self.runs_root))
        app = api_module.build_app_from_args(args, uploads_root=self.uploads_root, web_dist=self.web_dist)
        self.addCleanup(app.state.service.close)
        client = TestClient(app)
        health = client.get("/api/health").json()
        self.assertTrue(health["read_only"])
        self.assertFalse(health["auto_recover_replay"])
        self.assertEqual(health["runs_root"], str(self.runs_root.resolve()))
        self.assertEqual(health["runs_root_lock"]["mode"], "read-only-observer")
        self.assertEqual(
            health["launch_options"],
            {
                "replay_adapter": "none",
                "allow_real_device": False,
                "allow_oracle_verdict": False,
                "reduction_adapter": "none",
                "allow_real_reduction": False,
            },
        )
        # Observer itself creates no lock file and does not recover/clean.
        self.assertFalse(self.lock_path.exists(), "read-only observer must not create the writer lock file")
        self.assertEqual((run_dir / "manifest.json").read_bytes(), manifest_before)
        self.assertEqual(_active_manifest_state(run_dir)["state"], "REPLAYING")
        self.assertTrue(staging.is_dir())
        self.assertEqual(_tree(self.runs_root), runs_before)
        self.assertIsNone(app.state.service._replay_worker_thread)
        self.assertEqual(client.get("/api/runs/lt15c-readonly-cli-active").json()["state"], "REPLAYING")
        self.assertEqual(client.post("/api/runs", json={"run_id": "nope"}).status_code, 403)
        self.assertFalse(self.lock_path.exists())
        self.assertEqual(_active_manifest_state(run_dir)["state"], "REPLAYING")

    # ---- isolated --runs-root service ------------------------------------- #

    def test_isolated_runs_root_service_cannot_see_or_affect_first_root(self) -> None:
        writer_a = self._app()
        run_a_dir, run_a_before = _make_active_run(writer_a.state.service, "lt15c-a-only", "REPLAYING")
        tree_a_before = _tree(self.runs_root)

        root_b = self.tmp / "runs_isolated_b"
        # Build the second service via CLI args --runs-root (default writable, no adapter).
        parser = api_module._build_arg_parser()
        args_b = parser.parse_args(["--runs-root", str(root_b), "--port", "8132"])
        app_b = api_module.build_app_from_args(args_b, uploads_root=self.uploads_root, web_dist=self.web_dist)
        self.addCleanup(app_b.state.service.close)
        client_b = TestClient(app_b)
        health_b = client_b.get("/api/health").json()
        self.assertEqual(health_b["runs_root"], str(root_b.resolve()))
        self.assertFalse(health_b["read_only"])
        self.assertTrue(health_b["auto_recover_replay"])
        self.assertTrue(health_b["runs_root_lock"]["held"])
        self.assertEqual(client_b.get("/api/runs").json()["runs"], [])
        # Default CLI has no reducer method: creation must fail closed (mock removed).
        created = client_b.post("/api/runs", json={"run_id": "lt15c-b-only"})
        self.assertEqual(created.status_code, 400, created.text)
        self.assertEqual(created.json()["detail"]["code"], "REDUCTION_METHOD_REQUIRED")
        self.assertFalse((root_b / "lt15c-b-only").exists())
        # Seed a verified run via an explicitly injected test stub service on root B.
        app_b.state.service.close()
        seed_b = RunService(
            runs_root=root_b,
            uploads_root=self.uploads_root,
            reduction_adapter=MockTargetRoundAdapter(),
        )
        self.addCleanup(seed_b.close)
        seed_b.create_run(CreateRunInput(run_id="lt15c-b-only"))
        seed_b.close()
        self.assertEqual([item["run_id"] for item in client_b.get("/api/runs").json()["runs"]], ["lt15c-b-only"])
        # A cannot see B; A unchanged; B observer only sees B.
        self.assertEqual([item["run_id"] for item in TestClient(writer_a).get("/api/runs").json()["runs"]], ["lt15c-a-only"])
        self.assertEqual(_tree(self.runs_root), tree_a_before)
        self.assertEqual((run_a_dir / "manifest.json").read_bytes(), run_a_before)
        self.assertEqual(_active_manifest_state(run_a_dir)["state"], "REPLAYING")
        observer_b_app = self._app(runs_root=root_b, read_only=True)
        observer_b = TestClient(observer_b_app)
        self.assertEqual([item["run_id"] for item in observer_b.get("/api/runs").json()["runs"]], ["lt15c-b-only"])
        self.assertEqual(observer_b.get("/api/runs/lt15c-a-only").status_code, 404)
        self.assertEqual(_tree(root_b).get("lt15c-a-only/manifest.json"), None)

    # ---- read-only CLI option conflicts rejected -------------------------- #

    def test_read_only_launch_option_conflicts_are_rejected_without_side_effects(self) -> None:
        parser = api_module._build_arg_parser()
        bad_argv = [
            ["--read-only", "--replay-adapter", "local-device"],
            ["--read-only", "--allow-real-device"],
            ["--read-only", "--allow-oracle-verdict"],
            ["--read-only", "--replay-adapter", "local-device", "--allow-real-device", "--allow-oracle-verdict"],
        ]
        for argv in bad_argv:
            with self.subTest(argv=argv):
                args = parser.parse_args(argv)
                self.assertIsNotNone(api_module._validate_launch_options(args.replay_adapter, bool(args.allow_real_device), bool(args.allow_oracle_verdict), bool(args.read_only)))
                with self.assertRaises(ValueError):
                    api_module.build_app_from_args(args, runs_root=self.runs_root, uploads_root=self.uploads_root, web_dist=self.web_dist)
                self.assertFalse(self.lock_path.exists(), "rejected read-only options must not acquire/create a lock")
        self.assertIsNone(api_module._validate_launch_options("none", False, False, True))
        self.assertIsNotNone(api_module._validate_launch_options("local-device", False, False, True))
        self.assertIsNotNone(api_module._validate_launch_options("none", True, False, True))
        self.assertIsNotNone(api_module._validate_launch_options("none", False, True, True))

        # run_server rejects before building/serving; exit code 2 + explicit error code.
        for kwargs, expected_code in (
            ({"read_only": True, "replay_adapter_name": "local-device"}, "READ_ONLY_OPTIONS_CONFLICT"),
            ({"read_only": True, "allow_real_device": True}, "READ_ONLY_OPTIONS_CONFLICT"),
            ({"read_only": True, "allow_oracle_verdict": True}, "READ_ONLY_OPTIONS_CONFLICT"),
        ):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = api_module.run_server(port=8133, runs_root=self.runs_root, uploads_root=self.uploads_root, web_dist=self.web_dist, **kwargs)
            self.assertEqual(rc, 2)
            payload = json.loads(err.getvalue().strip().splitlines()[-1])
            self.assertEqual(payload["code"], expected_code)
            self.assertIn("--read-only", payload["message"])
            self.assertFalse(self.lock_path.exists())

        # main() rejects with SystemExit(2) via argparse, still no lock/server/device.
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as caught_exit:
            api_module.main(["--read-only", "--replay-adapter", "local-device", "--runs-root", str(self.runs_root), "--port", "8134"])
        self.assertEqual(caught_exit.exception.code, 2)
        self.assertIn("--read-only", err.getvalue())
        self.assertFalse(self.lock_path.exists())
        self.assertEqual(api_module.BIND_HOST, "127.0.0.1")

    # ---- second writable CLI start returns RUNS_ROOT_LOCKED (exit 3) ------ #

    def test_second_writer_cli_start_fails_with_runs_root_locked_and_no_side_effects(self) -> None:
        writer_app, run_dir, staging, manifest_before = self._seed_active_replaying()
        runs_before = _tree(self.runs_root)
        holder_before = read_lock_metadata(self.lock_path)

        def port_in_use(port: int) -> bool:
            sock = socket.socket()
            sock.settimeout(0.2)
            try:
                return sock.connect_ex(("127.0.0.1", port)) == 0
            finally:
                sock.close()

        self.assertFalse(port_in_use(8135))
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = api_module.run_server(
                port=8135,
                runs_root=self.runs_root,
                uploads_root=self.uploads_root,
                web_dist=self.web_dist,
            )
        self.assertEqual(rc, 3, f"stdout={out.getvalue()!r} stderr={err.getvalue()!r}")
        payload = json.loads(err.getvalue().strip().splitlines()[-1])
        self.assertEqual(payload["code"], "RUNS_ROOT_LOCKED")
        self.assertEqual(payload["status"], "error")
        self.assertEqual((payload["details"].get("holder") or {}).get("pid"), os.getpid())
        self.assertIn("LOCKED", payload["message"].upper())
        # No server was bound and no cleanup/recovery/run files changed.
        self.assertFalse(port_in_use(8135))
        self.assertEqual(_tree(self.runs_root), runs_before)
        self.assertEqual((run_dir / "manifest.json").read_bytes(), manifest_before)
        self.assertEqual(_active_manifest_state(run_dir)["state"], "REPLAYING")
        self.assertTrue(staging.is_dir())
        self.assertEqual((read_lock_metadata(self.lock_path) or {}).get("acquired_at"), (holder_before or {}).get("acquired_at"))
        self.assertTrue(writer_app.state.service.runs_root_lock_info()["held"])


if __name__ == "__main__":
    unittest.main()
