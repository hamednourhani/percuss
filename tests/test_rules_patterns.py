"""Tests for rules.py, patterns.py, and planner.py."""

from __future__ import annotations

from percuss.models import BreakLimits
from percuss.patterns import generate_pattern_hypotheses, load_patterns
from percuss.planner import plan_hypotheses
from percuss.rules import generate_rule_hypotheses, resolve_schema
from tests.sample_service import SAMPLE_LIMITS_MD, SAMPLE_OPENAPI


def test_resolve_schema_handles_ref_and_cycle() -> None:
    root = {
        "components": {
            "schemas": {
                "Node": {
                    "type": "object",
                    "properties": {"next": {"$ref": "#/components/schemas/Node"}},
                }
            }
        }
    }
    resolved = resolve_schema({"$ref": "#/components/schemas/Node"}, root)
    assert resolved["type"] == "object"


def test_rules_and_patterns_cover_sample_openapi() -> None:
    rules = generate_rule_hypotheses(SAMPLE_OPENAPI)
    rule_ids = {h.rule_or_pattern_id for h in rules}
    assert "unbounded-array" in rule_ids
    assert "unbounded-string" in rule_ids
    assert "unpaged-list" in rule_ids
    assert "concurrent-write" in rule_ids

    patterns, raw_yaml = load_patterns()
    assert len(patterns) == 6
    pat_hyps = generate_pattern_hypotheses(SAMPLE_OPENAPI, patterns)
    pat_ids = {h.rule_or_pattern_id for h in pat_hyps}
    assert "oversized-array-neighbor" in pat_ids
    assert "deep-or-wide-nested-items" in pat_ids
    assert "huge-string-field" in pat_ids
    assert "concurrent-duplicate-write" in pat_ids
    assert "grow-then-list" in pat_ids

    plan = plan_hypotheses(
        schema=SAMPLE_OPENAPI,
        patterns=patterns,
        limits_text=SAMPLE_LIMITS_MD,
        patterns_text=raw_yaml,
        break_limits=BreakLimits(),
        max_hypotheses=20,
    )
    assert 0 < len(plan.hypotheses) <= 20
    # Pattern oversized-array-neighbor / deep-or-wide-nested-items prioritized first
    assert plan.hypotheses[0].endpoint.path == "/items"
    assert plan.hypotheses[0].source == "pattern"


def test_planner_caps_at_hard_limit() -> None:
    patterns, raw_yaml = load_patterns()
    # Create a schema with many endpoints to exceed 20 hypotheses
    many_paths = {
        f"/ep-{i}": {
            "post": {
                "requestBody": {
                    "content": {
                        "application/json": {
                            "schema": {
                                "type": "object",
                                "properties": {
                                    "items": {"type": "array", "items": {"type": "string"}},
                                    "text": {"type": "string"},
                                },
                            }
                        }
                    }
                }
            }
        }
        for i in range(15)
    }
    schema = {"openapi": "3.0.3", "paths": many_paths}
    plan_large = plan_hypotheses(
        schema=schema,
        patterns=patterns,
        limits_text=SAMPLE_LIMITS_MD,
        patterns_text=raw_yaml,
        break_limits=BreakLimits(),
        max_hypotheses=25,
    )
    assert len(plan_large.hypotheses) == 25
    assert plan_large.truncated_count > 0

    plan_small = plan_hypotheses(
        schema=schema,
        patterns=patterns,
        limits_text=SAMPLE_LIMITS_MD,
        patterns_text=raw_yaml,
        break_limits=BreakLimits(),
        max_hypotheses=5,
    )
    assert len(plan_small.hypotheses) == 5
    assert plan_small.truncated_count > plan_large.truncated_count
