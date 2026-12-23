"""One-command offline dry run (LT-WO-05 + LT-WO-06A + LT-WO-16A opt-in).

    python platform/backend/offline_dry_run.py --out-dir runs/graph_smoke_v1

Produces, without device / network / real model calls by default:

* ``graph.json`` + ``graph_build_report.json`` from the real normalized trace,
  source_map and source-package XML frames;
* ``reducer_prompt.txt`` + ``reducer_raw_response.txt``;
* ``candidate_keep.json`` (offline mock adapter output; clearly marked mock);
* ``validation.json`` (deterministic keep-list validation).

Default adapter remains ``mock``.  LT-WO-16A adds an explicit, fail-closed real
model opt-in: ``--adapter real-model --allow-real-model`` plus external provider
configuration (``--providers-config`` / environment; see reducer.py).  Real
calls additionally write ``reducer_model_call.json``.  No real config is read
or network call made unless both flags and valid external config are present.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

try:  # script/import-path usage
    import graph_builder
    import reducer
except ImportError:  # pragma: no cover - package-style fallback
    from . import graph_builder, reducer


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Offline dry run: graph builder + mock reducer + deterministic validation.")
    parser.add_argument("--out-dir", default=str(reducer.DEFAULT_OUTPUT_DIR), help="directory for graph/candidate/validation artifacts")
    parser.add_argument("--normalized", default=str(graph_builder.DEFAULT_NORMALIZED), help="normalized.jsonl path")
    parser.add_argument("--source-map", default=str(graph_builder.DEFAULT_SOURCE_MAP), help="source_map.jsonl path")
    parser.add_argument("--canonical", default=str(graph_builder.DEFAULT_CANONICAL), help="canonical.json path")
    parser.add_argument("--source-package", default=None, help="source package directory (default: canonical.package.directory)")
    parser.add_argument("--contract", default=str(graph_builder.DEFAULT_CONTRACT), help="graph-1 schema path")
    parser.add_argument("--anchors", default=None, help="comma-separated explicit anchor event IDs (default: canonical target round)")
    parser.add_argument("--adapter", choices=["mock", reducer.REAL_MODEL_ADAPTER_NAME], default="mock", help="'mock' (default) or explicit 'real-model' (also requires --allow-real-model)")
    parser.add_argument("--allow-real-model", action="store_true", help="explicit opt-in for a real model call; default off (fail-closed)")
    parser.add_argument("--provider", default=None, help="provider entry label in external providers file (never printed/recorded)")
    parser.add_argument("--providers-config", default=None, help="external providers.json path outside repository")
    parser.add_argument("--config-source", choices=["auto", "providers-file", "env"], default="auto", help="real-model config source")
    parser.add_argument("--model", default=None, help="optional model-name override")
    parser.add_argument("--temperature", type=float, default=None, help="optional temperature override")
    parser.add_argument("--max-tokens", type=int, default=None, help="optional max_tokens override")
    parser.add_argument("--timeout-seconds", type=float, default=None, help="optional HTTP timeout override")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_arg_parser().parse_args(argv)
    real_adapter = None
    # Fail closed before writing anything if a non-mock adapter is requested
    # without the explicit LT-WO-16A opt-in (or if config is invalid).
    if args.adapter != "mock":
        if not args.allow_real_model:
            print(
                json.dumps(
                    {
                        "status": "FAIL",
                        "stage": "reducer",
                        "code": "ADAPTER_NOT_AUTHORIZED",
                        "message": "real model adapter requires explicit --allow-real-model; default remains mock (no config read, no network)",
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                file=sys.stderr,
            )
            return 2
        try:
            real_adapter = reducer.build_real_adapter(
                provider=args.provider,
                providers_config=args.providers_config,
                config_source=args.config_source,
                model=args.model,
                temperature=args.temperature,
                max_tokens=args.max_tokens,
                timeout_seconds=args.timeout_seconds,
            )
        except reducer.ReducerError as exc:
            print(
                json.dumps(
                    {
                        "status": "FAIL",
                        "stage": "reducer",
                        "code": exc.code,
                        "message": reducer._redact_cli_error(str(exc), real_model=True),
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                file=sys.stderr,
            )
            return 2
    out_dir = Path(args.out_dir)
    graph_path = out_dir / "graph.json"
    report_path = out_dir / "graph_build_report.json"

    try:
        graph_outcome = graph_builder.build_from_paths(
            normalized_path=args.normalized,
            source_map_path=args.source_map,
            canonical_path=args.canonical,
            source_package=args.source_package,
            contract_path=args.contract,
            output_path=graph_path,
            report_path=report_path,
            write=True,
        )
    except graph_builder.GraphBuildError as exc:
        print(json.dumps({"status": "FAIL", "stage": "graph", "code": exc.code, "message": str(exc)}, ensure_ascii=False, indent=2), file=sys.stderr)
        return 2

    explicit_anchors = None
    if args.anchors:
        explicit_anchors = [item.strip() for item in args.anchors.split(",") if item.strip()] or None

    try:
        reducer_outcome = reducer.run_reducer(
            graph_path=graph_path,
            normalized_path=args.normalized,
            canonical_path=args.canonical,
            contract_path=args.contract,
            out_dir=out_dir,
            anchors=explicit_anchors,
            adapter=real_adapter,
            adapter_name=args.adapter,
            write=True,
            allow_real_model=bool(args.allow_real_model and args.adapter != "mock"),
        )
    except reducer.ReducerError as exc:
        message = reducer._redact_cli_error(str(exc), real_model=args.adapter != "mock")
        print(json.dumps({"status": "FAIL", "stage": "reducer", "code": exc.code, "message": message}, ensure_ascii=False, indent=2), file=sys.stderr)
        return 2

    evaluation = reducer_outcome.evaluation
    validation = evaluation.validation
    summary = graph_outcome.report["summary"]
    payload = {
        "status": "PASS" if validation["valid"] else "FAIL",
        "mock": evaluation.candidate["mock_run"],
        "adapter": evaluation.candidate["adapter"],
        "graph": {
            "path": str(graph_path),
            "sha256": graph_outcome.graph_sha256,
            "node_count": summary["node_count"],
            "edge_count": summary["edge_count"],
            "self_loop_count": summary["self_loop_count"],
            "coverage_all": summary["coverage"]["all_events"],
            "coverage_actions": summary["coverage"]["action_events"],
            "signature_collision_groups": summary["signature_collision_groups"],
            "schema_valid": graph_outcome.report["schema_validation"]["valid"],
            "report": str(report_path),
        },
        "candidate": {
            "path": str(reducer_outcome.candidate_path),
            "keep_count": len(evaluation.candidate.get("keep") or []),
            "keep": evaluation.candidate.get("keep"),
            "mock": evaluation.candidate["mock_run"],
        },
        "validation": {
            "path": str(reducer_outcome.validation_path),
            "valid": validation["valid"],
            "checks": {check["id"]: check["status"] for check in validation["checks"]},
            "errors": [error["code"] for error in validation["errors"]],
            "anchor_source": evaluation.anchor_source,
            "anchors": [anchor.to_dict() for anchor in evaluation.anchors],
        },
    }
    if reducer_outcome.model_call_path is not None:
        call = reducer_outcome.call_metadata or {}
        payload.update(
            {
                "model": call.get("model") or (evaluation.candidate.get("adapter") or {}).get("model"),
                "config_source": call.get("config_source"),
                "transport": call.get("transport"),
                "usage": call.get("usage"),
                "latency_ms": call.get("latency_ms"),
                "finish_reason": call.get("finish_reason"),
                "http_status": call.get("http_status"),
                "call_status": call.get("status"),
                "model_call_path": str(reducer_outcome.model_call_path),
                "model_call_sha256": reducer_outcome.model_call_sha256,
                "outcome": call.get("outcome"),
            }
        )
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if validation["valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
