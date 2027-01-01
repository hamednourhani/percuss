"""Core contracts for Percuss's extendable plain-code scoring system (D8, D12, D13)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

from percuss.models import Hypothesis, HypothesisResult, PreflightRecord, ScorePart


@dataclass
class ScoringState:
    """Snapshot of run signals consumed by ScoreComponent implementations."""

    executed: list[HypothesisResult] = field(default_factory=list)
    preflight: dict[tuple[str, str], PreflightRecord] = field(default_factory=dict)
    confirmed_endpoints: set[tuple[str, str]] = field(default_factory=set)
    confirmed_families: set[tuple[str, str, str]] = field(default_factory=set)
    tested_endpoints: set[tuple[str, str]] = field(default_factory=set)
    tested_families: set[tuple[str, str, str]] = field(default_factory=set)
    strange_endpoints: set[tuple[str, str]] = field(default_factory=set)
    observer_metrics: dict[str, dict[str, Any]] = field(default_factory=dict)
    extra_signals: dict[str, Any] = field(default_factory=dict)
    slow_threshold_s: float = 1.0
    strange_slow_fraction: float = 0.70

    def record_result(self, result: HypothesisResult) -> None:
        self.executed.append(result)
        ep_key = (result.hypothesis.endpoint.method.upper(), result.hypothesis.endpoint.path)
        fam = result.hypothesis.rule_or_pattern_id or result.hypothesis.probe.kind
        fam_key = (ep_key[0], ep_key[1], fam)
        self.tested_endpoints.add(ep_key)
        self.tested_families.add(fam_key)

        if result.verdict == "confirmed":
            self.confirmed_endpoints.add(ep_key)
            self.confirmed_families.add(fam_key)

        if result.observer_data:
            self.observer_metrics[result.hypothesis.id] = dict(result.observer_data)

        if _is_strange(result, self.slow_threshold_s, self.strange_slow_fraction):
            self.strange_endpoints.add(ep_key)


def _is_strange(
    result: HypothesisResult,
    slow_threshold_s: float,
    strange_slow_fraction: float,
) -> bool:
    if result.verdict in {"flaky", "not_confirmed"}:
        return True
    # H6: confirmed crashes and 5xx errors make the endpoint strange
    if result.verdict == "confirmed" and result.breaks in {"crash", "error"}:
        return True
    if result.step_failures:
        for fail in result.step_failures:
            codes = fail.get("status_codes") or []
            if any(isinstance(c, int) and 500 <= c <= 599 for c in codes):
                return True
    if result.final_step.latencies_ms and slow_threshold_s > 0:
        max_ms = max(result.final_step.latencies_ms)
        if max_ms >= slow_threshold_s * 1000.0 * strange_slow_fraction:
            return True
    pts = [
        float(p["median_ms"])
        for p in result.curve
        if isinstance(p, dict) and isinstance(p.get("median_ms"), (int, float))
    ]
    if len(pts) >= 2 and pts[0] > 0 and pts[-1] / pts[0] >= 2.0 and pts[-1] >= 10.0:
        return True
    return False


class ScoreComponent(Protocol):
    """One small scoring module returning ``(value 1..5, short reason)``."""

    name: str

    def score(self, idea: Hypothesis, state: ScoringState) -> tuple[int, str]: ...


ScoreCombiner = Callable[[list[ScorePart]], float]


def weighted_sum_combiner(parts: list[ScorePart]) -> float:
    """Default combiner: sum of ``value * weight`` across enabled components."""
    return round(sum(float(p.value) * float(p.weight) for p in parts), 4)
