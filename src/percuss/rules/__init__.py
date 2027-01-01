"""Modular OpenAPI rules package (preserving backwards-compatible imports)."""

from __future__ import annotations

from typing import Any

from percuss.models import Hypothesis
from percuss.rules.builtins import DEFAULT_RULE_REGISTRY
from percuss.rules.openapi import generate_schema_findings, resolve_schema, synthesize_sample
from percuss.rules.registry import Rule, RuleRegistry

__all__ = [
    "DEFAULT_RULE_REGISTRY",
    "Rule",
    "RuleRegistry",
    "generate_rule_hypotheses",
    "generate_schema_findings",
    "resolve_schema",
    "synthesize_sample",
]


def generate_rule_hypotheses(
    schema: dict[str, Any],
    registry: RuleRegistry | None = None,
    *,
    enabled: dict[str, bool] | None = None,
    rule_settings: dict[str, dict[str, Any]] | None = None,
) -> list[Hypothesis]:
    """Emit ``source='rule'`` hypotheses using ``registry`` (defaults to built-in rules)."""
    active = registry if registry is not None else DEFAULT_RULE_REGISTRY
    return active.generate(schema, enabled=enabled, rule_settings=rule_settings)
