"""Deterministic validation for replay-result-1 (LT-WO-11A).

Two layers:

1. **Contract schema** — ``contracts/replay-result-1.schema.json`` validated with
   the dependency-free ``contract_validation`` subset (Draft 2020-12).
2. **Business invariants** that JSON Schema cannot express:
   * ``run_id`` matches the run;
   * legacy single-boolean ``bug_reproduced`` is rejected (must never be used
     as the new verdict);
   * ``execution_status`` / ``oracle_status`` / ``target_reproduced`` matrix and
     violation/unresolved-rule consistency;
   * unless the caller explicitly enables ``allow_oracle_verdict`` (LT-WO-11B/12
     opt-in for a non-mock adapter with a real independent Oracle), adapters may
     only emit ``oracle_status=NOT_EVALUABLE`` and ``target_reproduced=null``;
     LT-WO-11A always calls with ``allow_oracle_verdict=False`` (independent
     Oracle not implemented yet) and never enables it for mock/stub adapters;
   * every evidence path resolves inside ``run_dir`` and exists; evidence
     ``files[]`` hashes and the candidate-trace hash match real bytes;
   * required hashes are well-formed and ``device_profile_hash`` matches the
     run's frozen device_profile_hash under the LT-WO-07B stable-fields rule
     (ignore ``captured_at``/``notes``/``profile_hash``; live files whose stored
     hash differs from the frozen baseline hash are accepted iff their 20 stable
     fields hash to the frozen value);
   * optional known hashes (source/normalized/request) match run inputs;
   * basic action/event count consistency when those optional P0 counters are
     supplied.

The validator is read-only.  It never executes uploaded files, never imports
``platform/device``, and never changes the frozen contract.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Mapping, Optional

try:  # script/import-path usage (platform/backend on sys.path)
    import contract_validation
except ImportError:  # pragma: no cover - package-style fallback
    from . import contract_validation

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_REPLAY_SCHEMA = ROOT / "contracts" / "replay-result-1.schema.json"
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
EXECUTION_STATUSES = ("COMPLETED", "INVALID_TRACE", "PRECONDITION_MISSING", "EXECUTION_UNRESOLVED", "INFRA_ERROR", "DEVICE_MISMATCH")
ORACLE_STATUSES = ("TARGET_VIOLATION", "NOT_REPRODUCED", "PRECONDITION_MISSING", "NOT_EVALUABLE")
ORACLE_VERDICT_STATUSES = ("TARGET_VIOLATION", "NOT_REPRODUCED", "PRECONDITION_MISSING")
REQUIRED_EVIDENCE_FILES = ("manifest", "events", "oracle_result", "replay_log")
OPTIONAL_EVIDENCE_FILES = ("request", "device_profile")
OPTIONAL_EVIDENCE_DIRS = ("xml_dir", "screenshots_dir")
# Backend-ingested device evidence lives under <run>/replay/; legacy 11A stub
# results use root-relative paths.  Keep in sync with local_replay_adapter.py.
REPLAY_EVIDENCE_DIRNAME = "replay"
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

_SCHEMA_CACHE: dict[str, tuple[dict[str, Any], str]] = {}


def _load_schema(schema_path: Optional[str | Path] = None) -> tuple[dict[str, Any], str]:
    path = Path(schema_path) if schema_path is not None else DEFAULT_REPLAY_SCHEMA
    key = str(path.resolve())
    if key not in _SCHEMA_CACHE:
        raw = path.read_bytes()
        _SCHEMA_CACHE[key] = (json.loads(raw.decode("utf-8")), hashlib.sha256(raw).hexdigest())
    return _SCHEMA_CACHE[key]


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while True:
            chunk = stream.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


# LT-WO-07B stable profile-hash rule (kept in sync with platform/device/profile_compare.py):
# capture-time volatility and the self-referential stored hash never participate in comparison.
PROFILE_VOLATILE_FIELDS = ("captured_at", "notes")
PROFILE_HASH_FIELD = "profile_hash"
PROFILE_IGNORED_FIELDS = PROFILE_VOLATILE_FIELDS + (PROFILE_HASH_FIELD,)


def stable_profile_view(profile: Mapping[str, Any]) -> dict[str, Any]:
    """Return the stable device-profile fields (LT-WO-07B: ignore captured_at/notes/profile_hash)."""

    if not isinstance(profile, Mapping):
        raise ValueError("device profile is not a JSON object")
    return {key: value for key, value in profile.items() if key not in PROFILE_IGNORED_FIELDS}


def stable_profile_hash(profile: Mapping[str, Any]) -> str:
    """Canonical SHA-256 over the 20 stable device-profile fields (LT-WO-07B).

    The live profile's own stored ``profile_hash`` includes ``captured_at`` and
    ``notes`` (e.g. b7edd35b…), while the frozen baseline hash (1b1411be…) is
    computed over the stable fields only.  Comparing the stored hash would
    always mis-reject a real live profile, so evidence.device_profile is always
    hashed with this stable rule.  Any stable-field difference (or missing/extra
    stable field) changes the digest and is rejected.
    """

    payload = stable_profile_view(profile)
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def full_profile_hash(profile: Mapping[str, Any]) -> str:
    """Recompute the package/device contract profile_hash (all fields except profile_hash).

    Uploaded packages freeze this full-object digest in their validation/manifest.
    It differs from :func:`stable_profile_hash` whenever the recorded profile carries
    the optional volatile ``captured_at`` / ``notes`` metadata.
    """

    if not isinstance(profile, Mapping):
        raise ValueError("device profile is not a JSON object")
    payload = {key: value for key, value in profile.items() if key != PROFILE_HASH_FIELD}
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def profile_matches_frozen_hash(profile: Mapping[str, Any], frozen_hash: str) -> tuple[bool, str]:
    """Return ``(matches, effective_stable_hash)`` for a frozen package profile digest.

    Normal case: the frozen digest is already the LT-WO-07B stable-fields hash.
    Compatibility case: a Kea2-uploaded package froze the profile's full-object
    ``profile_hash`` (stored in the JSON and recomputable from all non-hash fields).
    That digest is an alias of the profile's stable-fields hash only when *all three*
    agree: stored profile_hash == frozen digest, recomputed full hash == frozen digest,
    and the stable fields hash equals the same profile.  Any tampering of stable fields
    changes the stable digest and therefore still fails downstream comparison.
    """

    stable = stable_profile_hash(profile)
    if stable == frozen_hash:
        return True, stable
    stored = profile.get(PROFILE_HASH_FIELD)
    if isinstance(stored, str) and stored == frozen_hash and full_profile_hash(profile) == frozen_hash:
        return True, stable
    return False, stable


def _stable_profile_hash_from_file(path: Path) -> tuple[str, Optional[str]]:
    """Return ``(stable_fields_hash, stored_profile_hash_or_None)`` for a profile file."""

    profile = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(profile, dict):
        raise ValueError("device profile is not a JSON object")
    stored = profile.get(PROFILE_HASH_FIELD)
    return stable_profile_hash(profile), (stored if isinstance(stored, str) else None)


def resolve_evidence_run_dir(value: Any, run_dir: Path, run_id: str) -> bool:
    """Accept evidence.run_dir values that refer to the exact run directory.

    Accepted: absolute path equal to run_dir; ``runs/<run_id>`` relative to the
    repository root; ``<run_id>``; or a path relative to the runs root.
    Anything else is rejected so evidence cannot point at another run.
    """

    if not isinstance(value, str) or not value.strip():
        return False
    text = value.strip()
    run_resolved = run_dir.resolve()
    candidates: list[Path] = []
    try:
        candidate = Path(text)
        if candidate.is_absolute():
            candidates.append(candidate)
        else:
            candidates.extend(
                [
                    ROOT / candidate,
                    run_resolved.parent.parent / candidate,
                    run_resolved.parent / candidate,
                    run_resolved / candidate,
                ]
            )
            if text in (run_id, run_resolved.name):
                candidates.append(run_resolved)
    except (OSError, ValueError):
        return False
    for path in candidates:
        try:
            if path.resolve() == run_resolved:
                return True
        except (OSError, ValueError):
            continue
    return False


def _safe_inside(run_dir: Path, relative: Any) -> tuple[Optional[Path], Optional[str]]:
    """Resolve a relative evidence path strictly inside run_dir.

    Returns ``(path, error_reason)``.  Schema pattern already rejects many bad
    forms; this is defence in depth and catches symlink escapes.
    """

    if not isinstance(relative, str) or not relative:
        return None, "empty-or-non-string-path"
    if "\x00" in relative or "\r" in relative or "\n" in relative:
        return None, "control-character-in-path"
    if relative.startswith("/") or "\\" in relative or ":" in relative:
        return None, "absolute-backslash-or-drive-path"
    parts = relative.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return None, "empty-dot-or-dotdot-segment"
    run_resolved = run_dir.resolve()
    candidate = (run_dir / Path(*parts)).resolve()
    try:
        candidate.relative_to(run_resolved)
    except ValueError:
        return None, "path-escapes-run-directory"
    return candidate, None


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def validate_replay_result(
    result: Any,
    *,
    run_dir: str | Path,
    manifest: Mapping[str, Any],
    run_id: Optional[str] = None,
    expected_device_profile_hash: Optional[str] = None,
    allow_oracle_verdict: bool = False,
    require_device_profile: Optional[bool] = None,
    schema_path: Optional[str | Path] = None,
) -> dict[str, Any]:
    """Validate a replay-result-1 object against contract + local business rules.

    ``require_device_profile`` (LT-WO-11B task-21 Medium fix):
    * explicit ``True`` -> ``evidence.device_profile`` (live or baseline) is
      mandatory; omission -> ``REPLAY_DEVICE_PROFILE_REQUIRED``;
    * explicit ``False`` -> only the legacy 11A stub/root-evidence compatibility
      path (never use for device/real results);
    * default ``None`` -> auto: required for every result **except** a manifest
      that explicitly marks a legacy 11A mock/stub run (``replay.adapter.is_mock
      is True`` and no ``replay.require_device_profile`` recorded).  Device runs
      (``LocalReplayAdapter`` records ``require_device_profile=true``), direct
      fixture calls and any ``replay/``-prefixed evidence always require the
      profile.  ``RunService`` passes the manifest flag explicitly.
    """

    run_path = Path(run_dir).resolve()
    manifest = manifest if isinstance(manifest, Mapping) else {}
    run_id = str(run_id if run_id is not None else manifest.get("run_id") or "")
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    checks: list[dict[str, Any]] = []
    evidence_checked: list[dict[str, Any]] = []

    def add(code: str, message: str, **extra: Any) -> None:
        entry: dict[str, Any] = {"code": code, "message": message}
        for key, value in extra.items():
            if value is not None:
                entry[key] = value
        errors.append(entry)

    def warn(code: str, message: str, **extra: Any) -> None:
        entry: dict[str, Any] = {"code": code, "message": message}
        for key, value in extra.items():
            if value is not None:
                entry[key] = value
        warnings.append(entry)

    def record_check(check_id: str, ok: bool, detail: str) -> None:
        checks.append({"id": check_id, "status": "PASS" if ok else "FAIL", "detail": detail})

    def finish() -> dict[str, Any]:
        return {
            "valid": not errors,
            "status": "PASS" if not errors else "FAIL",
            "errors": errors,
            "warnings": warnings,
            "checks": checks,
            "evidence_checked": evidence_checked,
            "contract": {
                "schema": "contracts/replay-result-1.schema.json",
                "schema_version": "replay-result-1",
                "schema_sha256": schema_sha,
            },
        }

    # ---- contract schema ------------------------------------------------ #
    try:
        schema, schema_sha = _load_schema(schema_path)
    except Exception as exc:  # pragma: no cover - contract file missing/corrupt
        add("REPLAY_VALIDATOR_SCHEMA_UNAVAILABLE", f"cannot load replay-result-1 schema: {exc}")
        schema, schema_sha = {}, ""
        record_check("schema", False, f"schema unavailable: {exc}")
        return finish()

    if not isinstance(result, Mapping):
        add("REPLAY_RESULT_NOT_OBJECT", f"replay-result-1 must be a JSON object, got {type(result).__name__}")
        record_check("schema", False, "result is not an object")
        return finish()

    schema_errors: list[Any] = []
    try:
        schema_errors = contract_validation.validate_instance(result, schema)
    except contract_validation.SchemaError as exc:  # pragma: no cover - frozen contract sanity
        add("REPLAY_VALIDATOR_SCHEMA_UNAVAILABLE", f"replay-result-1 schema is invalid: {exc}")
        record_check("schema", False, "schema self-check failed")
        return finish()
    for schema_error in schema_errors:
        location = schema_error.path if getattr(schema_error, "path", "") else "$"
        add(
            "REPLAY_SCHEMA_INVALID",
            f"{location}: {schema_error.message}",
            path=location,
            details={"keyword": getattr(schema_error, "keyword", None)},
        )
    record_check("schema", not schema_errors, f"{len(schema_errors)} schema error(s)" if schema_errors else "replay-result-1 schema valid")

    # ---- legacy single-boolean verdict must never be accepted ------------- #
    if "bug_reproduced" in result:
        add(
            "REPLAY_LEGACY_BUG_REPRODUCED_FORBIDDEN",
            "legacy single boolean 'bug_reproduced' must not be used as a replay-result-1 verdict",
        )

    # ---- identity -------------------------------------------------------- #
    result_run_id = result.get("run_id")
    if result_run_id != run_id:
        add("REPLAY_RUN_ID_MISMATCH", f"result.run_id={result_run_id!r} does not match run {run_id!r}", expected=run_id, actual=result_run_id)
    record_check("identity", result_run_id == run_id, "run_id matches" if result_run_id == run_id else "run_id mismatch")

    # ---- execution/oracle/target invariants ------------------------------ #
    exec_status = result.get("execution_status")
    oracle_status = result.get("oracle_status")
    target = result.get("target_reproduced")
    violations = result.get("violation_details") if isinstance(result.get("violation_details"), list) else None
    unresolved = result.get("unresolved_events") if isinstance(result.get("unresolved_events"), list) else None

    def invariant(problem: str, message: str) -> None:
        add("REPLAY_INVARIANT_VIOLATION", message, details={"problem": problem})

    if exec_status not in EXECUTION_STATUSES:
        invariant("EXECUTION_STATUS_ENUM", f"execution_status {exec_status!r} is not in {list(EXECUTION_STATUSES)}")
    if oracle_status not in ORACLE_STATUSES:
        invariant("ORACLE_STATUS_ENUM", f"oracle_status {oracle_status!r} is not in {list(ORACLE_STATUSES)}")

    if exec_status != "COMPLETED":
        if oracle_status != "NOT_EVALUABLE":
            invariant("NON_COMPLETED_ORACLE", f"execution_status={exec_status!r} requires oracle_status=NOT_EVALUABLE, got {oracle_status!r}")
        if target is not None:
            invariant("NON_COMPLETED_TARGET", f"execution_status={exec_status!r} requires target_reproduced=null, got {target!r}")
    else:
        if unresolved:
            invariant("COMPLETED_WITH_UNRESOLVED", "execution_status=COMPLETED requires unresolved_events=[]")

    if target is True and oracle_status != "TARGET_VIOLATION":
        invariant("TARGET_TRUE_ORACLE", "target_reproduced=true requires oracle_status=TARGET_VIOLATION")
    if target is False and oracle_status != "NOT_REPRODUCED":
        invariant("TARGET_FALSE_ORACLE", "target_reproduced=false requires oracle_status=NOT_REPRODUCED")
    if target is None and oracle_status in ("TARGET_VIOLATION", "NOT_REPRODUCED"):
        invariant("NULL_TARGET_ORACLE", f"oracle_status={oracle_status!r} requires boolean target_reproduced")

    if oracle_status == "TARGET_VIOLATION":
        if exec_status != "COMPLETED":
            invariant("VIOLATION_REQUIRES_COMPLETED", "oracle_status=TARGET_VIOLATION requires execution_status=COMPLETED")
        if violations is not None and not violations:
            invariant("VIOLATION_DETAILS_REQUIRED", "oracle_status=TARGET_VIOLATION requires non-empty violation_details")
    if oracle_status in ("NOT_REPRODUCED", "NOT_EVALUABLE") and violations:
        invariant("VIOLATION_DETAILS_MUST_BE_EMPTY", f"oracle_status={oracle_status!r} requires violation_details=[]")
    if oracle_status == "PRECONDITION_MISSING":
        if exec_status != "COMPLETED":
            invariant("ORACLE_PRECONDITION_REQUIRES_COMPLETED", "oracle_status=PRECONDITION_MISSING requires execution_status=COMPLETED")
        if target is not None:
            invariant("ORACLE_PRECONDITION_TARGET_NULL", "oracle_status=PRECONDITION_MISSING requires target_reproduced=null")

    # No Oracle verdict unless the caller explicitly enabled it (LT-WO-11B/12
    # with a real independent Oracle and a non-mock adapter).  LT-WO-11A default = denied.
    if not allow_oracle_verdict:
        if oracle_status != "NOT_EVALUABLE":
            add(
                "REPLAY_ORACLE_FORBIDDEN_FOR_STUB",
                f"Oracle verdicts are not enabled for this replay (stub/mock or allow_oracle_verdict=False; independent Oracle not implemented in LT-WO-11A); got oracle_status={oracle_status!r}",
            )
        if target is not None:
            add("REPLAY_STUB_TARGET_MUST_BE_NULL", f"Oracle-disabled adapter must report target_reproduced=null; got {target!r}")
    record_check(
        "execution_oracle_target",
        not any(error["code"].startswith("REPLAY_INVARIANT") or error["code"].startswith("REPLAY_ORACLE_") or error["code"] == "REPLAY_STUB_TARGET_MUST_BE_NULL" for error in errors),
        f"execution_status={exec_status!r}, oracle_status={oracle_status!r}, target_reproduced={target!r}",
    )

    # ---- evidence paths -------------------------------------------------- #
    evidence = result.get("evidence")
    evidence_root_ok = False
    evidence_paths: dict[str, Path] = {}
    if not isinstance(evidence, Mapping):
        add("REPLAY_EVIDENCE_INVALID", "evidence must be an object")
    else:
        evidence_root_ok = resolve_evidence_run_dir(evidence.get("run_dir"), run_path, run_id)
        if not evidence_root_ok:
            add(
                "REPLAY_EVIDENCE_RUN_DIR_MISMATCH",
                f"evidence.run_dir {evidence.get('run_dir')!r} does not resolve to the run directory {str(run_path)!r}",
                expected=str(run_path),
                actual=evidence.get("run_dir"),
            )

        def resolve_evidence_field(field: str, *, required: bool, kind: str) -> None:
            value = evidence.get(field)
            if value is None and not required:
                return
            if field == "reset_xml" and value is None:
                return
            path, reason = _safe_inside(run_path, value)
            if path is None:
                add(
                    "REPLAY_EVIDENCE_OUTSIDE_RUN",
                    f"evidence.{field} {value!r} is outside/unsafe for the run directory ({reason})",
                    field=field,
                    value=value,
                )
                return
            evidence_paths[field] = path
            if kind == "dir":
                if not path.is_dir():
                    add("REPLAY_EVIDENCE_MISSING", f"evidence.{field} directory does not exist: {value!r}", field=field, value=value)
                return
            if not path.is_file():
                add("REPLAY_EVIDENCE_MISSING", f"evidence.{field} file does not exist: {value!r}", field=field, value=value)
                return
            evidence_checked.append({"field": field, "path": value, "sha256": _sha256_file(path)})

        for field in REQUIRED_EVIDENCE_FILES:
            resolve_evidence_field(field, required=True, kind="file")
        candidate_trace_value = evidence.get("candidate_trace")
        if candidate_trace_value is None:
            add(
                "REPLAY_CANDIDATE_TRACE_REQUIRED",
                "local replay-result-1 validation requires evidence.candidate_trace so hashes.candidate_trace_sha256 can be verified against real bytes",
            )
        else:
            resolve_evidence_field("candidate_trace", required=True, kind="file")
        for field in OPTIONAL_EVIDENCE_FILES:
            resolve_evidence_field(field, required=False, kind="file")
        for field in OPTIONAL_EVIDENCE_DIRS:
            resolve_evidence_field(field, required=False, kind="dir")
        if evidence.get("reset_xml") is not None:
            resolve_evidence_field("reset_xml", required=False, kind="file")

        # violation evidence_path + evidence.files hashes.
        if violations:
            for index, violation in enumerate(violations):
                if not isinstance(violation, Mapping):
                    continue
                path_value = violation.get("evidence_path")
                path, reason = _safe_inside(run_path, path_value)
                if path is None:
                    add(
                        "REPLAY_EVIDENCE_OUTSIDE_RUN",
                        f"violation_details[{index}].evidence_path {path_value!r} is outside/unsafe ({reason})",
                        path=f"violation_details[{index}].evidence_path",
                    )
                elif not path.is_file():
                    add(
                        "REPLAY_EVIDENCE_MISSING",
                        f"violation_details[{index}].evidence_path does not exist: {path_value!r}",
                        path=f"violation_details[{index}].evidence_path",
                    )
                else:
                    evidence_checked.append({"field": f"violation_details[{index}].evidence_path", "path": path_value, "sha256": _sha256_file(path)})
        declared_files = evidence.get("files")
        if isinstance(declared_files, list):
            for index, item in enumerate(declared_files):
                if not isinstance(item, Mapping):
                    continue
                path_value = item.get("path")
                declared_sha = item.get("sha256")
                path, reason = _safe_inside(run_path, path_value)
                if path is None:
                    add(
                        "REPLAY_EVIDENCE_OUTSIDE_RUN",
                        f"evidence.files[{index}].path {path_value!r} is outside/unsafe ({reason})",
                        path=f"evidence.files[{index}]",
                    )
                    continue
                if not path.is_file():
                    add("REPLAY_EVIDENCE_MISSING", f"evidence.files[{index}] file does not exist: {path_value!r}", path=f"evidence.files[{index}]")
                    continue
                actual_sha = _sha256_file(path)
                actual_bytes = path.stat().st_size
                evidence_checked.append({"field": f"evidence.files[{index}]", "path": path_value, "sha256": actual_sha})
                if not isinstance(declared_sha, str) or not SHA256_RE.fullmatch(declared_sha):
                    add("REPLAY_HASH_FORMAT_INVALID", f"evidence.files[{index}].sha256 is not a lowercase 64-hex digest", path=f"evidence.files[{index}]")
                elif declared_sha != actual_sha:
                    add(
                        "REPLAY_EVIDENCE_FILE_HASH_MISMATCH",
                        f"evidence.files[{index}] hash mismatch for {path_value!r}",
                        expected=declared_sha,
                        actual=actual_sha,
                        path=f"evidence.files[{index}]",
                    )
                declared_bytes = item.get("bytes")
                if declared_bytes is not None:
                    if not _is_int(declared_bytes):
                        add(
                            "REPLAY_EVIDENCE_FILE_SIZE_MISMATCH",
                            f"evidence.files[{index}].bytes must be an integer when present",
                            actual=declared_bytes,
                            path=f"evidence.files[{index}]",
                        )
                    elif declared_bytes != actual_bytes:
                        add(
                            "REPLAY_EVIDENCE_FILE_SIZE_MISMATCH",
                            f"evidence.files[{index}] byte-size mismatch for {path_value!r}",
                            expected=declared_bytes,
                            actual=actual_bytes,
                            path=f"evidence.files[{index}]",
                        )
    # ---- request-binding context (LT-WO-11C) ----------------------------- #
    # The backend root request.json and the device child request
    # (evidence.request -> replay/request.json) are separate bindings.  An
    # adapter-backed result may only point evidence.request at the copied child
    # request; legacy 11A stub results keep evidence.request=request.json (or
    # absent); raw 乙 child runs carry no backend request record.
    replay_prefixed_evidence = False
    if isinstance(evidence, Mapping):
        for field_name in EVIDENCE_PATH_FIELDS:
            field_value = evidence.get(field_name)
            if isinstance(field_value, str) and (field_value == REPLAY_EVIDENCE_DIRNAME or field_value.startswith(REPLAY_EVIDENCE_DIRNAME + "/")):
                replay_prefixed_evidence = True
                break
    replay_block_context = manifest.get("replay") if isinstance(manifest.get("replay"), Mapping) else {}
    replay_adapter_context = replay_block_context.get("adapter") if isinstance(replay_block_context.get("adapter"), Mapping) else {}
    # "adapter-backed" means the LocalReplayAdapter/device subprocess path
    # (device-subprocess kind, require_device_profile=true, or replay/ evidence).
    # Non-mock test stubs (11A oracle hook) still use root-relative evidence and
    # remain on the legacy explicit-compat path for evidence.request paths.
    adapter_backed = bool(
        replay_adapter_context.get("kind") == "device-subprocess"
        or replay_adapter_context.get("name") == "local-device-replay-adapter"
        or replay_block_context.get("require_device_profile") is True
        or replay_prefixed_evidence
    )
    backend_request_record = manifest.get("request") if isinstance(manifest.get("request"), Mapping) else None
    replay_root_record = replay_block_context.get("root_request_sha256")
    backend_request_binding_applicable = bool(backend_request_record is not None or replay_root_record is not None or adapter_backed)
    if backend_request_binding_applicable and isinstance(evidence, Mapping):
        request_evidence_value = evidence.get("request")
        child_request_expected = f"{REPLAY_EVIDENCE_DIRNAME}/request.json"
        if adapter_backed:
            if request_evidence_value is not None and request_evidence_value != child_request_expected:
                add(
                    "REPLAY_EVIDENCE_REQUEST_PATH_INVALID",
                    f"adapter-backed result evidence.request must point to the copied device child request {child_request_expected!r}; the backend root request is bound separately and may not be substituted",
                    expected=child_request_expected,
                    actual=request_evidence_value,
                )
        elif request_evidence_value is not None and request_evidence_value != "request.json":
            add(
                "REPLAY_EVIDENCE_REQUEST_PATH_INVALID",
                "legacy 11A stub result evidence.request must be 'request.json' (run-root request) or absent; adapter-backed results must use replay/request.json",
                expected="request.json",
                actual=request_evidence_value,
            )
    record_check(
        "evidence",
        evidence_root_ok
        and not any(
            error["code"].startswith("REPLAY_EVIDENCE")
            or error["code"] in ("REPLAY_CANDIDATE_TRACE_REQUIRED", "REPLAY_HASH_FORMAT_INVALID", "REPLAY_DEVICE_PROFILE_REQUIRED")
            for error in errors
        ),
        f"{len(evidence_checked)} evidence file(s) checked" if evidence_root_ok else "evidence.run_dir invalid",
    )

    # ---- backend root-request binding (LT-WO-11C) ------------------------ #
    # Root request: recorded at run creation (manifest.request.sha256) and at
    # replay enqueue (manifest.replay.root_request_sha256), compared to the
    # actual run-root request.json -> tampering either side fails closed.
    # Child request: evidence.request must be replay/request.json for
    # adapter-backed results and is bound by hashes.request_sha256 separately.
    # Legacy 11A stub runs (mock adapter, root request record) bind the root
    # request only; raw 乙 child runs / legacy fixtures without a backend
    # request record skip root binding (explicit compatibility path).
    hash_checks: list[dict[str, Any]] = []
    root_errors_before = len(errors)
    root_binding_detail = "not applicable (no backend request record; legacy fixture or raw child run)"
    root_recorded_sha: Optional[str] = None
    root_record_problem: Optional[str] = None
    if backend_request_record is not None:
        root_file_value = backend_request_record.get("file", "request.json")
        root_sha_value = backend_request_record.get("sha256")
        if root_file_value != "request.json":
            root_record_problem = f"manifest.request.file must be 'request.json', got {root_file_value!r}"
        elif not isinstance(root_sha_value, str) or not SHA256_RE.fullmatch(root_sha_value):
            root_record_problem = "manifest.request.sha256 is missing or not a lowercase 64-hex digest"
        else:
            root_recorded_sha = root_sha_value
    replay_recorded_sha: Optional[str] = None
    replay_record_problem: Optional[str] = None
    if replay_root_record is not None:
        if isinstance(replay_root_record, str) and SHA256_RE.fullmatch(replay_root_record):
            replay_recorded_sha = replay_root_record
        else:
            replay_record_problem = "manifest.replay.root_request_sha256 is not a lowercase 64-hex digest"
    if backend_request_binding_applicable:
        if root_record_problem is not None:
            add("REPLAY_ROOT_REQUEST_HASH_MISMATCH", f"backend root request record is invalid: {root_record_problem}", field="manifest.request")
        if replay_record_problem is not None:
            add("REPLAY_ROOT_REQUEST_HASH_MISMATCH", f"backend replay root request record is invalid: {replay_record_problem}", field="manifest.replay.root_request_sha256")
        if root_recorded_sha and replay_recorded_sha and root_recorded_sha != replay_recorded_sha:
            add(
                "REPLAY_ROOT_REQUEST_HASH_MISMATCH",
                "manifest.request.sha256 and manifest.replay.root_request_sha256 disagree; root request binding is ambiguous",
                expected=root_recorded_sha,
                actual=replay_recorded_sha,
            )
        expected_root_sha = root_recorded_sha or replay_recorded_sha
        root_request_path = run_path / "request.json"
        if expected_root_sha is None:
            if adapter_backed:
                add(
                    "REPLAY_ROOT_REQUEST_HASH_MISSING",
                    "adapter-backed replay requires a recorded backend root request hash (manifest.request.sha256 and/or manifest.replay.root_request_sha256)",
                    field="manifest.request",
                )
                root_binding_detail = "adapter-backed result without recorded root request hash -> rejected"
            else:
                root_binding_detail = "no recorded root request hash (legacy mock/fixture compatibility)"
        elif root_request_path.is_symlink():
            add(
                "REPLAY_ROOT_REQUEST_HASH_MISMATCH",
                "backend run request.json is a symlink; refusing root-request binding",
                expected=expected_root_sha,
                actual="symlink",
            )
            root_binding_detail = "root request.json symlink -> rejected"
        elif not root_request_path.is_file():
            add(
                "REPLAY_ROOT_REQUEST_HASH_MISMATCH",
                "backend run request.json is missing; root-request binding fails closed",
                expected=expected_root_sha,
                actual=None,
            )
            hash_checks.append({"field": "root_request_sha256", "expected": expected_root_sha, "actual": None})
            root_binding_detail = "root request.json missing -> rejected"
        else:
            try:
                actual_root_sha: Optional[str] = _sha256_file(root_request_path)
            except OSError:
                actual_root_sha = None
            hash_checks.append({"field": "root_request_sha256", "expected": expected_root_sha, "actual": actual_root_sha})
            if actual_root_sha != expected_root_sha:
                add(
                    "REPLAY_ROOT_REQUEST_HASH_MISMATCH",
                    "backend root request.json hash does not match the recorded root request hash (root request was tampered with or the manifest record is stale)",
                    expected=expected_root_sha,
                    actual=actual_root_sha,
                    field="root_request_sha256",
                )
                root_binding_detail = "root request hash mismatch -> rejected"
            else:
                root_binding_detail = f"root request.json matches recorded root hash {expected_root_sha[:12]}…"
    record_check("request_binding", len(errors) == root_errors_before, root_binding_detail)

    # ---- hashes ---------------------------------------------------------- #
    hashes = result.get("hashes")
    if not isinstance(hashes, Mapping):
        add("REPLAY_HASHES_INVALID", "hashes must be an object")
    else:
        for field in ("candidate_trace_sha256", "device_profile_hash"):
            value = hashes.get(field)
            if not isinstance(value, str) or not SHA256_RE.fullmatch(value):
                add("REPLAY_HASH_FORMAT_INVALID", f"hashes.{field} must be a lowercase 64-hex SHA-256", field=field)

        candidate_trace_path = evidence_paths.get("candidate_trace")
        candidate_sha = hashes.get("candidate_trace_sha256")
        if candidate_trace_path is not None and candidate_trace_path.is_file():
            actual_candidate_sha = _sha256_file(candidate_trace_path)
            hash_checks.append({"field": "candidate_trace_sha256", "expected": candidate_sha, "actual": actual_candidate_sha})
            if isinstance(candidate_sha, str) and SHA256_RE.fullmatch(candidate_sha) and candidate_sha != actual_candidate_sha:
                add(
                    "REPLAY_CANDIDATE_TRACE_HASH_MISMATCH",
                    "hashes.candidate_trace_sha256 does not match the bytes of evidence.candidate_trace",
                    expected=candidate_sha,
                    actual=actual_candidate_sha,
                )
        elif candidate_trace_path is None:
            # Missing path already reported; keep hash unverifiable.
            pass

        source_hashes = manifest.get("source_hashes") if isinstance(manifest.get("source_hashes"), Mapping) else {}
        expected_profile_hash = expected_device_profile_hash
        if expected_profile_hash is None:
            expected_profile_hash = manifest.get("device_profile_hash") or source_hashes.get("device_profile_hash")
        result_profile_hash = hashes.get("device_profile_hash")
        result_profile_well_formed = isinstance(result_profile_hash, str) and bool(SHA256_RE.fullmatch(result_profile_hash))
        # Compatibility for Kea2-uploaded packages whose frozen digest is the full
        # profile_hash (includes captured_at/notes).  Alias resolution only succeeds
        # when the evidence profile itself stores and recomputes that exact digest;
        # all comparison below still uses its LT-WO-07B stable-fields hash.
        effective_profile_hash = expected_profile_hash
        frozen_profile_hash_alias: Optional[str] = None
        profile_evidence_path = evidence_paths.get("device_profile")
        if (
            isinstance(expected_profile_hash, str)
            and SHA256_RE.fullmatch(expected_profile_hash)
            and profile_evidence_path is not None
            and profile_evidence_path.is_file()
        ):
            try:
                frozen_profile_obj = json.loads(profile_evidence_path.read_text(encoding="utf-8"))
            except Exception:
                frozen_profile_obj = None
            if isinstance(frozen_profile_obj, Mapping):
                try:
                    alias_matches, alias_stable = profile_matches_frozen_hash(frozen_profile_obj, expected_profile_hash)
                except ValueError:
                    alias_matches, alias_stable = False, expected_profile_hash
                if alias_matches and alias_stable != expected_profile_hash:
                    effective_profile_hash = alias_stable
                    frozen_profile_hash_alias = expected_profile_hash
        if not expected_profile_hash:
            add("REPLAY_DEVICE_PROFILE_HASH_MISSING", "run manifest has no frozen device_profile_hash; replay requires a frozen device profile")
        elif result_profile_well_formed:
            check_entry = {"field": "device_profile_hash", "expected": effective_profile_hash, "actual": result_profile_hash}
            if frozen_profile_hash_alias is not None:
                check_entry["frozen_package_profile_hash"] = frozen_profile_hash_alias
            hash_checks.append(check_entry)
            if result_profile_hash != effective_profile_hash:
                add(
                    "REPLAY_DEVICE_PROFILE_HASH_MISMATCH",
                    "hashes.device_profile_hash does not match the run's frozen device_profile_hash",
                    expected=effective_profile_hash,
                    actual=result_profile_hash,
                    **({"frozen_package_profile_hash": frozen_profile_hash_alias} if frozen_profile_hash_alias else {}),
                )

        # LT-WO-11B follow-up (task-21 Medium): replay results must carry
        # evidence.device_profile; omitting it must not bypass the stable-fields
        # rule.  Default = required (direct callers, device results); RunService
        # passes the manifest flag explicitly (true for LocalReplayAdapter,
        # false for legacy 11A stub/legacy runs), and any replay/-prefixed
        # evidence also implies the requirement.  Context is computed in the
        # evidence section above (shared with root-request binding, LT-WO-11C).
        replay_block = replay_block_context
        replay_adapter = replay_adapter_context
        legacy_stub_manifest = bool(replay_adapter.get("is_mock") is True and "require_device_profile" not in replay_block)
        explicit_requirement = require_device_profile
        if explicit_requirement is None:
            # Auto: honor the recorded manifest flag when present; otherwise only
            # legacy 11A stub manifests are exempt.  Device runs, minimal fixtures
            # and direct callers require the profile.
            if "require_device_profile" in replay_block:
                auto_required = bool(replay_block.get("require_device_profile"))
            else:
                auto_required = not legacy_stub_manifest
        else:
            auto_required = bool(explicit_requirement)
        device_profile_required = auto_required or replay_prefixed_evidence
        profile_evidence_path = evidence_paths.get("device_profile")
        if frozen_profile_hash_alias is not None:
            warn(
                "REPLAY_DEVICE_PROFILE_FROZEN_RAW_HASH_ALIASED",
                "run froze the uploaded package's full profile_hash (includes captured_at/notes); its baseline stable-fields hash is the effective replay expectation",
                frozen_package_profile_hash=frozen_profile_hash_alias,
                stable_fields_hash=effective_profile_hash,
                ignored_fields=list(PROFILE_IGNORED_FIELDS),
            )
        if device_profile_required and profile_evidence_path is None:
            add(
                "REPLAY_DEVICE_PROFILE_REQUIRED",
                "device-backed replay requires evidence.device_profile (live or baseline) so the LT-WO-07B stable-fields hash can be verified; omitting the profile is not allowed",
                require_device_profile=bool(require_device_profile),
                replay_prefixed_evidence=replay_prefixed_evidence,
            )
        elif profile_evidence_path is not None and profile_evidence_path.is_file():
            try:
                stable_profile_digest, stored_own_hash = _stable_profile_hash_from_file(profile_evidence_path)
            except Exception as exc:
                add("REPLAY_DEVICE_PROFILE_INVALID", f"evidence.device_profile cannot be parsed as device-profile-1: {exc}")
            else:
                # LT-WO-11B fix: compare the LT-WO-07B stable-fields digest, never
                # the live file's stored profile_hash (which includes captured_at/notes).
                if stored_own_hash is not None and stored_own_hash != stable_profile_digest:
                    warn(
                        "REPLAY_DEVICE_PROFILE_OWN_HASH_IGNORED",
                        "evidence.device_profile carries its own profile_hash that includes volatile fields; compliance uses the LT-WO-07B stable-fields hash",
                        stored_profile_hash=stored_own_hash,
                        stable_fields_hash=stable_profile_digest,
                        ignored_fields=list(PROFILE_IGNORED_FIELDS),
                    )
                hash_checks.append(
                    {
                        "field": "evidence.device_profile.stable_fields_hash",
                        "expected": effective_profile_hash,
                        "actual": stable_profile_digest,
                        "ignored_fields": list(PROFILE_IGNORED_FIELDS),
                    }
                )
                if isinstance(effective_profile_hash, str) and SHA256_RE.fullmatch(effective_profile_hash) and stable_profile_digest != effective_profile_hash:
                    add(
                        "REPLAY_DEVICE_PROFILE_HASH_MISMATCH",
                        "evidence.device_profile stable-fields hash (captured_at/notes/profile_hash ignored) does not match the run's frozen device_profile_hash",
                        expected=effective_profile_hash,
                        actual=stable_profile_digest,
                        ignored_fields=list(PROFILE_IGNORED_FIELDS),
                    )
                if result_profile_well_formed and result_profile_hash != stable_profile_digest:
                    add(
                        "REPLAY_DEVICE_PROFILE_HASH_MISMATCH",
                        "hashes.device_profile_hash does not match evidence.device_profile's stable-fields hash",
                        expected=stable_profile_digest,
                        actual=result_profile_hash,
                    )

        inputs = manifest.get("inputs") if isinstance(manifest.get("inputs"), Mapping) else {}
        source_package = inputs.get("source_package") if isinstance(inputs.get("source_package"), Mapping) else {}
        source_expected = source_package.get("steps_log_sha256") or source_hashes.get("source_trace_sha256")
        normalized_expected = manifest.get("normalized_sha256")
        if normalized_expected is None and isinstance(inputs.get("normalized_trace"), Mapping):
            normalized_expected = inputs["normalized_trace"].get("sha256")
        if normalized_expected is None:
            normalized_expected = source_hashes.get("normalized_trace_sha256")
        # The request hash is verified against the evidence.request copy when present
        # (a LocalReplayAdapter run copies the device child request under replay/request.json),
        # otherwise against the run's own request.json (stub / offline-tooling layout).
        if "request" in evidence_paths:
            request_path: Optional[Path] = evidence_paths["request"]
        else:
            request_path = run_path / "request.json"
        request_expected = _sha256_file(request_path) if request_path is not None and request_path.is_file() else None
        optional_known = {
            "source_trace_sha256": source_expected,
            "normalized_trace_sha256": normalized_expected,
            "request_sha256": request_expected,
        }
        for field, expected in optional_known.items():
            actual = hashes.get(field)
            if actual is None:
                continue
            if not isinstance(actual, str) or not SHA256_RE.fullmatch(actual):
                add("REPLAY_HASH_FORMAT_INVALID", f"hashes.{field} must be a lowercase 64-hex SHA-256", field=field)
                continue
            if expected is None:
                warn("REPLAY_INPUT_HASH_UNVERIFIABLE", f"hashes.{field} supplied but the run manifest/input does not record an expected value")
                continue
            hash_checks.append({"field": field, "expected": expected, "actual": actual})
            if actual != expected:
                add(
                    "REPLAY_INPUT_HASH_MISMATCH",
                    f"hashes.{field} does not match the run input ({field})",
                    field=field,
                    expected=expected,
                    actual=actual,
                )
        if hashes.get("manifest_sha256") is not None:
            warn(
                "REPLAY_MANIFEST_HASH_NOT_ENFORCED",
                "manifest_sha256 is not enforced: manifest.json is rewritten as the replay job advances",
            )
        for field in ("app_apk_sha256", "reset_preset_sha256", "vc_sha256"):
            value = hashes.get(field)
            if value is not None and (not isinstance(value, str) or not SHA256_RE.fullmatch(value)):
                add("REPLAY_HASH_FORMAT_INVALID", f"hashes.{field} must be a lowercase 64-hex SHA-256", field=field)
    record_check(
        "hashes",
        not any(error["code"].startswith("REPLAY_HASH") or error["code"].startswith("REPLAY_INPUT_HASH") or error["code"].startswith("REPLAY_CANDIDATE_TRACE_HASH") or error["code"].startswith("REPLAY_DEVICE_PROFILE_HASH") or error["code"].startswith("REPLAY_ROOT_REQUEST_") for error in errors),
        f"{len(hash_checks)} hash comparison(s) checked",
    )

    # ---- optional P0 counters consistency -------------------------------- #
    if exec_status in EXECUTION_STATUSES or exec_status is None:
        count_errors_before = len(errors)
        input_events = result.get("input_event_count")
        input_actions = result.get("input_action_count")
        actual_actions = result.get("actual_action_count")
        unauthorized = result.get("unauthorized_extra_actions")
        skipped_count = len(result.get("skipped_events") or []) if isinstance(result.get("skipped_events"), list) else None
        unresolved_count = len(unresolved) if unresolved is not None else None
        if input_actions is not None and actual_actions is not None and _is_int(input_actions) and _is_int(actual_actions):
            if actual_actions > input_actions:
                invariant("ACTION_COUNT_EXCEEDS_INPUT", f"actual_action_count={actual_actions} exceeds input_action_count={input_actions}")
            if exec_status == "COMPLETED" and actual_actions != input_actions:
                invariant("COMPLETED_ACTION_COUNT_MISMATCH", f"execution_status=COMPLETED requires actual_action_count==input_action_count ({actual_actions} != {input_actions})")
        if exec_status == "COMPLETED" and unauthorized is not None and unauthorized != 0:
            invariant("UNAUTHORIZED_EXTRA_ACTIONS", f"execution_status=COMPLETED requires unauthorized_extra_actions=0, got {unauthorized!r}")
        if (
            _is_int(input_events)
            and _is_int(actual_actions)
            and skipped_count is not None
            and unresolved_count is not None
            and input_events != actual_actions + skipped_count + unresolved_count
        ):
            invariant(
                "EVENT_COUNT_INCONSISTENT",
                f"input_event_count={input_events} != actual_action_count({actual_actions}) + skipped({skipped_count}) + unresolved({unresolved_count})",
            )
        record_check("counts", len(errors) == count_errors_before, "optional P0 counters are consistent or absent")

    return finish()


def validation_error_codes(validation: Mapping[str, Any]) -> list[str]:
    """Return the (possibly repeated) top-level error codes from a validation payload."""

    codes: list[str] = []
    for error in validation.get("errors") or []:
        code = error.get("code")
        if isinstance(code, str) and code not in codes:
            codes.append(code)
    return codes
