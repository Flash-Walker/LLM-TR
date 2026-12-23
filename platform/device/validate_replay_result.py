# -*- coding: utf-8 -*-
"""Validate a replay-result-1 document and its evidence paths.

Run with the Anaconda interpreter (jsonschema 4.19.2 available):

    & 'D:\\Anaconda\\python.exe' -B platform\\device\\validate_replay_result.py `
        --result runs\\lt10_replay_v81_v1\\replay-result-1.json `
        --out runs\\lt10_replay_v81_v1\\replay-result-1.schema_validation.json

Checks:
1. Draft 2020-12 JSON Schema validation against contracts/replay-result-1.schema.json;
2. evidence path safety/existence and evidence.files SHA-256 values, via
   replayer_adapter.validate_evidence_paths().
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True

DEVICE_DIR = Path(__file__).resolve().parent
REPO_ROOT = Path(__file__).resolve().parents[2]
if str(DEVICE_DIR) not in sys.path:
    sys.path.insert(0, str(DEVICE_DIR))

import replayer_adapter  # noqa: E402


def _resolve_run_dir(result, explicit):
    if explicit:
        return Path(explicit).resolve()
    ev = result.get("evidence") if isinstance(result, dict) else None
    value = ev.get("run_dir") if isinstance(ev, dict) else None
    if not isinstance(value, str) or not value:
        return None
    path = Path(value)
    return path.resolve() if path.is_absolute() else (REPO_ROOT / path).resolve()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Validate replay-result-1 schema and evidence paths")
    parser.add_argument("--result", required=True)
    parser.add_argument("--schema", default=str(REPO_ROOT / "contracts" / "replay-result-1.schema.json"))
    parser.add_argument("--run-dir", default=None)
    parser.add_argument("--out", default=None)
    args = parser.parse_args(argv)

    result_path = Path(args.result).resolve()
    schema_path = Path(args.schema).resolve()
    result = json.loads(result_path.read_text(encoding="utf-8"))
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    report = {
        "schema": "llm-tr-replay-result-schema-validation-1",
        "result_path": str(result_path),
        "schema_path": str(schema_path),
        "result_sha256": replayer_adapter.sha256_file(result_path),
        "result_bytes": result_path.stat().st_size,
        "validator": None,
        "jsonschema_version": None,
        "schema_valid": False,
        "schema_errors": [],
        "evidence_paths_valid": False,
        "evidence_path_errors": [],
        "evidence_paths_checked": 0,
        "result": "FAILED",
    }
    try:
        import jsonschema

        report["validator"] = "jsonschema.Draft202012Validator"
        report["jsonschema_version"] = getattr(jsonschema, "__version__", "unknown")
        validator = jsonschema.Draft202012Validator(schema)
        errors = sorted(validator.iter_errors(result), key=lambda error: list(error.absolute_path))
        report["schema_valid"] = not errors
        report["schema_errors"] = [
            {
                "path": "/".join(str(part) for part in error.absolute_path) or "(root)",
                "message": error.message,
            }
            for error in errors
        ]
    except Exception as exc:  # noqa: BLE001
        report["schema_errors"] = [{"path": "(validator)", "message": repr(exc)}]
    try:
        run_dir = _resolve_run_dir(result, args.run_dir)
        if run_dir is None:
            raise replayer_adapter.ReplayerAdapterError("evidence.run_dir missing")
        path_report = replayer_adapter.validate_evidence_paths(result, run_dir)
        report["evidence_paths_valid"] = True
        report["evidence_paths_checked"] = len(path_report.get("checked_paths") or [])
    except Exception as exc:  # noqa: BLE001
        report["evidence_path_errors"] = [str(exc)]
    report["result"] = "PASS" if report["schema_valid"] and report["evidence_paths_valid"] else "FAIL"
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with out_path.open("w", encoding="utf-8", newline="\n") as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["result"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
