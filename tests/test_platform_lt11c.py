"""Tests for LT-WO-11C stage A: offline hardening + real LT-12B v2 artifact ingestion.

No real device / AVD / Replayer / LLM is started:
* ``LT12BFakeRunner`` read-only copies ``runs/lt12b_replay_v81_positive_v2`` into a
  temporary child run (simulating a device child run id) instead of invoking
  ``platform/device/device_replay.py``; real-device execution stays disabled.
* CLI opt-in tests build the app through ``build_app_from_args`` and only inspect
  health / parser behavior; they never enqueue a real-device replay.
* Existing 乙 LT-12B v2 run and ``uploads/`` are read-only and hash-checked.
  Original LT-12B run is never modified.

Pure validator / staging-cleanup tests run on both Python 3.9 and 3.12; HTTP /
CLI / LT-12B ingestion tests require FastAPI and are skipped on 3.12.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Mapping, Optional

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "platform" / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import replay_validation  # noqa: E402
from local_replay_adapter import (  # noqa: E402
    DeviceReplayInvocation,
    DeviceRunOutcome,
    LocalReplayAdapter,
)
from replay_adapter import REPLAY_RESULT_FILENAME  # noqa: E402
from reducer import MockTargetRoundAdapter  # noqa: E402
from run_service import (  # noqa: E402
    REPLAY_STAGING_SCHEMA,
    RUN_MANIFEST_SCHEMA,
    RunService,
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

FROZEN_PROFILE_HASH = "1b1411be39aee33e6004deae5dc5d90221c57a61b23b9caa2d70cdc5bd618402"
REAL_PACKAGE_ID = "pkg_6e452bb662ae4264"
LT10_DIR = ROOT / "runs" / "lt10_replay_v81_v1"
LT12B_V2_DIR = ROOT / "runs" / "lt12b_replay_v81_positive_v2"
LT12B_RR_SHA = "d844a2cbaab8eaf62d8351c648f8c7b486d3d06a4ddf19a1ad8bd1ec75f67554"
LT12B_REQUEST_SHA = "cd93798549ed76b3e18e86f5f197f730937ce9ec037b110095a67b4e8b2ca223"
LT12B_CANDIDATE_SHA = "7feb842305af8ea7b82190a40e15236c1ea10d8f10151f60660cea39f4bd9188"
LT12B_VIOLATION_OBSERVED = "f}&("
LT12B_VIOLATION_EXPECTED = "f}&(<%xW"
LT12B_VIOLATION_STEP = 38
LT12B_VIOLATION_CONTEXT = (
    "post-replay Saved page at pbt-03 fail boundary (step 38): target reading list at recorded row index 1 "
    "(container bounds [42, 1255, 804, 1312]) displays truncated item_title 'f}&('; old target title 'beta' is "
    "absent; surrounding rows match recorded context; rename dialog is closed; target binding established "
    "(row slot/geometry + context + old-name removal)."
)
LT12B_VIOLATION_CODE = "TITLE_TRUNCATED_PREFIX"
LT12B_VIOLATION_EVENT = "wiki_rename102_v2-line-000038"
LT12B_VIOLATION_PBT = "pbt-03"
LT12B_FILES_COUNT = 44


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


def _write_json_lf(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(text)


def _write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _snapshot_tree(root: Path, *, exclude_dirs: tuple[str, ...] = ()) -> dict[str, dict[str, Any]]:
    snapshot: dict[str, dict[str, Any]] = {}
    if not root.is_dir():
        return snapshot
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(root).as_posix()
        if exclude_dirs and any(relative == item or relative.startswith(item + "/") for item in exclude_dirs):
            continue
        snapshot[relative] = {"bytes": path.stat().st_size, "sha256": _sha256_file(path)}
    return snapshot


def _error_code(response: Any) -> Optional[str]:
    try:
        payload = response.json()
    except Exception:
        return None
    detail = payload.get("detail") if isinstance(payload, dict) else None
    if isinstance(detail, dict):
        return detail.get("code")
    return None


def _wait_verdict(client: Any, run_id: str, *, timeout: float = 90.0) -> dict[str, Any]:
    deadline = time.time() + timeout
    while time.time() < deadline:
        detail = client.get(f"/api/runs/{run_id}").json()
        if detail.get("state") == "VERDICT":
            return detail
        time.sleep(0.02)
    raise AssertionError(f"timed out waiting for VERDICT on {run_id}")


# --------------------------------------------------------------------------- #
# 1) Root-request vs child-request binding (validator, pure: py3.9 + py3.12)
# --------------------------------------------------------------------------- #


class RootRequestBindingTests(unittest.TestCase):
    """LT-WO-11C: backend root request hash is bound separately from evidence.request."""

    RUN_ID = "lt11c-root-binding-run"

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.run_dir = self.tmp / "runs" / self.RUN_ID
        self.run_dir.mkdir(parents=True)
        self.root_request_bytes = (
            json.dumps(
                {
                    "schema": "llm-tr-run-request-1",
                    "run_id": self.RUN_ID,
                    "trace_id": "wiki_rename102_v2",
                    "package_id": REAL_PACKAGE_ID,
                    "source": "uploaded_package",
                    "anchors": ["wiki_rename102_v2-line-000038"],
                },
                ensure_ascii=False,
            )
            + "\n"
        ).encode("utf-8")
        self.child_request_bytes = (
            json.dumps(
                {
                    "schema": "llm-tr-lt12b-request-1",
                    "run_id": "lt11c-child-device-run",
                    "task": "device child replay request (synthetic fixture for tests)",
                },
                ensure_ascii=False,
            )
            + "\n"
        ).encode("utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    # -- fixture builders -------------------------------------------------- #

    def _build_adapter_backed(
        self,
        *,
        with_root_record: bool = True,
        with_replay_root: bool = True,
        with_evidence_request: bool = True,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Adapter-backed fixture: replay/ evidence + root request record + child request."""

        root_sha = _sha256_bytes(self.root_request_bytes)
        child_sha = _sha256_bytes(self.child_request_bytes)
        _write_bytes(self.run_dir / "request.json", self.root_request_bytes)
        profile_bytes = (LT10_DIR / "device_profile_baseline.json").read_bytes()
        evidence_files = {
            "device_manifest.json": b'{"schema":"llm-tr-lt12b-manifest-1","run_id":"lt11c-child-device-run"}\n',
            "events.jsonl": b'{"event_id":"e1","outcome":"EXECUTED"}\n',
            "oracle_result.json": b'{"oracle_status":"NOT_EVALUABLE"}\n',
            "replay_stdout.log": b"child stdout\n",
            "candidate.jsonl": b'{"event_id":"e1","action":null,"boundary":"pbt_start"}\n',
            "request.json": self.child_request_bytes,
            "device_profile.json": profile_bytes,
        }
        for name, data in evidence_files.items():
            _write_bytes(self.run_dir / "replay" / name, data)
        listed = {
            "device_manifest.json": "device_manifest",
            "events.jsonl": "events_ledger",
            "oracle_result.json": "oracle_result",
            "replay_stdout.log": "replay_log",
            "candidate.jsonl": "candidate_trace",
            "request.json": "request",
            "device_profile.json": "device_profile",
        }
        files = []
        for name, data in evidence_files.items():
            files.append(
                {
                    "path": f"replay/{name}",
                    "sha256": _sha256_bytes(data),
                    "bytes": len(data),
                    "kind": listed[name],
                }
            )
        evidence: dict[str, Any] = {
            "run_dir": f"runs/{self.RUN_ID}",
            "manifest": "replay/device_manifest.json",
            "events": "replay/events.jsonl",
            "oracle_result": "replay/oracle_result.json",
            "replay_log": "replay/replay_stdout.log",
            "candidate_trace": "replay/candidate.jsonl",
            "device_profile": "replay/device_profile.json",
            "files": files,
        }
        hashes: dict[str, Any] = {
            "candidate_trace_sha256": _sha256_bytes(evidence_files["candidate.jsonl"]),
            "device_profile_hash": FROZEN_PROFILE_HASH,
        }
        if with_evidence_request:
            evidence["request"] = "replay/request.json"
            hashes["request_sha256"] = child_sha
        result: dict[str, Any] = {
            "schema_version": "replay-result-1",
            "run_id": self.RUN_ID,
            "execution_status": "COMPLETED",
            "oracle_status": "NOT_EVALUABLE",
            "target_reproduced": None,
            "violation_details": [],
            "extra_violations": [],
            "unresolved_events": [],
            "skipped_events": [],
            "evidence": evidence,
            "versions": {"replayer_version": "test-device-replayer", "oracle_version": "independent-wiki-rename-oracle-1"},
            "hashes": hashes,
        }
        replay_block: dict[str, Any] = {
            "adapter": {
                "name": "local-device-replay-adapter",
                "kind": "device-subprocess",
                "is_mock": False,
                "version": "test",
            },
            "require_device_profile": True,
            "oracle_verdict_allowed": False,
        }
        manifest: dict[str, Any] = {
            "run_id": self.RUN_ID,
            "device_profile_hash": FROZEN_PROFILE_HASH,
            "replay": replay_block,
        }
        if with_root_record:
            manifest["request"] = {"file": "request.json", "sha256": root_sha, "bytes": len(self.root_request_bytes)}
        if with_replay_root:
            replay_block["root_request_sha256"] = root_sha
        return manifest, result

    def _build_stub_legacy(self) -> tuple[dict[str, Any], dict[str, Any]]:
        """Legacy 11A stub fixture: root-relative evidence, evidence.request=request.json."""

        root_sha = _sha256_bytes(self.root_request_bytes)
        _write_bytes(self.run_dir / "request.json", self.root_request_bytes)
        files_data = {
            "events.jsonl": b'{"event_id":"e1","outcome":"EXECUTED"}\n',
            "oracle_result.json": b'{"oracle_status":"NOT_EVALUABLE"}\n',
            "stdout.log": b"stub stdout\n",
            "candidate.jsonl": b'{"event_id":"e1","action":null,"boundary":"pbt_start"}\n',
            "other.json": b'{"note":"alt request-ish file"}\n',
        }
        for name, data in files_data.items():
            _write_bytes(self.run_dir / name, data)
        files = [
            {"path": name, "sha256": _sha256_bytes(data), "bytes": len(data), "kind": "stub_evidence"}
            for name, data in files_data.items()
        ]
        files.append({"path": "request.json", "sha256": root_sha, "bytes": len(self.root_request_bytes), "kind": "request"})
        result: dict[str, Any] = {
            "schema_version": "replay-result-1",
            "run_id": self.RUN_ID,
            "execution_status": "COMPLETED",
            "oracle_status": "NOT_EVALUABLE",
            "target_reproduced": None,
            "violation_details": [],
            "extra_violations": [],
            "unresolved_events": [],
            "skipped_events": [],
            "evidence": {
                "run_dir": f"runs/{self.RUN_ID}",
                "manifest": "manifest.json",
                "events": "events.jsonl",
                "oracle_result": "oracle_result.json",
                "replay_log": "stdout.log",
                "candidate_trace": "candidate.jsonl",
                "request": "request.json",
                "files": files,
            },
            "versions": {"replayer_version": "llm-tr-stub-replay-adapter/1.0", "oracle_version": "test-oracle"},
            "hashes": {
                "candidate_trace_sha256": _sha256_bytes(files_data["candidate.jsonl"]),
                "device_profile_hash": FROZEN_PROFILE_HASH,
                "request_sha256": root_sha,
            },
        }
        _write_json_lf(self.run_dir / "manifest.json", {"run_id": self.RUN_ID})
        manifest: dict[str, Any] = {
            "run_id": self.RUN_ID,
            "device_profile_hash": FROZEN_PROFILE_HASH,
            "request": {"file": "request.json", "sha256": root_sha, "bytes": len(self.root_request_bytes)},
            "replay": {
                "adapter": {"name": "stub-replay-adapter", "kind": "stub", "is_mock": True, "version": "1"},
                "require_device_profile": False,
                "oracle_verdict_allowed": False,
            },
        }
        return manifest, result

    def _validate(
        self,
        result: Mapping[str, Any],
        manifest: Mapping[str, Any],
        *,
        require_device_profile: bool = True,
    ) -> dict[str, Any]:
        return replay_validation.validate_replay_result(
            result,
            run_dir=self.run_dir,
            manifest=manifest,
            run_id=self.RUN_ID,
            expected_device_profile_hash=FROZEN_PROFILE_HASH,
            allow_oracle_verdict=False,
            require_device_profile=require_device_profile,
        )

    @staticmethod
    def _codes(validation: Mapping[str, Any]) -> list[str]:
        return replay_validation.validation_error_codes(validation)

    def test_adapter_backed_validates_and_binds_root_and_child_separately(self) -> None:
        manifest, result = self._build_adapter_backed()
        root_sha = _sha256_bytes(self.root_request_bytes)
        child_sha = _sha256_bytes(self.child_request_bytes)
        self.assertNotEqual(root_sha, child_sha)
        validation = self._validate(result, manifest)
        self.assertTrue(validation["valid"], validation["errors"])
        self.assertEqual(validation["errors"], [])
        checks = {check["id"]: check["status"] for check in validation["checks"]}
        self.assertEqual(checks.get("request_binding"), "PASS")
        self.assertEqual(checks.get("hashes"), "PASS")
        self.assertEqual(checks.get("evidence"), "PASS")
        self.assertEqual(result["hashes"]["request_sha256"], child_sha)
        self.assertEqual(manifest["request"]["sha256"], root_sha)
        self.assertEqual(manifest["replay"]["root_request_sha256"], root_sha)

    def test_root_request_tamper_fails_closed(self) -> None:
        manifest, result = self._build_adapter_backed()
        _write_bytes(self.run_dir / "request.json", self.root_request_bytes + b" ")
        validation = self._validate(result, manifest)
        self.assertFalse(validation["valid"])
        self.assertIn("REPLAY_ROOT_REQUEST_HASH_MISMATCH", self._codes(validation))
        checks = {check["id"]: check["status"] for check in validation["checks"]}
        self.assertEqual(checks.get("request_binding"), "FAIL")
        self.assertEqual(checks.get("hashes"), "FAIL")
        # Restoring the root request makes the same result valid again (read-side).
        _write_bytes(self.run_dir / "request.json", self.root_request_bytes)
        self.assertTrue(self._validate(result, manifest)["valid"])

    def test_child_request_tamper_fails_closed_without_touching_root_binding(self) -> None:
        manifest, result = self._build_adapter_backed()
        tampered = self.child_request_bytes + b"\n"
        _write_bytes(self.run_dir / "replay" / "request.json", tampered)
        # Update only evidence.files for the child request so the evidence-file hash passes;
        # hashes.request_sha256 still carries the original child hash -> child binding fails.
        for item in result["evidence"]["files"]:
            if item["path"] == "replay/request.json":
                item["sha256"] = _sha256_bytes(tampered)
                item["bytes"] = len(tampered)
        validation = self._validate(result, manifest)
        self.assertFalse(validation["valid"])
        codes = self._codes(validation)
        self.assertIn("REPLAY_INPUT_HASH_MISMATCH", codes)
        self.assertNotIn("REPLAY_ROOT_REQUEST_HASH_MISMATCH", codes)
        checks = {check["id"]: check["status"] for check in validation["checks"]}
        self.assertEqual(checks.get("request_binding"), "PASS")
        # Restore child file + evidence.files entry -> valid.
        _write_bytes(self.run_dir / "replay" / "request.json", self.child_request_bytes)
        for item in result["evidence"]["files"]:
            if item["path"] == "replay/request.json":
                item["sha256"] = _sha256_bytes(self.child_request_bytes)
                item["bytes"] = len(self.child_request_bytes)
        self.assertTrue(self._validate(result, manifest)["valid"])

    def test_manifest_root_hash_disagreement_and_missing_record(self) -> None:
        manifest, result = self._build_adapter_backed()
        manifest["replay"]["root_request_sha256"] = "f" * 64
        validation = self._validate(result, manifest)
        self.assertFalse(validation["valid"])
        self.assertIn("REPLAY_ROOT_REQUEST_HASH_MISMATCH", self._codes(validation))

        manifest2, result2 = self._build_adapter_backed(with_root_record=False, with_replay_root=False)
        validation2 = self._validate(result2, manifest2)
        self.assertFalse(validation2["valid"])
        self.assertIn("REPLAY_ROOT_REQUEST_HASH_MISSING", self._codes(validation2))
        self.assertNotIn("REPLAY_EVIDENCE_REQUEST_PATH_INVALID", self._codes(validation2))

    def test_adapter_backed_evidence_request_must_point_to_child_copy(self) -> None:
        # Pointing evidence.request at another replay/ file (with a matching hash) is rejected.
        manifest, result = self._build_adapter_backed()
        oracle_bytes = (self.run_dir / "replay" / "oracle_result.json").read_bytes()
        result["evidence"]["request"] = "replay/oracle_result.json"
        result["hashes"]["request_sha256"] = _sha256_bytes(oracle_bytes)
        validation = self._validate(result, manifest)
        self.assertFalse(validation["valid"])
        codes = self._codes(validation)
        self.assertIn("REPLAY_EVIDENCE_REQUEST_PATH_INVALID", codes)
        self.assertNotIn("REPLAY_INPUT_HASH_MISMATCH", codes)
        self.assertNotIn("REPLAY_ROOT_REQUEST_HASH_MISMATCH", codes)

        # Pointing evidence.request at the backend root request is also rejected for adapter-backed runs.
        manifest2, result2 = self._build_adapter_backed()
        root_sha = _sha256_bytes(self.root_request_bytes)
        result2["evidence"]["request"] = "request.json"
        result2["hashes"]["request_sha256"] = root_sha
        validation2 = self._validate(result2, manifest2)
        self.assertFalse(validation2["valid"])
        codes2 = self._codes(validation2)
        self.assertIn("REPLAY_EVIDENCE_REQUEST_PATH_INVALID", codes2)
        self.assertNotIn("REPLAY_ROOT_REQUEST_HASH_MISMATCH", codes2)

    def test_adapter_backed_result_without_evidence_request_stays_root_bound(self) -> None:
        # LT-10 shape: no evidence.request / request hash, but root request is still enforced.
        manifest, result = self._build_adapter_backed(with_evidence_request=False)
        self.assertTrue(self._validate(result, manifest)["valid"])
        _write_bytes(self.run_dir / "request.json", self.root_request_bytes + b"tamper")
        validation = self._validate(result, manifest)
        self.assertFalse(validation["valid"])
        self.assertIn("REPLAY_ROOT_REQUEST_HASH_MISMATCH", self._codes(validation))

        # A child request hash without evidence.request must not silently fall back to the root
        # request (which would mis-bind the child hash): hash check fails closed.
        manifest2, result2 = self._build_adapter_backed(with_evidence_request=False)
        result2["hashes"]["request_sha256"] = _sha256_bytes(self.child_request_bytes)
        child_hash_only = self._validate(result2, manifest2)
        self.assertFalse(child_hash_only["valid"])
        self.assertIn("REPLAY_INPUT_HASH_MISMATCH", self._codes(child_hash_only))
        self.assertNotIn("REPLAY_ROOT_REQUEST_HASH_MISMATCH", self._codes(child_hash_only))

    def test_legacy_stub_path_keeps_root_request_and_explicit_compat(self) -> None:
        manifest, result = self._build_stub_legacy()
        validation = self._validate(result, manifest, require_device_profile=False)
        self.assertTrue(validation["valid"], validation["errors"])
        checks = {check["id"]: check["status"] for check in validation["checks"]}
        self.assertEqual(checks.get("request_binding"), "PASS")

        # Stub root request is still bound: tampering it fails closed.
        _write_bytes(self.run_dir / "request.json", self.root_request_bytes + b"x")
        tampered = self._validate(result, manifest, require_device_profile=False)
        self.assertFalse(tampered["valid"])
        self.assertIn("REPLAY_ROOT_REQUEST_HASH_MISMATCH", self._codes(tampered))
        _write_bytes(self.run_dir / "request.json", self.root_request_bytes)

        # Legacy stub evidence.request may only be request.json (or absent); elsewhere is rejected.
        other_sha = _sha256_bytes((self.run_dir / "other.json").read_bytes())
        result["evidence"]["request"] = "other.json"
        result["hashes"]["request_sha256"] = other_sha
        bad = self._validate(result, manifest, require_device_profile=False)
        self.assertFalse(bad["valid"])
        self.assertIn("REPLAY_EVIDENCE_REQUEST_PATH_INVALID", self._codes(bad))

    def test_raw_child_run_without_backend_request_record_skips_root_binding(self) -> None:
        # Raw 乙 LT-10 / LT-12-audit layout: no backend request record, root-relative evidence.
        manifest, result = self._build_stub_legacy()
        manifest.pop("request", None)
        validation = self._validate(result, manifest, require_device_profile=False)
        self.assertTrue(validation["valid"], validation["errors"])
        detail = {check["id"]: check for check in validation["checks"]}.get("request_binding")
        self.assertIsNotNone(detail)
        self.assertIn("not applicable", detail["detail"])
        # No backend root record -> no separate root binding; the raw child request is still
        # protected by evidence.request + hashes.request_sha256 (fail-closed via input hash).
        _write_bytes(self.run_dir / "request.json", self.root_request_bytes + b"changed")
        changed = self._validate(result, manifest, require_device_profile=False)
        self.assertFalse(changed["valid"])
        self.assertIn("REPLAY_INPUT_HASH_MISMATCH", self._codes(changed))
        self.assertNotIn("REPLAY_ROOT_REQUEST_HASH_MISMATCH", self._codes(changed))


# --------------------------------------------------------------------------- #
# 2) Startup cleanup of orphaned replay staging dirs (pure: py3.9 + py3.12)
# --------------------------------------------------------------------------- #


class StagingCleanupTests(unittest.TestCase):
    """LT-WO-11C: startup/recovery cleans only own orphaned .replay_staging_*.tmp dirs."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        # LT-WO-15C: close services before removing the temp tree (cleanups are LIFO).
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.runs_root = self.tmp / "runs"
        self.runs_root.mkdir(parents=True)
        self.uploads_root = self.tmp / "uploads"
        self.uploads_root.mkdir(parents=True)
        self.web_dist = ROOT / "web" / "dist"
        self._lt15c_services: list[RunService] = []

    def tearDown(self) -> None:
        pass

    def _service(self, *, auto_recover: bool = False) -> RunService:
        # LT-WO-15C: each call simulates a fresh single-instance startup; hand
        # off the writer lock from any previous instance first.
        for previous in self._lt15c_services:
            previous.release_runs_root_lock()
        service = RunService(
            runs_root=self.runs_root,
            uploads_root=self.uploads_root,
            web_dist=self.web_dist,
            auto_recover_replay=auto_recover,
        )
        self._lt15c_services.append(service)
        self.addCleanup(service.close)
        return service

    @staticmethod
    def _staging_name(run_id: str = "run-orphan", token: str = "abcdef012345") -> str:
        return f".replay_staging_{run_id}_{token}.tmp"

    def _make_staging(self, name: str, payload: bytes = b"orphan\n") -> Path:
        path = self.runs_root / name
        path.mkdir(parents=True, exist_ok=False)
        (path / "device_manifest.json").write_bytes(payload)
        (path / "nested").mkdir()
        (path / "nested" / "part.bin").write_bytes(b"part")
        return path

    def _symlink_supported(self) -> bool:
        probe_target = self.tmp / "symlink_probe_target.txt"
        probe_target.write_text("probe\n", encoding="utf-8")
        probe_link = self.tmp / "symlink_probe_link.txt"
        try:
            os.symlink(str(probe_target), str(probe_link))
            return True
        except (OSError, NotImplementedError):
            return False

    def test_startup_cleans_exact_own_staging_only_and_records_result(self) -> None:
        orphan_ok = self._make_staging(self._staging_name("orphan-a"))
        orphan_second = self._make_staging(self._staging_name("orphan-b", "0123456789ab"))
        # Exact-pattern file (not a directory) must be refused, not deleted.
        matching_file = self.runs_root / self._staging_name("matching-file")
        matching_file.write_text("not a dir\n", encoding="utf-8")
        # Foreign/malformed names and ordinary run dirs must be untouched.
        foreign = self.runs_root / "keep_me"
        foreign.mkdir()
        (foreign / "sentinel.txt").write_text("keep\n", encoding="utf-8")
        malformed = self.runs_root / ".replay_staging_badtoken.tmp"
        malformed.mkdir()
        (malformed / "sentinel.txt").write_text("keep\n", encoding="utf-8")
        too_long_run = self.runs_root / f".replay_staging_{'r' * 129}_abcdef012345.tmp"
        too_long_run.mkdir()
        (too_long_run / "sentinel.txt").write_text("keep\n", encoding="utf-8")

        service = self._service(auto_recover=False)
        result = service.staging_cleanup_result
        self.assertEqual(result["schema"], REPLAY_STAGING_SCHEMA)
        self.assertFalse(orphan_ok.exists())
        self.assertFalse(orphan_second.exists())
        self.assertTrue(matching_file.is_file(), "exact-pattern file must be refused, not removed")
        self.assertTrue(foreign.is_dir() and (foreign / "sentinel.txt").is_file())
        self.assertTrue(malformed.is_dir() and (malformed / "sentinel.txt").is_file())
        self.assertTrue(too_long_run.is_dir() and (too_long_run / "sentinel.txt").is_file())
        self.assertEqual(sorted(result["cleaned"]), sorted([orphan_ok.name, orphan_second.name]))
        self.assertEqual(result["cleaned_count"], 2)
        self.assertEqual(result["scanned_matching"], 3)
        self.assertEqual(result["refused"], [{"name": matching_file.name, "reason": "not_directory"}])
        self.assertEqual(result["refused_count"], 1)
        self.assertEqual(result["error_count"], 0)
        # describe()/health exposes the recorded result.
        self.assertEqual(service.describe()["replay_staging_cleanup"], result)

        # Idempotent on a second startup; new orphan created later is cleaned as well.
        self.assertEqual(self._service(auto_recover=False).staging_cleanup_result["cleaned_count"], 0)
        late = self._make_staging(self._staging_name("late-orphan"))
        second_result = self._service(auto_recover=False).staging_cleanup_result
        self.assertFalse(late.exists())
        self.assertEqual(second_result["cleaned"], [late.name])

    def test_symlink_staging_refused_and_never_followed(self) -> None:
        outside = self.tmp / "outside_dir"
        outside.mkdir()
        sentinel = outside / "sentinel.txt"
        sentinel.write_text("must-not-be-deleted\n", encoding="utf-8")
        symlink_supported = self._symlink_supported()
        if symlink_supported:
            symlink_entry = self.runs_root / self._staging_name("symlink-entry")
            os.symlink(str(outside), str(symlink_entry))
            inner = self._make_staging(self._staging_name("inner-symlink"))
            inner_link = inner / "link-out.txt"
            os.symlink(str(sentinel), str(inner_link))
            # A valid orphan coexists and must still be cleaned.
            good = self._make_staging(self._staging_name("good-orphan"))
            service = self._service(auto_recover=False)
            result = service.staging_cleanup_result
            self.assertFalse(good.exists())
            self.assertEqual(result["cleaned"], [good.name])
            refused = {item["name"]: item["reason"] for item in result["refused"]}
            self.assertEqual(refused.get(symlink_entry.name), "symlink")
            self.assertEqual(refused.get(inner.name), "contains_symlink")
            # Refused entries and the outside target are untouched, not followed.
            self.assertTrue(symlink_entry.is_symlink())
            self.assertTrue(inner.is_dir() and inner_link.is_symlink())
            self.assertEqual(sentinel.read_text(encoding="utf-8"), "must-not-be-deleted\n")
        else:
            # Host without symlink privilege: still verify the normal cleanup path and
            # that the result schema contains refused/errors lists for the review.
            good = self._make_staging(self._staging_name("good-no-symlink"))
            result = self._service(auto_recover=False).staging_cleanup_result
            self.assertFalse(good.exists())
            self.assertIsInstance(result["refused"], list)
            self.assertIsInstance(result["errors"], list)

    def test_startup_cleanup_runs_with_recovery(self) -> None:
        orphan = self._make_staging(self._staging_name("recovery-orphan"))
        queued_run = "lt11c-queued-recovery"
        queued_dir = self.runs_root / queued_run
        queued_dir.mkdir()
        manifest = {
            "schema": RUN_MANIFEST_SCHEMA,
            "run_id": queued_run,
            "state": "QUEUED",
            "status": "replay_queued",
            "state_history": [{"state": "QUEUED", "at": "2026-12-17T00:00:00Z", "detail": "queued"}],
            "replay": {"status": "QUEUED", "job_id": "replay-recovery", "attempt": 1},
            "reserved_states_entered": True,
            "offline_only": False,
            "errors": [],
            "created_at": "2026-12-17T00:00:00Z",
            "updated_at": "2026-12-17T00:00:00Z",
        }
        _write_json_lf(queued_dir / "manifest.json", manifest)
        service = self._service(auto_recover=True)
        self.assertFalse(orphan.exists(), "startup cleanup runs before replay recovery")
        self.assertEqual(service.staging_cleanup_result["cleaned"], [orphan.name])
        recovered = service._load_manifest(queued_run)[1]
        self.assertEqual(recovered["state"], "VERDICT")
        self.assertEqual(recovered["status"], "replay_interrupted")
        self.assertEqual(recovered["replay"]["status"], "INTERRUPTED")
        self.assertFalse((queued_dir / REPLAY_RESULT_FILENAME).exists())


# --------------------------------------------------------------------------- #
# 3) LT-12B v2 fake runner + HTTP / CLI tests (FastAPI; skipped on 3.12)
# --------------------------------------------------------------------------- #


class LT12BFakeRunner:
    """Read-only copy of 乙 LT-12B v2 into a temp child run (never real device_replay)."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.invocations: list[Any] = []

    def __call__(self, invocation: DeviceReplayInvocation) -> DeviceRunOutcome:
        self.calls.append(invocation.backend_run_id)
        self.invocations.append(invocation)
        # Read-only copy from the frozen 乙 run; the original is never written.
        shutil.copytree(LT12B_V2_DIR, invocation.child_run_dir)
        result_path = invocation.child_run_dir / REPLAY_RESULT_FILENAME
        child_result = json.loads(result_path.read_text(encoding="utf-8"))
        child_result["run_id"] = invocation.child_run_id
        child_result["evidence"]["run_dir"] = str(invocation.child_run_dir)
        mode = getattr(self, "_lt11c_mode", None)
        if mode == "evidence_request_other":
            alt = invocation.child_run_dir / "oracle_result.json"
            child_result["evidence"]["request"] = "oracle_result.json"
            child_result["hashes"]["request_sha256"] = _sha256_file(alt)
        _write_json_lf(result_path, child_result)
        manifest_path = invocation.child_run_dir / "manifest.json"
        child_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        child_manifest["run_id"] = invocation.child_run_id
        child_manifest["replay_result"] = {
            "path": REPLAY_RESULT_FILENAME,
            "sha256": _sha256_file(result_path),
            "bytes": result_path.stat().st_size,
        }
        _write_json_lf(manifest_path, child_manifest)
        return DeviceRunOutcome(
            returncode=0,
            stdout="LT-12B v2 artifact copied by fake runner (no device)",
            stderr="",
            device_started=False,
            runner="fake-callable",
        )


class _ModeRunner(LT12BFakeRunner):
    """Fake runner with a per-call result mode (e.g., evidence_request_other)."""

    def __init__(self, mode: str = "valid") -> None:
        super().__init__()
        self.mode = mode

    def __call__(self, invocation: DeviceReplayInvocation) -> DeviceRunOutcome:
        self._lt11c_mode = self.mode
        try:
            return super().__call__(invocation)
        finally:
            self._lt11c_mode = None


@unittest.skipUnless(FASTAPI_AVAILABLE, f"FastAPI/httpx not installed in this interpreter (use py -3.9): {FASTAPI_IMPORT_ERROR}")
class LT11CHttpTests(unittest.TestCase):
    """CLI opt-in, startup health, and real LT-12B v2 offline ingestion through the full stack."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.tmp = Path(cls._tmp.name)
        cls.uploads_root = ROOT / "uploads"
        cls.web_dist = ROOT / "web" / "dist"
        cls.lt12b_snapshot = _snapshot_tree(LT12B_V2_DIR)
        cls.uploads_snapshot = _snapshot_tree(cls.uploads_root / REAL_PACKAGE_ID)

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            assert _snapshot_tree(LT12B_V2_DIR) == cls.lt12b_snapshot, "original LT-12B v2 run was modified"
            assert _snapshot_tree(cls.uploads_root / REAL_PACKAGE_ID) == cls.uploads_snapshot, "uploads were modified"
        finally:
            cls._tmp.cleanup()

    # -- helpers ----------------------------------------------------------- #

    def _app(self, runs_root: Path, *, runner: Any = None, allow_real_device: bool = False, allow_oracle_verdict: bool = False) -> Any:
        adapter = None
        if runner is not None:
            adapter = LocalReplayAdapter(device_runner=runner, allow_real_device=allow_real_device)
        app = api_module.create_app(
            runs_root=runs_root,
            uploads_root=self.uploads_root,
            web_dist=self.web_dist,
            replay_adapter=adapter,
            allow_oracle_verdict=allow_oracle_verdict,
            reduction_adapter=MockTargetRoundAdapter(),
        )
        self.addCleanup(app.state.service.close)
        return app

    def _create_package_run(self, client: Any, run_id: str) -> None:
        response = client.post("/api/runs", json={"run_id": run_id, "package_id": REAL_PACKAGE_ID})
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()["state"], "VALIDATED")

    def _ingest_lt12b_v2(self, runs_name: str, *, allow_oracle: bool, mode: str = "valid") -> tuple[Any, Any, str, Any, Path]:
        # Nested under ".../runs" so the backend uses the real-layout relative
        # evidence.run_dir ("runs/<backend_run_id>") and sibling child dirs.
        runs_root = self.tmp / runs_name / "runs"
        runner = _ModeRunner(mode)
        app = self._app(runs_root, runner=runner, allow_oracle_verdict=allow_oracle)
        client = TestClient(app)
        run_id = f"lt11c-{runs_name}"
        self._create_package_run(client, run_id)
        enqueue = client.post(f"/api/runs/{run_id}/replay")
        self.assertEqual(enqueue.status_code, 202, enqueue.text)
        self.assertEqual(enqueue.json()["state"], "QUEUED")
        detail = _wait_verdict(client, run_id)
        return client, app, run_id, runner, runs_root

    # -- CLI / health / fail-closed ---------------------------------------- #

    def test_default_cli_fails_closed_503_and_health_truth(self) -> None:
        parser = api_module._build_arg_parser()
        args = parser.parse_args([])
        self.assertEqual(args.replay_adapter, "none")
        self.assertFalse(args.allow_real_device)
        self.assertFalse(args.allow_oracle_verdict)
        self.assertFalse(hasattr(args, "host"))
        self.assertEqual(api_module.BIND_HOST, "127.0.0.1")
        self.assertEqual(api_module.BIND_PORT, 8000)

        runs_root = self.tmp / "runs_default_cli"
        app = api_module.build_app_from_args(args, runs_root=runs_root, uploads_root=self.uploads_root, web_dist=self.web_dist)
        self.addCleanup(app.state.service.close)
        client = TestClient(app)
        health = client.get("/api/health").json()
        self.assertEqual(health["bind"]["host"], "127.0.0.1")
        self.assertTrue(health["bind"]["host_locked"])
        self.assertFalse(health["replay_adapter_configured"])
        self.assertIsNone(health["replay_adapter"])
        self.assertEqual(health["replay_adapter_is_mock"], None)
        self.assertFalse(health["replay_device_adapter_configured"])
        self.assertFalse(health["replay_real_device_enabled"])
        self.assertFalse(health["oracle_verdict_capability"])
        self.assertFalse(health["oracle_verdict_enabled"])
        self.assertFalse(health["mock_accepts_oracle_verdict"])
        self.assertTrue(health["mock_only"])
        self.assertTrue(health["offline_only"])
        self.assertEqual(health["adapter"], "mock")
        self.assertFalse(health["device_adapter"])
        self.assertTrue(health["replay_root_request_binding"])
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
        self.assertEqual(health["replay_staging_cleanup"]["schema"], REPLAY_STAGING_SCHEMA)

        self.assertIsNone(app.state.service.replay_adapter)
        # Default CLI also has no reducer method: creation fails closed.
        denied = client.post(
            "/api/runs", json={"run_id": "lt11c-default-503", "package_id": REAL_PACKAGE_ID}
        )
        self.assertEqual(denied.status_code, 400, denied.text)
        self.assertEqual(denied.json()["detail"]["code"], "REDUCTION_METHOD_REQUIRED")
        self.assertFalse((runs_root / "lt11c-default-503").exists())
        # Replay fail-closed contract still holds for a run created with a
        # test-only stub reducer and no replay adapter configured.
        app.state.service.close()
        stub_app = api_module.create_app(
            runs_root=runs_root,
            uploads_root=self.uploads_root,
            web_dist=self.web_dist,
            replay_adapter=None,
            reduction_adapter=MockTargetRoundAdapter(),
        )
        self.addCleanup(stub_app.state.service.close)
        client = TestClient(stub_app)
        self._create_package_run(client, "lt11c-default-503")
        enqueue = client.post("/api/runs/lt11c-default-503/replay")
        self.assertEqual(enqueue.status_code, 503, enqueue.text)
        self.assertEqual(_error_code(enqueue), "REPLAY_ADAPTER_NOT_CONFIGURED")
        detail = client.get("/api/runs/lt11c-default-503").json()
        self.assertEqual(detail["state"], "VALIDATED")
        self.assertFalse(detail["replay_started"])
        self.assertEqual(detail["replay"]["status"], "NOT_STARTED")
        self.assertFalse((runs_root / "lt11c-default-503" / REPLAY_RESULT_FILENAME).exists())
        self.assertEqual(list(runs_root.glob(".replay_staging_*")), [])

    def test_cli_local_device_opt_in_health_and_option_guards(self) -> None:
        parser = api_module._build_arg_parser()
        adapter_only = parser.parse_args(["--replay-adapter", "local-device"])
        app_only = api_module.build_app_from_args(
            adapter_only, runs_root=self.tmp / "runs_cli_adapter", uploads_root=self.uploads_root, web_dist=self.web_dist
        )
        self.addCleanup(app_only.state.service.close)
        h_only = TestClient(app_only).get("/api/health").json()
        self.assertTrue(h_only["replay_adapter_configured"])
        self.assertEqual(h_only["replay_adapter"]["kind"], "device-subprocess")
        self.assertFalse(h_only["replay_adapter"]["is_mock"])
        self.assertTrue(h_only["replay_device_adapter_configured"])
        self.assertFalse(h_only["replay_real_device_enabled"])
        self.assertFalse(h_only["oracle_verdict_capability"])
        self.assertFalse(h_only["mock_only"])
        self.assertTrue(h_only["offline_only"], "adapter configured without --allow-real-device is still offline")
        self.assertEqual(h_only["adapter"], "device-subprocess")
        self.assertTrue(h_only["device_adapter"])
        self.assertEqual(
            h_only["launch_options"],
            {
                "replay_adapter": "local-device",
                "allow_real_device": False,
                "allow_oracle_verdict": False,
                "reduction_adapter": "none",
                "allow_real_reduction": False,
            },
        )
        self.assertFalse(app_only.state.service.replay_adapter.allow_real_device)

        real_args = parser.parse_args(["--replay-adapter", "local-device", "--allow-real-device"])
        app_real = api_module.build_app_from_args(
            real_args, runs_root=self.tmp / "runs_cli_real", uploads_root=self.uploads_root, web_dist=self.web_dist
        )
        self.addCleanup(app_real.state.service.close)
        h_real = TestClient(app_real).get("/api/health").json()
        self.assertTrue(h_real["replay_real_device_enabled"])
        self.assertTrue(h_real["replay_device_adapter_configured"])
        self.assertFalse(h_real["offline_only"])
        self.assertFalse(h_real["oracle_verdict_capability"], "Oracle still requires --allow-oracle-verdict")
        self.assertTrue(app_real.state.service.replay_adapter.allow_real_device)
        # Merely building the app / querying health must not start a device or create child dirs.
        self.assertEqual(list((self.tmp / "runs_cli_real").glob("*__device*")), [])
        self.assertEqual(list((self.tmp / "runs_cli_real").glob(".replay_staging_*")), [])

        oracle_args = parser.parse_args(["--replay-adapter", "local-device", "--allow-real-device", "--allow-oracle-verdict"])
        app_oracle = api_module.build_app_from_args(
            oracle_args, runs_root=self.tmp / "runs_cli_oracle", uploads_root=self.uploads_root, web_dist=self.web_dist
        )
        self.addCleanup(app_oracle.state.service.close)
        h_oracle = TestClient(app_oracle).get("/api/health").json()
        self.assertTrue(h_oracle["replay_real_device_enabled"])
        self.assertTrue(h_oracle["oracle_verdict_capability"])
        self.assertTrue(h_oracle["oracle_verdict_enabled"])
        self.assertFalse(h_oracle["mock_accepts_oracle_verdict"])
        self.assertIn("allow_oracle_verdict=True", h_oracle["oracle_verdict_policy"])
        self.assertEqual(
            h_oracle["launch_options"],
            {
                "replay_adapter": "local-device",
                "allow_real_device": True,
                "allow_oracle_verdict": True,
                "reduction_adapter": "none",
                "allow_real_reduction": False,
            },
        )

        # Unsafe / incomplete opt-in combinations are rejected fail-closed.
        for argv in (
            ["--allow-real-device"],
            ["--allow-oracle-verdict"],
            ["--replay-adapter", "local-device", "--allow-oracle-verdict"],
        ):
            self.assertIsNotNone(api_module._validate_launch_options(*_argv_to_options(parser.parse_args(argv))), argv)
            with self.assertRaises(ValueError):
                api_module.build_app_from_args(parser.parse_args(argv), runs_root=self.tmp / "runs_bad", uploads_root=self.uploads_root, web_dist=self.web_dist)
        self.assertIsNone(api_module._validate_launch_options("none", False, False))
        self.assertIsNone(api_module._validate_launch_options("local-device", True, True))

        # run_server refuses invalid combinations with exit 2 without starting uvicorn.
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            rc = api_module.run_server(port=8000, replay_adapter_name="none", allow_real_device=True)
        self.assertEqual(rc, 2)
        self.assertIn("LAUNCH_OPTIONS_INVALID", stderr.getvalue())
        for argv in (["--allow-real-device"], ["--replay-adapter", "local-device", "--allow-oracle-verdict"], ["--replay-adapter", "bogus"]):
            with contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as caught:
                    api_module.main(argv)
            self.assertEqual(caught.exception.code, 2, argv)
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                parser.parse_args(["--host", "0.0.0.0"])

    def test_startup_staging_cleanup_reported_in_health(self) -> None:
        runs_root = self.tmp / "runs_cleanup_health"
        runs_root.mkdir(parents=True)
        orphan = runs_root / ".replay_staging_health-orphan_abcdef012345.tmp"
        orphan.mkdir()
        (orphan / "device_manifest.json").write_text("{}\n", encoding="utf-8")
        foreign = runs_root / "keep_foreign"
        foreign.mkdir()
        (foreign / "sentinel.txt").write_text("keep\n", encoding="utf-8")
        app = api_module.create_app(runs_root=runs_root, uploads_root=self.uploads_root, web_dist=self.web_dist)
        self.addCleanup(app.state.service.close)
        health = TestClient(app).get("/api/health").json()
        cleanup = health["replay_staging_cleanup"]
        self.assertEqual(cleanup["schema"], REPLAY_STAGING_SCHEMA)
        self.assertEqual(cleanup["cleaned"], [orphan.name])
        self.assertEqual(cleanup["cleaned_count"], 1)
        self.assertEqual(cleanup["error_count"], 0)
        self.assertFalse(orphan.exists())
        self.assertTrue((foreign / "sentinel.txt").is_file())
        self.assertEqual(health["launch_options"], None)

    # -- real LT-12B v2 artifact ingestion --------------------------------- #

    def test_lt12b_v2_ingestion_default_denies_target_violation(self) -> None:
        client, app, run_id, runner, runs_root = self._ingest_lt12b_v2("runs_lt12b_deny", allow_oracle=False)
        self.assertEqual(runner.calls, [run_id])
        detail = client.get(f"/api/runs/{run_id}").json()
        self.assertEqual(detail["state"], "VERDICT")
        self.assertEqual(detail["status"], "replay_invalid_result")
        self.assertEqual(detail["replay"]["status"], "INVALID_RESULT")
        self.assertIsNone(detail["replay"]["execution_status"])
        self.assertEqual(detail["replay"]["oracle_status"], "NOT_EVALUABLE")
        self.assertIsNone(detail["replay"]["target_reproduced"])
        self.assertEqual(detail["replay"]["verdict"]["kind"], "invalid_result")
        self.assertFalse(detail["is_replay_result"])
        codes = [error.get("code") for error in detail["replay"]["errors"]]
        self.assertIn("REPLAY_ORACLE_FORBIDDEN_FOR_STUB", codes)
        self.assertIn("REPLAY_STUB_TARGET_MUST_BE_NULL", codes)
        self.assertFalse((runs_root / run_id / REPLAY_RESULT_FILENAME).exists(), "no root replay-result on default deny")
        result = client.get(f"/api/runs/{run_id}/replay-result")
        self.assertEqual(result.status_code, 409)
        self.assertEqual(_error_code(result), "REPLAY_RESULT_UNAVAILABLE")
        manifest = json.loads((runs_root / run_id / "manifest.json").read_text(encoding="utf-8"))
        replay = manifest["replay"]
        self.assertEqual(replay["status"], "INVALID_RESULT")
        root_sha = _sha256_file(runs_root / run_id / "request.json")
        child_sha = _sha256_file(runs_root / run_id / "replay" / "request.json")
        self.assertEqual(child_sha, LT12B_REQUEST_SHA)
        self.assertNotEqual(root_sha, child_sha)
        self.assertEqual(replay["root_request_sha256"], root_sha)
        self.assertEqual(manifest["request"]["sha256"], root_sha)
        self.assertEqual(replay["request_binding"]["root_request_sha256"], root_sha)
        self.assertEqual(replay["request_binding"]["child_request_sha256"], child_sha)
        self.assertTrue(replay["request_binding"]["root_request_matches_record"])
        self.assertTrue(replay["request_binding"]["bindings_separate"])
        self.assertEqual(replay["request_binding"]["evidence_request_path"], "replay/request.json")
        self.assertTrue((runs_root / run_id / "replay" / "request.json").is_file())
        self.assertTrue((runs_root / run_id / "replay" / "device_manifest.json").is_file())
        self.assertFalse((runs_root / run_id / "replay" / REPLAY_RESULT_FILENAME).exists())
        # No target=true leaked into backend artifacts; replay target stays null.
        manifest_text = (runs_root / run_id / "manifest.json").read_text(encoding="utf-8")
        self.assertNotIn('"target_reproduced": true', manifest_text)
        self.assertIsNone(manifest["replay"]["target_reproduced"])
        self.assertEqual(manifest["replay"]["oracle_status"], "NOT_EVALUABLE")

    def test_lt12b_v2_ingestion_explicit_allow_and_request_tamper_binding(self) -> None:
        client, app, run_id, runner, runs_root = self._ingest_lt12b_v2("runs_lt12b_allow", allow_oracle=True)
        self.assertEqual(runner.calls, [run_id])
        detail = client.get(f"/api/runs/{run_id}").json()
        self.assertEqual(detail["state"], "VERDICT")
        self.assertEqual(detail["status"], "ok")
        self.assertEqual(detail["replay"]["status"], "COMPLETED")
        self.assertEqual(detail["replay"]["execution_status"], "COMPLETED")
        self.assertEqual(detail["replay"]["oracle_status"], "TARGET_VIOLATION")
        self.assertIs(detail["replay"]["target_reproduced"], True)
        self.assertEqual(detail["replay"]["verdict"]["kind"], "oracle_verdict")
        self.assertTrue(detail["replay"]["verdict"]["is_oracle_verdict"])
        self.assertTrue(detail["is_replay_result"])
        self.assertFalse(detail["device_started"], "offline ingestion via fake runner must not claim a device started")
        self.assertFalse(detail["real_model_called"])
        self.assertEqual(detail["errors"], [])
        adapter_meta = detail["replay"]["adapter_metadata"]
        self.assertIs(adapter_meta["fixture"], True)
        self.assertEqual(adapter_meta["runner"], "fake-callable")
        self.assertIs(adapter_meta["device_started"], False)

        result_response = client.get(f"/api/runs/{run_id}/replay-result")
        self.assertEqual(result_response.status_code, 200, result_response.text)
        result = result_response.json()
        self.assertEqual(result["run_id"], run_id)
        self.assertEqual(result["execution_status"], "COMPLETED")
        self.assertEqual(result["oracle_status"], "TARGET_VIOLATION")
        self.assertIs(result["target_reproduced"], True)
        self.assertEqual(result["versions"]["replayer_version"], "Replayer_Mode1 v8.1 (sha256=eb226d009e52246fddbe06ea5362b9dca6b8d62e0362b912c0eac4321e7ae39b) [LT-WO-12B real replay]")
        self.assertEqual(result["versions"]["oracle_version"], "independent-wiki-rename-oracle-1")

        # violation_details preserved (only evidence_path gains the replay/ prefix).
        self.assertEqual(len(result["violation_details"]), 1)
        violation = result["violation_details"][0]
        self.assertEqual(violation["observed"], LT12B_VIOLATION_OBSERVED)
        self.assertEqual(violation["expected"], LT12B_VIOLATION_EXPECTED)
        self.assertEqual(violation["step"], LT12B_VIOLATION_STEP)
        self.assertEqual(violation["context"], LT12B_VIOLATION_CONTEXT)
        self.assertEqual(violation["code"], LT12B_VIOLATION_CODE)
        self.assertEqual(violation["event_id"], LT12B_VIOLATION_EVENT)
        self.assertEqual(violation["pbt_id"], LT12B_VIOLATION_PBT)
        self.assertEqual(violation["evidence_path"], "replay/xml/replay_after.xml")
        self.assertTrue((runs_root / run_id / "replay" / "xml" / "replay_after.xml").is_file())
        self.assertEqual(len(result["unresolved_events"]), 0)
        self.assertEqual(len(result["skipped_events"]), 2)
        self.assertEqual(result["input_event_count"], result["actual_action_count"] + len(result["skipped_events"]) + len(result["unresolved_events"]))

        # Evidence paths/hashes all live under replay/ and validate against real copied bytes.
        backend_dir = runs_root / run_id
        evidence = result["evidence"]
        self.assertEqual(evidence["run_dir"], f"runs/{run_id}")
        self.assertEqual(evidence["manifest"], "replay/device_manifest.json")
        self.assertEqual(evidence["events"], "replay/events.jsonl")
        self.assertEqual(evidence["oracle_result"], "replay/oracle_result.json")
        self.assertEqual(evidence["replay_log"], "replay/replay_stdout.log")
        self.assertEqual(evidence["candidate_trace"], "replay/candidate.jsonl")
        self.assertEqual(evidence["request"], "replay/request.json")
        self.assertEqual(evidence["device_profile"], "replay/device_profile_baseline.json")
        self.assertEqual(len(evidence["files"]), LT12B_FILES_COUNT)
        for item in evidence["files"]:
            self.assertTrue(item["path"].startswith("replay/"), item["path"])
            target = backend_dir / item["path"]
            self.assertTrue(target.is_file(), item["path"])
            self.assertEqual(_sha256_file(target), item["sha256"], item["path"])
            self.assertEqual(target.stat().st_size, item["bytes"], item["path"])
        self.assertFalse((backend_dir / "replay" / REPLAY_RESULT_FILENAME).exists(), "child root result must not be copied")
        device_manifest = json.loads((backend_dir / "replay" / "device_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(device_manifest["run_id"], f"{run_id}__device")

        # Real hashes preserved.
        root_sha = _sha256_file(backend_dir / "request.json")
        child_sha = _sha256_file(backend_dir / "replay" / "request.json")
        self.assertEqual(child_sha, LT12B_REQUEST_SHA)
        self.assertEqual(result["hashes"]["request_sha256"], child_sha)
        self.assertEqual(result["hashes"]["candidate_trace_sha256"], LT12B_CANDIDATE_SHA)
        self.assertEqual(result["hashes"]["device_profile_hash"], FROZEN_PROFILE_HASH)
        self.assertNotEqual(root_sha, child_sha)

        # Root request vs child request recorded separately in the backend manifest.
        manifest = json.loads((backend_dir / "manifest.json").read_text(encoding="utf-8"))
        replay = manifest["replay"]
        self.assertEqual(manifest["request"]["sha256"], root_sha)
        self.assertEqual(replay["root_request_sha256"], root_sha)
        self.assertEqual(replay["root_request_sha256"], replay["root_request_sha256"].lower())
        binding = replay["request_binding"]
        self.assertEqual(binding["root_request_path"], "request.json")
        self.assertEqual(binding["root_request_sha256"], root_sha)
        self.assertEqual(binding["root_request_recorded_sha256"], root_sha)
        self.assertEqual(binding["root_request_replay_recorded_sha256"], root_sha)
        self.assertTrue(binding["root_request_matches_record"])
        self.assertEqual(binding["evidence_request_path"], "replay/request.json")
        self.assertEqual(binding["child_request_path"], "replay/request.json")
        self.assertEqual(binding["child_request_sha256"], child_sha)
        self.assertTrue(binding["bindings_separate"])

        # --- tamper root request after success: read-side fails closed, restore recovers ---
        root_path = backend_dir / "request.json"
        root_bytes = root_path.read_bytes()
        root_path.write_bytes(root_bytes + b" ")
        tampered_detail = client.get(f"/api/runs/{run_id}").json()
        self.assertEqual(tampered_detail["status"], "replay_invalid_result")
        self.assertEqual(tampered_detail["replay"]["status"], "INVALID_RESULT")
        self.assertFalse(tampered_detail["is_replay_result"])
        tampered_codes = [error.get("code") for error in tampered_detail["replay"]["result_errors"]]
        self.assertIn("REPLAY_ROOT_REQUEST_HASH_MISMATCH", tampered_codes)
        self.assertNotIn("REPLAY_INPUT_HASH_MISMATCH", tampered_codes)
        self.assertFalse(tampered_detail["replay"]["request_binding_current"]["root_request_matches_record"])
        tampered_result = client.get(f"/api/runs/{run_id}/replay-result")
        self.assertEqual(tampered_result.status_code, 409)
        self.assertEqual(_error_code(tampered_result), "REPLAY_RESULT_INVALID")
        # Stored binding record was not rewritten by a read; restore root -> valid again.
        root_path.write_bytes(root_bytes)
        restored = client.get(f"/api/runs/{run_id}/replay-result")
        self.assertEqual(restored.status_code, 200, restored.text)
        self.assertEqual(restored.json()["oracle_status"], "TARGET_VIOLATION")
        self.assertEqual(client.get(f"/api/runs/{run_id}").json()["status"], "ok")

        # --- tamper child request after success: child binding fails, root binding stays PASS ---
        child_path = backend_dir / "replay" / "request.json"
        child_bytes = child_path.read_bytes()
        child_path.write_bytes(child_bytes + b" ")
        child_detail = client.get(f"/api/runs/{run_id}").json()
        self.assertEqual(child_detail["status"], "replay_invalid_result")
        self.assertFalse(child_detail["is_replay_result"])
        child_codes = [error.get("code") for error in child_detail["replay"]["result_errors"]]
        self.assertIn("REPLAY_INPUT_HASH_MISMATCH", child_codes)
        self.assertNotIn("REPLAY_ROOT_REQUEST_HASH_MISMATCH", child_codes)
        self.assertIn("REPLAY_EVIDENCE_FILE_HASH_MISMATCH", child_codes)
        child_result = client.get(f"/api/runs/{run_id}/replay-result")
        self.assertEqual(child_result.status_code, 409)
        self.assertEqual(_error_code(child_result), "REPLAY_RESULT_INVALID")
        child_path.write_bytes(child_bytes)
        self.assertEqual(client.get(f"/api/runs/{run_id}/replay-result").status_code, 200)

    def test_lt12b_v2_evidence_request_pointing_elsewhere_is_rejected(self) -> None:
        client, app, run_id, runner, runs_root = self._ingest_lt12b_v2(
            "runs_lt12b_bad_request_path", allow_oracle=True, mode="evidence_request_other"
        )
        detail = client.get(f"/api/runs/{run_id}").json()
        self.assertEqual(detail["status"], "replay_invalid_result")
        self.assertEqual(detail["replay"]["status"], "INVALID_RESULT")
        self.assertFalse(detail["is_replay_result"])
        codes = [error.get("code") for error in detail["replay"]["errors"]]
        self.assertIn("REPLAY_EVIDENCE_REQUEST_PATH_INVALID", codes)
        self.assertNotIn("REPLAY_ORACLE_FORBIDDEN_FOR_STUB", codes, "Oracle was explicitly allowed; path binding alone rejects")
        self.assertNotIn("REPLAY_INPUT_HASH_MISMATCH", codes, "the alt file's hash matched; the path rule rejects")
        self.assertFalse((runs_root / run_id / REPLAY_RESULT_FILENAME).exists())
        result = client.get(f"/api/runs/{run_id}/replay-result")
        self.assertEqual(result.status_code, 409)
        self.assertEqual(_error_code(result), "REPLAY_RESULT_UNAVAILABLE")
        manifest = json.loads((runs_root / run_id / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["replay"]["status"], "INVALID_RESULT")
        self.assertTrue(manifest["replay"]["request_binding"]["root_request_matches_record"])
        self.assertEqual(manifest["replay"]["request_binding"]["evidence_request_path"], "replay/oracle_result.json")
        self.assertEqual(manifest["replay"]["request_binding"]["child_request_sha256"], LT12B_REQUEST_SHA)

    def test_enqueue_rejects_tampered_root_request_fail_closed(self) -> None:
        runs_root = self.tmp / "runs_root_tamper"
        runner = _ModeRunner("valid")
        app = self._app(runs_root, runner=runner, allow_oracle_verdict=False)
        client = TestClient(app)
        run_id = "lt11c-enqueue-root-tamper"
        self._create_package_run(client, run_id)
        root_path = runs_root / run_id / "request.json"
        root_bytes = root_path.read_bytes()
        original_manifest = (runs_root / run_id / "manifest.json").read_bytes()
        root_path.write_bytes(root_bytes + b" ")
        enqueue = client.post(f"/api/runs/{run_id}/replay")
        self.assertEqual(enqueue.status_code, 409, enqueue.text)
        self.assertEqual(_error_code(enqueue), "REPLAY_ROOT_REQUEST_HASH_MISMATCH")
        detail = client.get(f"/api/runs/{run_id}").json()
        self.assertEqual(detail["state"], "VALIDATED")
        self.assertFalse(detail["replay_started"])
        self.assertEqual(detail["replay"]["status"], "NOT_STARTED")
        self.assertEqual(runner.calls, [])
        self.assertEqual((runs_root / run_id / "manifest.json").read_bytes(), original_manifest)
        self.assertFalse((runs_root / f"{run_id}__device").exists())
        self.assertFalse((runs_root / run_id / REPLAY_RESULT_FILENAME).exists())
        self.assertEqual(list(runs_root.glob(".replay_staging_*")), [])

        # Restore root request -> enqueue succeeds; deny path still blocks Oracle verdict.
        root_path.write_bytes(root_bytes)
        enqueue2 = client.post(f"/api/runs/{run_id}/replay")
        self.assertEqual(enqueue2.status_code, 202, enqueue2.text)
        self.assertEqual(enqueue2.json()["replay"]["root_request_sha256"], _sha256_file(root_path))
        verdict = _wait_verdict(client, run_id)
        self.assertEqual(verdict["status"], "replay_invalid_result")
        self.assertEqual(runner.calls, [run_id])


def _argv_to_options(args: Any) -> tuple[str, bool, bool]:
    return (str(args.replay_adapter), bool(args.allow_real_device), bool(args.allow_oracle_verdict))


if __name__ == "__main__":
    unittest.main()
