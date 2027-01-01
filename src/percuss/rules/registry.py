"""Pluggable Rule protocol and RuleRegistry for modular hypothesis generation."""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Protocol

from percuss.models import Hypothesis
from percuss.rules.openapi import generate_schema_findings


class Rule(Protocol):
    """Single modular schema rule producing zero or more baseline hypotheses."""

    id: str
    category: str

    def apply(self, findings: list[dict[str, Any]], schema: dict[str, Any]) -> list[Hypothesis]: ...


class RuleRegistry:
    """Registry holding pluggable rules so new rule families add without editing a monolith."""

    def __init__(self, rules: list[Rule] | None = None) -> None:
        self._rules: list[Rule] = []
        if rules:
            for rule in rules:
                self.register(rule)

    def register(self, rule: Rule) -> None:
        if any(existing.id == rule.id for existing in self._rules):
            raise ValueError(f"Rule with id {rule.id!r} is already registered")
        self._rules.append(rule)

    def list_rules(self) -> list[Rule]:
        return list(self._rules)

    def generate(
        self,
        schema: dict[str, Any],
        *,
        enabled: dict[str, bool] | None = None,
        rule_settings: dict[str, dict[str, Any]] | None = None,
    ) -> list[Hypothesis]:
        """Run enabled registered rules against ``schema`` and assign sequential ``rule-NNN`` IDs."""
        findings = generate_schema_findings(schema)
        raw_hypotheses: list[Hypothesis] = []
        for rule in self._rules:
            if enabled is not None and enabled.get(rule.id, True) is False:
                continue
            active_rule: Any = rule
            if rule_settings and rule.id in rule_settings and hasattr(rule, "with_settings"):
                active_rule = rule.with_settings(rule_settings[rule.id])
            raw_hypotheses.extend(active_rule.apply(findings, schema))
        return [
            replace(hyp, id=f"rule-{idx:03d}")
            for idx, hyp in enumerate(raw_hypotheses, start=1)
        ]
