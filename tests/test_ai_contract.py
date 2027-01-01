"""Tests for Stage 2B ai_contract.py (stage2-v1 review prompt and strict validator)."""

from __future__ import annotations

import json

from percuss.ai_contract import (
    CONTRACT_VERSION,
    build_review_prompt,
    validate_review_response,
)
from percuss.models import (
    BreakLimits,
    Budget,
    Endpoint,
    Hypothesis,
    HypothesisResult,
    Probe,
    Step,
    StepObservation,
)
from percuss.safety import HARD_LIMITS


def _executed_result(hid: str = "pattern-001") -> HypothesisResult:
    hyp = Hypothesis(
        id=hid,
        source="pattern",
        claim="POST /items ramp",
        endpoint=Endpoint("POST", "/items"),
        probe=Probe(
            kind="ramp",
            steps=[Step("POST", "/items", json={"items": {"$list": {"of": {"sku": "x"}, "count": "{n}"}}})],
            ramp_sizes=[10, 50, 90],
        ),
    )
    return HypothesisResult(
        hypothesis=hyp,
        budget_used=Budget(),
        reset_duration_s=0.1,
        total_observation=StepObservation(requests_sent=3),
        final_step=StepObservation(requests_sent=1),
        step_failures=[],
        verdict="not_found",
        verdict_reason="no limit broken",
        breaks=None,
        tested_bounds={"ramp_sizes_tested": [10, 50, 90]},
        confirmation_replay=None,
        reproducer_path=None,
        reproducer=None,
        duration_s=0.3,
        round=1,
    )


def _queued() -> list[Hypothesis]:
    return [
        Hypothesis(
            id="pattern-002",
            source="pattern",
            claim="POST /items burst",
            endpoint=Endpoint("POST", "/items"),
            probe=Probe(kind="burst", steps=[Step("POST", "/items", repeat=20, parallel=20)]),
        ),
        Hypothesis(
            id="rule-001",
            source="rule",
            claim="GET /health single",
            endpoint=Endpoint("GET", "/health"),
            probe=Probe(kind="single", steps=[Step("GET", "/health")]),
        ),
    ]


def test_build_review_prompt_includes_contract_and_untrusted_warning() -> None:
    prompt = build_review_prompt(
        digest={"contract_version": CONTRACT_VERSION, "round": 2, "results": []},
        limits_text="slow: median of 5 sends > 1s",
        schema={
            "paths": {
                "/quotes": {
                    "post": {
                        "description": "VERY_VERBOSE_DESCRIPTION_SHOULD_BE_STRIPPED",
                        "responses": {"200": {"description": "ok"}},
                    }
                }
            }
        },
    )
    assert CONTRACT_VERSION in prompt
    assert "UNTRUSTED DATA ONLY" in prompt
    assert "untrusted_response_snippet" in prompt
    assert "start from the parent's working 'probe'" in prompt
    assert "## Compact endpoint index" in prompt
    assert '"/quotes"' in prompt
    assert "VERY_VERBOSE_DESCRIPTION_SHOULD_BE_STRIPPED" not in prompt


def test_validate_review_response_full_checks() -> None:
    raw = {
        "stop": False,
        "stop_reason": "",
        "drop": [
            {"id": "pattern-002", "reason": "redundant"},
            {"id": "does-not-exist", "reason": "should be ignored"},
        ],
        "hypotheses": [
            # Valid child linked to pattern-001 with huge budget (clamped)
            {
                "parent_id": "pattern-001",
                "rationale": "latency climbed toward threshold",
                "claim": "POST /items turns slow above 100",
                "endpoint": {"method": "POST", "path": "/items"},
                "probe": {
                    "kind": "ramp",
                    "steps": [{"method": "POST", "path": "/items", "json": {"items": {"$list": {"of": {"sku": "x"}, "count": "{n}"}}}}],
                    "ramp_sizes": [120, 200],
                },
                "budget": {"max_requests": 99999, "max_parallel": 500},
            },
            # Bad parent_id -> dropped
            {
                "parent_id": "ghost-999",
                "claim": "invalid parent",
                "endpoint": {"method": "GET", "path": "/health"},
                "probe": {"kind": "single", "steps": [{"method": "GET", "path": "/health"}]},
            },
            # Duplicate of surviving queued rule-001 -> dropped
            {
                "parent_id": "pattern-001",
                "claim": "GET /health single",
                "endpoint": {"method": "GET", "path": "/health"},
                "probe": {"kind": "single", "steps": [{"method": "GET", "path": "/health"}]},
            },
        ],
        "order": ["ai-r2-001", "rule-001"],
    }

    decision = validate_review_response(
        "```json\n" + json.dumps(raw) + "\n```",
        round_num=2,
        executed=[_executed_result()],
        unrun_queue=_queued(),
        safety=HARD_LIMITS,
        break_limits=BreakLimits(hang_timeout_s=10.0),
    )

    assert decision.stop is False
    assert len(decision.dropped_branches) == 1
    assert decision.dropped_branches[0].id == "pattern-002"
    assert decision.dropped_branches[0].round == 2

    assert [h.id for h in decision.added_hypotheses] == ["ai-r2-001"]
    child = decision.added_hypotheses[0]
    assert child.parent_id == "pattern-001"
    assert child.round == 2
    assert child.rationale == "latency climbed toward threshold"
    assert child.budget.max_requests == 2000
    assert child.budget.max_parallel == 50

    assert [h.id for h in decision.next_queue] == ["ai-r2-001", "rule-001"]
    assert len(decision.dropped_invalid) == 2
    assert "parent_id" in decision.dropped_invalid[0].reason
    assert "duplicate of" in decision.dropped_invalid[1].reason


def test_validate_review_invalid_json_and_stop_true() -> None:
    queued = _queued()
    bad = validate_review_response("broken {{{", round_num=2, executed=[_executed_result()], unrun_queue=queued)
    assert bad.stop is False
    assert bad.next_queue == queued
    assert bad.dropped_invalid[0].index == -1

    stopped = validate_review_response(
        json.dumps({"stop": True, "stop_reason": "all high-risk paths covered"}),
        round_num=2,
        executed=[_executed_result()],
        unrun_queue=queued,
    )
    assert stopped.stop is True
    assert stopped.stop_reason == "all high-risk paths covered"
