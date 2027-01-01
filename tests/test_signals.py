"""Tests for Stage 2A signals.py, curve telemetry, and snippet sanitization."""

from __future__ import annotations

from percuss.models import (
    Endpoint,
    Hypothesis,
    HypothesisResult,
    Probe,
    Step,
    StepObservation,
    Budget,
)
from percuss.safety import sanitize_response_snippet
from percuss.signals import (
    build_review_digest,
    compute_curve_growth,
    extract_endpoint_universe,
)


def test_sanitize_response_snippet_strips_controls_and_truncates() -> None:
    raw = b'{"error":\n\t"limit must be <= 200\x00\x07"}\n' + b"x" * 300
    cleaned = sanitize_response_snippet(raw, max_chars=200)
    assert len(cleaned) == 200
    assert "\n" not in cleaned
    assert "\t" not in cleaned
    assert "\x00" not in cleaned
    assert "limit must be <= 200" in cleaned


def test_compute_curve_growth() -> None:
    curve = [
        {"size": 10, "status": {"200": 1}, "median_ms": 5.0},
        {"size": 1000, "status": {"200": 1}, "median_ms": 70.0},
    ]
    assert compute_curve_growth(curve) == 14.0
    assert compute_curve_growth([{"size": 10, "median_ms": 5.0}]) is None
    assert compute_curve_growth([{"step": 0, "median_ms": 5.0}, {"step": 1, "median_ms": 50.0}]) is None


def test_build_review_digest_and_extensible_extractors() -> None:
    schema = {
        "paths": {
            "/quotes": {"post": {}},
            "/depots": {"get": {}},
            "/reports/daily": {"get": {}},
        }
    }
    assert extract_endpoint_universe(schema) == [
        "GET /depots",
        "GET /reports/daily",
        "POST /quotes",
    ]

    h1 = Hypothesis(
        id="pattern-001",
        source="pattern",
        claim="POST /quotes ramp",
        endpoint=Endpoint("POST", "/quotes"),
        probe=Probe(kind="ramp", steps=[Step("POST", "/quotes")], ramp_sizes=[10, 1000]),
    )
    res1 = HypothesisResult(
        hypothesis=h1,
        budget_used=Budget(),
        reset_duration_s=0.1,
        total_observation=StepObservation(requests_sent=2),
        final_step=StepObservation(requests_sent=1),
        step_failures=[],
        verdict="not_found",
        verdict_reason="no limit broken",
        breaks=None,
        tested_bounds={"ramp_sizes_tested": [10, 1000]},
        confirmation_replay=None,
        reproducer_path=None,
        reproducer=None,
        duration_s=0.2,
        round=1,
        curve=[
            {"size": 10, "status": {"200": 1}, "median_ms": 3.0},
            {"size": 1000, "status": {"200": 1}, "median_ms": 45.0},
        ],
        untrusted_response_snippet="line1\nline2\x00" + "z" * 250,
    )
    queued = [
        Hypothesis(
            id="rule-001",
            source="rule",
            claim="GET /depots unpaged",
            endpoint=Endpoint("GET", "/depots"),
            probe=Probe(kind="single", steps=[Step("GET", "/depots")]),
        )
    ]

    digest = build_review_digest(
        round_num=2,
        max_rounds=3,
        hypotheses_left=12,
        seconds_left=450.0,
        batch_limit=6,
        schema=schema,
        executed=[res1],
        unrun_queue=queued,
        extra_extractors={"custom_count": lambda items: {"total": len(items)}},
    )

    assert digest["contract_version"] == "stage2-v1"
    assert digest["round"] == 2
    assert digest["coverage"]["tested_endpoints"] == ["POST /quotes"]
    assert digest["coverage"]["untested_endpoints"] == ["GET /depots", "GET /reports/daily"]
    assert digest["results"][0]["curve_growth_ratio"] == 15.0
    assert digest["results"][0]["probe"]["kind"] == "ramp"
    assert digest["results"][0]["tested_bounds"] == {"ramp_sizes_tested": [10, 1000]}
    assert len(digest["results"][0]["untrusted_response_snippet"]) == 200
    assert "\n" not in digest["results"][0]["untrusted_response_snippet"]
    assert digest["unrun_queue"][0]["id"] == "rule-001"
    assert digest["extra_signals"] == {"custom_count": {"total": 1}}
