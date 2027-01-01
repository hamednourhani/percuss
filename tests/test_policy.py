"""Tests for pluggable deepening policies: never, fixed_depth, and ai_decides (D21)."""

from __future__ import annotations

import json

from percuss.ai_planner import AIPlanRawResponse
from percuss.models import (
    Budget,
    Endpoint,
    Hypothesis,
    HypothesisResult,
    Probe,
    Reproducer,
    Step,
    StepObservation,
)
from percuss.policy import DeepenContext, create_policy


class _StubAI:
    def __init__(self, content: str, *, fail: bool = False) -> None:
        self.content = content
        self.fail = fail
        self.model = "stub"

    def propose(self, ctx: object) -> AIPlanRawResponse:
        if self.fail:
            raise ValueError("network error")
        return AIPlanRawResponse(content=self.content, model="stub", tokens={"input": 10, "output": 5, "total": 15})


def _confirmed_burst_result() -> HypothesisResult:
    step = Step(
        method="POST",
        path="/orders",
        json={"items": {"$list": {"of": {"sku": "x"}, "count": 100}}},
        repeat=10,
        parallel=10,
    )
    hyp = Hypothesis(
        id="rule-001",
        source="rule",
        claim="burst POST /orders fails",
        endpoint=Endpoint("POST", "/orders"),
        probe=Probe(kind="burst", steps=[step]),
        depth=0,
    )
    obs = StepObservation(requests_sent=10, status_counts={"500": 2, "200": 8}, latencies_ms=[20.0] * 10)
    return HypothesisResult(
        hypothesis=hyp,
        budget_used=Budget(),
        reset_duration_s=0.0,
        total_observation=obs,
        final_step=obs,
        step_failures=[],
        verdict="confirmed",
        verdict_reason="500 confirmed without reset",
        breaks="error",
        tested_bounds={},
        confirmation_replay=None,
        reproducer_path=None,
        reproducer=Reproducer(claim="burst", breaks="error", steps=[step]),
        duration_s=0.2,
    )


def _ctx(res: HypothesisResult, max_depth: int = 3) -> DeepenContext:
    return DeepenContext(
        round_num=2,
        max_depth=max_depth,
        max_children_per_idea=3,
        remaining_child_time_s=100.0,
        remaining_hypotheses=10,
        remaining_seconds=200.0,
        candidates=[res],
        executed=[res],
        preflight={},
        schema={"paths": {"/orders": {"post": {}}}},
        limits_text="hang: 10s",
    )


def test_never_and_fixed_depth_policies() -> None:
    res = _confirmed_burst_result()
    never = create_policy("never")
    decs, trace, _ = never.decide(_ctx(res))
    assert trace is None
    assert decs[0].action == "stop"

    fixed = create_policy("fixed_depth")
    decs2, _, _ = fixed.decide(_ctx(res))
    assert decs2[0].action == "narrow_down"
    assert len(decs2[0].children) == 3
    assert all(c.is_narrowing and c.parent_id == "rule-001" and c.depth == 1 for c in decs2[0].children)

    # Respect max_depth
    decs_cap, _, _ = fixed.decide(_ctx(res, max_depth=1))
    assert decs_cap[0].action == "stop"


def test_ai_decides_policy_and_fallback_to_fixed_depth() -> None:
    res = _confirmed_burst_result()
    good_json = json.dumps(
        {
            "decisions": [
                {
                    "parent_id": "rule-001",
                    "action": "narrow_down",
                    "reason": "test single send",
                    "children": [
                        {
                            "claim": "single POST /orders with 100 items",
                            "endpoint": {"method": "POST", "path": "/orders"},
                            "probe": {
                                "kind": "single",
                                "steps": [{"method": "POST", "path": "/orders", "json": {"items": []}}],
                            },
                        }
                    ],
                }
            ]
        }
    )
    pol = create_policy("ai_decides", ai_client=_StubAI(good_json))
    decs, trace, dropped = pol.decide(_ctx(res))
    assert trace is not None and trace.phase == "policy"
    assert not dropped
    assert decs[0].action == "narrow_down"
    assert len(decs[0].children) == 1
    assert decs[0].children[0].is_narrowing is True

    # Failure falls back cleanly to fixed_depth
    bad_pol = create_policy("ai_decides", ai_client=_StubAI("not-json", fail=True))
    fb_decs, fb_trace, fb_dropped = bad_pol.decide(_ctx(res))
    assert fb_trace is not None and fb_trace.finish_reason == "error_fallback_fixed_depth"
    assert fb_dropped
    assert fb_decs[0].policy_name == "fixed_depth"
    assert fb_decs[0].action == "narrow_down"
