"""Built-in deepening policies: never, fixed_depth, and ai_decides (D21)."""

from __future__ import annotations

import copy
import time
from typing import Any

import httpx

from percuss.ai_contract import build_policy_prompt, validate_policy_response
from percuss.ai_planner import AIPlanContext
from percuss.events import utc_now_iso
from percuss.models import (
    AITraceRecord,
    BreakLimits,
    DroppedAIItem,
    Hypothesis,
    HypothesisResult,
    Probe,
    Step,
    compute_case_id,
)
from percuss.policy.base import DeepenContext, DeepenDecision, DeepeningPolicy
from percuss.safety import HARD_LIMITS, SafetyLimits

_BREAK_PRIORITY = {"crash": 0, "error": 1, "hang": 2, "slow": 3}


def _order_candidates(candidates: list[HypothesisResult]) -> list[HypothesisResult]:
    """Prioritize confirmed crashes/errors before slow replies, then non-confirmed signals."""
    def _key(res: HypothesisResult) -> tuple[int, int, str]:
        if res.verdict == "confirmed":
            return (0, _BREAK_PRIORITY.get(res.breaks or "", 9), res.hypothesis.id)
        return (1, 9, res.hypothesis.id)
    return sorted(candidates, key=_key)


def _halve_lists(obj: Any) -> tuple[Any, bool]:
    """Reduce any ``$list`` count or literal list length >= 2 by half."""
    changed = False
    if isinstance(obj, dict):
        if "$list" in obj and isinstance(obj["$list"], dict) and isinstance(obj["$list"].get("count"), int):
            count = int(obj["$list"]["count"])
            if count > 1:
                clone = copy.deepcopy(obj)
                clone["$list"]["count"] = max(1, count // 2)
                return clone, True
            return copy.deepcopy(obj), False
        out: dict[str, Any] = {}
        for k, v in obj.items():
            nv, ch = _halve_lists(v)
            out[k] = nv
            if ch:
                changed = True
        return out, changed
    if isinstance(obj, list) and len(obj) > 1:
        return copy.deepcopy(obj[: max(1, len(obj) // 2)]), True
    return copy.deepcopy(obj), False


def _deterministic_narrow_children(
    res: HypothesisResult,
    *,
    round_num: int,
    max_children: int,
) -> list[Hypothesis]:
    """Generate deterministic narrowing probes while preserving kind & setup (M1)."""
    parent = res.hypothesis
    probe = parent.probe
    base_setup = list(res.reproducer.setup) if res.reproducer else list(probe.setup)
    base_steps = list(res.reproducer.steps) if res.reproducer else list(probe.steps)
    if not base_steps:
        return []
    children: list[Hypothesis] = []
    next_depth = parent.depth + 1
    trigger = f"confirmed:{res.breaks or 'break'}"
    is_concurrent_multi = probe.kind in {"mixed", "workload"}

    # M1: soak probes narrow duration while keeping kind="soak" and setup
    if probe.kind == "soak":
        if probe.duration_s > 4.0 and len(children) < max_children:
            half_dur = max(3.0, round(probe.duration_s / 2.0, 1))
            new_probe = Probe(
                kind="soak",
                steps=copy.deepcopy(base_steps),
                duration_s=half_dur,
                setup=copy.deepcopy(base_setup),
            )
            children.append(
                Hypothesis(
                    id=f"nar-r{round_num}-{parent.id}-soak{int(half_dur)}",
                    source="policy",
                    claim=f"Narrow {parent.id}: shorter soak duration ({half_dur}s)",
                    endpoint=parent.endpoint,
                    probe=new_probe,
                    budget=parent.budget,
                    parent_id=parent.id,
                    rule_or_pattern_id=parent.rule_or_pattern_id,
                    field_or_param=parent.field_or_param,
                    round=round_num,
                    rationale=f"find shorter sustained-load trigger for {trigger}",
                    case_id=compute_case_id(parent.endpoint, new_probe),
                    depth=next_depth,
                    signal_trigger=trigger,
                    is_cheap=False,
                    is_narrowing=True,
                )
            )
        return children

    last = base_steps[-1]
    # 1. If parallel > 1, test with parallel=1 to isolate whether concurrency is required
    if max(s.parallel for s in base_steps) > 1 and len(children) < max_children:
        if is_concurrent_multi:
            solo_steps = [
                Step(
                    method=s.method,
                    path=s.path,
                    query=dict(s.query),
                    json=copy.deepcopy(s.json),
                    repeat=max(1, min(s.repeat, 5 if res.breaks == "slow" else 1)),
                    parallel=1,
                    save=dict(s.save),
                    save_collect=dict(s.save_collect),
                    expected_statuses=list(s.expected_statuses),
                )
                for s in base_steps
            ]
            new_probe = Probe(
                kind=probe.kind,
                steps=solo_steps,
                setup=copy.deepcopy(base_setup),
            )
        else:
            solo_step = Step(
                method=last.method,
                path=last.path,
                query=dict(last.query),
                json=copy.deepcopy(last.json),
                repeat=max(1, min(last.repeat, 5 if res.breaks == "slow" else 1)),
                parallel=1,
                save=dict(last.save),
                save_collect=dict(last.save_collect),
                expected_statuses=list(last.expected_statuses),
            )
            new_steps = base_steps[:-1] + [solo_step]
            new_probe = Probe(
                kind="sequence" if len(new_steps) > 1 else "single",
                steps=new_steps,
                setup=copy.deepcopy(base_setup),
            )
        children.append(
            Hypothesis(
                id=f"nar-r{round_num}-{parent.id}-seq",
                source="policy",
                claim=f"Narrow {parent.id}: test without concurrency (parallel=1)",
                endpoint=parent.endpoint,
                probe=new_probe,
                budget=parent.budget,
                parent_id=parent.id,
                rule_or_pattern_id=parent.rule_or_pattern_id,
                field_or_param=parent.field_or_param,
                round=round_num,
                rationale=f"isolate concurrency cause for {trigger}",
                case_id=compute_case_id(parent.endpoint, new_probe),
                depth=next_depth,
                signal_trigger=trigger,
                is_cheap=False,
                is_narrowing=True,
            )
        )

    # 2. If parallel > 2, halve concurrency (preserving mixed/workload kind per M1)
    max_par = max(s.parallel for s in base_steps)
    if max_par > 2 and len(children) < max_children:
        half_p = max(2, max_par // 2)
        if is_concurrent_multi:
            half_steps = [
                Step(
                    method=s.method,
                    path=s.path,
                    query=dict(s.query),
                    json=copy.deepcopy(s.json),
                    repeat=max(1, min(s.repeat, max(2, s.parallel // 2))),
                    parallel=max(1, s.parallel // 2),
                    save=dict(s.save),
                    save_collect=dict(s.save_collect),
                    expected_statuses=list(s.expected_statuses),
                )
                for s in base_steps
            ]
            new_probe = Probe(
                kind=probe.kind,
                steps=half_steps,
                setup=copy.deepcopy(base_setup),
            )
        else:
            half_step = Step(
                method=last.method,
                path=last.path,
                query=dict(last.query),
                json=copy.deepcopy(last.json),
                repeat=half_p,
                parallel=half_p,
                save=dict(last.save),
                save_collect=dict(last.save_collect),
                expected_statuses=list(last.expected_statuses),
            )
            new_steps = base_steps[:-1] + [half_step]
            new_probe = Probe(
                kind="sequence" if len(new_steps) > 1 else "burst",
                steps=new_steps,
                setup=copy.deepcopy(base_setup),
            )
        children.append(
            Hypothesis(
                id=f"nar-r{round_num}-{parent.id}-p{half_p}",
                source="policy",
                claim=f"Narrow {parent.id}: reduce concurrency to parallel={half_p}",
                endpoint=parent.endpoint,
                probe=new_probe,
                budget=parent.budget,
                parent_id=parent.id,
                rule_or_pattern_id=parent.rule_or_pattern_id,
                field_or_param=parent.field_or_param,
                round=round_num,
                rationale=f"find smaller concurrency trigger for {trigger}",
                case_id=compute_case_id(parent.endpoint, new_probe),
                depth=next_depth,
                signal_trigger=trigger,
                is_cheap=False,
                is_narrowing=True,
            )
        )

    # 3. If body contains a list / $list > 1, halve its size (preserving mixed/workload kind per M1)
    if len(children) < max_children:
        smaller_body, changed = _halve_lists(last.json)
        if changed:
            small_step = Step(
                method=last.method,
                path=last.path,
                query=dict(last.query),
                json=smaller_body,
                repeat=last.repeat,
                parallel=last.parallel,
                save=dict(last.save),
                save_collect=dict(last.save_collect),
                expected_statuses=list(last.expected_statuses),
            )
            new_steps = base_steps[:-1] + [small_step]
            new_kind = (
                probe.kind
                if is_concurrent_multi
                else ("sequence" if len(new_steps) > 1 else ("burst" if small_step.parallel > 1 else "single"))
            )
            new_probe = Probe(
                kind=new_kind,
                steps=new_steps,
                setup=copy.deepcopy(base_setup),
            )
            children.append(
                Hypothesis(
                    id=f"nar-r{round_num}-{parent.id}-half",
                    source="policy",
                    claim=f"Narrow {parent.id}: halve payload array size",
                    endpoint=parent.endpoint,
                    probe=new_probe,
                    budget=parent.budget,
                    parent_id=parent.id,
                    rule_or_pattern_id=parent.rule_or_pattern_id,
                    field_or_param=parent.field_or_param,
                    round=round_num,
                    rationale=f"find smaller size trigger for {trigger}",
                    case_id=compute_case_id(parent.endpoint, new_probe),
                    depth=next_depth,
                    signal_trigger=trigger,
                    is_cheap=False,
                    is_narrowing=True,
                )
            )
    return children


class NeverDeepenPolicy:
    """Stops every candidate without generating follow-up children."""

    name = "never"

    def decide(
        self, ctx: DeepenContext
    ) -> tuple[list[DeepenDecision], AITraceRecord | None, list[DroppedAIItem]]:
        decisions = [
            DeepenDecision(
                parent_id=r.hypothesis.id,
                action="stop",
                reason="policy 'never' disabled follow-up branching",
                policy_name=self.name,
            )
            for r in ctx.candidates
        ]
        return decisions, None, []


class FixedDepthPolicy:
    """Deterministic fallback policy narrowing confirmed failures up to ``max_depth``."""

    name = "fixed_depth"

    def decide(
        self, ctx: DeepenContext
    ) -> tuple[list[DeepenDecision], AITraceRecord | None, list[DroppedAIItem]]:
        decisions: list[DeepenDecision] = []
        for res in _order_candidates(ctx.candidates):
            if res.hypothesis.depth + 1 >= ctx.max_depth:
                decisions.append(
                    DeepenDecision(
                        parent_id=res.hypothesis.id,
                        action="stop",
                        reason=f"max_depth ({ctx.max_depth}) reached",
                        policy_name=self.name,
                    )
                )
                continue
            if res.verdict != "confirmed":
                decisions.append(
                    DeepenDecision(
                        parent_id=res.hypothesis.id,
                        action="stop",
                        reason="fixed_depth narrows confirmed failures only",
                        policy_name=self.name,
                    )
                )
                continue
            children = _deterministic_narrow_children(
                res,
                round_num=ctx.round_num,
                max_children=max(1, ctx.max_children_per_idea),
            )
            if not children:
                decisions.append(
                    DeepenDecision(
                        parent_id=res.hypothesis.id,
                        action="stop",
                        reason="no further deterministic narrowing step available",
                        policy_name=self.name,
                    )
                )
            else:
                decisions.append(
                    DeepenDecision(
                        parent_id=res.hypothesis.id,
                        action="narrow_down",
                        reason=f"narrowing confirmed {res.breaks or 'failure'} deterministically",
                        policy_name=self.name,
                        children=children,
                    )
                )
        return decisions, None, []


class AIDecidesPolicy:
    """Calls AI once per checkpoint to decide explore/narrow_down/stop; falls back to fixed_depth."""

    name = "ai_decides"

    def __init__(
        self,
        ai_client: Any,
        *,
        safety: SafetyLimits = HARD_LIMITS,
        break_limits: BreakLimits | None = None,
    ) -> None:
        self.ai_client = ai_client
        self.safety = safety
        self.break_limits = break_limits or BreakLimits()
        self._fallback = FixedDepthPolicy()

    def decide(
        self, ctx: DeepenContext
    ) -> tuple[list[DeepenDecision], AITraceRecord | None, list[DroppedAIItem]]:
        ordered = _order_candidates(ctx.candidates)
        candidates_by_id = {r.hypothesis.id: r for r in ordered}
        if not ordered:
            return [], None, []

        if self.ai_client is None:
            return self._fallback.decide(ctx)

        payload_candidates: list[dict[str, Any]] = []
        for res in ordered:
            ep_key = (res.hypothesis.endpoint.method.upper(), res.hypothesis.endpoint.path)
            baseline = ctx.preflight.get(ep_key)
            payload_candidates.append(
                {
                    "parent_id": res.hypothesis.id,
                    "depth": res.hypothesis.depth,
                    "endpoint": res.hypothesis.endpoint.to_dict(),
                    "verdict": res.verdict,
                    "breaks": res.breaks,
                    "verdict_reason": res.verdict_reason,
                    "probe": res.hypothesis.probe.to_dict(),
                    "reproducer": res.reproducer.to_dict() if res.reproducer else None,
                    "working_baseline": baseline.request if baseline and baseline.ok else None,
                    "curve": res.curve,
                    "untrusted_response_snippet": res.untrusted_response_snippet,
                    "branch_history": [
                        h for h in ctx.branch_history if h.get("parent_id") == res.hypothesis.id
                    ],
                }
            )

        prompt = build_policy_prompt(
            candidates=payload_candidates,
            limits_text=ctx.limits_text,
            schema=ctx.schema,
            protocol=ctx.protocol,
            max_depth=ctx.max_depth,
            max_children_per_idea=ctx.max_children_per_idea,
            remaining_hypotheses=ctx.remaining_hypotheses,
            remaining_seconds=ctx.remaining_seconds,
            remaining_child_time_s=ctx.remaining_child_time_s,
        )

        t0 = time.monotonic()
        raw_content = ""
        raw_model: str | None = getattr(self.ai_client, "model", None)
        raw_tokens: dict[str, int] = {"input": 0, "output": 0, "total": 0}
        raw_cost: float | None = None
        raw_finish = ""
        try:
            raw = self.ai_client.propose(
                AIPlanContext(
                    prompt=prompt,
                    schema=ctx.schema,
                    limits_text=ctx.limits_text,
                    patterns_text="",
                    existing_hypotheses=[],
                    max_hypotheses=max(1, ctx.remaining_hypotheses),
                    phase="policy",
                    timeout_s=max(0.1, float(ctx.remaining_seconds)),
                )
            )
            # H5: capture raw answer, usage, and real finish_reason BEFORE parsing
            raw_content = raw.content
            raw_model = raw.model
            raw_tokens = dict(raw.tokens)
            raw_cost = raw.cost_usd
            raw_finish = getattr(raw, "finish_reason", "") or "stop"
        except (httpx.HTTPError, ValueError) as exc:
            dur = time.monotonic() - t0
            fb_decisions, _, fb_dropped = self._fallback.decide(ctx)
            trace = AITraceRecord(
                round=ctx.round_num,
                phase="policy",
                model=raw_model,
                prompt=prompt,
                raw_response=raw_content,
                finish_reason=raw_finish or "error_fallback_fixed_depth",
                duration_s=dur,
                tokens=raw_tokens,
                cost_usd=raw_cost,
                parsed_decision={"fallback": "fixed_depth", "error": str(exc)},
                rejected_items=[{"index": -1, "reason": f"ai policy call failed, fell back to fixed_depth: {exc}"}],
                created_at=utc_now_iso(),
            )
            return fb_decisions, trace, [
                DroppedAIItem(index=-1, reason=f"ai policy call failed, fell back to fixed_depth: {exc}"),
                *fb_dropped,
            ]

        dur = time.monotonic() - t0
        try:
            parsed_decisions, dropped = validate_policy_response(
                raw_content,
                round_num=ctx.round_num,
                candidates_by_id=candidates_by_id,
                safety=self.safety,
                break_limits=self.break_limits,
            )
        except ValueError as exc:
            # H5: keep real raw_response, tokens, cost_usd, and finish_reason when JSON is invalid/truncated
            fb_decisions, _, fb_dropped = self._fallback.decide(ctx)
            trace = AITraceRecord(
                round=ctx.round_num,
                phase="policy",
                model=raw_model,
                prompt=prompt,
                raw_response=raw_content,
                finish_reason=raw_finish,
                duration_s=dur,
                tokens=raw_tokens,
                cost_usd=raw_cost,
                parsed_decision={"fallback": "fixed_depth", "parse_error": str(exc)},
                rejected_items=[{"index": -1, "reason": f"invalid policy JSON, fell back to fixed_depth: {exc}"}],
                created_at=utc_now_iso(),
            )
            return fb_decisions, trace, [
                DroppedAIItem(index=-1, reason=f"invalid policy JSON, fell back to fixed_depth: {exc}"),
                *fb_dropped,
            ]

        out: list[DeepenDecision] = []
        decided_ids: set[str] = set()
        for d in parsed_decisions:
            decided_ids.add(d["parent_id"])
            out.append(
                DeepenDecision(
                    parent_id=d["parent_id"],
                    action=d["action"],
                    reason=d["reason"],
                    policy_name=self.name,
                    children=d["children"],
                )
            )

        # H5: any candidate omitted by the AI gets a fixed_depth fallback decision (never silently skipped)
        omitted = [r for r in ordered if r.hypothesis.id not in decided_ids]
        if omitted:
            fb_ctx = DeepenContext(
                round_num=ctx.round_num,
                max_depth=ctx.max_depth,
                max_children_per_idea=ctx.max_children_per_idea,
                remaining_child_time_s=ctx.remaining_child_time_s,
                remaining_hypotheses=ctx.remaining_hypotheses,
                remaining_seconds=ctx.remaining_seconds,
                candidates=omitted,
                executed=ctx.executed,
                preflight=ctx.preflight,
                schema=ctx.schema,
                limits_text=ctx.limits_text,
                protocol=ctx.protocol,
                branch_history=ctx.branch_history,
            )
            fb_decisions, _, fb_dropped = self._fallback.decide(fb_ctx)
            for fbd in fb_decisions:
                out.append(
                    DeepenDecision(
                        parent_id=fbd.parent_id,
                        action=fbd.action,
                        reason=f"no decision returned by AI; fell back to fixed_depth ({fbd.reason})",
                        policy_name=fbd.policy_name,
                        children=fbd.children,
                    )
                )
            dropped.extend(fb_dropped)

        trace = AITraceRecord(
            round=ctx.round_num,
            phase="policy",
            model=raw_model,
            prompt=prompt,
            raw_response=raw_content,
            finish_reason=raw_finish,
            duration_s=dur,
            tokens=raw_tokens,
            cost_usd=raw_cost,
            parsed_decision={
                "decisions": [
                    {
                        "parent_id": d.parent_id,
                        "action": d.action,
                        "reason": d.reason,
                        "children_count": len(d.children),
                    }
                    for d in out
                ]
            },
            rejected_items=[d.to_dict() for d in dropped],
            created_at=utc_now_iso(),
        )
        return out, trace, dropped


def create_policy(
    name: str,
    *,
    ai_client: Any = None,
    safety: SafetyLimits = HARD_LIMITS,
    break_limits: BreakLimits | None = None,
) -> DeepeningPolicy:
    if name == "never":
        return NeverDeepenPolicy()
    if name == "fixed_depth":
        return FixedDepthPolicy()
    if name == "ai_decides":
        return AIDecidesPolicy(ai_client, safety=safety, break_limits=break_limits)
    raise ValueError(f"Unknown deepening policy {name!r}; expected never, fixed_depth, or ai_decides")
