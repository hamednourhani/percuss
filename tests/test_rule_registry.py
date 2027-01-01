"""Tests for modular rules/ package and RuleRegistry."""

from __future__ import annotations

from typing import Any

import pytest

from percuss.models import Endpoint, Hypothesis, Probe, Step
from percuss.rules import DEFAULT_RULE_REGISTRY, RuleRegistry, generate_rule_hypotheses
from tests.sample_service import SAMPLE_OPENAPI


class CustomPingRule:
    id = "custom-ping"
    category = "custom"

    def apply(self, findings: list[dict[str, Any]], schema: dict[str, Any]) -> list[Hypothesis]:
        return [
            Hypothesis(
                id="",
                source="rule",
                rule_or_pattern_id=self.id,
                claim="custom health check",
                endpoint=Endpoint("GET", "/health"),
                probe=Probe(kind="single", steps=[Step("GET", "/health")]),
            )
        ]


def test_default_rule_registry_has_all_builtins() -> None:
    ids = [r.id for r in DEFAULT_RULE_REGISTRY.list_rules()]
    assert ids == [
        "unbounded-array",
        "unbounded-string",
        "unbounded-limit-number",
        "unpaged-list",
        "concurrent-write",
        "date-range-cross-field",
        "lifecycle",
        "deep-pagination",
        "mixed-concurrency",
        "repeated-operations",
        "sustained-load",
        "boundary-values",
        "wildcard-search",
        "same-resource-contention",
        "setup-mixed-concurrency",
        "transfer-deadlock",
        "reference-array",
    ]
    hyps = generate_rule_hypotheses(SAMPLE_OPENAPI)
    assert hyps
    assert hyps[0].id == "rule-001"


def test_custom_rule_registration_and_duplicate_guard() -> None:
    reg = RuleRegistry()
    reg.register(CustomPingRule())
    hyps = reg.generate(SAMPLE_OPENAPI)
    assert len(hyps) == 1
    assert hyps[0].id == "rule-001"
    assert hyps[0].rule_or_pattern_id == "custom-ping"

    with pytest.raises(ValueError, match="already registered"):
        reg.register(CustomPingRule())
