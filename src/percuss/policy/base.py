"""Core contracts for pluggable deepening policies (D21)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from percuss.models import (
    AITraceRecord,
    DroppedAIItem,
    Hypothesis,
    HypothesisResult,
    PreflightRecord,
)


@dataclass
class DeepenContext:
    """Context handed to a DeepeningPolicy at a review checkpoint."""

    round_num: int
    max_depth: int
    max_children_per_idea: int
    remaining_child_time_s: float
    remaining_hypotheses: int
    remaining_seconds: float
    candidates: list[HypothesisResult]
    executed: list[HypothesisResult]
    preflight: dict[tuple[str, str], PreflightRecord]
    schema: dict[str, Any]
    limits_text: str
    protocol: str = "http"
    branch_history: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class DeepenDecision:
    parent_id: str
    action: str  # explore | narrow_down | stop
    reason: str
    policy_name: str
    children: list[Hypothesis] = field(default_factory=list)


class DeepeningPolicy(Protocol):
    """Decides whether to explore, narrow down, or stop after failures/signals."""

    name: str

    def decide(
        self, ctx: DeepenContext
    ) -> tuple[list[DeepenDecision], AITraceRecord | None, list[DroppedAIItem]]: ...
