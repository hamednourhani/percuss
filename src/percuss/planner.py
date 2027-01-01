"""Combine rules + patterns (+ optional AI round), deduplicate, order, and cap."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from percuss.models import BreakLimits, DroppedAIItem, Hypothesis
from percuss.patterns import generate_pattern_hypotheses
from percuss.rules import generate_rule_hypotheses
from percuss.safety import HARD_LIMITS, SafetyLimits

_PRIORITY_RANK = {
    "oversized-array-neighbor": 0,
    "deep-or-wide-nested-items": 1,
    "unbounded-array": 2,
    "grow-then-list": 3,
    "unpaged-list": 4,
    "huge-pagination-limit": 5,
    "unbounded-limit-number": 6,
    "huge-string-field": 7,
    "unbounded-string": 8,
    "concurrent-duplicate-write": 9,
    "concurrent-write": 10,
    "date-range-cross-field": 1.5,
    "lifecycle": 4.5,
    "deep-pagination": 5.5,
    "mixed-concurrency": 9.5,
    "repeated-operations": 10.5,
    "sustained-load": 11.5,
    "boundary-values": 12,
}


@dataclass(frozen=True)
class PlanResult:
    hypotheses: list[Hypothesis]
    total_before_cap: int
    truncated_count: int
    model: str | None = None
    prompt: str = ""
    tokens: dict[str, int] = field(default_factory=lambda: {"input": 0, "output": 0, "total": 0})
    cost_usd: float | None = None
    dropped_ai_items: list[DroppedAIItem] = field(default_factory=list)


def _dedupe_key(hyp: Hypothesis) -> tuple[str, str, str, str]:
    kind = hyp.probe.kind
    # Keep sequential-repeat probes (parallel <= 1) separate from concurrent bursts
    if kind == "burst" and hyp.probe.steps and hyp.probe.steps[0].parallel <= 1:
        kind = "repeat"
    # Keep distinct wildcard-search patterns, chained lifecycle sequences, and reference-array sizes separate
    if hyp.rule_or_pattern_id in {"wildcard-search", "lifecycle", "reference-array"}:
        kind = f"{kind}:{hyp.resolved_case_id()}"
    return (
        hyp.endpoint.method.upper(),
        hyp.endpoint.path,
        hyp.field_or_param,
        kind,
    )


def deduplicate_and_order_baseline(
    rule_hypotheses: list[Hypothesis],
    pattern_hypotheses: list[Hypothesis],
) -> list[Hypothesis]:
    """Deduplicate by ``(method, path, field_or_param, probe_kind)``, preferring patterns."""
    chosen: dict[tuple[str, str, str, str], Hypothesis] = {}
    for hyp in rule_hypotheses:
        chosen[_dedupe_key(hyp)] = hyp
    for hyp in pattern_hypotheses:
        key = _dedupe_key(hyp)
        # Prefer the more specific pattern hypothesis over a generic rule
        chosen[key] = hyp

    ranked = sorted(
        chosen.values(),
        key=lambda h: (
            _PRIORITY_RANK.get(h.rule_or_pattern_id, 50),
            h.endpoint.path,
            h.endpoint.method,
            h.field_or_param,
            h.id,
        ),
    )
    return interleave_by_endpoint(ranked)


def interleave_by_endpoint(ranked: list[Hypothesis]) -> list[Hypothesis]:
    """Breadth-first order: every endpoint gets one hypothesis before any gets a second.

    Within an endpoint the incoming priority order is kept, and endpoints are visited in
    the order of their best-ranked hypothesis, so large APIs keep consistent depth.
    """
    groups: dict[tuple[str, str], list[Hypothesis]] = {}
    for h in ranked:
        groups.setdefault((h.endpoint.method.upper(), h.endpoint.path), []).append(h)
    ordered: list[Hypothesis] = []
    depth = 0
    while True:
        layer = [g[depth] for g in groups.values() if len(g) > depth]
        if not layer:
            break
        ordered.extend(layer)
        depth += 1
    return ordered


def plan_hypotheses(
    *,
    schema: dict[str, Any],
    patterns: list[dict[str, Any]],
    limits_text: str,
    patterns_text: str,
    break_limits: BreakLimits,
    max_hypotheses: int = 20,
    safety: SafetyLimits = HARD_LIMITS,
    ai_client: Any = None,
    cap_results: bool = True,
) -> PlanResult:
    """Produce the ordered, capped list of hypotheses for Stage 1."""
    rule_hyps = generate_rule_hypotheses(schema)
    pattern_hyps = generate_pattern_hypotheses(schema, patterns)
    baseline = deduplicate_and_order_baseline(rule_hyps, pattern_hyps)

    cap = max(1, int(max_hypotheses))
    model: str | None = None
    prompt = ""
    tokens = {"input": 0, "output": 0, "total": 0}
    cost_usd: float | None = None
    dropped: list[DroppedAIItem] = []

    if ai_client is not None:
        from percuss.ai_planner import (
            AIPlanContext,
            build_planner_prompt,
            validate_and_merge_ai_plan,
        )

        prompt = build_planner_prompt(
            schema=schema,
            limits_text=limits_text,
            patterns_text=patterns_text,
            existing_hypotheses=baseline,
            max_hypotheses=cap,
        )
        ctx = AIPlanContext(
            prompt=prompt,
            schema=schema,
            limits_text=limits_text,
            patterns_text=patterns_text,
            existing_hypotheses=baseline,
            max_hypotheses=cap,
        )
        raw_response = ai_client.propose(ctx)
        model = raw_response.model
        tokens = dict(raw_response.tokens)
        cost_usd = raw_response.cost_usd
        merged, dropped = validate_and_merge_ai_plan(
            raw_response.content,
            baseline,
            safety=safety,
            break_limits=break_limits,
        )
        candidates = merged
    else:
        candidates = baseline

    total_before_cap = len(candidates)
    if cap_results:
        selected = candidates[:cap]
        truncated = max(0, total_before_cap - len(selected))
    else:
        selected = list(candidates)
        truncated = 0

    return PlanResult(
        hypotheses=selected,
        total_before_cap=total_before_cap,
        truncated_count=truncated,
        model=model,
        prompt=prompt,
        tokens=tokens,
        cost_usd=cost_usd,
        dropped_ai_items=dropped,
    )
