from __future__ import annotations

from dataclasses import dataclass

from .observer import UiNode
from .trace_schema import TraceEvent


@dataclass(frozen=True)
class LocationResult:
    status: str
    candidates: tuple[UiNode, ...]
    strategy: str | None
    evidence: tuple[str, ...]

    @property
    def selected(self) -> UiNode | None:
        return self.candidates[0] if self.status == "unique" else None

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "strategy": self.strategy,
            "candidate_ids": [node.candidate_id for node in self.candidates],
            "evidence": list(self.evidence),
        }


class DeterministicLocator:
    """Frozen structural matching order; bounds are never a sole selector."""

    def locate(self, event: TraceEvent, nodes: tuple[UiNode, ...]) -> LocationResult:
        visible = tuple(node for node in nodes if node.visible)
        hints = event.locator_hints
        for hint_name in ("resource_id", "content_desc", "text"):
            hint = hints[hint_name]
            if hint is None:
                continue
            matches = tuple(
                node for node in visible
                if getattr(node, hint_name) == hint
                and (hints["class_name"] is None or node.class_name == hints["class_name"])
            )
            strategy = f"exact-{hint_name}"
            evidence = [f"{hint_name} exact match"]
            if hints["class_name"] is not None:
                evidence.append(f"class_name filter={hints['class_name']}")
            if len(matches) == 1:
                return LocationResult("unique", matches, strategy, tuple(evidence))
            if matches:
                return LocationResult("ambiguous", matches, strategy, tuple(evidence))

        class_name = hints["class_name"]
        if class_name is not None:
            matches = tuple(node for node in visible if node.class_name == class_name)
            evidence = (f"class_name exact match={class_name}",)
            if len(matches) == 1:
                return LocationResult("unique", matches, "unique-class", evidence)
            if matches:
                return LocationResult("ambiguous", matches, "unique-class", evidence)

        evidence = ["no unique structural match"]
        if hints["bounds"] is not None:
            evidence.append("bounds retained as a hint; coordinate-only execution forbidden")
        return LocationResult("not_found", (), None, tuple(evidence))

    @staticmethod
    def agent_candidates(location: LocationResult, nodes: tuple[UiNode, ...]) -> tuple[UiNode, ...]:
        if location.status == "ambiguous":
            return location.candidates
        return tuple(node for node in nodes if node.visible)
