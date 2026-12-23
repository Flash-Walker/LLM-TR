"""K2R (Kea2Reducer) reducer adapter for the LLM-TR platform (LT-30B).

This adapter wraps the *existing* K2R implementation located in the Kea2
workspace (``Reducer_kea/version_9.0/pruneStepsLog_v8.py``); it does not
re-implement or approximate the K2R algorithm.  K2R is a replay-adjudicated
reducer (Mode0 enrichment + script/monkey pruning + Mode1 final verification),
not an LLM method: this module never imports the model adapter and never makes
any model/network request.

Fail-closed contract:
* construction validates that the configured K2R script exists (and records
  its SHA256 and version metadata);
* device serial ``emulator-5554`` is refused (LT-30 boundary: never touch 5554);
* a run is only accepted as a K2R result when the subprocess exits 0, both
  ``stats.json`` and ``step_result.log`` exist, ``stats.reduce.final_verify``
  reports ``status == "passed"`` and every kept raw line can be mapped back,
  in order, to an event_id from the normalized trace;
* any failure is returned as an error payload (so the caller's parser and
  deterministic validator fail closed and retain artifacts), never silently
  falling back to mock or another method.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

K2R_ADAPTER_NAME = "k2r-kea2-reducer"
K2R_ADAPTER_KIND = "k2r"
K2R_PROVIDER = "local-k2r"
K2R_MODEL = "Kea2Reducer-v9.0"
K2R_VERSION = "Reducer_kea/version_9.0 (pruneStepsLog_v8.py)"
K2R_ALGORITHM = (
    "Kea2Reducer (K2R): tail prune + Mode0 replay enrichment + replay-adjudicated "
    "script/monkey pruning + Mode1 final verification; external K2R script, no LLM call"
)
DEFAULT_K2R_SCRIPT = Path(r"D:\KEA\v1.0.3\Kea2\Reducer_kea\version_9.0\pruneStepsLog_v8.py")
DEFAULT_K2R_DEVICE_SERIAL = "emulator-5556"
FORBIDDEN_DEVICE_SERIALS = frozenset({"5554", "emulator-5554"})
K2R_RUN_SCHEMA = "llm-tr-k2r-run-1"


class K2RAdapterError(RuntimeError):
    """Fail-closed K2R configuration error (contains no credentials)."""

    def __init__(self, message: str, *, code: str = "K2R_CONFIG_INVALID", details: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.details = details


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_device_serial(serial: Optional[str]) -> str:
    value = str(serial if serial is not None else DEFAULT_K2R_DEVICE_SERIAL).strip()
    if not value:
        raise K2RAdapterError("K2R device serial is empty", code="K2R_CONFIG_INVALID")
    if value in FORBIDDEN_DEVICE_SERIALS or "5554" in value:
        raise K2RAdapterError(
            "K2R device serial emulator-5554/5554 is forbidden by the LT-30 boundary",
            code="K2R_DEVICE_SERIAL_FORBIDDEN",
        )
    return value


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as stream:
        for line in stream:
            text = line.strip()
            if not text:
                continue
            value = json.loads(text)
            if isinstance(value, dict):
                rows.append(value)
    return rows


def _source_map_by_line(source_map_path: Path) -> dict[int, dict[str, Any]]:
    mapping: dict[int, dict[str, Any]] = {}
    for row in _read_jsonl(source_map_path):
        line = row.get("source_line_1based")
        if isinstance(line, int):
            mapping[line] = row
    return mapping


def map_kept_lines_to_event_ids(
    steps_lines: Sequence[str],
    kept_lines: Sequence[str],
    normalized_events: Sequence[Mapping[str, Any]],
) -> list[str]:
    """Map K2R kept raw ``steps.log`` lines back to normalized event IDs.

    The original K2R ``save_events`` emits each kept event's original raw JSON
    line in order.  Mapping is therefore a deterministic in-order subsequence
    match against the source trace lines, followed by the source line number to
    event_id mapping from ``normalized.jsonl``.  Any unmatched kept line is a
    fail-closed error (never drop or invent an event).
    """

    lines_by_source_line: dict[int, str] = {}
    for index, raw in enumerate(steps_lines, 1):
        text = raw.strip()
        if text:
            lines_by_source_line[index] = text
    event_by_source_line: dict[int, str] = {}
    for event in normalized_events:
        line = event.get("source_line_1based")
        event_id = event.get("event_id")
        if isinstance(line, int) and isinstance(event_id, str) and event_id:
            event_by_source_line[line] = event_id
    if not event_by_source_line:
        raise K2RAdapterError("normalized trace has no source_line_1based/event_id mapping", code="K2R_OUTPUT_UNMAPPABLE")

    # Ordered source lines that participate in K2R's parse_log (valid JSON
    # event rows, excluding blank lines).  normalized.jsonl defines the exact
    # event set; we walk those lines in order.
    ordered_lines = sorted(event_by_source_line)
    cursor = 0
    keep_ids: list[str] = []
    for kept in kept_lines:
        wanted = kept.strip()
        if not wanted:
            continue
        matched_index: Optional[int] = None
        for position in range(cursor, len(ordered_lines)):
            source_line = ordered_lines[position]
            if lines_by_source_line.get(source_line) == wanted:
                matched_index = position
                break
        if matched_index is None:
            raise K2RAdapterError(
                "K2R kept a line that cannot be matched in order to the source trace",
                code="K2R_OUTPUT_UNMAPPABLE",
                details={"kept_preview": wanted[:120], "cursor": cursor},
            )
        source_line = ordered_lines[matched_index]
        keep_ids.append(event_by_source_line[source_line])
        cursor = matched_index + 1
    if not keep_ids:
        raise K2RAdapterError("K2R output contains no kept events", code="K2R_OUTPUT_EMPTY")
    # Guard against duplicate event ids (impossible for strict line order).
    if len(set(keep_ids)) != len(keep_ids):
        raise K2RAdapterError("K2R output maps to duplicate event ids", code="K2R_OUTPUT_UNMAPPABLE")
    return keep_ids


def _compact_stats(stats: Mapping[str, Any]) -> dict[str, Any]:
    reduce_block = stats.get("reduce") if isinstance(stats.get("reduce"), Mapping) else {}
    final_verify = reduce_block.get("final_verify") if isinstance(reduce_block.get("final_verify"), Mapping) else {}
    monkey = reduce_block.get("monkey_prune") if isinstance(reduce_block.get("monkey_prune"), Mapping) else {}
    script = reduce_block.get("script_prune") if isinstance(reduce_block.get("script_prune"), Mapping) else {}
    return {
        "original": reduce_block.get("original"),
        "tail_prune_events": (reduce_block.get("tail_prune") or {}).get("events") if isinstance(reduce_block.get("tail_prune"), Mapping) else None,
        "script_prune_events": script.get("events"),
        "monkey_prune_events": monkey.get("events"),
        "total_deleted": reduce_block.get("total_deleted"),
        "reduction_rate": reduce_block.get("reduction_rate"),
        "final_verify_status": final_verify.get("status"),
        "final_verify_bug_reproduced": final_verify.get("bug_reproduced"),
        "bug_fails": stats.get("bug_fails"),
    }


class K2RReducerAdapter:
    """Non-LLM adapter that invokes the existing K2R implementation."""

    name = K2R_ADAPTER_NAME
    kind = K2R_ADAPTER_KIND
    provider = K2R_PROVIDER
    model = K2R_MODEL
    is_mock = False
    llm_called = False
    version = K2R_VERSION
    algorithm = K2R_ALGORITHM

    def __init__(
        self,
        *,
        script_path: Optional[str | Path] = None,
        python_executable: Optional[str] = None,
        device_serial: Optional[str] = None,
        adb_path: Optional[str] = None,
        timeout_seconds: Optional[float] = None,
        env: Optional[Mapping[str, str]] = None,
    ) -> None:
        resolved_script = Path(script_path).expanduser().resolve() if script_path else DEFAULT_K2R_SCRIPT.resolve()
        if not resolved_script.is_file():
            raise K2RAdapterError(
                "K2R implementation script is missing; explicit K2R reducer cannot be configured",
                code="K2R_SCRIPT_MISSING",
            )
        self.script_path = resolved_script
        self.script_sha256 = sha256_file(resolved_script)
        self.version_dir = "Reducer_kea/version_9.0"
        self.python_executable = str(python_executable or sys.executable)
        self.device_serial = validate_device_serial(device_serial)
        self.adb_path = str(adb_path).strip() if adb_path else None
        self.timeout_seconds = float(timeout_seconds) if timeout_seconds is not None else 3600.0
        if self.timeout_seconds <= 0:
            raise K2RAdapterError("K2R timeout must be positive", code="K2R_CONFIG_INVALID")
        self._env = dict(env) if env is not None else None
        self.last_call: Optional[dict[str, Any]] = None
        self.call_count = 0

    def __repr__(self) -> str:
        return (
            f"K2RReducerAdapter(script={self.script_path.name!r}, version={self.version!r}, "
            f"device_serial={self.device_serial!r}, is_mock=False, llm_called=False)"
        )

    __str__ = __repr__

    def info(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "provider": self.provider,
            "model": self.model,
            "mock": False,
            "llm_called": False,
            "version": self.version,
            "algorithm": self.algorithm,
            "source_script": str(self.script_path),
            "source_script_sha256": self.script_sha256,
            "source_workspace": self.version_dir,
            "device_serial": self.device_serial,
        }

    def get_last_call(self) -> Optional[dict[str, Any]]:
        return json.loads(json.dumps(self.last_call)) if self.last_call is not None else None

    def _base_call(self, *, call_id: str, trace_source: Mapping[str, Any], started_at: str) -> dict[str, Any]:
        return {
            "schema": K2R_RUN_SCHEMA,
            "call_id": call_id,
            "adapter": self.info(),
            "method": self.kind,
            "llm_called": False,
            "mock": False,
            "started_at": started_at,
            "finished_at": None,
            "latency_ms": None,
            "status": "pending",
            "exit_code": None,
            "timeout": False,
            "output_dir": None,
            "source_script": str(self.script_path),
            "source_script_sha256": self.script_sha256,
            "source_version": self.version,
            "steps_log": trace_source.get("steps_log"),
            "xml_dir": trace_source.get("xml_dir"),
            "stats_sha256": None,
            "step_result_sha256": None,
            "kept_count": None,
            "stats_summary": None,
            "error": None,
        }

    def _finish_error(self, call: dict[str, Any], *, t0: float, started_at: str, code: str, message: str) -> str:
        call["finished_at"] = utc_now()
        call["latency_ms"] = max(0, int(round((time.perf_counter() - t0) * 1000)))
        call["status"] = "error"
        call["error"] = {"code": code, "message": message}
        call["started_at"] = started_at
        self.last_call = call
        return json.dumps({"error": {"code": code, "message": message}}, ensure_ascii=False)

    def generate(self, prompt: str, *, context: Optional[Mapping[str, Any]] = None) -> str:  # noqa: ARG002
        self.call_count += 1
        call_id = "k2rrun-" + secrets.token_hex(6)
        started_at = utc_now()
        t0 = time.perf_counter()
        context_map = context if isinstance(context, Mapping) else {}
        trace_source = context_map.get("trace_source") if isinstance(context_map.get("trace_source"), Mapping) else {}
        call = self._base_call(call_id=call_id, trace_source=trace_source, started_at=started_at)

        steps_log_value = trace_source.get("steps_log")
        xml_dir_value = trace_source.get("xml_dir")
        normalized_path_value = trace_source.get("normalized_path")
        source_map_path_value = trace_source.get("source_map_path")
        if not steps_log_value or not Path(str(steps_log_value)).is_file():
            return self._finish_error(call, t0=t0, started_at=started_at, code="K2R_INPUT_MISSING", message="raw steps.log is missing for K2R")
        steps_log = Path(str(steps_log_value)).resolve()
        if not normalized_path_value or not Path(str(normalized_path_value)).is_file():
            return self._finish_error(call, t0=t0, started_at=started_at, code="K2R_INPUT_MISSING", message="normalized trace is missing for K2R")
        if not source_map_path_value or not Path(str(source_map_path_value)).is_file():
            return self._finish_error(call, t0=t0, started_at=started_at, code="K2R_INPUT_MISSING", message="source map is missing for K2R")
        normalized_path = Path(str(normalized_path_value)).resolve()
        source_map_path = Path(str(source_map_path_value)).resolve()
        xml_dir: Optional[Path] = None
        if xml_dir_value and Path(str(xml_dir_value)).is_dir():
            xml_dir = Path(str(xml_dir_value)).resolve()

        run_dir_value = trace_source.get("run_dir")
        if run_dir_value:
            out_dir = Path(str(run_dir_value)).resolve() / ("k2r_output_" + secrets.token_hex(4))
            try:
                out_dir.mkdir(parents=True, exist_ok=False)
            except OSError as exc:
                return self._finish_error(call, t0=t0, started_at=started_at, code="K2R_OUTPUT_DIR_ERROR", message=f"cannot create K2R output dir: {type(exc).__name__}")
        else:
            out_dir = Path(tempfile.mkdtemp(prefix="k2r_out_"))
        call["output_dir"] = str(out_dir)

        command = [self.python_executable, str(self.script_path), str(steps_log), "--output", str(out_dir)]
        if xml_dir is not None:
            command.extend(["--xml-dir", str(xml_dir)])
        env = dict(os.environ if self._env is None else self._env)
        env["KEA_DEVICE_SERIAL"] = self.device_serial
        app_package = trace_source.get("app_package")
        if isinstance(app_package, str) and app_package.strip():
            env["KEA_TARGET_APP"] = app_package.strip()
        if self.adb_path:
            env["KEA_ADB_PATH"] = self.adb_path

        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.timeout_seconds,
                env=env,
                cwd=str(self.script_path.parent),
            )
            call["exit_code"] = int(completed.returncode)
        except subprocess.TimeoutExpired:
            call["timeout"] = True
            return self._finish_error(call, t0=t0, started_at=started_at, code="K2R_TIMEOUT", message="K2R subprocess timed out")
        except OSError as exc:
            return self._finish_error(call, t0=t0, started_at=started_at, code="K2R_SUBPROCESS_ERROR", message=f"cannot start K2R subprocess: {type(exc).__name__}")

        stats_path = out_dir / "stats.json"
        step_result_path = out_dir / "step_result.log"
        if completed.returncode != 0:
            return self._finish_error(call, t0=t0, started_at=started_at, code="K2R_SUBPROCESS_FAILED", message=f"K2R exited with code {completed.returncode}")
        if not stats_path.is_file() or not step_result_path.is_file():
            return self._finish_error(call, t0=t0, started_at=started_at, code="K2R_OUTPUT_MISSING", message="K2R did not produce stats.json and step_result.log")
        try:
            stats_raw = stats_path.read_bytes()
            stats = json.loads(stats_raw.decode("utf-8"))
            step_result_raw = step_result_path.read_bytes()
            kept_lines = [line for line in step_result_raw.decode("utf-8").splitlines() if line.strip()]
            steps_lines = steps_log.read_text(encoding="utf-8").splitlines()
            normalized_events = _read_jsonl(normalized_path)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            return self._finish_error(call, t0=t0, started_at=started_at, code="K2R_OUTPUT_UNREADABLE", message=f"cannot read K2R outputs: {type(exc).__name__}")

        call["stats_sha256"] = sha256_bytes(stats_raw)
        call["step_result_sha256"] = sha256_bytes(step_result_raw)
        call["stats_summary"] = _compact_stats(stats if isinstance(stats, dict) else {})
        final_verify = ((stats.get("reduce") or {}).get("final_verify") if isinstance(stats, dict) and isinstance(stats.get("reduce"), dict) else None) or {}
        if not isinstance(stats, dict) or not isinstance(final_verify, dict) or final_verify.get("status") != "passed":
            return self._finish_error(
                call,
                t0=t0,
                started_at=started_at,
                code="K2R_FINAL_VERIFY_NOT_PASSED",
                message="K2R final verification did not pass; refusing unverified reduction output",
            )
        try:
            keep_ids = map_kept_lines_to_event_ids(steps_lines, kept_lines, normalized_events)
        except K2RAdapterError as exc:
            return self._finish_error(call, t0=t0, started_at=started_at, code=exc.code, message=str(exc))

        expected_kept = ((stats.get("reduce") or {}).get("monkey_prune") or {}).get("events") if isinstance(stats.get("reduce"), dict) else None
        if isinstance(expected_kept, int) and expected_kept != len(keep_ids):
            return self._finish_error(
                call,
                t0=t0,
                started_at=started_at,
                code="K2R_KEEP_COUNT_MISMATCH",
                message=f"K2R kept line count {len(keep_ids)} does not match stats.reduce.monkey_prune.events {expected_kept}",
            )

        call["kept_count"] = len(keep_ids)
        call["status"] = "ok"
        call["finished_at"] = utc_now()
        call["latency_ms"] = max(0, int(round((time.perf_counter() - t0) * 1000)))
        call["started_at"] = started_at
        self.last_call = call
        rationale = (
            "Kea2Reducer (K2R) verified reduction output from the existing K2R script: "
            f"kept {len(keep_ids)}/{len(normalized_events)} events; final_verify.status=passed; no LLM call."
        )
        return json.dumps({"keep": keep_ids, "rationale": rationale}, ensure_ascii=False)


def build_k2r_adapter(**kwargs: Any) -> K2RReducerAdapter:
    return K2RReducerAdapter(**kwargs)