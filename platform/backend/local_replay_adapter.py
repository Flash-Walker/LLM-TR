"""LocalReplayAdapter — LT-WO-11B bridge from backend runs to 乙 device_replay.py.

Scope of LT-WO-11B
------------------
* Implements the ``ReplayAdapter`` boundary from ``replay_adapter.py`` with
  ``is_mock=False`` so the backend can ingest real device replay evidence once
  LT-WO-11C is authorised.
* **No device is touched in LT-WO-11B.**  The real command (subprocess of
  ``platform/device/device_replay.py --version 8.1 --execute ...``) is built and
  wired, but real execution requires both an explicit ``allow_real_device=True``
  constructor opt-in and no fake ``device_runner``.  LT-WO-11B tests inject a
  fake ``device_runner`` (callable or Python script) and never launch the real
  script/AVD/Replayer/model.
* Real device results are copied into the backend run under ``replay/`` and the
  copied ``replay-result-1.json`` is rewritten: ``run_id`` -> backend run id,
  ``evidence.run_dir`` -> backend run dir, evidence paths -> ``replay/...``,
  ``evidence.files`` hashes/bytes recomputed from actual copied bytes.  The
  worker validates the rewritten object and only then writes the backend
  ``replay-result-1.json``; the adapter never writes that root file itself.
* Verdict-bearing fields (``execution_status``, ``oracle_status``,
  ``target_reproduced``, ``violation_details``, ``unresolved_events``,
  ``hashes``, ``versions``) are preserved verbatim — nothing is fabricated.
  Oracle verdicts still pass through the backend ``allow_oracle_verdict`` +
  non-mock gate; a mock/stub or Oracle-disabled service rejects them.

Child run convention
--------------------
* Child run id: ``<backend_run_id>__device`` (validated against the same
  ``^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$`` rule; shortened deterministically only
  if it would exceed 128 characters).
* Child run dir: ``<runs_root>/<child_run_id>``; it must NOT exist before the
  call (never overwrite an existing run).  For real runs ``runs_root`` is
  ``<repo>/runs``, matching device_replay.py's ``run_dir == REPO/runs/<id>``
  requirement.
* All inputs are derived from the backend run: package cache dir from
  ``request.extracted_package_dir.parent`` (i.e. ``uploads/<package_id>``),
  candidate keep from the run's ``candidate_keep.json``, baseline profile from
  the uploaded package's ``extracted/device_profile.json`` (verified against the
  run's frozen ``device_profile_hash`` using the LT-WO-07B stable-fields hash).
  No ``pkg_...`` or run name is hardcoded.
* Failure policy: child dir already exists, nonzero exit, timeout, missing child
  result, unsafe evidence, or missing inputs -> structured
  ``LocalReplayAdapterError`` (surfaced by the worker as ``ADAPTER_ERROR``), with
  no backend ``replay-result-1.json`` and no fake success.  Child artifacts stay
  in the child run dir for audit; nothing is copied to the backend run on those
  adapter errors.  Evidence copy is staged and renamed atomically, so copy-phase
  failures (symlink, rename collision, I/O error) leave neither a partial
  ``replay/`` nor a staging directory.  (An unexpected internal error *after* a
  fully successful evidence copy keeps the copied evidence for audit, but still
  writes no root replay-result.)
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

try:  # script/import-path usage (platform/backend on sys.path)
    import replay_validation
    from replay_adapter import REPLAY_RESULT_FILENAME, ReplayAdapterResult, ReplayRequest
except ImportError:  # pragma: no cover - package-style fallback
    from . import replay_validation
    from .replay_adapter import REPLAY_RESULT_FILENAME, ReplayAdapterResult, ReplayRequest

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DEVICE_REPLAY_PATH = ROOT / "platform" / "device" / "device_replay.py"
LOCAL_ADAPTER_NAME = "local-device-replay-adapter"
LOCAL_ADAPTER_KIND = "device-subprocess"
LOCAL_ADAPTER_VERSION = "lt-wo-11b-local-replay-adapter-1"
CHILD_RUN_SUFFIX = "__device"
REPLAY_EVIDENCE_DIRNAME = "replay"
DEVICE_MANIFEST_EVIDENCE_NAME = "device_manifest.json"
DEVICE_REPLAY_LOG_EVIDENCE_NAME = "replay_stdout.log"
DEFAULT_TIMEOUT_SECONDS = 1800.0
RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")

# Child evidence file names that are renamed when copied into backend replay/.
# The backend's own manifest.json / request.json / ... stay untouched at the run
# root; the device child manifest is preserved as replay/device_manifest.json.
CHILD_FILE_RENAMES = {
    "manifest.json": DEVICE_MANIFEST_EVIDENCE_NAME,
    "replayer_stdout.log": DEVICE_REPLAY_LOG_EVIDENCE_NAME,
}
EVIDENCE_PATH_FIELDS = (
    "manifest",
    "events",
    "oracle_result",
    "replay_log",
    "candidate_trace",
    "request",
    "device_profile",
    "reset_xml",
    "xml_dir",
    "screenshots_dir",
)
_STDOUT_TAIL = 1600
_STDERR_TAIL = 1600


class LocalReplayAdapterError(RuntimeError):
    """Structured adapter-boundary error (worker maps this to ADAPTER_ERROR)."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "LOCAL_REPLAY_ERROR",
        details: Optional[Mapping[str, Any]] = None,
        device_started: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = str(code)
        self.details = dict(details or {})
        self.device_started = bool(device_started)


@dataclass(frozen=True)
class DeviceReplayInvocation:
    """Audit snapshot of one device_replay.py invocation (real or fake)."""

    command: tuple[str, ...]
    backend_run_id: str
    child_run_id: str
    backend_run_dir: Path
    child_run_dir: Path
    package_cache_dir: Path
    candidate_keep: Path
    baseline_profile: Path
    device_replay_path: Path
    python_executable: str
    version: str
    timeout_seconds: float
    cwd: Path
    runner_kind: str  # "real" | "fake-callable" | "fake-script"
    env: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class DeviceRunOutcome:
    """Normalized result of a fake runner or a real subprocess invocation."""

    returncode: int = 0
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    device_started: Optional[bool] = None
    runner: Optional[str] = None


DeviceRunner = Callable[[DeviceReplayInvocation], Any]


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while True:
            chunk = stream.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _safe_relative(value: Any) -> Optional[str]:
    """Return a safe POSIX relative path or None (schema-compatible rules)."""

    if not isinstance(value, str) or not value:
        return None
    if "\x00" in value or "\r" in value or "\n" in value:
        return None
    if value.startswith("/") or "\\" in value or ":" in value:
        return None
    parts = value.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return None
    return value


def _renamed_evidence_rel(relative: str) -> str:
    """Map a child-run relative path to its backend replay/ relative name."""

    if relative in CHILD_FILE_RENAMES:
        return CHILD_FILE_RENAMES[relative]
    return relative


def _replace_directory_with_retry(source: Path, target: Path, *, attempts: int = 100, delay: float = 0.01) -> None:
    """Rename a staged evidence dir into place, retrying transient Windows sharing errors.

    The API may be enumerating the backend run dir (artifact listing) while the
    replay worker renames the fully-copied staging directory to ``replay/``.
    Staging lives outside the backend run dir (so readers never see partial
    files); a brief retry handles a transient directory-handle conflict.
    """

    last_error: Optional[OSError] = None
    for _ in range(attempts):
        if target.exists():
            raise LocalReplayAdapterError(
                f"backend evidence dir appeared before rename; refusing to overwrite: {target}",
                code="LOCAL_REPLAY_EVIDENCE_DIR_EXISTS",
                details={"replay_dir": str(target)},
            )
        try:
            source.replace(target)
            return
        except OSError as exc:
            last_error = exc
            if target.exists():
                raise LocalReplayAdapterError(
                    f"backend evidence dir appeared during rename; refusing to overwrite: {target}",
                    code="LOCAL_REPLAY_EVIDENCE_DIR_EXISTS",
                    details={"replay_dir": str(target)},
                ) from exc
            time.sleep(delay)
    if last_error is not None:
        raise last_error
    raise OSError(f"cannot rename {source} -> {target}")


def _tail(text: Any, limit: int) -> str:
    if text is None:
        return ""
    if isinstance(text, (bytes, bytearray)):
        text = bytes(text).decode("utf-8", errors="replace")
    text = str(text)
    if len(text) <= limit:
        return text
    return "..." + text[-limit:]


def derive_child_run_id(backend_run_id: str) -> str:
    """Derive the deterministic child run id ``<backend_run_id>__device``."""

    backend_run_id = str(backend_run_id)
    if not RUN_ID_RE.fullmatch(backend_run_id):
        raise LocalReplayAdapterError(
            f"backend run_id {backend_run_id!r} is not a valid run id for a device child run",
            code="LOCAL_REPLAY_INVALID_BACKEND_RUN_ID",
            details={"backend_run_id": backend_run_id},
        )
    candidate = backend_run_id + CHILD_RUN_SUFFIX
    if len(candidate) > 128:
        digest = _sha256_text(backend_run_id)[:8]
        prefix = backend_run_id[: 128 - len(CHILD_RUN_SUFFIX) - 2 - len(digest)]
        candidate = f"{prefix}__{digest}{CHILD_RUN_SUFFIX}"
    if not RUN_ID_RE.fullmatch(candidate) or candidate == backend_run_id:
        raise LocalReplayAdapterError(
            f"cannot derive a valid child run id from {backend_run_id!r}",
            code="LOCAL_REPLAY_INVALID_CHILD_RUN_ID",
            details={"backend_run_id": backend_run_id, "candidate": candidate},
        )
    return candidate


class LocalReplayAdapter:
    """ReplayAdapter that runs (or fakes) 乙's device_replay.py in a subprocess."""

    name = LOCAL_ADAPTER_NAME
    kind = LOCAL_ADAPTER_KIND
    is_mock = False
    version = LOCAL_ADAPTER_VERSION
    # Device-backed results must carry evidence.device_profile (live or baseline)
    # so the LT-WO-07B stable-fields hash can be verified; run_service records this
    # in manifest.replay.require_device_profile and the validator enforces it.
    requires_device_profile_evidence = True

    def __init__(
        self,
        *,
        repo_root: Optional[str | Path] = None,
        device_replay_path: Optional[str | Path] = None,
        device_python: Optional[str | Path] = None,
        device_runner: Optional[Any] = None,
        allow_real_device: bool = False,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        version: str = "8.1",
        env: Optional[Mapping[str, Any]] = None,
        runs_root: Optional[str | Path] = None,
    ) -> None:
        self.repo_root = Path(repo_root).resolve() if repo_root is not None else ROOT
        self.device_replay_path = Path(device_replay_path).resolve() if device_replay_path is not None else (self.repo_root / "platform" / "device" / "device_replay.py")
        self.device_python = str(device_python) if device_python is not None else sys.executable
        self.device_runner = device_runner
        # LT-WO-11B safety: real device execution is opt-in and only for LT-WO-11C.
        self.allow_real_device = bool(allow_real_device)
        self.timeout_seconds = float(timeout_seconds)
        if self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be > 0")
        self.version = str(version)
        self.env = {str(key): str(value) for key, value in (env or {}).items()}
        self.runs_root_override = Path(runs_root).resolve() if runs_root is not None else None
        self._lock = threading.Lock()
        # Telemetry for tests / audit (no device contact by itself).
        self.invocations: list[DeviceReplayInvocation] = []
        self.calls: list[str] = []
        self.active = 0
        self.max_active = 0

    # ------------------------------------------------------------------ #
    # ReplayAdapter protocol
    # ------------------------------------------------------------------ #

    def replay(self, request: ReplayRequest) -> ReplayAdapterResult:
        with self._lock:
            self.calls.append(str(request.run_id))
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            return self._replay(request)
        finally:
            with self._lock:
                self.active -= 1

    # ------------------------------------------------------------------ #
    # Input derivation
    # ------------------------------------------------------------------ #

    def _runner_kind(self) -> str:
        if self.device_runner is None:
            return "real"
        if callable(self.device_runner):
            return "fake-callable"
        if isinstance(self.device_runner, (str, os.PathLike)):
            return "fake-script"
        raise LocalReplayAdapterError(
            "device_runner must be None, a callable, or a script path",
            code="LOCAL_REPLAY_DEVICE_RUNNER_INVALID",
            details={"device_runner_type": type(self.device_runner).__name__},
        )

    def _derive_inputs(self, request: ReplayRequest, run_dir: Path) -> dict[str, Any]:
        manifest = request.manifest if isinstance(request.manifest, Mapping) else {}
        package_id = request.package_id or manifest.get("package_id")
        if not isinstance(package_id, str) or not package_id:
            raise LocalReplayAdapterError(
                "backend run has no package_id; LocalReplayAdapter needs an uploaded-package run (server-sample runs have no package cache)",
                code="LOCAL_REPLAY_PACKAGE_REQUIRED",
                details={"run_id": request.run_id},
            )
        extracted = request.extracted_package_dir
        if extracted is None:
            package_info = manifest.get("package") if isinstance(manifest.get("package"), Mapping) else {}
            if isinstance(package_info.get("extracted_dir"), str):
                extracted = Path(package_info["extracted_dir"])
        if extracted is None:
            raise LocalReplayAdapterError(
                "backend run has no extracted package directory; cannot derive package cache dir",
                code="LOCAL_REPLAY_PACKAGE_REQUIRED",
                details={"run_id": request.run_id, "package_id": package_id},
            )
        extracted_path = Path(extracted).resolve()
        if not extracted_path.is_dir():
            raise LocalReplayAdapterError(
                f"uploaded package extracted dir does not exist: {extracted_path}",
                code="LOCAL_REPLAY_PACKAGE_REQUIRED",
                details={"run_id": request.run_id, "package_id": package_id, "extracted_dir": str(extracted_path)},
            )
        package_cache_dir = extracted_path.parent
        if package_cache_dir.name != package_id:
            raise LocalReplayAdapterError(
                f"extracted dir {extracted_path} is not under a package cache dir named {package_id!r}",
                code="LOCAL_REPLAY_PACKAGE_INVALID",
                details={"package_id": package_id, "extracted_dir": str(extracted_path), "package_cache_dir": str(package_cache_dir)},
            )
        steps_log = extracted_path / "steps.log"
        if not steps_log.is_file():
            raise LocalReplayAdapterError(
                f"uploaded package cache is missing steps.log: {steps_log}",
                code="LOCAL_REPLAY_PACKAGE_INVALID",
                details={"package_id": package_id, "steps_log": str(steps_log)},
            )

        candidate_keep_raw = request.candidate_keep_path
        if candidate_keep_raw is None:
            candidate_keep_raw = run_dir / "candidate_keep.json"
        candidate_keep = Path(candidate_keep_raw).resolve()
        try:
            candidate_keep.relative_to(run_dir.resolve())
        except ValueError as exc:
            raise LocalReplayAdapterError(
                f"candidate_keep path is outside the backend run dir: {candidate_keep}",
                code="LOCAL_REPLAY_CANDIDATE_KEEP_INVALID",
                details={"candidate_keep": str(candidate_keep), "run_dir": str(run_dir)},
            ) from exc
        if not candidate_keep.is_file():
            raise LocalReplayAdapterError(
                f"backend run has no candidate_keep.json for device replay: {candidate_keep}",
                code="LOCAL_REPLAY_CANDIDATE_KEEP_MISSING",
                details={"candidate_keep": str(candidate_keep)},
            )
        try:
            keep_doc = json.loads(candidate_keep.read_text(encoding="utf-8"))
        except Exception as exc:
            raise LocalReplayAdapterError(
                f"candidate_keep.json is not valid JSON: {exc}",
                code="LOCAL_REPLAY_CANDIDATE_KEEP_INVALID",
                details={"candidate_keep": str(candidate_keep)},
            ) from exc
        keep_ids = keep_doc.get("keep") if isinstance(keep_doc, Mapping) else None
        if not isinstance(keep_ids, list) or not keep_ids or not all(isinstance(item, str) and item for item in keep_ids):
            raise LocalReplayAdapterError(
                "candidate_keep.json 'keep' must be a non-empty list of event ids",
                code="LOCAL_REPLAY_CANDIDATE_KEEP_INVALID",
                details={"candidate_keep": str(candidate_keep)},
            )

        baseline_raw = request.device_profile_path if request.device_profile_path is not None else (extracted_path / "device_profile.json")
        baseline_profile = Path(baseline_raw).resolve()
        if not baseline_profile.is_file():
            raise LocalReplayAdapterError(
                f"frozen baseline device profile is missing: {baseline_profile}",
                code="LOCAL_REPLAY_BASELINE_PROFILE_MISSING",
                details={"baseline_profile": str(baseline_profile)},
            )
        frozen_hash = request.device_profile_hash if request.device_profile_hash is not None else manifest.get("device_profile_hash")
        if not isinstance(frozen_hash, str) or not replay_validation.SHA256_RE.fullmatch(frozen_hash):
            raise LocalReplayAdapterError(
                "backend run has no valid frozen device_profile_hash; device replay needs a frozen profile",
                code="LOCAL_REPLAY_PROFILE_HASH_MISSING",
                details={"device_profile_hash": frozen_hash},
            )
        manifest_frozen = manifest.get("device_profile_hash")
        if manifest_frozen is not None and manifest_frozen != frozen_hash:
            raise LocalReplayAdapterError(
                "request device_profile_hash differs from the run manifest's frozen device_profile_hash",
                code="LOCAL_REPLAY_PROFILE_HASH_MISMATCH",
                details={"request": frozen_hash, "manifest": manifest_frozen},
            )
        try:
            baseline_obj = json.loads(baseline_profile.read_text(encoding="utf-8"))
            baseline_stable = replay_validation.stable_profile_hash(baseline_obj)
            profile_matches, baseline_stable = replay_validation.profile_matches_frozen_hash(baseline_obj, frozen_hash)
        except Exception as exc:
            raise LocalReplayAdapterError(
                f"baseline device profile cannot be parsed as device-profile-1: {exc}",
                code="LOCAL_REPLAY_BASELINE_PROFILE_INVALID",
                details={"baseline_profile": str(baseline_profile)},
            ) from exc
        if not profile_matches:
            raise LocalReplayAdapterError(
                "baseline device profile stable-fields hash does not match the run's frozen device_profile_hash (LT-WO-07B rule ignores captured_at/notes/profile_hash; a legacy full profile_hash alias is accepted only when the profile stores and recomputes that exact digest)",
                code="LOCAL_REPLAY_PROFILE_HASH_MISMATCH",
                details={
                    "expected_frozen": frozen_hash,
                    "baseline_stable_fields_hash": baseline_stable,
                    "baseline_profile": str(baseline_profile),
                    "ignored_fields": list(replay_validation.PROFILE_IGNORED_FIELDS),
                },
            )

        oracle_contract_path = extracted_path / "oracle" / "input_contract_clean_reset.json"
        reference_reset_path = extracted_path / "oracle" / "reference_reset_after.xml"
        if oracle_contract_path.is_file() or reference_reset_path.is_file():
            if not (oracle_contract_path.is_file() and reference_reset_path.is_file()):
                raise LocalReplayAdapterError(
                    "uploaded package oracle/ must contain both input_contract_clean_reset.json and reference_reset_after.xml; refusing a partial Oracle contract",
                    code="LOCAL_REPLAY_ORACLE_PACKAGE_INCOMPLETE",
                    details={
                        "package_id": package_id,
                        "oracle_contract_present": oracle_contract_path.is_file(),
                        "reference_reset_present": reference_reset_path.is_file(),
                    },
                )
            oracle_contract_path = oracle_contract_path.resolve()
            reference_reset_path = reference_reset_path.resolve()
        else:
            # Preserve legacy behavior: packages without oracle/ use the active target's frozen rename contract.
            oracle_contract_path = None
            reference_reset_path = None

        return {
            "manifest": manifest,
            "package_id": package_id,
            "package_cache_dir": package_cache_dir,
            "extracted_package_dir": extracted_path,
            "candidate_keep": candidate_keep,
            "baseline_profile": baseline_profile,
            "frozen_device_profile_hash": frozen_hash,
            "oracle_contract": oracle_contract_path,
            "reference_reset_after_xml": reference_reset_path,
        }

    # ------------------------------------------------------------------ #
    # Command / execution
    # ------------------------------------------------------------------ #

    def _resolve_runs_root(self, run_dir: Path) -> Path:
        if self.runs_root_override is not None:
            runs_root = self.runs_root_override
        elif run_dir.parent.name == "runs":
            # Normal backend layout: <repo-or-temp>/runs/<backend_run_id>.
            runs_root = run_dir.parent
        elif run_dir.parent == (self.repo_root / "runs"):
            runs_root = run_dir.parent
        else:
            # Hermetic/test layouts may use any runs root directory; the child run
            # is a sibling of the backend run.  (Real device_replay.py additionally
            # requires <repo>/runs/<id>; LT-WO-11C uses the normal layout.)
            runs_root = run_dir.parent
        try:
            run_dir.relative_to(runs_root)
        except ValueError as exc:
            raise LocalReplayAdapterError(
                f"backend run dir {run_dir} is not under runs root {runs_root}",
                code="LOCAL_REPLAY_BACKEND_RUN_DIR_UNSAFE",
                details={"run_dir": str(run_dir), "runs_root": str(runs_root)},
            ) from exc
        return runs_root

    def _build_invocation(
        self,
        request: ReplayRequest,
        run_dir: Path,
        derived: Mapping[str, Any],
        runner_kind: str,
    ) -> DeviceReplayInvocation:
        runs_root = self._resolve_runs_root(run_dir)
        backend_run_id = str(request.run_id)
        child_run_id = derive_child_run_id(backend_run_id)
        child_run_dir = (runs_root / child_run_id).resolve()
        try:
            child_run_dir.relative_to(runs_root.resolve())
        except ValueError as exc:  # pragma: no cover - derive_child_run_id guarantees a safe name
            raise LocalReplayAdapterError(
                f"child run dir {child_run_dir} escapes runs root {runs_root}",
                code="LOCAL_REPLAY_CHILD_RUN_UNSAFE",
                details={"child_run_id": child_run_id, "runs_root": str(runs_root)},
            ) from exc
        if child_run_dir == run_dir.resolve():
            raise LocalReplayAdapterError(
                "child run dir must differ from the backend run dir",
                code="LOCAL_REPLAY_CHILD_RUN_UNSAFE",
                details={"run_id": backend_run_id},
            )
        if child_run_dir.exists():
            raise LocalReplayAdapterError(
                f"child run dir already exists; refusing to overwrite: {child_run_dir}",
                code="LOCAL_REPLAY_CHILD_RUN_EXISTS",
                details={"child_run_id": child_run_id, "child_run_dir": str(child_run_dir)},
            )

        script_path: Path
        if runner_kind == "fake-script":
            script_path = Path(str(self.device_runner)).resolve()
            if not script_path.is_file():
                raise LocalReplayAdapterError(
                    f"fake device_runner script does not exist: {script_path}",
                    code="LOCAL_REPLAY_DEVICE_RUNNER_SCRIPT_MISSING",
                    details={"script": str(script_path)},
                )
        elif runner_kind == "real":
            if not self.allow_real_device:
                raise LocalReplayAdapterError(
                    "real device execution is disabled by default in LT-WO-11B; inject a fake device_runner for offline validation or pass allow_real_device=True only in LT-WO-11C after authorization (no child run was created and no device operation was started)",
                    code="LOCAL_REPLAY_REAL_DEVICE_NOT_ENABLED",
                    details={"device_replay_path": str(self.device_replay_path), "child_run_id": child_run_id},
                )
            script_path = self.device_replay_path
            if not script_path.is_file():
                raise LocalReplayAdapterError(
                    f"device_replay.py script not found: {script_path}",
                    code="LOCAL_REPLAY_DEVICE_SCRIPT_MISSING",
                    details={"device_replay_path": str(script_path)},
                )
        else:
            # fake-callable: the real command is still recorded for audit only.
            script_path = self.device_replay_path

        arguments = [
            "--version",
            str(self.version),
            "--execute",
            "--run-id",
            child_run_id,
            "--package-cache-dir",
            str(Path(derived["package_cache_dir"]).resolve()),
            "--candidate-keep",
            str(Path(derived["candidate_keep"]).resolve()),
            "--baseline-profile",
            str(Path(derived["baseline_profile"]).resolve()),
            "--run-dir",
            str(child_run_dir),
        ]
        if derived.get("oracle_contract") is not None:
            arguments.extend([
                "--oracle-contract",
                str(Path(derived["oracle_contract"]).resolve()),
                "--reference-reset-xml",
                str(Path(derived["reference_reset_after_xml"]).resolve()),
            ])
        command = tuple([self.device_python, "-X", "utf8", "-B", str(script_path), *arguments])
        env = os.environ.copy()
        env.update(self.env)
        return DeviceReplayInvocation(
            command=command,
            backend_run_id=backend_run_id,
            child_run_id=child_run_id,
            backend_run_dir=run_dir,
            child_run_dir=child_run_dir,
            package_cache_dir=Path(derived["package_cache_dir"]).resolve(),
            candidate_keep=Path(derived["candidate_keep"]).resolve(),
            baseline_profile=Path(derived["baseline_profile"]).resolve(),
            device_replay_path=script_path,
            python_executable=self.device_python,
            version=str(self.version),
            timeout_seconds=self.timeout_seconds,
            cwd=self.repo_root,
            runner_kind=runner_kind,
            env=env,
        )

    def _emit_progress(self, callback: Optional[Callable[[Mapping[str, Any]], None]], payload: Mapping[str, Any]) -> None:
        if not callable(callback):
            return
        try:
            callback(dict(payload))
        except Exception:
            # Progress is best-effort observability; it must never turn a
            # successful or failed device run into an unhandled worker error.
            pass

    def _execute(self, invocation: DeviceReplayInvocation) -> DeviceRunOutcome:
        runner_kind = invocation.runner_kind
        if runner_kind == "fake-callable":
            runner = self.device_runner
            assert callable(runner)
            try:
                raw = runner(invocation)
            except subprocess.TimeoutExpired as exc:
                raise LocalReplayAdapterError(
                    f"fake device runner timed out after {invocation.timeout_seconds}s (child_run_id={invocation.child_run_id})",
                    code="LOCAL_REPLAY_TIMEOUT",
                    details={
                        "child_run_id": invocation.child_run_id,
                        "child_run_dir": str(invocation.child_run_dir),
                        "timeout_seconds": invocation.timeout_seconds,
                        "runner": runner_kind,
                        "stdout": _tail(getattr(exc, "stdout", ""), _STDOUT_TAIL),
                        "stderr": _tail(getattr(exc, "stderr", ""), _STDERR_TAIL),
                    },
                    device_started=False,
                ) from exc
            except LocalReplayAdapterError:
                raise
            except Exception as exc:
                raise LocalReplayAdapterError(
                    f"fake device runner raised {type(exc).__name__}: {exc}",
                    code="LOCAL_REPLAY_DEVICE_RUNNER_FAILED",
                    details={
                        "child_run_id": invocation.child_run_id,
                        "child_run_dir": str(invocation.child_run_dir),
                        "runner": runner_kind,
                        "error_type": type(exc).__name__,
                    },
                    device_started=bool(getattr(exc, "device_started", False)),
                ) from exc
            return self._normalize_outcome(raw, invocation)

        # fake-script and real both execute a Python script in a subprocess.
        env = dict(invocation.env)
        try:
            completed = subprocess.run(
                list(invocation.command),
                cwd=str(invocation.cwd),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=invocation.timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise LocalReplayAdapterError(
                f"device runner subprocess timed out after {invocation.timeout_seconds}s (child_run_id={invocation.child_run_id})",
                code="LOCAL_REPLAY_TIMEOUT",
                details={
                    "child_run_id": invocation.child_run_id,
                    "child_run_dir": str(invocation.child_run_dir),
                    "timeout_seconds": invocation.timeout_seconds,
                    "runner": runner_kind,
                    "command": list(invocation.command),
                    "stdout": _tail(getattr(exc, "stdout", ""), _STDOUT_TAIL),
                    "stderr": _tail(getattr(exc, "stderr", ""), _STDERR_TAIL),
                },
                device_started=(runner_kind == "real"),
            ) from exc
        except OSError as exc:
            raise LocalReplayAdapterError(
                f"cannot launch device runner subprocess: {exc}",
                code="LOCAL_REPLAY_DEVICE_RUNNER_FAILED",
                details={
                    "child_run_id": invocation.child_run_id,
                    "child_run_dir": str(invocation.child_run_dir),
                    "runner": runner_kind,
                    "command": list(invocation.command),
                    "error_type": type(exc).__name__,
                },
                device_started=False,
            ) from exc
        return DeviceRunOutcome(
            returncode=int(completed.returncode),
            stdout=completed.stdout or "",
            stderr=completed.stderr or "",
            timed_out=False,
            device_started=(runner_kind == "real"),
            runner=runner_kind,
        )

    def _normalize_outcome(self, raw: Any, invocation: DeviceReplayInvocation) -> DeviceRunOutcome:
        runner_kind = invocation.runner_kind
        if raw is None:
            outcome = DeviceRunOutcome(returncode=0)
        elif isinstance(raw, DeviceRunOutcome):
            outcome = raw
        elif isinstance(raw, int):
            outcome = DeviceRunOutcome(returncode=int(raw))
        elif isinstance(raw, Mapping):
            if "returncode" not in raw:
                raise LocalReplayAdapterError(
                    "device_runner mapping must contain 'returncode'",
                    code="LOCAL_REPLAY_DEVICE_RUNNER_INVALID",
                    details={"keys": sorted(str(key) for key in raw.keys()), "runner": runner_kind},
                )
            outcome = DeviceRunOutcome(
                returncode=int(raw.get("returncode") or 0),
                stdout=str(raw.get("stdout") or ""),
                stderr=str(raw.get("stderr") or ""),
                timed_out=bool(raw.get("timed_out", False)),
                device_started=raw.get("device_started") if "device_started" in raw else None,
                runner=raw.get("runner"),
            )
        elif hasattr(raw, "returncode"):
            outcome = DeviceRunOutcome(
                returncode=int(getattr(raw, "returncode") or 0),
                stdout=str(getattr(raw, "stdout", "") or ""),
                stderr=str(getattr(raw, "stderr", "") or ""),
                timed_out=bool(getattr(raw, "timed_out", False)),
                device_started=getattr(raw, "device_started", None),
                runner=getattr(raw, "runner", None),
            )
        else:
            raise LocalReplayAdapterError(
                f"device_runner returned unsupported object of type {type(raw).__name__}",
                code="LOCAL_REPLAY_DEVICE_RUNNER_INVALID",
                details={"runner": runner_kind},
            )
        if outcome.device_started is None:
            device_started = runner_kind == "real"
        else:
            device_started = bool(outcome.device_started)
        return DeviceRunOutcome(
            returncode=int(outcome.returncode),
            stdout=_tail(outcome.stdout, 8000),
            stderr=_tail(outcome.stderr, 8000),
            timed_out=bool(outcome.timed_out),
            device_started=device_started,
            runner=str(outcome.runner or runner_kind),
        )

    # ------------------------------------------------------------------ #
    # Evidence ingestion / replay-result rewrite
    # ------------------------------------------------------------------ #

    def _copy_child_evidence(self, child_run_dir: Path, backend_run_dir: Path) -> dict[str, str]:
        """Copy every regular child file into backend ``replay/`` atomically.

        Returns ``child_relative -> backend_relative`` (including the ``replay/``
        prefix).  The child root ``replay-result-1.json`` is deliberately NOT
        copied: only the worker may write the validated backend result at the
        backend run root.

        The copy is staged in a hidden sibling directory and only renamed to
        ``replay/`` after every file was copied successfully.  Any error
        (symlink, rename collision, I/O failure) removes the staging directory,
        so an adapter error never leaves a partial backend ``replay/`` tree.
        """

        replay_dir = backend_run_dir / REPLAY_EVIDENCE_DIRNAME
        replay_resolved = replay_dir.resolve()
        if replay_dir.exists():
            raise LocalReplayAdapterError(
                f"backend evidence dir already exists; refusing to overwrite: {replay_dir}",
                code="LOCAL_REPLAY_EVIDENCE_DIR_EXISTS",
                details={"replay_dir": str(replay_dir)},
            )
        # Stage OUTSIDE the backend run dir so concurrent artifact readers never
        # see partial files; the completed tree is renamed to replay/ atomically.
        staging_dir = backend_run_dir.parent / f".replay_staging_{backend_run_dir.name}_{secrets.token_hex(6)}.tmp"
        staging_resolved = staging_dir.resolve()
        copy_index: dict[str, str] = {}
        seen_targets: set[str] = set()
        try:
            staging_dir.mkdir(parents=False, exist_ok=False)
        except OSError as exc:
            raise LocalReplayAdapterError(
                f"cannot create backend evidence staging dir {staging_dir}: {exc}",
                code="LOCAL_REPLAY_EVIDENCE_COPY_FAILED",
                details={"replay_dir": str(replay_dir), "staging_dir": str(staging_dir)},
            ) from exc
        try:
            for path in sorted(child_run_dir.rglob("*")):
                relative = path.relative_to(child_run_dir).as_posix()
                # Symlink check MUST precede the root-result skip: a symlinked
                # replay-result-1.json is never acceptable (checked again before
                # reading the child result).
                if path.is_symlink():
                    raise LocalReplayAdapterError(
                        f"child evidence contains a symlink; refusing to copy: {relative}",
                        code="LOCAL_REPLAY_EVIDENCE_UNSAFE",
                        details={"child_run_dir": str(child_run_dir), "path": relative},
                    )
                if relative == REPLAY_RESULT_FILENAME:
                    # Never copy the unvalidated child result; the worker writes
                    # the rewritten, validated result at the backend run root.
                    continue
                mapped_rel = _renamed_evidence_rel(relative)
                target = (staging_dir / Path(*mapped_rel.split("/"))).resolve()
                try:
                    target.relative_to(staging_resolved)
                except ValueError as exc:
                    raise LocalReplayAdapterError(
                        f"copied evidence path escapes backend replay dir: {relative}",
                        code="LOCAL_REPLAY_EVIDENCE_UNSAFE",
                        details={"path": relative, "mapped": mapped_rel},
                    ) from exc
                if path.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                if not path.is_file():
                    continue
                if mapped_rel in seen_targets:
                    raise LocalReplayAdapterError(
                        f"child evidence path collision at {mapped_rel}",
                        code="LOCAL_REPLAY_EVIDENCE_UNSAFE",
                        details={"path": relative, "mapped": mapped_rel},
                    )
                seen_targets.add(mapped_rel)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, target)
                copy_index[relative] = f"{REPLAY_EVIDENCE_DIRNAME}/{mapped_rel}"
            if replay_dir.exists():
                raise LocalReplayAdapterError(
                    f"backend evidence dir appeared during copy; refusing to overwrite: {replay_dir}",
                    code="LOCAL_REPLAY_EVIDENCE_DIR_EXISTS",
                    details={"replay_dir": str(replay_dir)},
                )
            _replace_directory_with_retry(staging_dir, replay_dir)
        except LocalReplayAdapterError:
            shutil.rmtree(staging_dir, ignore_errors=True)
            raise
        except OSError as exc:
            shutil.rmtree(staging_dir, ignore_errors=True)
            raise LocalReplayAdapterError(
                f"failed to copy child evidence into {replay_dir}: {exc}",
                code="LOCAL_REPLAY_EVIDENCE_COPY_FAILED",
                details={"child_run_dir": str(child_run_dir), "replay_dir": str(replay_dir)},
            ) from exc
        except Exception:
            shutil.rmtree(staging_dir, ignore_errors=True)
            raise
        return copy_index

    def _refers_to_child_run(
        self,
        value: Any,
        *,
        child_run_dir: Path,
        child_run_id: str,
        runs_root: Path,
    ) -> bool:
        if not isinstance(value, str) or not value.strip():
            return False
        text = value.strip()
        try:
            child_resolved = child_run_dir.resolve()
        except OSError:
            return False
        candidates: list[Path] = []
        try:
            path_value = Path(text)
            if path_value.is_absolute():
                candidates.append(path_value)
            else:
                candidates.extend(
                    [
                        self.repo_root / path_value,
                        runs_root / path_value,
                        runs_root.parent / path_value,
                        child_run_dir.parent / path_value,
                        child_run_dir / path_value,
                    ]
                )
            if text in (child_run_id, child_run_dir.name):
                candidates.append(child_resolved)
        except (OSError, ValueError):
            return False
        for candidate in candidates:
            try:
                if candidate.resolve() == child_resolved:
                    return True
            except (OSError, ValueError):
                continue
        return False

    @staticmethod
    def _backend_run_reference(run_dir: Path) -> str:
        if run_dir.parent.name == "runs":
            return f"runs/{run_dir.name}"
        return str(run_dir.resolve())

    def _rewrite_evidence_path(self, value: Any) -> Any:
        """Prefix a safe relative child path with ``replay/``; leave unsafe paths for the validator."""

        if value is None:
            return None
        safe = _safe_relative(value)
        if safe is None:
            return value  # unsafe / absolute / traversal: leave as-is so validation fails closed
        return f"{REPLAY_EVIDENCE_DIRNAME}/{_renamed_evidence_rel(safe)}"

    def _rewrite_evidence_path_entries(self, value: Any) -> None:
        if isinstance(value, dict):
            for key, item in list(value.items()):
                if key == "evidence_path" and isinstance(item, str):
                    value[key] = self._rewrite_evidence_path(item)
                else:
                    self._rewrite_evidence_path_entries(item)
        elif isinstance(value, list):
            for item in value:
                self._rewrite_evidence_path_entries(item)

    def _rewrite_file_item(
        self,
        item: dict[str, Any],
        *,
        backend_run_dir: Path,
        copy_index: Mapping[str, str],
    ) -> None:
        original = item.get("path")
        safe = _safe_relative(original)
        if safe is None:
            return  # leave unsafe path/hash for the validator to reject
        mapped = f"{REPLAY_EVIDENCE_DIRNAME}/{_renamed_evidence_rel(safe)}"
        mapped_target = copy_index.get(safe)
        declared_sha = item.get("sha256")
        declared_bytes = item.get("bytes")
        copied_path = (backend_run_dir / mapped_target) if mapped_target is not None else None
        item["path"] = mapped
        if copied_path is None or not copied_path.is_file():
            # Missing source evidence: keep declared hash/bytes; validator reports missing.
            return
        actual_sha = _sha256_file(copied_path)
        actual_bytes = copied_path.stat().st_size
        declared_ok = (
            isinstance(declared_sha, str)
            and bool(replay_validation.SHA256_RE.fullmatch(declared_sha))
            and declared_sha == actual_sha
            and (declared_bytes is None or (isinstance(declared_bytes, int) and declared_bytes == actual_bytes))
        )
        if declared_ok:
            # Recompute from actual copied bytes (required for replay/ path rewrite).
            item["sha256"] = actual_sha
            item["bytes"] = actual_bytes
        # If the child declared a mismatching hash/bytes, keep the declared values
        # untouched so validation rejects the result; never launder a mismatch.

    def _rewrite_child_result(
        self,
        child_result: Mapping[str, Any],
        *,
        child_run_id: str,
        child_run_dir: Path,
        backend_run_id: str,
        backend_run_dir: Path,
        runs_root: Path,
        copy_index: Mapping[str, str],
    ) -> dict[str, Any]:
        rewritten = json.loads(json.dumps(child_result))  # deep copy; JSON-only contract object

        # run_id is rewritten ONLY when the child result identifies the child run.
        # A mismatching run_id is left untouched so the validator reports
        # REPLAY_RUN_ID_MISMATCH -> INVALID_RESULT instead of silently fixing it.
        if rewritten.get("run_id") == child_run_id:
            rewritten["run_id"] = backend_run_id

        evidence = rewritten.get("evidence")
        if isinstance(evidence, dict):
            if self._refers_to_child_run(
                evidence.get("run_dir"),
                child_run_dir=child_run_dir,
                child_run_id=child_run_id,
                runs_root=runs_root,
            ):
                evidence["run_dir"] = self._backend_run_reference(backend_run_dir)
            # Otherwise leave the mismatching run_dir for validation to reject.
            for field_name in EVIDENCE_PATH_FIELDS:
                if field_name in evidence and evidence[field_name] is not None:
                    evidence[field_name] = self._rewrite_evidence_path(evidence[field_name])
            files = evidence.get("files")
            if isinstance(files, list):
                for item in files:
                    if isinstance(item, dict):
                        self._rewrite_file_item(item, backend_run_dir=backend_run_dir, copy_index=copy_index)
        # Violation/outcome evidence paths also live under replay/ after copying.
        for field_name in ("violation_details", "extra_violations", "unresolved_events", "skipped_events"):
            if field_name in rewritten:
                self._rewrite_evidence_path_entries(rewritten[field_name])
        return rewritten

    # ------------------------------------------------------------------ #
    # Main flow
    # ------------------------------------------------------------------ #

    def _invalid_child_result_marker(self, *, backend_run_id: str, message: str) -> dict[str, Any]:
        """Schema-invalid marker so the worker records INVALID_RESULT (not fake success)."""

        return {
            "schema_version": "replay-result-1",
            "run_id": backend_run_id,
            "_local_adapter_error": message,
        }

    def _replay(self, request: ReplayRequest) -> ReplayAdapterResult:
        run_dir = Path(request.run_dir).resolve()
        backend_run_id = str(request.run_id)
        if not run_dir.is_dir():
            raise LocalReplayAdapterError(
                f"backend run dir does not exist: {run_dir}",
                code="LOCAL_REPLAY_BACKEND_RUN_DIR_MISSING",
                details={"run_dir": str(run_dir)},
            )
        runner_kind = self._runner_kind()
        derived = self._derive_inputs(request, run_dir)
        invocation = self._build_invocation(request, run_dir, derived, runner_kind)
        with self._lock:
            self.invocations.append(invocation)
        progress_callback = request.progress_callback
        self._emit_progress(
            progress_callback,
            {
                "stage": "device-subprocess-starting",
                "child_run_id": invocation.child_run_id,
                "runner": runner_kind,
                "version": invocation.version,
                "package_id": derived["package_id"],
            },
        )

        outcome = self._execute(invocation)
        device_started = bool(outcome.device_started if outcome.device_started is not None else (runner_kind == "real"))
        if outcome.timed_out:
            raise LocalReplayAdapterError(
                f"device runner reported timeout (child_run_id={invocation.child_run_id})",
                code="LOCAL_REPLAY_TIMEOUT",
                details={
                    "child_run_id": invocation.child_run_id,
                    "child_run_dir": str(invocation.child_run_dir),
                    "timeout_seconds": invocation.timeout_seconds,
                    "runner": runner_kind,
                    "stdout": _tail(outcome.stdout, _STDOUT_TAIL),
                    "stderr": _tail(outcome.stderr, _STDERR_TAIL),
                },
                device_started=device_started,
            )
        if int(outcome.returncode) != 0:
            raise LocalReplayAdapterError(
                f"device runner exited with code {outcome.returncode} (child_run_id={invocation.child_run_id}); no replay result was ingested",
                code="LOCAL_REPLAY_PROCESS_FAILED",
                details={
                    "child_run_id": invocation.child_run_id,
                    "child_run_dir": str(invocation.child_run_dir),
                    "returncode": int(outcome.returncode),
                    "runner": runner_kind,
                    "stdout": _tail(outcome.stdout, _STDOUT_TAIL),
                    "stderr": _tail(outcome.stderr, _STDERR_TAIL),
                },
                device_started=device_started,
            )

        child_run_dir = invocation.child_run_dir
        runs_root = self._resolve_runs_root(run_dir)
        if child_run_dir.is_symlink():
            raise LocalReplayAdapterError(
                f"child run dir is a symlink; refusing to trust evidence: {child_run_dir}",
                code="LOCAL_REPLAY_EVIDENCE_UNSAFE",
                details={"child_run_id": invocation.child_run_id, "child_run_dir": str(child_run_dir)},
                device_started=device_started,
            )
        if not child_run_dir.is_dir():
            raise LocalReplayAdapterError(
                f"device runner succeeded but child run dir is missing: {child_run_dir}",
                code="LOCAL_REPLAY_CHILD_RUN_MISSING",
                details={"child_run_id": invocation.child_run_id, "child_run_dir": str(child_run_dir)},
                device_started=device_started,
            )
        try:
            child_run_dir.resolve().relative_to(runs_root.resolve())
        except (OSError, ValueError) as exc:
            raise LocalReplayAdapterError(
                f"child run dir resolves outside runs root; refusing evidence: {child_run_dir}",
                code="LOCAL_REPLAY_EVIDENCE_UNSAFE",
                details={"child_run_id": invocation.child_run_id, "child_run_dir": str(child_run_dir), "runs_root": str(runs_root)},
                device_started=device_started,
            ) from exc
        child_result_path = child_run_dir / REPLAY_RESULT_FILENAME
        if child_result_path.is_symlink():
            raise LocalReplayAdapterError(
                f"child {REPLAY_RESULT_FILENAME} is a symlink; refusing to read/ingest it",
                code="LOCAL_REPLAY_EVIDENCE_UNSAFE",
                details={"child_run_id": invocation.child_run_id, "result_path": str(child_result_path)},
                device_started=device_started,
            )
        if not child_result_path.is_file():
            raise LocalReplayAdapterError(
                f"device run produced no {REPLAY_RESULT_FILENAME} (child_run_id={invocation.child_run_id}); refusing to fabricate a result",
                code="LOCAL_REPLAY_RESULT_MISSING",
                details={
                    "child_run_id": invocation.child_run_id,
                    "child_run_dir": str(child_run_dir),
                    "result_path": str(child_result_path),
                    "runner": runner_kind,
                },
                device_started=device_started,
            )
        try:
            expected_child_result = child_run_dir.resolve() / REPLAY_RESULT_FILENAME
            actual_child_result = child_result_path.resolve()
        except OSError as exc:
            raise LocalReplayAdapterError(
                f"cannot resolve child {REPLAY_RESULT_FILENAME}: {exc}",
                code="LOCAL_REPLAY_EVIDENCE_UNSAFE",
                details={"child_run_id": invocation.child_run_id, "result_path": str(child_result_path)},
                device_started=device_started,
            ) from exc
        if actual_child_result != expected_child_result:
            raise LocalReplayAdapterError(
                f"child {REPLAY_RESULT_FILENAME} resolves outside the child run dir; refusing to ingest it",
                code="LOCAL_REPLAY_EVIDENCE_UNSAFE",
                details={"child_run_id": invocation.child_run_id, "resolved": str(actual_child_result), "expected": str(expected_child_result)},
                device_started=device_started,
            )

        copy_index = self._copy_child_evidence(child_run_dir, run_dir)

        # Parse the child result AFTER the child run exists; malformed JSON is an
        # invalid result (INVALID_RESULT), not an adapter crash and never success.
        parse_error: Optional[str] = None
        child_result: Any = None
        try:
            child_result = json.loads(child_result_path.read_text(encoding="utf-8"))
        except Exception as exc:
            parse_error = f"child {REPLAY_RESULT_FILENAME} is not valid JSON: {exc}"
        if parse_error is not None:
            metadata = self._success_metadata(invocation, outcome, device_started, runner_kind, execution_status=None, parse_error=parse_error)
            self._emit_progress(progress_callback, {"stage": "device-result-invalid", "child_run_id": invocation.child_run_id, "reason": "unreadable-child-result"})
            return ReplayAdapterResult(
                result=self._invalid_child_result_marker(backend_run_id=backend_run_id, message=parse_error),
                evidence_files={},
                metadata=metadata,
            )
        if not isinstance(child_result, Mapping):
            message = f"child {REPLAY_RESULT_FILENAME} must be a JSON object, got {type(child_result).__name__}"
            metadata = self._success_metadata(invocation, outcome, device_started, runner_kind, execution_status=None, parse_error=message)
            self._emit_progress(progress_callback, {"stage": "device-result-invalid", "child_run_id": invocation.child_run_id, "reason": "child-result-not-object"})
            return ReplayAdapterResult(
                result=self._invalid_child_result_marker(backend_run_id=backend_run_id, message=message),
                evidence_files={},
                metadata=metadata,
            )

        rewritten = self._rewrite_child_result(
            child_result,
            child_run_id=invocation.child_run_id,
            child_run_dir=child_run_dir,
            backend_run_id=backend_run_id,
            backend_run_dir=run_dir,
            runs_root=runs_root,
            copy_index=copy_index,
        )
        execution_status = rewritten.get("execution_status") if isinstance(rewritten, Mapping) else None
        metadata = self._success_metadata(invocation, outcome, device_started, runner_kind, execution_status=execution_status)
        self._emit_progress(
            progress_callback,
            {
                "stage": "device-result-ingested",
                "child_run_id": invocation.child_run_id,
                "runner": runner_kind,
                "execution_status": execution_status,
                "evidence_dir": REPLAY_EVIDENCE_DIRNAME,
            },
        )
        return ReplayAdapterResult(result=rewritten, evidence_files={}, metadata=metadata)

    def _success_metadata(
        self,
        invocation: DeviceReplayInvocation,
        outcome: DeviceRunOutcome,
        device_started: bool,
        runner_kind: str,
        *,
        execution_status: Any,
        parse_error: Optional[str] = None,
    ) -> dict[str, Any]:
        metadata: dict[str, Any] = {
            "device_started": bool(device_started),
            "real_model_called": False,
            "runner": runner_kind,
            "fixture": runner_kind != "real",
            "child_run_id": invocation.child_run_id,
            "child_run_dir": str(invocation.child_run_dir),
            "evidence_dir": REPLAY_EVIDENCE_DIRNAME,
            "adapter": LOCAL_ADAPTER_NAME,
            "adapter_version": LOCAL_ADAPTER_VERSION,
            "device_replay_path": str(invocation.device_replay_path),
            "version": invocation.version,
            "returncode": int(outcome.returncode),
            "progress": {
                "stage": "device-result-ingested",
                "child_run_id": invocation.child_run_id,
                "runner": runner_kind,
                "execution_status": execution_status,
            },
        }
        if parse_error is not None:
            metadata["parse_error"] = parse_error
            metadata["progress"] = {
                "stage": "device-result-invalid",
                "child_run_id": invocation.child_run_id,
                "runner": runner_kind,
                "execution_status": None,
            }
        return metadata
