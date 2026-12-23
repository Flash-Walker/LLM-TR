from __future__ import annotations

import hashlib
from copy import deepcopy
from typing import Any

from .errors import ReplayError


class OfflineOracle:
    """P0 has no real VC: every offline run is explicitly not evaluable."""

    name = "offline-noop-v1"
    version = hashlib.sha256(name.encode("utf-8")).hexdigest()

    def evaluate(self, *, run_id: str, events: list[dict[str, Any]]) -> dict[str, Any]:
        # A detached copy prevents an Oracle implementation from mutating the event ledger.
        detached_events = deepcopy(events)
        return {
            "run_id": run_id,
            "oracle_status": "NOT_EVALUABLE",
            "target_reproduced": None,
            "violation_details": [],
            "extra_violations": [],
            "oracle_version": self.version,
            "reason": "P0 synthetic dry-run has no real device evidence and no target VC",
            "observed_event_count": len(detached_events),
        }


def validated_target_reproduced(execution_status: str, oracle_result: dict[str, Any]) -> bool | None:
    oracle_status = oracle_result["oracle_status"]
    claimed = oracle_result.get("target_reproduced")
    if execution_status == "COMPLETED" and oracle_status == "TARGET_VIOLATION":
        expected: bool | None = True
    elif execution_status == "COMPLETED" and oracle_status == "NOT_REPRODUCED":
        expected = False
    elif oracle_status == "NOT_EVALUABLE":
        expected = None
    else:
        raise ReplayError(
            f"invalid execution/oracle combination: {execution_status}/{oracle_status}",
            code="RESULT_INVARIANT_VIOLATION",
        )
    if claimed is not expected:
        raise ReplayError("Oracle target_reproduced violates the result invariant", code="RESULT_INVARIANT_VIOLATION")
    return expected
