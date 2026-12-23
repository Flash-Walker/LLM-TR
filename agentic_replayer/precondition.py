from __future__ import annotations

from .observer import SyntheticUI
from .trace_schema import TraceEvent


def missing_preconditions(ui: SyntheticUI, event: TraceEvent) -> dict | None:
    """Check only explicit fixture state; never create or navigate to satisfy it."""
    requirements = ui.requirements_for(event.event_id)
    required = set(requirements.get("objects_present", []))
    missing = sorted(required - ui.objects_present)
    if missing:
        return {
            "code": "PRECONDITION_MISSING",
            "event_id": event.event_id,
            "missing_objects": missing,
            "required_objects": sorted(required),
        }
    return None
