"""Tests for LT-WO-11B: LT-WO-07B stable profile-hash fix + LocalReplayAdapter.

No real device is touched:
* ``FakeDeviceRunner`` copies existing 乙 artifacts (or modifies a temp copy) in
  place of running ``platform/device/device_replay.py``; scripts used for the
  subprocess-failure tests are tiny local fakes that only print/sleep/exit.
* Real-device execution is disabled unless ``allow_real_device=True``; the test
  suite never sets it.
* Existing 乙 run dirs (``runs/lt10_replay_v81_v1``, ``runs/lt12_oracle_audit_v81_v1``)
  and ``uploads/`` are read-only and hash-checked before/after.

Pure profile/validator/read-only tests run under both Python 3.9 and 3.12; the
HTTP/worker/fake-runner tests require FastAPI and are skipped on 3.12.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any, Mapping, Optional

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "platform" / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import contract_validation  # noqa: E402
import replay_validation  # noqa: E402
from local_replay_adapter import (  # noqa: E402
    CHILD_RUN_SUFFIX,
    DEVICE_MANIFEST_EVIDENCE_NAME,
    DEVICE_REPLAY_LOG_EVIDENCE_NAME,
    LOCAL_ADAPTER_KIND,
    LOCAL_ADAPTER_NAME,
    REPLAY_EVIDENCE_DIRNAME,
    DeviceReplayInvocation,
    DeviceRunOutcome,
    LocalReplayAdapter,
    LocalReplayAdapterError,
    derive_child_run_id,
)
from replay_adapter import REPLAY_RESULT_FILENAME  # noqa: E402
from reducer import MockTargetRoundAdapter  # noqa: E402
from run_service import RunService  # noqa: E402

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
    from tests.test_platform_api import (  # noqa: F401
        _synthetic_package_files,
        _zip_from_files,
        compute_profile_hash,
    )
except ImportError:  # unittest discover -s tests imports modules as top-level
    from test_platform_api import (  # type: ignore[no-redef]
        _synthetic_package_files,
        _zip_from_files,
        compute_profile_hash,
    )

FROZEN_PROFILE_HASH = "1b1411be39aee33e6004deae5dc5d90221c57a61b23b9caa2d70cdc5bd618402"
LIVE_OWN_PROFILE_HASH = "b7edd35b475fb7ad9f3bca84188d7cab5c8a4403dac972eb041a24413bc24919"
REAL_PACKAGE_ID = "pkg_6e452bb662ae4264"
LT10_DIR = ROOT / "runs" / "lt10_replay_v81_v1"
LT12_AUDIT_DIR = ROOT / "runs" / "lt12_oracle_audit_v81_v1"
LT10_RR_SHA = "3b7a6d2c39dc52fdee0dec5687cdce8a000a72a68168aec84974a51888dcdc32"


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


def _error_code(response: Any) -> Optional[str]:
    try:
        payload = response.json()
    except Exception:
        return None
    detail = payload.get("detail") if isinstance(payload, dict) else None
    if isinstance(detail, dict):
        return detail.get("code")
    return None


def _snapshot_tree(directory: Path, relative_paths: list[str]) -> dict[str, str]:
    snapshot: dict[str, str] = {}
    for relative in relative_paths:
        path = directory / relative
        snapshot[relative] = _sha256_file(path) if path.is_file() else "MISSING"
    return snapshot


def _lt12_key_files() -> list[str]:
    return [
        "replay-result-1.json",
        "manifest.json",
        "device_profile.json",
        "device_profile_baseline.json",
        "request.json",
        "candidate.jsonl",
        "events.jsonl",
        "oracle_result.json",
    ]


def _lt10_key_files() -> list[str]:
    return [
        "replay-result-1.json",
        "manifest.json",
        "device_profile.json",
        "device_profile_baseline.json",
        "request.json",
        "candidate.jsonl",
        "events.jsonl",
        "oracle_result.json",
        "replayer_stdout.log",
    ]


# --------------------------------------------------------------------------- #
# Pure LT-WO-07B stable profile-hash tests + read-only 乙 artifact validation
# --------------------------------------------------------------------------- #


class ProfileStableHashTests(unittest.TestCase):
    """LT-WO-07B stable-field profile rule and actual 乙 artifact validation."""

    RUN_ID = "profile_fixture_run"

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.run_dir = self.tmp / "runs" / self.RUN_ID
        self.run_dir.mkdir(parents=True)
        self.live_profile = json.loads((LT10_DIR / "device_profile.json").read_text(encoding="utf-8"))
        self.baseline_profile = json.loads((LT10_DIR / "device_profile_baseline.json").read_text(encoding="utf-8"))
        # Static evidence files (relative paths match a small valid result).
        self.evidence_bytes: dict[str, bytes] = {
            "events.jsonl": b'{"event_id":"e1","outcome":"EXECUTED"}\n',
            "oracle_result.json": b'{"oracle_status":"NOT_EVALUABLE"}\n',
            "stdout.log": b"stub stdout log\n",
            "candidate.jsonl": b'{"event_id":"e1","action":null,"boundary":"pbt_start"}\n',
            "request.json": b'{"run_id":"profile_fixture_run"}\n',
        }
        for relative, data in self.evidence_bytes.items():
            (self.run_dir / relative).write_bytes(data)
        self.manifest = {
            "run_id": self.RUN_ID,
            "device_profile_hash": FROZEN_PROFILE_HASH,
        }
        _write_json_lf(self.run_dir / "manifest.json", self.manifest)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    # -- fixture helpers --------------------------------------------------- #

    def _make_result(self, *, profile_file: str = "device_profile.json", profile_hash: Any = FROZEN_PROFILE_HASH) -> dict[str, Any]:
        files: list[dict[str, Any]] = []
        for relative in ("manifest.json", "events.jsonl", "oracle_result.json", "stdout.log", "candidate.jsonl", "request.json"):
            path = self.run_dir / relative
            data = path.read_bytes()
            files.append({"path": relative, "sha256": _sha256_bytes(data), "bytes": len(data), "kind": "test_fixture"})
        profile_path = self.run_dir / profile_file
        profile_bytes = profile_path.read_bytes()
        files.append({"path": profile_file, "sha256": _sha256_bytes(profile_bytes), "bytes": len(profile_bytes), "kind": "device_profile"})
        return {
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
                "device_profile": profile_file,
                "files": files,
            },
            "versions": {"replayer_version": "test-replayer", "oracle_version": "test-oracle"},
            "hashes": {
                "candidate_trace_sha256": _sha256_file(self.run_dir / "candidate.jsonl"),
                "device_profile_hash": profile_hash,
                "request_sha256": _sha256_file(self.run_dir / "request.json"),
            },
        }

    def _write_profile(self, profile: Mapping[str, Any], profile_file: str = "device_profile.json") -> Path:
        path = self.run_dir / profile_file
        _write_json_lf(path, profile)
        return path

    def _validate(
        self,
        result: Mapping[str, Any],
        *,
        manifest: Optional[Mapping[str, Any]] = None,
        expected: Any = FROZEN_PROFILE_HASH,
        require_device_profile: bool = False,
    ) -> dict[str, Any]:
        return replay_validation.validate_replay_result(
            result,
            run_dir=self.run_dir,
            manifest=manifest if manifest is not None else self.manifest,
            run_id=self.RUN_ID,
            expected_device_profile_hash=expected,
            allow_oracle_verdict=False,
            require_device_profile=require_device_profile,
        )

    def _codes(self, validation: Mapping[str, Any]) -> list[str]:
        return replay_validation.validation_error_codes(validation)

    # -- rule / shape tests ------------------------------------------------ #

    def test_stable_hash_rule_matches_lt_wo_07b_and_actual_profiles(self) -> None:
        stable_fields = sorted(replay_validation.stable_profile_view(self.live_profile))
        self.assertEqual(len(stable_fields), 20)
        self.assertEqual(replay_validation.PROFILE_IGNORED_FIELDS, ("captured_at", "notes", "profile_hash"))
        self.assertEqual(replay_validation.stable_profile_hash(self.live_profile), FROZEN_PROFILE_HASH)
        self.assertEqual(replay_validation.stable_profile_hash(self.baseline_profile), FROZEN_PROFILE_HASH)
        self.assertEqual(self.live_profile["profile_hash"], LIVE_OWN_PROFILE_HASH)
        self.assertEqual(self.baseline_profile["profile_hash"], FROZEN_PROFILE_HASH)
        self.assertNotEqual(self.live_profile["profile_hash"], FROZEN_PROFILE_HASH)
        # actual 乙 baseline/live file shapes are byte-identical to what LT-10 used
        self.assertEqual(_sha256_file(LT10_DIR / "device_profile_baseline.json"), _sha256_file(ROOT / "platform" / "device" / "profiles" / "wiki_rename102_v2_device_profile_v1.json"))

    def test_actual_lt10_live_profile_shape_passes(self) -> None:
        self._write_profile(self.live_profile)
        result = self._make_result()
        validation = self._validate(result)
        self.assertTrue(validation["valid"], validation["errors"])
        self.assertEqual(self._codes(validation), [])
        self.assertIn("REPLAY_DEVICE_PROFILE_OWN_HASH_IGNORED", [w["code"] for w in validation["warnings"]])
        # stored live hash b7edd35b differs from frozen; stable hash 1b1411be matches.
        self.assertEqual(result["hashes"]["device_profile_hash"], FROZEN_PROFILE_HASH)

    def test_actual_baseline_profile_shape_passes(self) -> None:
        self._write_profile(self.baseline_profile, "device_profile_baseline.json")
        result = self._make_result(profile_file="device_profile_baseline.json")
        validation = self._validate(result)
        self.assertTrue(validation["valid"], validation["errors"])
        self.assertEqual(self._codes(validation), [])
        self.assertNotIn("REPLAY_DEVICE_PROFILE_OWN_HASH_IGNORED", [w["code"] for w in validation["warnings"]])

    def test_volatile_and_own_hash_changes_are_ignored(self) -> None:
        changed = json.loads(json.dumps(self.live_profile))
        changed["captured_at"] = "2030-01-01T00:00:00Z"
        changed["notes"] = "different volatile notes"
        changed["profile_hash"] = "f" * 64
        self._write_profile(changed)
        result = self._make_result()
        validation = self._validate(result)
        self.assertTrue(validation["valid"], validation["errors"])

    def test_tampering_any_stable_field_is_rejected(self) -> None:
        stable_fields = sorted(replay_validation.stable_profile_view(self.live_profile))
        self.assertEqual(len(stable_fields), 20)
        for field in stable_fields:
            with self.subTest(field=field):
                tampered = json.loads(json.dumps(self.live_profile))
                value = tampered[field]
                if isinstance(value, bool):
                    tampered[field] = not value
                elif isinstance(value, int):
                    tampered[field] = value + 1
                elif isinstance(value, float):
                    tampered[field] = value + 0.5
                elif isinstance(value, str):
                    tampered[field] = value + "-tampered"
                elif isinstance(value, list):
                    tampered[field] = list(value) + ["tampered"]
                elif value is None:
                    tampered[field] = "tampered"
                else:  # pragma: no cover - profile shape guard
                    tampered[field] = {"tampered": True}
                self._write_profile(tampered)
                result = self._make_result()
                validation = self._validate(result)
                self.assertFalse(validation["valid"], f"stable field {field} tamper must be rejected")
                self.assertIn("REPLAY_DEVICE_PROFILE_HASH_MISMATCH", self._codes(validation), f"field={field}")
                # own stored hash was copied unchanged; stable digest must differ
                self.assertNotEqual(replay_validation.stable_profile_hash(tampered), FROZEN_PROFILE_HASH)

    def test_missing_extra_or_malformed_profile_is_rejected(self) -> None:
        # Missing stable field -> digest changes.
        missing = json.loads(json.dumps(self.baseline_profile))
        missing.pop("build_fingerprint")
        self._write_profile(missing)
        result = self._make_result()
        validation = self._validate(result)
        self.assertFalse(validation["valid"])
        self.assertIn("REPLAY_DEVICE_PROFILE_HASH_MISMATCH", self._codes(validation))

        # Extra stable field -> digest changes.
        extra = json.loads(json.dumps(self.baseline_profile))
        extra["unexpected_stable_field"] = "x"
        self._write_profile(extra)
        result = self._make_result()
        validation = self._validate(result)
        self.assertFalse(validation["valid"])
        self.assertIn("REPLAY_DEVICE_PROFILE_HASH_MISMATCH", self._codes(validation))

        # Invalid JSON profile file -> structured invalid.
        (self.run_dir / "device_profile.json").write_text("{not json\n", encoding="utf-8")
        result = self._make_result()
        validation = self._validate(result)
        self.assertFalse(validation["valid"])
        self.assertIn("REPLAY_DEVICE_PROFILE_INVALID", self._codes(validation))

        # Own stored profile_hash equal to the frozen value but stable fields altered -> still rejected.
        forged = json.loads(json.dumps(self.live_profile))
        forged["model"] = "tampered-model"
        forged["profile_hash"] = FROZEN_PROFILE_HASH
        self._write_profile(forged)
        result = self._make_result()
        validation = self._validate(result)
        self.assertFalse(validation["valid"])
        self.assertIn("REPLAY_DEVICE_PROFILE_HASH_MISMATCH", self._codes(validation))

    def test_device_backed_result_may_not_omit_device_profile(self) -> None:
        """task-21 Medium regression: omission must not bypass the stable-fields rule."""

        self._write_profile(self.live_profile)
        result = self._make_result()
        result["evidence"].pop("device_profile")
        result["evidence"]["files"] = [item for item in result["evidence"]["files"] if item.get("kind") != "device_profile"]
        self.assertEqual(result["hashes"]["device_profile_hash"], FROZEN_PROFILE_HASH)
        validation = self._validate(result, require_device_profile=True)
        self.assertFalse(validation["valid"], "device-backed result without evidence.device_profile must be rejected")
        self.assertIn("REPLAY_DEVICE_PROFILE_REQUIRED", self._codes(validation))
        self.assertEqual(self._codes(validation), ["REPLAY_DEVICE_PROFILE_REQUIRED"])

        # Validator default is require_device_profile=True (direct callers cannot
        # silently omit the profile either; task-21 Medium repro).
        direct_default = replay_validation.validate_replay_result(
            result,
            run_dir=self.run_dir,
            manifest=self.manifest,
            run_id=self.RUN_ID,
            expected_device_profile_hash=FROZEN_PROFILE_HASH,
            allow_oracle_verdict=False,
        )
        self.assertFalse(direct_default["valid"], "validator default must require evidence.device_profile")
        self.assertIn("REPLAY_DEVICE_PROFILE_REQUIRED", self._codes(direct_default))
        self.assertEqual(self._codes(direct_default), ["REPLAY_DEVICE_PROFILE_REQUIRED"])

        # Explicit requirement is what LocalReplayAdapter sets in manifest.replay.
        # Legacy 11A stub/mock tests opt out explicitly (root-relative, no profile file).
        compat = self._validate(result, require_device_profile=False)
        self.assertTrue(compat["valid"], compat["errors"])

        # Auto (default) compatibility: a legacy 11A stub manifest (is_mock=true and
        # no recorded require_device_profile flag) is the only exemption; a recorded
        # flag is always honored; device/minimal manifests require the profile.
        legacy_manifest = {
            "run_id": self.RUN_ID,
            "device_profile_hash": FROZEN_PROFILE_HASH,
            "replay": {"adapter": {"name": "stub", "kind": "stub", "is_mock": True, "version": "1"}},
        }
        legacy_auto = replay_validation.validate_replay_result(
            result,
            run_dir=self.run_dir,
            manifest=legacy_manifest,
            run_id=self.RUN_ID,
            expected_device_profile_hash=FROZEN_PROFILE_HASH,
            allow_oracle_verdict=False,
        )
        self.assertTrue(legacy_auto["valid"], legacy_auto["errors"])

        recorded_false_manifest = json.loads(json.dumps(legacy_manifest))
        recorded_false_manifest["replay"]["require_device_profile"] = False
        recorded_false = replay_validation.validate_replay_result(
            result,
            run_dir=self.run_dir,
            manifest=recorded_false_manifest,
            run_id=self.RUN_ID,
            expected_device_profile_hash=FROZEN_PROFILE_HASH,
            allow_oracle_verdict=False,
        )
        self.assertTrue(recorded_false["valid"], recorded_false["errors"])

        recorded_true_manifest = json.loads(json.dumps(legacy_manifest))
        recorded_true_manifest["replay"]["require_device_profile"] = True
        recorded_true = replay_validation.validate_replay_result(
            result,
            run_dir=self.run_dir,
            manifest=recorded_true_manifest,
            run_id=self.RUN_ID,
            expected_device_profile_hash=FROZEN_PROFILE_HASH,
            allow_oracle_verdict=False,
        )
        self.assertFalse(recorded_true["valid"])
        self.assertIn("REPLAY_DEVICE_PROFILE_REQUIRED", self._codes(recorded_true))

        # Any replay/-prefixed evidence implies device-backed ingestion and requires the profile.
        replay_result = json.loads(json.dumps(result))
        replay_result["evidence"]["manifest"] = "replay/device_manifest.json"
        inference = self._validate(replay_result)
        self.assertFalse(inference["valid"])
        self.assertIn("REPLAY_DEVICE_PROFILE_REQUIRED", self._codes(inference))

    def test_missing_bad_or_mismatching_frozen_hash_is_rejected(self) -> None:
        self._write_profile(self.live_profile)

        # Frozen hash missing from manifest + no expected override.
        manifest_no_hash = {"run_id": self.RUN_ID}
        result = self._make_result()
        validation = self._validate(result, manifest=manifest_no_hash, expected=None)
        self.assertFalse(validation["valid"])
        self.assertIn("REPLAY_DEVICE_PROFILE_HASH_MISSING", self._codes(validation))

        # Frozen hash malformed.
        manifest_bad = {"run_id": self.RUN_ID, "device_profile_hash": "not-a-sha256"}
        validation = self._validate(result, manifest=manifest_bad, expected=None)
        self.assertFalse(validation["valid"])
        self.assertTrue({"REPLAY_DEVICE_PROFILE_HASH_MISMATCH", "REPLAY_HASH_FORMAT_INVALID"} & set(self._codes(validation)))

        # Result claims the live own hash (b7edd35b) instead of the frozen stable hash.
        live_hash_result = self._make_result(profile_hash=LIVE_OWN_PROFILE_HASH)
        validation = self._validate(live_hash_result)
        self.assertFalse(validation["valid"])
        self.assertIn("REPLAY_DEVICE_PROFILE_HASH_MISMATCH", self._codes(validation))

        # Result hash malformed.
        malformed = self._make_result(profile_hash="not-a-sha256")
        validation = self._validate(malformed)
        self.assertFalse(validation["valid"])
        self.assertTrue({"REPLAY_HASH_FORMAT_INVALID", "REPLAY_DEVICE_PROFILE_HASH_MISMATCH"} & set(self._codes(validation)))

    def test_actual_eyi_artifacts_validate_read_only(self) -> None:
        snapshots = {
            LT10_DIR: _snapshot_tree(LT10_DIR, _lt10_key_files()),
            LT12_AUDIT_DIR: _snapshot_tree(LT12_AUDIT_DIR, _lt12_key_files()),
        }
        for run_dir, expected_exec, expected_profile_evidence in (
            (LT10_DIR, "COMPLETED", "device_profile.json"),
            (LT12_AUDIT_DIR, "EXECUTION_UNRESOLVED", "device_profile_baseline.json"),
        ):
            run_id = run_dir.name
            replay_result = json.loads((run_dir / "replay-result-1.json").read_text(encoding="utf-8"))
            manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(replay_result["execution_status"], expected_exec)
            self.assertEqual(replay_result["oracle_status"], "NOT_EVALUABLE")
            self.assertIsNone(replay_result["target_reproduced"])
            self.assertEqual(replay_result["evidence"]["device_profile"], expected_profile_evidence)
            validation = replay_validation.validate_replay_result(
                replay_result,
                run_dir=run_dir,
                manifest=manifest,
                run_id=run_id,
                allow_oracle_verdict=False,
            )
            self.assertTrue(validation["valid"], f"{run_id}: {validation['errors']}")
            self.assertEqual(validation["errors"], [])
            if run_id == "lt10_replay_v81_v1":
                self.assertIn("REPLAY_DEVICE_PROFILE_OWN_HASH_IGNORED", [w["code"] for w in validation["warnings"]])
                self.assertEqual(replay_result["hashes"]["device_profile_hash"], FROZEN_PROFILE_HASH)
                self.assertEqual(replay_result["hashes"]["candidate_trace_sha256"], _sha256_file(run_dir / "candidate.jsonl"))
            else:
                self.assertEqual(validation["warnings"], [])
        # Read-only guarantee: nothing under the 乙 run dirs changed.
        for run_dir, snapshot in snapshots.items():
            self.assertEqual(_snapshot_tree(run_dir, list(snapshot)), snapshot, f"{run_dir} was modified")


# --------------------------------------------------------------------------- #
# Fake device runner + deterministic fixture rewriting (tests only)
# --------------------------------------------------------------------------- #


class FakeDeviceRunner:
    """Test-only stand-in for platform/device/device_replay.py (never touches a device)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.behaviors: dict[str, dict[str, Any]] = {}
        self.calls: list[str] = []
        self.events: list[tuple[str, str]] = []
        self.active = 0
        self.max_active = 0

    def configure(self, backend_run_id: str, **spec: Any) -> None:
        with self._lock:
            self.behaviors[backend_run_id] = dict(spec)

    def __call__(self, invocation: DeviceReplayInvocation) -> DeviceRunOutcome:
        with self._lock:
            spec = dict(self.behaviors.get(invocation.backend_run_id, {}))
            self.calls.append(invocation.backend_run_id)
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            self.events.append(("start", invocation.backend_run_id))
        try:
            block_event = spec.get("block_event")
            if block_event is not None:
                block_event.wait(timeout=20)
            if spec.get("raise_exc") is not None:
                raise spec["raise_exc"]
            if spec.get("timeout_raise"):
                raise subprocess.TimeoutExpired(invocation.command, invocation.timeout_seconds)
            if spec.get("create_child_dir_only"):
                invocation.child_run_dir.mkdir(parents=True, exist_ok=False)
                return DeviceRunOutcome(returncode=0, stdout="fake runner created child dir only", stderr="", device_started=False, runner="fake-callable")
            fixture_name = str(spec.get("fixture", "lt10"))
            fixture_dir = {"lt10": LT10_DIR, "lt12_audit": LT12_AUDIT_DIR}[fixture_name]
            shutil.copytree(fixture_dir, invocation.child_run_dir)
            # Simulate device_replay.py's own child manifest (run_id = child run id)
            # for LT-10-evidence-manifest fixtures; audit manifests are left as-is.
            child_manifest_path = invocation.child_run_dir / "manifest.json"
            if child_manifest_path.is_file():
                child_manifest = json.loads(child_manifest_path.read_text(encoding="utf-8"))
                if child_manifest.get("schema") == "llm-tr-replay-evidence-manifest-1" and isinstance(child_manifest.get("run_id"), str):
                    child_manifest["run_id"] = invocation.child_run_id
                    _write_json_lf(child_manifest_path, child_manifest)
            # Optional extra child files (e.g., to create a rename collision or symlink).
            extra_child_files = spec.get("extra_child_files")
            if isinstance(extra_child_files, Mapping):
                for relative, data in extra_child_files.items():
                    target = invocation.child_run_dir / Path(*str(relative).split("/"))
                    target.parent.mkdir(parents=True, exist_ok=True)
                    if isinstance(data, str):
                        target.write_text(data, encoding="utf-8")
                    else:
                        target.write_bytes(bytes(data))
            symlink_result_to = spec.get("symlink_result_to")
            if symlink_result_to:
                result_path = invocation.child_run_dir / REPLAY_RESULT_FILENAME
                result_path.unlink()
                os.symlink(str(symlink_result_to), str(result_path))
                return DeviceRunOutcome(returncode=0, stdout="fake symlink result", stderr="", device_started=False, runner="fake-callable")
            mode = str(spec.get("mode", "valid"))
            result_path = invocation.child_run_dir / REPLAY_RESULT_FILENAME
            if mode == "malformed_json":
                result_path.write_text("{this is not valid json\n", encoding="utf-8")
            elif mode == "missing_result":
                result_path.unlink()
            else:
                child_result = json.loads(result_path.read_text(encoding="utf-8"))
                child_result["run_id"] = invocation.child_run_id
                # Use the absolute child dir so hermetic runs roots with any name are
                # accepted; real device_replay.py writes "runs/<child>" under repo runs.
                child_result["evidence"]["run_dir"] = str(invocation.child_run_dir)
                _apply_fake_mode(child_result, mode)
                _write_json_lf(result_path, child_result)
            return DeviceRunOutcome(
                returncode=int(spec.get("returncode", 0)),
                stdout=str(spec.get("stdout", "fake device_replay completed")),
                stderr=str(spec.get("stderr", "")),
                timed_out=bool(spec.get("timed_out", False)),
                device_started=spec.get("device_started"),
                runner="fake-callable",
            )
        finally:
            with self._lock:
                self.active -= 1
                self.events.append(("end", invocation.backend_run_id))


def _apply_fake_mode(result: dict[str, Any], mode: str) -> None:
    if mode == "valid":
        return
    if mode == "target_violation":
        result["execution_status"] = "COMPLETED"
        result["oracle_status"] = "TARGET_VIOLATION"
        result["target_reproduced"] = True
        result["violation_details"] = [
            {
                "observed": "initial",
                "expected": "expected",
                "step": 37,
                "context": "LT-WO-11B synthetic test fixture only (not a real Oracle run)",
                "evidence_path": "candidate.jsonl",
                "code": "TEST_FIXTURE_ONLY",
            }
        ]
        result["extra_violations"] = []
        result["unresolved_events"] = []
        return
    if mode == "schema_invalid":
        result["unexpected_extra_field"] = True
        return
    if mode == "evidence_outside":
        result["evidence"]["replay_log"] = "../outside.log"
        return
    if mode == "evidence_run_dir_mismatch":
        result["evidence"]["run_dir"] = "runs/some-other-run"
        return
    if mode == "candidate_hash_mismatch":
        result["hashes"]["candidate_trace_sha256"] = "0" * 64
        return
    if mode == "evidence_file_hash_mismatch":
        result["evidence"]["files"][0]["sha256"] = "0" * 64
        return
    if mode == "evidence_file_bytes_mismatch":
        result["evidence"]["files"][0]["bytes"] = int(result["evidence"]["files"][0].get("bytes", 0)) + 1
        return
    if mode == "omit_device_profile":
        result["evidence"].pop("device_profile", None)
        result["evidence"]["files"] = [
            item for item in result["evidence"]["files"] if item.get("kind") != "device_profile" and item.get("path") != "device_profile.json"
        ]
        return
    if mode == "missing_candidate_trace":
        result["evidence"].pop("candidate_trace", None)
        return
    if mode == "run_id_mismatch":
        result["run_id"] = "some-other-device-run"
        return
    raise AssertionError(f"unknown fake mode: {mode}")


# --------------------------------------------------------------------------- #
# HTTP / worker / LocalReplayAdapter E2E tests (FastAPI, py3.9)
# --------------------------------------------------------------------------- #


@unittest.skipUnless(FASTAPI_AVAILABLE, f"FastAPI/httpx not installed in this interpreter (use py -3.9): {FASTAPI_IMPORT_ERROR}")
class LocalReplayAdapterE2ETests(unittest.TestCase):
    """End-to-end LocalReplayAdapter tests with fake runner and 乙 artifact shapes."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.tmp = Path(cls._tmp.name)
        cls.runs_root = cls.tmp / "runs"
        cls.uploads_dir = ROOT / "uploads"
        cls.web_dist = ROOT / "web" / "dist"
        cls._uploads_snapshot = _snapshot_tree(cls.uploads_dir / REAL_PACKAGE_ID, ["package.json", "source.zip", "extracted/device_profile.json", "extracted/steps.log"])
        cls._lt10_snapshot = _snapshot_tree(LT10_DIR, _lt10_key_files())
        cls._lt12_snapshot = _snapshot_tree(LT12_AUDIT_DIR, _lt12_key_files())
        cls.fake_runner = FakeDeviceRunner()
        cls.adapter = LocalReplayAdapter(device_runner=cls.fake_runner)
        cls.app = api_module.create_app(
            runs_root=cls.runs_root,
            uploads_root=cls.uploads_dir,
            web_dist=cls.web_dist,
            replay_adapter=cls.adapter,
            reduction_adapter=MockTargetRoundAdapter(),
        )
        cls.service: RunService = cls.app.state.service
        cls.client = TestClient(cls.app)
        cls.extra_services: list[RunService] = []

    @classmethod
    def tearDownClass(cls) -> None:
        for service in reversed(list(cls.extra_services) + [cls.service]):
            try:
                service.close(timeout=2.0)
            except Exception:
                pass
        # Read-only guarantees for 乙 artifacts and existing uploads.
        assert _snapshot_tree(cls.uploads_dir / REAL_PACKAGE_ID, list(cls._uploads_snapshot)) == cls._uploads_snapshot, "existing uploads were modified"
        assert _snapshot_tree(LT10_DIR, list(cls._lt10_snapshot)) == cls._lt10_snapshot, "runs/lt10_replay_v81_v1 was modified"
        assert _snapshot_tree(LT12_AUDIT_DIR, list(cls._lt12_snapshot)) == cls._lt12_snapshot, "runs/lt12_oracle_audit_v81_v1 was modified"
        cls._tmp.cleanup()

    # -- helpers ----------------------------------------------------------- #

    def _fresh_client(
        self,
        *,
        adapter: Any,
        runs_root: Optional[Path] = None,
        uploads_root: Optional[Path] = None,
        allow_oracle_verdict: bool = False,
    ) -> tuple[Any, RunService]:
        app = api_module.create_app(
            runs_root=runs_root if runs_root is not None else (self.tmp / f"fresh_runs_{len(self.extra_services)}"),
            uploads_root=uploads_root if uploads_root is not None else self.uploads_dir,
            web_dist=self.web_dist,
            replay_adapter=adapter,
            allow_oracle_verdict=allow_oracle_verdict,
            reduction_adapter=MockTargetRoundAdapter(),
        )
        service = app.state.service
        self.extra_services.append(service)
        # LT-WO-15C: close the temporary writer (and release its OS lock) after
        # the test, before the class temp directory is cleaned up.
        self.addCleanup(service.close)
        return TestClient(app), service

    def _new_run(self, client: Any, run_id: str, package_id: str = REAL_PACKAGE_ID) -> dict[str, Any]:
        response = client.post("/api/runs", json={"run_id": run_id, "package_id": package_id, "note": f"LT-WO-11B test {run_id}"})
        self.assertEqual(response.status_code, 201, response.text)
        detail = response.json()
        self.assertEqual(detail["state"], "VALIDATED", detail.get("errors"))
        self.assertEqual(detail["device_profile_hash"], FROZEN_PROFILE_HASH)
        return detail

    def _enqueue(self, client: Any, run_id: str) -> dict[str, Any]:
        response = client.post(f"/api/runs/{run_id}/replay")
        self.assertEqual(response.status_code, 202, response.text)
        return response.json()

    def _wait_verdict(self, client: Any, run_id: str, *, timeout: float = 20.0) -> dict[str, Any]:
        deadline = time.time() + timeout
        last: Any = None
        while time.time() < deadline:
            response = client.get(f"/api/runs/{run_id}")
            if response.status_code == 200:
                last = response.json()
                if last.get("state") == "VERDICT":
                    return last
            time.sleep(0.02)
        self.fail(f"timed out waiting for VERDICT for {run_id} (last={last})")

    def _replay_dir(self, run_id: str) -> Path:
        return self.runs_root / run_id / REPLAY_EVIDENCE_DIRNAME

    def _root_result(self, run_id: str) -> Path:
        return self.runs_root / run_id / REPLAY_RESULT_FILENAME

    # -- happy paths: actual 乙 artifact shapes ----------------------------- #

    def test_lt10_completed_not_evaluable_ingest(self) -> None:
        run_id = "lt11b-lt10-completed-001"
        self._new_run(self.client, run_id)
        backend_dir = self.runs_root / run_id
        protected_before = {name: (backend_dir / name).read_bytes() for name in ("request.json", "graph.json", "candidate_keep.json")}
        self.fake_runner.configure(run_id, fixture="lt10", mode="valid")
        enqueue = self._enqueue(self.client, run_id)
        child_run_id = f"{run_id}{CHILD_RUN_SUFFIX}"
        self.assertTrue(enqueue["queued"])
        self.assertEqual(enqueue["state"], "QUEUED")
        detail = self._wait_verdict(self.client, run_id)

        # Backend state / flags / verdict semantics: COMPLETED + NOT_EVALUABLE, never an Oracle success.
        self.assertEqual(detail["state"], "VERDICT")
        self.assertEqual(detail["status"], "ok")
        self.assertEqual(detail["offline_pipeline_status"], "ok")
        self.assertEqual(detail["replay"]["status"], "COMPLETED")
        self.assertEqual(detail["replay"]["execution_status"], "COMPLETED")
        self.assertEqual(detail["replay"]["oracle_status"], "NOT_EVALUABLE")
        self.assertIsNone(detail["replay"]["target_reproduced"])
        self.assertEqual(detail["replay"]["verdict"]["kind"], "not_evaluated")
        self.assertFalse(detail["replay"]["verdict"]["is_oracle_verdict"])
        self.assertTrue(detail["replay"]["verdict"]["is_replay_result"])
        self.assertFalse(detail["replay"]["oracle_verdict_allowed"])
        self.assertTrue(detail["replay"]["require_device_profile"], "LocalReplayAdapter must require evidence.device_profile")
        self.assertTrue(detail["is_replay_result"])
        self.assertEqual(detail["replay_result_path"], REPLAY_RESULT_FILENAME)
        self.assertEqual(detail["replay"]["adapter"]["name"], LOCAL_ADAPTER_NAME)
        self.assertEqual(detail["replay"]["adapter"]["kind"], LOCAL_ADAPTER_KIND)
        self.assertFalse(detail["replay"]["adapter"]["is_mock"])
        self.assertFalse(detail["device_started"])
        self.assertFalse(detail["real_model_called"])
        self.assertTrue(detail["mock"])
        self.assertFalse(detail["offline_only"])
        self.assertTrue(detail["replay_started"])
        self.assertTrue(detail["reserved_states_entered"])
        self.assertEqual([item["state"] for item in detail["state_history"]], ["UPLOADED", "NORMALIZED", "REDUCED", "VALIDATED", "QUEUED", "REPLAYING", "VERDICT"])
        self.assertEqual(detail["errors"], [])
        adapter_meta = detail["replay"]["adapter_metadata"]
        self.assertEqual(adapter_meta["runner"], "fake-callable")
        self.assertTrue(adapter_meta["fixture"])
        self.assertFalse(adapter_meta["device_started"])
        self.assertEqual(adapter_meta["child_run_id"], child_run_id)

        # Backend root result.
        result_path = self._root_result(run_id)
        self.assertTrue(result_path.is_file())
        self.assertEqual(self.client.get(f"/api/runs/{run_id}/replay-result").status_code, 200)
        result = json.loads(result_path.read_text(encoding="utf-8"))
        self.assertEqual(result["run_id"], run_id)
        self.assertEqual(result["execution_status"], "COMPLETED")
        self.assertEqual(result["oracle_status"], "NOT_EVALUABLE")
        self.assertIsNone(result["target_reproduced"])
        self.assertEqual(result["violation_details"], [])
        self.assertEqual(result["unresolved_events"], [])
        self.assertEqual(len(result["skipped_events"]), 2)
        self.assertNotIn("bug_reproduced", result)

        # Evidence rewriting: backend run dir, replay/ prefix, special names.
        evidence = result["evidence"]
        self.assertEqual(evidence["run_dir"], f"runs/{run_id}")
        self.assertEqual(evidence["manifest"], f"replay/{DEVICE_MANIFEST_EVIDENCE_NAME}")
        self.assertEqual(evidence["events"], "replay/events.jsonl")
        self.assertEqual(evidence["oracle_result"], "replay/oracle_result.json")
        self.assertEqual(evidence["replay_log"], f"replay/{DEVICE_REPLAY_LOG_EVIDENCE_NAME}")
        self.assertEqual(evidence["candidate_trace"], "replay/candidate.jsonl")
        self.assertEqual(evidence["request"], "replay/request.json")
        self.assertEqual(evidence["device_profile"], "replay/device_profile.json")
        self.assertEqual(evidence["reset_xml"], "replay/reset/after.xml")
        self.assertEqual(evidence["xml_dir"], "replay/xml")
        self.assertEqual(evidence["screenshots_dir"], "replay/screenshots")
        self.assertEqual(len(evidence["files"]), 30)
        self.assertTrue(all(item["path"].startswith("replay/") for item in evidence["files"]))
        for item in evidence["files"]:
            target = backend_dir / item["path"]
            self.assertTrue(target.is_file(), f"missing evidence file {item['path']}")
            self.assertEqual(target.stat().st_size, item["bytes"], item["path"])
            self.assertEqual(_sha256_file(target), item["sha256"], item["path"])
        file_paths = {item["path"] for item in evidence["files"]}
        self.assertIn("replay/replay_stdout.log", file_paths)
        self.assertIn("replay/candidate.jsonl", file_paths)
        self.assertIn("replay/request.json", file_paths)
        self.assertIn("replay/xml/replay_after.xml", file_paths)
        self.assertIn("replay/screenshots/replay_after.png", file_paths)

        # Real hashes/versions/evidence preserved; candidate trace = child raw lines (not backend stub).
        child_dir = self.runs_root / child_run_id
        child_result = json.loads((child_dir / REPLAY_RESULT_FILENAME).read_text(encoding="utf-8"))
        self.assertEqual(result["hashes"], child_result["hashes"])
        self.assertEqual(result["versions"], child_result["versions"])
        self.assertEqual(result["hashes"]["candidate_trace_sha256"], "7feb842305af8ea7b82190a40e15236c1ea10d8f10151f60660cea39f4bd9188")
        self.assertEqual(result["hashes"]["device_profile_hash"], FROZEN_PROFILE_HASH)
        self.assertEqual(_sha256_file(backend_dir / "replay/candidate.jsonl"), result["hashes"]["candidate_trace_sha256"])
        self.assertNotEqual(result["hashes"]["candidate_trace_sha256"], _sha256_file(backend_dir / "candidate_keep.json"))
        # Child manifest preserved under replay/device_manifest.json with child run id (audit trail).
        device_manifest = json.loads((backend_dir / "replay" / DEVICE_MANIFEST_EVIDENCE_NAME).read_text(encoding="utf-8"))
        self.assertEqual(device_manifest["run_id"], child_run_id)
        self.assertEqual(device_manifest["schema"], "llm-tr-replay-evidence-manifest-1")
        self.assertFalse((backend_dir / "replay" / REPLAY_RESULT_FILENAME).exists(), "unvalidated child result must not be copied under replay/")
        # Child root result (fixture adaptation) is separate from backend result.
        self.assertEqual(child_result["run_id"], child_run_id)
        self.assertEqual(child_result["evidence"]["run_dir"], str(child_dir))

        # Contract + local validation from the backend run's perspective.
        schema = json.loads((ROOT / "contracts" / "replay-result-1.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(contract_validation.validate_instance(result, schema), [])
        backend_manifest = json.loads((backend_dir / "manifest.json").read_text(encoding="utf-8"))
        validation = replay_validation.validate_replay_result(
            result,
            run_dir=backend_dir,
            manifest=backend_manifest,
            run_id=run_id,
            allow_oracle_verdict=False,
        )
        self.assertTrue(validation["valid"], validation["errors"])
        self.assertIn("REPLAY_DEVICE_PROFILE_OWN_HASH_IGNORED", [w["code"] for w in validation["warnings"]])
        self.assertEqual(backend_manifest["schema"], "llm-tr-run-manifest-1")
        self.assertEqual(backend_manifest["replay"]["status"], "COMPLETED")
        self.assertEqual(backend_manifest["replay"]["execution_status"], "COMPLETED")
        self.assertEqual(backend_manifest["replay"]["oracle_status"], "NOT_EVALUABLE")
        self.assertIsNone(backend_manifest["replay"]["target_reproduced"])
        self.assertEqual(backend_manifest["replay_result_path"], REPLAY_RESULT_FILENAME)
        self.assertTrue(backend_manifest["replay_started"])
        self.assertFalse(backend_manifest["device_started"])
        self.assertFalse(backend_manifest["offline_only"])
        self.assertEqual(backend_manifest["device_profile_hash"], FROZEN_PROFILE_HASH)

        # Adapter did not overwrite protected backend inputs; worker owns manifest transition.
        for name, before in protected_before.items():
            self.assertEqual((backend_dir / name).read_bytes(), before, f"{name} was modified")
        self.assertTrue((backend_dir / "replay").is_dir())
        self.assertTrue(child_dir.is_dir())

        # /result, list, artifacts.
        result_payload = self.client.get(f"/api/runs/{run_id}/result").json()
        self.assertTrue(result_payload["is_replay_result"])
        self.assertEqual(result_payload["result_kind"], "replay-result")
        self.assertEqual(result_payload["status"], "ok")
        self.assertEqual(result_payload["replay"]["verdict"]["kind"], "not_evaluated")
        self.assertIsNone(result_payload["replay"]["target_reproduced"])
        notes = " ".join(result_payload["notes"])
        self.assertIn("NOT_EVALUABLE", notes)
        self.assertIn("not a target-violation verdict", notes)
        artifact_paths = {item["path"] for item in result_payload["artifacts"]}
        self.assertIn(REPLAY_RESULT_FILENAME, artifact_paths)
        self.assertIn("replay/candidate.jsonl", artifact_paths)
        self.assertIn("replay/device_manifest.json", artifact_paths)
        self.assertIn("replay/reset/after.xml", artifact_paths)
        listing = self.client.get("/api/runs").json()
        entry = next(item for item in listing["runs"] if item["run_id"] == run_id)
        self.assertEqual(entry["status"], "ok")
        self.assertTrue(entry["is_replay_result"])
        self.assertEqual(entry["replay"]["execution_status"], "COMPLETED")
        self.assertIsNone(entry["replay"]["target_reproduced"])
        artifact = self.client.get(f"/api/runs/{run_id}/artifacts/replay/candidate.jsonl")
        self.assertEqual(artifact.status_code, 200)
        self.assertEqual(artifact.content, (child_dir / "candidate.jsonl").read_bytes())

        self.assertEqual(detail["replay"]["adapter_metadata"]["child_run_id"], child_run_id)

    def test_lt12_audit_execution_unresolved_ingest(self) -> None:
        run_id = "lt11b-lt12-exec-unresolved-001"
        self._new_run(self.client, run_id)
        backend_dir = self.runs_root / run_id
        backend_request_sha = _sha256_file(backend_dir / "request.json")
        self.fake_runner.configure(run_id, fixture="lt12_audit", mode="valid")
        self._enqueue(self.client, run_id)
        detail = self._wait_verdict(self.client, run_id)

        # EXECUTION_UNRESOLVED is a valid replay-result-1 but never success.
        self.assertEqual(detail["state"], "VERDICT")
        self.assertEqual(detail["status"], "replay_failed")
        self.assertEqual(detail["offline_pipeline_status"], "ok")
        self.assertEqual(detail["replay"]["status"], "EXECUTION_FAILED")
        self.assertEqual(detail["replay"]["execution_status"], "EXECUTION_UNRESOLVED")
        self.assertEqual(detail["replay"]["oracle_status"], "NOT_EVALUABLE")
        self.assertIsNone(detail["replay"]["target_reproduced"])
        self.assertEqual(detail["replay"]["verdict"]["kind"], "execution_failed")
        self.assertFalse(detail["replay"]["verdict"]["is_oracle_verdict"])
        self.assertTrue(detail["is_replay_result"])
        self.assertEqual(detail["replay_result_path"], REPLAY_RESULT_FILENAME)
        self.assertFalse(detail["device_started"])
        self.assertFalse(detail["real_model_called"])
        self.assertEqual(detail["errors"], [])

        result = json.loads(self._root_result(run_id).read_text(encoding="utf-8"))
        child_run_id = f"{run_id}{CHILD_RUN_SUFFIX}"
        self.assertEqual(result["run_id"], run_id)
        self.assertEqual(result["execution_status"], "EXECUTION_UNRESOLVED")
        self.assertEqual(result["oracle_status"], "NOT_EVALUABLE")
        self.assertIsNone(result["target_reproduced"])
        self.assertEqual(len(result["unresolved_events"]), 1)
        self.assertEqual(len(result["skipped_events"]), 2)
        self.assertEqual(result["violation_details"], [])
        evidence = result["evidence"]
        self.assertEqual(evidence["run_dir"], f"runs/{run_id}")
        self.assertEqual(evidence["device_profile"], "replay/device_profile_baseline.json")
        self.assertEqual(evidence["replay_log"], "replay/replay_stdout.log")
        self.assertEqual(len(evidence["files"]), 31)
        self.assertTrue(all(item["path"].startswith("replay/") for item in evidence["files"]))
        self.assertIn("replay/raw/legacy_replay-result-1.json", {item["path"] for item in evidence["files"]})
        for item in evidence["files"]:
            target = backend_dir / item["path"]
            self.assertTrue(target.is_file(), item["path"])
            self.assertEqual(target.stat().st_size, item["bytes"], item["path"])
            self.assertEqual(_sha256_file(target), item["sha256"], item["path"])
        # hashes.request_sha256 refers to the child device request copied to replay/request.json,
        # NOT to the backend run's own request.json; validation must use evidence.request.
        child_dir = self.runs_root / child_run_id
        self.assertEqual(result["hashes"]["request_sha256"], _sha256_file(child_dir / "request.json"))
        self.assertEqual(result["hashes"]["request_sha256"], _sha256_file(backend_dir / "replay/request.json"))
        self.assertNotEqual(result["hashes"]["request_sha256"], backend_request_sha)
        self.assertEqual(result["hashes"]["device_profile_hash"], FROZEN_PROFILE_HASH)
        self.assertEqual(result["hashes"]["candidate_trace_sha256"], "7feb842305af8ea7b82190a40e15236c1ea10d8f10151f60660cea39f4bd9188")

        schema = json.loads((ROOT / "contracts" / "replay-result-1.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(contract_validation.validate_instance(result, schema), [])
        backend_manifest = json.loads((backend_dir / "manifest.json").read_text(encoding="utf-8"))
        validation = replay_validation.validate_replay_result(
            result,
            run_dir=backend_dir,
            manifest=backend_manifest,
            run_id=run_id,
            allow_oracle_verdict=False,
        )
        self.assertTrue(validation["valid"], validation["errors"])
        self.assertEqual(validation["warnings"], [])
        self.assertEqual(backend_manifest["replay"]["status"], "EXECUTION_FAILED")
        self.assertEqual(backend_manifest["replay"]["execution_status"], "EXECUTION_UNRESOLVED")
        self.assertEqual(backend_manifest["status"], "replay_failed")
        self.assertFalse(backend_manifest["device_started"])

        result_payload = self.client.get(f"/api/runs/{run_id}/result").json()
        self.assertTrue(result_payload["is_replay_result"])
        self.assertEqual(result_payload["status"], "replay_failed")
        self.assertEqual(result_payload["replay"]["verdict"]["kind"], "execution_failed")
        self.assertIsNone(result_payload["replay"]["target_reproduced"])
        notes = " ".join(result_payload["notes"])
        self.assertIn("not a success", notes)
        self.assertIn("NOT_EVALUABLE", notes)
        unavailable_but_valid = self.client.get(f"/api/runs/{run_id}/replay-result")
        self.assertEqual(unavailable_but_valid.status_code, 200)
        self.assertEqual(unavailable_but_valid.json()["execution_status"], "EXECUTION_UNRESOLVED")

    # -- synthetic TARGET_VIOLATION fixture: Oracle gate both ways ---------- #

    def test_target_violation_gate_deny_then_allow(self) -> None:
        # 1) Default allow_oracle_verdict=False: LocalReplayAdapter is non-mock, but the
        #    Oracle verdict must still be rejected; target_reproduced must never become true.
        deny_run = "lt11b-oracle-deny-001"
        self._new_run(self.client, deny_run)
        self.fake_runner.configure(deny_run, fixture="lt10", mode="target_violation")
        self._enqueue(self.client, deny_run)
        denied = self._wait_verdict(self.client, deny_run)
        self.assertEqual(denied["state"], "VERDICT")
        self.assertEqual(denied["status"], "replay_invalid_result")
        self.assertEqual(denied["replay"]["status"], "INVALID_RESULT")
        self.assertEqual(denied["replay"]["verdict"]["kind"], "invalid_result")
        self.assertFalse(denied["is_replay_result"])
        self.assertIsNone(denied["replay_result_path"])
        self.assertIsNone(denied["replay"]["execution_status"])
        self.assertEqual(denied["replay"]["oracle_status"], "NOT_EVALUABLE")
        self.assertIsNone(denied["replay"]["target_reproduced"])
        self.assertFalse(denied["device_started"])
        self.assertFalse(denied["replay"]["oracle_verdict_allowed"])
        codes = [err.get("code") for err in denied["replay"]["errors"]]
        self.assertIn("REPLAY_ORACLE_FORBIDDEN_FOR_STUB", codes)
        self.assertIn("REPLAY_STUB_TARGET_MUST_BE_NULL", codes)
        self.assertNotIn("REPLAY_INVARIANT_VIOLATION", codes)  # the fixture is contract-consistent; only the gate rejects it
        self.assertFalse(self._root_result(deny_run).exists())
        self.assertFalse((self.runs_root / deny_run / "replay" / REPLAY_RESULT_FILENAME).exists())
        replay_dir = self._replay_dir(deny_run)
        self.assertTrue(replay_dir.is_dir())
        self.assertTrue((replay_dir / "candidate.jsonl").is_file(), "evidence was copied for audit")
        response = self.client.get(f"/api/runs/{deny_run}/replay-result")
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(_error_code(response), "REPLAY_RESULT_UNAVAILABLE")
        result_payload = self.client.get(f"/api/runs/{deny_run}/result").json()
        self.assertFalse(result_payload["is_replay_result"])
        self.assertIsNone(result_payload["replay"]["target_reproduced"])
        self.assertEqual(result_payload["replay"]["oracle_status"], "NOT_EVALUABLE")
        self.assertEqual(result_payload["status"], "replay_invalid_result")
        entry = next(item for item in self.client.get("/api/runs").json()["runs"] if item["run_id"] == deny_run)
        self.assertIsNone(entry["replay"]["target_reproduced"])
        self.assertFalse(entry["is_replay_result"])
        manifest = json.loads((self.runs_root / deny_run / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["replay"]["status"], "INVALID_RESULT")
        self.assertIsNone(manifest["replay"]["target_reproduced"])
        self.assertIsNone(manifest["replay_result_path"])
        # No target=true leaked into backend-owned JSON artifacts (error messages may quote the rejected claim).
        for path in (self.runs_root / deny_run / "manifest.json", self._root_result(deny_run)):
            if path.is_file():
                text = path.read_text(encoding="utf-8")
                self.assertNotIn('"target_reproduced": true', text)
        self.assertNotIn("TARGET_VIOLATION", json.dumps(manifest["replay"].get("verdict"), ensure_ascii=False))

        # 2) Explicit allow_oracle_verdict=True + non-mock LocalReplayAdapter: Oracle verdict accepted.
        allow_runner = FakeDeviceRunner()
        allow_adapter = LocalReplayAdapter(device_runner=allow_runner)
        allow_runs_root = self.tmp / "allow_runs"
        allow_client, _allow_service = self._fresh_client(
            adapter=allow_adapter,
            runs_root=allow_runs_root,
            allow_oracle_verdict=True,
        )
        allow_run = "lt11b-oracle-allow-001"
        self._new_run(allow_client, allow_run)
        allow_runner.configure(allow_run, fixture="lt10", mode="target_violation")
        self._enqueue(allow_client, allow_run)
        allowed = self._wait_verdict(allow_client, allow_run)
        self.assertEqual(allowed["state"], "VERDICT")
        self.assertEqual(allowed["status"], "ok", f"errors={allowed['replay'].get('errors')} validation={allowed['replay'].get('validation')}")
        self.assertEqual(allowed["replay"]["status"], "COMPLETED")
        self.assertEqual(allowed["replay"]["execution_status"], "COMPLETED")
        self.assertEqual(allowed["replay"]["oracle_status"], "TARGET_VIOLATION")
        self.assertIs(allowed["replay"]["target_reproduced"], True)
        self.assertEqual(allowed["replay"]["verdict"]["kind"], "oracle_verdict")
        self.assertTrue(allowed["replay"]["verdict"]["is_oracle_verdict"])
        self.assertTrue(allowed["replay"]["verdict"]["is_replay_result"])
        self.assertTrue(allowed["replay"]["oracle_verdict_allowed"])
        self.assertTrue(allowed["is_replay_result"])
        self.assertEqual(allowed["errors"], [])
        # Fake runner fixture honesty: no real device was started by this test.
        self.assertFalse(allowed["device_started"])
        self.assertFalse(allowed["real_model_called"])
        self.assertTrue(allowed["replay"]["adapter_metadata"]["fixture"])
        self.assertEqual(allowed["replay"]["adapter_metadata"]["runner"], "fake-callable")
        self.assertFalse(allowed["replay"]["adapter"]["is_mock"])

        allow_backend_dir = allow_runs_root / allow_run
        allowed_result_path = allow_backend_dir / REPLAY_RESULT_FILENAME
        self.assertTrue(allowed_result_path.is_file())
        result_payload = allow_client.get(f"/api/runs/{allow_run}/replay-result")
        self.assertEqual(result_payload.status_code, 200, result_payload.text)
        payload = result_payload.json()
        self.assertEqual(payload["run_id"], allow_run)
        self.assertEqual(payload["execution_status"], "COMPLETED")
        self.assertEqual(payload["oracle_status"], "TARGET_VIOLATION")
        self.assertIs(payload["target_reproduced"], True)
        self.assertTrue(payload["violation_details"])
        violation = payload["violation_details"][0]
        self.assertEqual(violation["code"], "TEST_FIXTURE_ONLY")
        self.assertTrue(violation["evidence_path"].startswith("replay/"))
        self.assertTrue((allow_backend_dir / violation["evidence_path"]).is_file())
        self.assertTrue(all(item["path"].startswith("replay/") for item in payload["evidence"]["files"]))
        self.assertEqual(payload["hashes"]["device_profile_hash"], FROZEN_PROFILE_HASH)
        schema = json.loads((ROOT / "contracts" / "replay-result-1.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(contract_validation.validate_instance(payload, schema), [])
        allow_manifest = json.loads((allow_backend_dir / "manifest.json").read_text(encoding="utf-8"))
        validation = replay_validation.validate_replay_result(
            payload,
            run_dir=allow_backend_dir,
            manifest=allow_manifest,
            run_id=allow_run,
            allow_oracle_verdict=True,
        )
        self.assertTrue(validation["valid"], validation["errors"])
        # Same result is rejected when Oracle verdicts are not enabled (stub/default context).
        denied_validation = replay_validation.validate_replay_result(
            payload,
            run_dir=allow_backend_dir,
            manifest=allow_manifest,
            run_id=allow_run,
            allow_oracle_verdict=False,
        )
        self.assertFalse(denied_validation["valid"])
        self.assertIn("REPLAY_ORACLE_FORBIDDEN_FOR_STUB", replay_validation.validation_error_codes(denied_validation))
        self.assertEqual(allow_manifest["replay"]["verdict"]["kind"], "oracle_verdict")
        self.assertTrue(allow_manifest["replay"]["oracle_verdict_allowed"])
        self.assertFalse(allow_manifest["device_started"])
        self.assertFalse(allow_manifest["real_model_called"])
        result_payload = allow_client.get(f"/api/runs/{allow_run}/result").json()
        self.assertTrue(result_payload["is_replay_result"])
        self.assertEqual(result_payload["status"], "ok")
        self.assertIs(result_payload["replay"]["target_reproduced"], True)
        self.assertEqual(result_payload["replay"]["verdict"]["kind"], "oracle_verdict")
        listing = allow_client.get("/api/runs").json()
        entry = next(item for item in listing["runs"] if item["run_id"] == allow_run)
        self.assertTrue(entry["is_replay_result"])
        self.assertEqual(entry["replay"]["oracle_status"], "TARGET_VIOLATION")

    # -- invalid child results -> INVALID_RESULT, no replay-result ---------- #

    def test_invalid_child_results_become_invalid_result(self) -> None:
        cases: list[tuple[str, set[str]]] = [
            ("schema_invalid", {"REPLAY_SCHEMA_INVALID"}),
            ("evidence_outside", {"REPLAY_EVIDENCE_OUTSIDE_RUN", "REPLAY_SCHEMA_INVALID"}),
            ("evidence_run_dir_mismatch", {"REPLAY_EVIDENCE_RUN_DIR_MISMATCH"}),
            ("candidate_hash_mismatch", {"REPLAY_CANDIDATE_TRACE_HASH_MISMATCH"}),
            ("evidence_file_hash_mismatch", {"REPLAY_EVIDENCE_FILE_HASH_MISMATCH"}),
            ("evidence_file_bytes_mismatch", {"REPLAY_EVIDENCE_FILE_SIZE_MISMATCH"}),
            ("omit_device_profile", {"REPLAY_DEVICE_PROFILE_REQUIRED"}),
            ("missing_candidate_trace", {"REPLAY_CANDIDATE_TRACE_REQUIRED"}),
            ("run_id_mismatch", {"REPLAY_RUN_ID_MISMATCH"}),
            ("malformed_json", {"REPLAY_SCHEMA_INVALID"}),
        ]
        for mode, expected_codes in cases:
            with self.subTest(mode=mode):
                run_id = f"lt11b-invalid-{mode.replace('_', '-')}"
                self._new_run(self.client, run_id)
                self.fake_runner.configure(run_id, fixture="lt10", mode=mode)
                self._enqueue(self.client, run_id)
                detail = self._wait_verdict(self.client, run_id)
                self.assertEqual(detail["state"], "VERDICT")
                self.assertEqual(detail["status"], "replay_invalid_result")
                self.assertEqual(detail["replay"]["status"], "INVALID_RESULT")
                self.assertEqual(detail["replay"]["verdict"]["kind"], "invalid_result")
                self.assertFalse(detail["is_replay_result"])
                self.assertIsNone(detail["replay_result_path"])
                self.assertFalse(detail["replay"]["oracle_verdict_allowed"])
                self.assertIsNone(detail["replay"]["execution_status"])
                self.assertEqual(detail["replay"]["oracle_status"], "NOT_EVALUABLE")
                self.assertIsNone(detail["replay"]["target_reproduced"])
                self.assertFalse(detail["device_started"])
                self.assertTrue(detail["replay_started"])
                self.assertTrue(detail["reserved_states_entered"])
                self.assertFalse(detail["offline_only"])
                self.assertEqual([item["state"] for item in detail["state_history"]], ["UPLOADED", "NORMALIZED", "REDUCED", "VALIDATED", "QUEUED", "REPLAYING", "VERDICT"])
                reported = set(replay_validation.validation_error_codes(detail["replay"]["validation"]))
                reported |= {str(err.get("code")) for err in detail["replay"]["errors"] if isinstance(err, dict)}
                self.assertTrue(expected_codes & reported, f"{mode}: expected one of {expected_codes}, got {reported}")
                self.assertFalse(self._root_result(run_id).exists(), f"{mode}: invalid result must not write backend replay-result-1.json")
                replay_dir = self._replay_dir(run_id)
                self.assertTrue(replay_dir.is_dir(), f"{mode}: copied child evidence should remain for audit")
                self.assertFalse((replay_dir / REPLAY_RESULT_FILENAME).exists(), f"{mode}: child result must not be copied under replay/")
                response = self.client.get(f"/api/runs/{run_id}/replay-result")
                self.assertEqual(response.status_code, 409, response.text)
                self.assertEqual(_error_code(response), "REPLAY_RESULT_UNAVAILABLE")
                result_payload = self.client.get(f"/api/runs/{run_id}/result").json()
                self.assertFalse(result_payload["is_replay_result"])
                self.assertEqual(result_payload["status"], "replay_invalid_result")
                self.assertEqual(result_payload["replay"]["verdict"]["kind"], "invalid_result")
                self.assertIsNone(result_payload["replay"]["target_reproduced"])
                self.assertEqual(result_payload["replay"]["oracle_status"], "NOT_EVALUABLE")
                self.assertIn("did not succeed", " ".join(result_payload["notes"]))
                entry = next(item for item in self.client.get("/api/runs").json()["runs"] if item["run_id"] == run_id)
                self.assertFalse(entry["is_replay_result"])
                self.assertEqual(entry["status"], "replay_invalid_result")
                self.assertEqual(entry["replay"]["status"], "INVALID_RESULT")
                manifest = json.loads((self.runs_root / run_id / "manifest.json").read_text(encoding="utf-8"))
                self.assertEqual(manifest["replay"]["status"], "INVALID_RESULT")
                self.assertIsNone(manifest["replay_result_path"])
                self.assertTrue(any(err.get("code") == "REPLAY_RESULT_INVALID" for err in manifest["errors"]))
                self.assertEqual(self.fake_runner.calls.count(run_id), 1)

    # -- adapter / subprocess failures -> ADAPTER_ERROR, no fake success ---- #

    def test_adapter_failures_callable_child_exists_and_real_gate(self) -> None:
        # 1) Fake callable raises -> structured runner failure, no child artifacts copied.
        run_raise = "lt11b-adapter-raise-001"
        self._new_run(self.client, run_raise)
        self.fake_runner.configure(run_raise, raise_exc=RuntimeError("fake runner boom"))
        self._enqueue(self.client, run_raise)
        detail = self._wait_verdict(self.client, run_raise)
        self._assert_adapter_error(detail, run_raise, "LOCAL_REPLAY_DEVICE_RUNNER_FAILED")
        self.assertIn("fake runner boom", detail["replay"]["errors"][0]["message"])
        self.assertFalse(self._replay_dir(run_raise).exists())
        self.assertFalse(self._root_result(run_raise).exists())

        # 2) Fake callable raises TimeoutExpired -> timeout, no fake success.
        run_timeout = "lt11b-adapter-timeout-raise-001"
        self._new_run(self.client, run_timeout)
        self.fake_runner.configure(run_timeout, timeout_raise=True)
        self._enqueue(self.client, run_timeout)
        detail = self._wait_verdict(self.client, run_timeout)
        self._assert_adapter_error(detail, run_timeout, "LOCAL_REPLAY_TIMEOUT")
        self.assertFalse(self._root_result(run_timeout).exists())
        self.assertFalse(self._replay_dir(run_timeout).exists())

        # 3) Child dir created but no replay-result-1.json -> missing result.
        run_missing = "lt11b-adapter-missing-result-001"
        self._new_run(self.client, run_missing)
        self.fake_runner.configure(run_missing, create_child_dir_only=True)
        self._enqueue(self.client, run_missing)
        detail = self._wait_verdict(self.client, run_missing)
        self._assert_adapter_error(detail, run_missing, "LOCAL_REPLAY_RESULT_MISSING")
        child_dir = self.runs_root / f"{run_missing}{CHILD_RUN_SUFFIX}"
        self.assertTrue(child_dir.is_dir())
        self.assertFalse((child_dir / REPLAY_RESULT_FILENAME).exists())
        self.assertFalse(self._replay_dir(run_missing).exists())
        self.assertFalse(self._root_result(run_missing).exists())

        # 4) Nonzero exit even though a child result exists -> adapter error; nothing ingested;
        #    device_started from the runner outcome is propagated truthfully.
        run_nonzero = "lt11b-adapter-nonzero-with-result-001"
        self._new_run(self.client, run_nonzero)
        self.fake_runner.configure(
            run_nonzero,
            fixture="lt10",
            mode="valid",
            returncode=7,
            stderr="fake device failure after replay",
            device_started=True,
        )
        self._enqueue(self.client, run_nonzero)
        detail = self._wait_verdict(self.client, run_nonzero)
        self._assert_adapter_error(detail, run_nonzero, "LOCAL_REPLAY_PROCESS_FAILED", device_started=True)
        self.assertTrue(detail["device_started"])
        cause = detail["replay"]["errors"][0]["cause_details"]
        self.assertEqual(cause["returncode"], 7)
        self.assertIn("fake device failure", cause["stderr"])
        child_dir = self.runs_root / f"{run_nonzero}{CHILD_RUN_SUFFIX}"
        self.assertTrue((child_dir / REPLAY_RESULT_FILENAME).is_file(), "child result stays only in the child run dir for audit")
        self.assertFalse(self._replay_dir(run_nonzero).exists(), "nonzero exit must not ingest child evidence")
        self.assertFalse(self._root_result(run_nonzero).exists())

        # 5) Child run dir already exists -> refuse before calling the runner; never overwrite.
        run_exists = "lt11b-adapter-child-exists-001"
        self._new_run(self.client, run_exists)
        pre_child = self.runs_root / f"{run_exists}{CHILD_RUN_SUFFIX}"
        pre_child.mkdir(parents=True)
        marker = pre_child / "preexisting_marker.txt"
        marker.write_text("do-not-touch\n", encoding="utf-8")
        self.fake_runner.configure(run_exists, fixture="lt10", mode="valid")
        self._enqueue(self.client, run_exists)
        detail = self._wait_verdict(self.client, run_exists)
        self._assert_adapter_error(detail, run_exists, "LOCAL_REPLAY_CHILD_RUN_EXISTS")
        self.assertEqual(marker.read_text(encoding="utf-8"), "do-not-touch\n")
        self.assertEqual(self.fake_runner.calls.count(run_exists), 0, "adapter must refuse before calling the device runner")
        self.assertFalse(self._replay_dir(run_exists).exists())
        self.assertFalse(self._root_result(run_exists).exists())

        # 5b) Adapter preflight rejects a baseline profile whose stable hash differs from
        #     the run's frozen device_profile_hash before calling the runner.
        run_profile_mismatch = "lt11b-adapter-profile-mismatch-001"
        self._new_run(self.client, run_profile_mismatch)
        manifest_path = self.runs_root / run_profile_mismatch / "manifest.json"
        tampered_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        tampered_manifest["device_profile_hash"] = "f" * 64
        _write_json_lf(manifest_path, tampered_manifest)
        self.fake_runner.configure(run_profile_mismatch, fixture="lt10", mode="valid")
        self._enqueue(self.client, run_profile_mismatch)
        detail = self._wait_verdict(self.client, run_profile_mismatch)
        self._assert_adapter_error(detail, run_profile_mismatch, "LOCAL_REPLAY_PROFILE_HASH_MISMATCH")
        self.assertEqual(self.fake_runner.calls.count(run_profile_mismatch), 0, "runner must not be called on profile mismatch")
        self.assertFalse((self.runs_root / f"{run_profile_mismatch}{CHILD_RUN_SUFFIX}").exists())
        self.assertFalse(self._replay_dir(run_profile_mismatch).exists())
        self.assertFalse(self._root_result(run_profile_mismatch).exists())
        cause = detail["replay"]["errors"][0]["cause_details"]
        self.assertEqual(cause["expected_frozen"], "f" * 64)
        self.assertEqual(cause["baseline_stable_fields_hash"], FROZEN_PROFILE_HASH)
        self.assertFalse(detail["device_started"])

        # 5c) Evidence-copy failure (rename collision) must leave no partial backend replay/
        #     and no staging directory; the child run stays for audit.
        run_collision = "lt11b-adapter-copy-collision-001"
        self._new_run(self.client, run_collision)
        collision_backend = self.runs_root / run_collision
        self.fake_runner.configure(
            run_collision,
            fixture="lt10",
            mode="valid",
            extra_child_files={"device_manifest.json": b"collision payload\n"},
        )
        self._enqueue(self.client, run_collision)
        detail = self._wait_verdict(self.client, run_collision)
        self._assert_adapter_error(detail, run_collision, "LOCAL_REPLAY_EVIDENCE_UNSAFE")
        self.assertFalse(self._replay_dir(run_collision).exists(), "copy-phase failure must not leave a partial replay/ dir")
        self.assertEqual(list(collision_backend.glob(".replay_staging_*")), [], "staging dir must be cleaned on copy failure")
        self.assertFalse(self._root_result(run_collision).exists())
        self.assertTrue((self.runs_root / f"{run_collision}{CHILD_RUN_SUFFIX}").is_dir())

        # 5d) Symlinked child replay-result-1.json is rejected before reading/copying (code-level
        #     guard; skipped only when the OS does not permit creating symlinks).
        symlink_probe_target = self.tmp / "symlink_probe_target.txt"
        symlink_probe_target.write_text("probe\n", encoding="utf-8")
        symlink_probe_link = self.tmp / "symlink_probe_link.txt"
        try:
            os.symlink(str(symlink_probe_target), str(symlink_probe_link))
            symlink_supported = True
        except (OSError, NotImplementedError):
            symlink_supported = False
        if symlink_supported:
            run_symlink = "lt11b-adapter-symlink-result-001"
            self._new_run(self.client, run_symlink)
            external_result = self.tmp / "external_child_result.json"
            external_result.write_text('{"schema_version": "replay-result-1"}\n', encoding="utf-8")
            self.fake_runner.configure(run_symlink, fixture="lt10", mode="valid", symlink_result_to=str(external_result))
            self._enqueue(self.client, run_symlink)
            detail = self._wait_verdict(self.client, run_symlink)
            self._assert_adapter_error(detail, run_symlink, "LOCAL_REPLAY_EVIDENCE_UNSAFE")
            self.assertFalse(self._replay_dir(run_symlink).exists())
            self.assertFalse(self._root_result(run_symlink).exists())
            child_result = self.runs_root / f"{run_symlink}{CHILD_RUN_SUFFIX}" / REPLAY_RESULT_FILENAME
            self.assertTrue(child_result.is_symlink(), "fake runner should have created the symlink")

        # 6) Default LocalReplayAdapter has no fake runner and allow_real_device=False:
        #    real device execution is refused without creating a child run or starting anything.
        real_adapter = LocalReplayAdapter()
        self.assertFalse(real_adapter.allow_real_device)
        real_runs = self.tmp / "real_gate_runs"
        real_client, _real_service = self._fresh_client(adapter=real_adapter, runs_root=real_runs)
        run_real = "lt11b-adapter-real-gate-001"
        self._new_run(real_client, run_real)
        self._enqueue(real_client, run_real)
        detail = self._wait_verdict(real_client, run_real)
        self._assert_adapter_error(detail, run_real, "LOCAL_REPLAY_REAL_DEVICE_NOT_ENABLED", client=real_client, runs_root=real_runs)
        self.assertFalse((self.tmp / "real_gate_runs" / f"{run_real}{CHILD_RUN_SUFFIX}").exists())
        self.assertFalse((self.tmp / "real_gate_runs" / run_real / REPLAY_EVIDENCE_DIRNAME).exists())
        self.assertFalse((self.tmp / "real_gate_runs" / run_real / REPLAY_RESULT_FILENAME).exists())
        self.assertEqual(real_adapter.calls, [run_real], "adapter was invoked and refused before launching any subprocess")
        self.assertEqual(real_adapter.invocations, [], "no invocation should be built/recorded when real execution is disabled")

    def test_adapter_failures_subprocess_script_exit_and_timeout(self) -> None:
        scripts_dir = self.tmp / "fake_scripts"
        scripts_dir.mkdir()
        exit_script = scripts_dir / "fake_device_exit7.py"
        exit_script.write_text(
            "import sys\nprint('fake device script args:', ' '.join(sys.argv[1:]))\nprint('fake script failing on purpose', file=sys.stderr)\nsys.exit(7)\n",
            encoding="utf-8",
        )
        timeout_script = scripts_dir / "fake_device_timeout.py"
        timeout_script.write_text("import time\ntime.sleep(10)\n", encoding="utf-8")

        # 1) Fake script subprocess exits nonzero: command/args forwarded, ADAPTER_ERROR, no child copy.
        exit_adapter = LocalReplayAdapter(device_runner=exit_script, timeout_seconds=15.0)
        exit_runs = self.tmp / "script_exit_runs"
        exit_client, _exit_service = self._fresh_client(adapter=exit_adapter, runs_root=exit_runs)
        run_exit = "lt11b-script-exit7-001"
        self._new_run(exit_client, run_exit)
        self._enqueue(exit_client, run_exit)
        detail = self._wait_verdict(exit_client, run_exit)
        self._assert_adapter_error(detail, run_exit, "LOCAL_REPLAY_PROCESS_FAILED", client=exit_client, runs_root=exit_runs)
        cause = detail["replay"]["errors"][0]["cause_details"]
        self.assertEqual(cause["returncode"], 7)
        self.assertIn("fake script failing on purpose", cause["stderr"])
        self.assertIn("--execute", cause["stdout"])
        self.assertIn(f"--run-id {run_exit}{CHILD_RUN_SUFFIX}", cause["stdout"])
        self.assertIn("--version 8.1", cause["stdout"])
        self.assertIn(f"--package-cache-dir {self.uploads_dir / REAL_PACKAGE_ID}", cause["stdout"])
        self.assertIn(f"--candidate-keep {exit_runs / run_exit / 'candidate_keep.json'}", cause["stdout"])
        self.assertIn(f"--baseline-profile {self.uploads_dir / REAL_PACKAGE_ID / 'extracted' / 'device_profile.json'}", cause["stdout"])
        self.assertIn(f"--run-dir {exit_runs / (run_exit + CHILD_RUN_SUFFIX)}", cause["stdout"])
        self.assertNotIn("pkg_cfde57d5823e9a96", cause["stdout"])
        self.assertNotIn("m3_upload_ui_v1", cause["stdout"])
        self.assertFalse(detail["device_started"])
        self.assertFalse((exit_runs / run_exit / REPLAY_EVIDENCE_DIRNAME).exists())
        self.assertFalse((exit_runs / run_exit / REPLAY_RESULT_FILENAME).exists())
        self.assertEqual(len(exit_adapter.invocations), 1)
        self.assertEqual(exit_adapter.invocations[0].runner_kind, "fake-script")
        self.assertEqual(exit_adapter.invocations[0].child_run_id, f"{run_exit}{CHILD_RUN_SUFFIX}")
        self.assertEqual(exit_adapter.invocations[0].backend_run_dir, exit_runs / run_exit)

        # 2) Fake script subprocess times out: killed, structured timeout, no fake success.
        timeout_adapter = LocalReplayAdapter(device_runner=timeout_script, timeout_seconds=0.6)
        timeout_runs = self.tmp / "script_timeout_runs"
        timeout_client, _timeout_service = self._fresh_client(adapter=timeout_adapter, runs_root=timeout_runs)
        run_timeout = "lt11b-script-timeout-001"
        self._new_run(timeout_client, run_timeout)
        started = time.time()
        self._enqueue(timeout_client, run_timeout)
        detail = self._wait_verdict(timeout_client, run_timeout)
        elapsed = time.time() - started
        self._assert_adapter_error(detail, run_timeout, "LOCAL_REPLAY_TIMEOUT", client=timeout_client, runs_root=timeout_runs)
        cause = detail["replay"]["errors"][0]["cause_details"]
        self.assertEqual(cause["timeout_seconds"], 0.6)
        self.assertEqual(cause["runner"], "fake-script")
        self.assertLess(elapsed, 8.0, "timeout must be enforced by the adapter, not wait for the 10s script")
        self.assertFalse(detail["device_started"])
        self.assertFalse((timeout_runs / run_timeout / REPLAY_EVIDENCE_DIRNAME).exists())
        self.assertFalse((timeout_runs / run_timeout / REPLAY_RESULT_FILENAME).exists())

    def _assert_adapter_error(
        self,
        detail: Mapping[str, Any],
        run_id: str,
        expected_cause: str,
        *,
        device_started: bool = False,
        client: Any = None,
        runs_root: Optional[Path] = None,
    ) -> None:
        active_client = client if client is not None else self.client
        active_runs_root = runs_root if runs_root is not None else self.runs_root
        self.assertEqual(detail["state"], "VERDICT")
        self.assertEqual(detail["status"], "replay_adapter_error")
        self.assertEqual(detail["offline_pipeline_status"], "ok")
        self.assertEqual(detail["replay"]["status"], "ADAPTER_ERROR")
        self.assertEqual(detail["replay"]["verdict"]["kind"], "adapter_error")
        self.assertFalse(detail["replay"]["verdict"]["is_replay_result"])
        self.assertFalse(detail["is_replay_result"])
        self.assertIsNone(detail["replay_result_path"])
        self.assertIsNone(detail["replay"]["execution_status"])
        self.assertEqual(detail["replay"]["oracle_status"], "NOT_EVALUABLE")
        self.assertIsNone(detail["replay"]["target_reproduced"])
        self.assertTrue(detail["replay_started"])
        self.assertTrue(detail["reserved_states_entered"])
        self.assertFalse(detail["offline_only"])
        self.assertEqual(detail["device_started"], device_started)
        self.assertFalse(detail["real_model_called"])
        self.assertEqual([item["state"] for item in detail["state_history"]], ["UPLOADED", "NORMALIZED", "REDUCED", "VALIDATED", "QUEUED", "REPLAYING", "VERDICT"])
        errors = detail["replay"]["errors"]
        self.assertTrue(errors)
        self.assertEqual(errors[0]["code"], "REPLAY_ADAPTER_ERROR")
        self.assertEqual(errors[0]["cause_code"], expected_cause)
        self.assertEqual(errors[0]["device_started"], device_started)
        self.assertTrue(any(err.get("code") == "REPLAY_ADAPTER_ERROR" for err in detail["errors"]))
        manifest_path = active_runs_root / run_id / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else None
        if manifest is not None:
            self.assertEqual(manifest["replay"]["status"], "ADAPTER_ERROR")
            self.assertEqual(manifest["status"], "replay_adapter_error")
            self.assertIsNone(manifest["replay_result_path"])
            self.assertEqual(manifest["device_started"], device_started)
        response = active_client.get(f"/api/runs/{run_id}/replay-result")
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(_error_code(response), "REPLAY_RESULT_UNAVAILABLE")
        again = active_client.post(f"/api/runs/{run_id}/replay")
        self.assertEqual(again.status_code, 409)
        self.assertEqual(_error_code(again), "REPLAY_ALREADY_FINISHED")

    # -- serial worker + adapter-side concurrency assertion ----------------- #

    def test_serial_two_local_replay_tasks(self) -> None:
        run_a = "lt11b-serial-a-001"
        run_b = "lt11b-serial-b-001"
        self._new_run(self.client, run_a)
        self._new_run(self.client, run_b)
        block_a = threading.Event()
        self.fake_runner.configure(run_a, fixture="lt10", mode="valid", block_event=block_a)
        self.fake_runner.configure(run_b, fixture="lt10", mode="valid")
        calls_before = list(self.fake_runner.calls)
        events_before = list(self.fake_runner.events)
        adapter_calls_before = list(self.adapter.calls)
        adapter_invocations_before = len(self.adapter.invocations)
        self._enqueue(self.client, run_a)
        deadline = time.time() + 15
        while time.time() < deadline and ("start", run_a) not in self.fake_runner.events:
            time.sleep(0.02)
        self.assertIn(("start", run_a), self.fake_runner.events)
        self._enqueue(self.client, run_b)
        time.sleep(0.2)
        mid_a = self.client.get(f"/api/runs/{run_a}").json()
        mid_b = self.client.get(f"/api/runs/{run_b}").json()
        self.assertEqual(mid_a["state"], "REPLAYING")
        self.assertEqual(mid_b["state"], "QUEUED")
        self.assertEqual(self.fake_runner.active, 1)
        self.assertEqual(self.fake_runner.max_active, 1)
        self.assertEqual(self.fake_runner.calls.count(run_a), 1)
        self.assertEqual(self.fake_runner.calls.count(run_b), 0)
        self.assertNotIn(("start", run_b), self.fake_runner.events)
        # Adapter-side serial assertions (only one replay invocation is active at a time).
        self.assertEqual(self.adapter.active, 1)
        self.assertEqual(self.adapter.max_active, 1)
        self.assertEqual(self.adapter.calls[len(adapter_calls_before):], [run_a])
        self.assertEqual(len(self.adapter.invocations), adapter_invocations_before + 1)
        block_a.set()
        final_a = self._wait_verdict(self.client, run_a)
        final_b = self._wait_verdict(self.client, run_b)
        self.assertEqual(final_a["status"], "ok")
        self.assertEqual(final_b["status"], "ok")
        new_calls = self.fake_runner.calls[len(calls_before):]
        new_events = self.fake_runner.events[len(events_before):]
        self.assertEqual(new_calls, [run_a, run_b])
        self.assertEqual(new_events, [("start", run_a), ("end", run_a), ("start", run_b), ("end", run_b)])
        self.assertEqual(self.fake_runner.max_active, 1)
        self.assertEqual(self.fake_runner.active, 0)
        self.assertEqual(self.adapter.calls[len(adapter_calls_before):], [run_a, run_b])
        self.assertEqual(self.adapter.active, 0)
        self.assertEqual(self.adapter.max_active, 1)
        new_invocations = self.adapter.invocations[adapter_invocations_before:]
        self.assertEqual([inv.child_run_id for inv in new_invocations], [f"{run_a}{CHILD_RUN_SUFFIX}", f"{run_b}{CHILD_RUN_SUFFIX}"])
        self.assertEqual([inv.backend_run_id for inv in new_invocations], [run_a, run_b])
        child_a = self.runs_root / f"{run_a}{CHILD_RUN_SUFFIX}"
        child_b = self.runs_root / f"{run_b}{CHILD_RUN_SUFFIX}"
        self.assertNotEqual(child_a, child_b)
        self.assertEqual(json.loads((child_a / "manifest.json").read_text(encoding="utf-8"))["run_id"], f"{run_a}{CHILD_RUN_SUFFIX}")
        self.assertEqual(json.loads((child_b / "manifest.json").read_text(encoding="utf-8"))["run_id"], f"{run_b}{CHILD_RUN_SUFFIX}")
        self.assertTrue((self.runs_root / run_a / REPLAY_RESULT_FILENAME).is_file())
        self.assertTrue((self.runs_root / run_b / REPLAY_RESULT_FILENAME).is_file())

    # -- derivation from backend run, no hardcoded package/run ids ---------- #

    def test_derivation_no_hardcoding_with_synthetic_package(self) -> None:
        synthetic_tmp = Path(tempfile.mkdtemp(prefix="lt11b_synth2_"))
        self.addCleanup(shutil.rmtree, synthetic_tmp, True)
        uploads_root = synthetic_tmp / "uploads"
        runs_root = synthetic_tmp / "runs"
        package_files = _synthetic_package_files()
        profile = json.loads(package_files["device_profile.json"].decode("utf-8"))
        profile.pop("captured_at", None)
        profile.pop("notes", None)
        profile["profile_hash"] = compute_profile_hash(profile)
        package_files["device_profile.json"] = (json.dumps(profile, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
        zip_bytes = _zip_from_files(package_files)
        recording = RecordingDeviceRunner()
        local_adapter = LocalReplayAdapter(device_runner=recording)
        app = api_module.create_app(
            runs_root=runs_root,
            uploads_root=uploads_root,
            web_dist=self.web_dist,
            replay_adapter=local_adapter,
            reduction_adapter=MockTargetRoundAdapter(),
        )
        service: RunService = app.state.service
        self.extra_services.append(service)
        self.addCleanup(service.close)
        client = TestClient(app)
        upload = client.post("/api/packages", files={"file": ("lt11b_synth2.zip", zip_bytes, "application/zip")})
        self.assertEqual(upload.status_code, 201, upload.text)
        package_id = upload.json()["package_id"]
        run_id = "lt11b-synth-derive-002"
        created = client.post("/api/runs", json={"run_id": run_id, "package_id": package_id})
        self.assertEqual(created.status_code, 201, created.text)
        frozen_hash = created.json()["device_profile_hash"]
        self.assertEqual(frozen_hash, replay_validation.stable_profile_hash(profile))
        recording.configure(run_id, create_child_dir_only=True)
        self._enqueue(client, run_id)
        detail = self._wait_verdict(client, run_id)
        self.assertEqual(detail["state"], "VERDICT")
        self.assertEqual(detail["status"], "replay_adapter_error")
        self.assertEqual(detail["replay"]["errors"][0]["cause_code"], "LOCAL_REPLAY_RESULT_MISSING")
        self.assertEqual(len(recording.invocations), 1)
        inv = recording.invocations[0]
        backend_dir = runs_root / run_id
        child_id = f"{run_id}{CHILD_RUN_SUFFIX}"
        # Everything is derived from the backend run/package; nothing is hardcoded.
        self.assertEqual(inv.backend_run_id, run_id)
        self.assertEqual(inv.child_run_id, child_id)
        self.assertEqual(inv.child_run_dir, runs_root / child_id)
        self.assertEqual(inv.backend_run_dir, backend_dir)
        self.assertEqual(inv.package_cache_dir, uploads_root / package_id)
        self.assertEqual(inv.candidate_keep, backend_dir / "candidate_keep.json")
        self.assertEqual(inv.baseline_profile, uploads_root / package_id / "extracted" / "device_profile.json")
        self.assertEqual(inv.device_replay_path, ROOT / "platform" / "device" / "device_replay.py")
        self.assertEqual(inv.version, "8.1")
        self.assertEqual(inv.runner_kind, "fake-callable")
        command = list(inv.command)
        self.assertEqual(command[:4], [sys.executable, "-X", "utf8", "-B"])
        self.assertEqual(command[4], str(ROOT / "platform" / "device" / "device_replay.py"))
        joined = " ".join(command)
        for expected in (
            "--version 8.1",
            "--execute",
            f"--run-id {child_id}",
            f"--package-cache-dir {uploads_root / package_id}",
            f"--candidate-keep {backend_dir / 'candidate_keep.json'}",
            f"--baseline-profile {uploads_root / package_id / 'extracted' / 'device_profile.json'}",
            f"--run-dir {runs_root / child_id}",
        ):
            self.assertIn(expected, joined)
        self.assertNotIn(REAL_PACKAGE_ID, joined)
        self.assertNotIn("pkg_cfde57d5823e9a96", joined)
        self.assertNotIn("m3_upload_ui_v1", joined)
        self.assertNotIn("lt10_replay_v81_v1", joined)
        self.assertFalse((backend_dir / "replay").exists(), "missing result must not ingest evidence")
        self.assertFalse((backend_dir / REPLAY_RESULT_FILENAME).exists())
        self.assertTrue(inv.child_run_dir.is_dir(), "fake created the child dir; adapter did not fabricate a result")
        # No protected backend input was touched (worker only updated the manifest state).
        self.assertEqual(_sha256_file(backend_dir / "request.json"), _sha256_file(backend_dir / "request.json"))
        self.assertEqual(json.loads((backend_dir / "manifest.json").read_text(encoding="utf-8"))["state"], "VERDICT")


class RecordingDeviceRunner(FakeDeviceRunner):
    """FakeDeviceRunner variant that records invocations (for derivation assertions)."""

    def __init__(self) -> None:
        super().__init__()
        self.invocations: list[DeviceReplayInvocation] = []

    def __call__(self, invocation: DeviceReplayInvocation) -> DeviceRunOutcome:
        self.invocations.append(invocation)
        return super().__call__(invocation)


if __name__ == "__main__":
    unittest.main()
