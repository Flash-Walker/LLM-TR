from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from agentic_replayer.errors import ReplayError
from agentic_replayer.runner import run_from_paths


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the Agentic Replayer P0 synthetic offline dry-run.")
    parser.add_argument("--request", required=True, help="Path to ar-request-1 JSON")
    parser.add_argument("--fixture", required=True, help="Path to ar-synthetic-ui-1 JSON")
    parser.add_argument("--runs-root", default="runs", help="Output directory for evidence runs")
    args = parser.parse_args(argv)
    try:
        outcome = run_from_paths(args.request, args.fixture, args.runs_root)
    except (ReplayError, OSError, json.JSONDecodeError) as exc:
        code = getattr(exc, "code", "OFFLINE_RUN_ERROR")
        print(json.dumps({"error": code, "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps({
        "run_dir": str(outcome.run_dir),
        "execution_status": outcome.result["execution_status"],
        "oracle_status": outcome.result["oracle_status"],
        "target_reproduced": outcome.result["target_reproduced"],
        "unauthorized_extra_actions": outcome.result["unauthorized_extra_actions"],
    }, ensure_ascii=False, indent=2))
    return 0 if outcome.result["execution_status"] == "COMPLETED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
