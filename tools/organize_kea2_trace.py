from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from agentic_replayer.errors import ReplayError
from agentic_replayer.kea2_adapter import organize_trace


def main() -> int:
    parser = argparse.ArgumentParser(description="Organize a Kea2 JSONL trace and map its XML evidence offline.")
    parser.add_argument("--package-dir", type=Path, required=True)
    parser.add_argument("--trace-id", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = organize_trace(args.package_dir, args.trace_id, args.output_dir)
    except (ReplayError, OSError, ValueError) as exc:
        print(json.dumps({"status": "ERROR", "message": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps({
        "status": report["status"],
        "events": report["events"],
        "lossless_checks_passed": report["lossless_checks_passed"],
        "xml_captures": report["xml_captures"],
        "p0_compile": report["p0_compile"],
        "output_dir": str(args.output_dir.resolve()),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
