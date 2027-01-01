"""Tests for ai_planner.py validation, OpenAI-compatible client, and prompt building."""

from __future__ import annotations

import json

import httpx

from percuss.ai_planner import (
    AIPlanContext,
    OpenAICompatibleClient,
    validate_and_merge_ai_plan,
)
from percuss.models import BreakLimits, Endpoint, Hypothesis, Probe, Step
from percuss.safety import HARD_LIMITS


def _baseline() -> list[Hypothesis]:
    return [
        Hypothesis(
            id="pattern-001",
            source="pattern",
            claim="POST /items array ramp",
            endpoint=Endpoint("POST", "/items"),
            probe=Probe(kind="ramp", steps=[Step(method="POST", path="/items")], ramp_sizes=[10, 100]),
        ),
        Hypothesis(
            id="rule-001",
            source="rule",
            claim="GET /health single",
            endpoint=Endpoint("GET", "/health"),
            probe=Probe(kind="single", steps=[Step(method="GET", path="/health")]),
        ),
    ]


def test_validate_and_merge_accepts_valid_and_drops_invalid() -> None:
    raw = {
        "order": ["ai-001", "unknown-id", "pattern-001", "ai-001"],
        "hypotheses": [
            # ai-001: valid sequence with huge requested budget (should be clamped!)
            {
                "claim": "create records then GET /records slows down",
                "endpoint": {"method": "GET", "path": "/records"},
                "probe": {
                    "kind": "sequence",
                    "steps": [
                        {"method": "POST", "path": "/records", "json": {"name": "r-{i}"}, "repeat": 4, "save": {"tid": "/id"}},
                        {"method": "GET", "path": "/records"},
                    ],
                    "ramp_sizes": [],
                },
                "budget": {"max_requests": 99999, "max_parallel": 500, "max_payload_bytes": 999999999, "timeout_s": 500},
            },
            # index 1: invalid probe kind -> dropped
            {
                "claim": "bad kind",
                "endpoint": {"method": "GET", "path": "/health"},
                "probe": {"kind": "fuzz", "steps": [{"method": "GET", "path": "/health"}]},
            },
            # index 2: non-relative path -> dropped
            {
                "claim": "ssrf path",
                "endpoint": {"method": "GET", "path": "http://evil.com/steal"},
                "probe": {"kind": "single", "steps": [{"method": "GET", "path": "http://evil.com/steal"}]},
            },
            # index 3: > 5 steps -> dropped
            {
                "claim": "too many steps",
                "endpoint": {"method": "GET", "path": "/health"},
                "probe": {
                    "kind": "sequence",
                    "steps": [{"method": "GET", "path": "/health"}] * 6,
                },
            },
            # index 4: ramp missing ramp_sizes -> dropped
            {
                "claim": "empty ramp",
                "endpoint": {"method": "POST", "path": "/items"},
                "probe": {"kind": "ramp", "steps": [{"method": "POST", "path": "/items"}], "ramp_sizes": []},
            },
        ],
    }

    merged, dropped = validate_and_merge_ai_plan(
        "```json\n" + json.dumps(raw) + "\n```",
        _baseline(),
        safety=HARD_LIMITS,
        break_limits=BreakLimits(hang_timeout_s=10.0),
    )

    assert [h.id for h in merged] == ["ai-001", "pattern-001", "rule-001"]
    assert merged[0].budget.max_requests == 2000
    assert merged[0].budget.max_parallel == 50
    assert merged[0].budget.max_payload_bytes == 5 * 1024 * 1024
    assert merged[0].budget.timeout_s == 10.0

    assert len(dropped) == 4
    assert [d.index for d in dropped] == [1, 2, 3, 4]


def test_validate_invalid_json_falls_back_to_baseline() -> None:
    baseline = _baseline()
    merged, dropped = validate_and_merge_ai_plan("not json at all {{{", baseline)
    assert merged == baseline
    assert len(dropped) == 1
    assert dropped[0].index == -1
    assert "invalid JSON" in dropped[0].reason


def test_openai_compatible_client_mock_transport() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("Authorization")
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "model": "deepseek-flash",
                "choices": [{"message": {"content": '{"order": [], "hypotheses": []}'}}],
                "usage": {"prompt_tokens": 120, "completion_tokens": 30, "total_tokens": 150, "cost": 0.0005},
            },
        )

    client = OpenAICompatibleClient(
        api_base_url="https://api.deepseek.com/v1/",
        api_key="sk-super-secret-value",
        model="deepseek-flash",
        transport=httpx.MockTransport(handler),
    )
    resp = client.propose(
        AIPlanContext(
            prompt="hello planner",
            schema={},
            limits_text="",
            patterns_text="",
            existing_hypotheses=[],
            max_hypotheses=20,
        )
    )

    assert captured["url"] == "https://api.deepseek.com/v1/chat/completions"
    assert captured["auth"] == "Bearer sk-super-secret-value"
    assert captured["body"]["model"] == "deepseek-flash"
    assert resp.model == "deepseek-flash"
    assert resp.tokens == {"input": 120, "output": 30, "total": 150}
    assert resp.cost_usd == 0.0005
    assert "sk-super-secret-value" not in resp.content


def test_validate_drops_duplicate_ai_proposals() -> None:
    raw = {
        "order": ["ai-001", "ai-002", "pattern-001"],
        "hypotheses": [
            # Exact claim duplicate of pattern-001
            {
                "claim": "  POST /items array ramp  ",
                "endpoint": {"method": "POST", "path": "/items"},
                "probe": {
                    "kind": "ramp",
                    "steps": [{"method": "POST", "path": "/items", "json": {"x": "{n}"}}],
                    "ramp_sizes": [10, 50],
                },
            },
            # Exact probe duplicate of rule-001 with different claim
            {
                "claim": "different wording for identical GET /health probe",
                "endpoint": {"method": "GET", "path": "/health"},
                "probe": {
                    "kind": "single",
                    "steps": [{"method": "GET", "path": "/health"}],
                    "ramp_sizes": [],
                },
            },
            # Genuinely new hypothesis -> kept
            {
                "claim": "unique burst on /health",
                "endpoint": {"method": "GET", "path": "/health"},
                "probe": {
                    "kind": "burst",
                    "steps": [{"method": "GET", "path": "/health", "repeat": 5, "parallel": 5}],
                },
            },
        ],
    }
    merged, dropped = validate_and_merge_ai_plan(json.dumps(raw), _baseline())
    assert [h.id for h in merged] == ["pattern-001", "rule-001", "ai-003"]
    assert len(dropped) == 2
    assert dropped[0].index == 0 and "duplicate of" in dropped[0].reason and "pattern-001" in dropped[0].reason
    assert dropped[1].index == 1 and "duplicate of" in dropped[1].reason and "rule-001" in dropped[1].reason
