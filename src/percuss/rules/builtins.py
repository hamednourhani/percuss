"""Built-in deterministic OpenAPI rules registered on DEFAULT_RULE_REGISTRY."""

from __future__ import annotations

from typing import Any

from percuss.models import Budget, Endpoint, Hypothesis, Probe, Step
from percuss.rules.boundary import BoundaryValuesRule, DateRangeCrossFieldRule
from percuss.rules.contention import SameResourceContentionRule, SetupMixedConcurrencyRule, TransferDeadlockRule
from percuss.rules.lifecycle import LifecycleRule
from percuss.rules.pagination import DeepPaginationRule
from percuss.rules.references import ReferenceArrayRule
from percuss.rules.registry import RuleRegistry
from percuss.rules.search import WildcardSearchRule
from percuss.rules.workloads import MixedConcurrencyRule, RepeatedOperationsRule, SustainedLoadRule


class UnboundedArrayRule:
    id = "unbounded-array"
    category = "arrays"

    def apply(self, findings: list[dict[str, Any]], schema: dict[str, Any]) -> list[Hypothesis]:
        out: list[Hypothesis] = []
        for f in findings:
            if f["kind"] != "unbounded_array":
                continue
            method, path, field_name = f["method"], f["path"], f["field"]
            max_items = f.get("max_items")
            if isinstance(max_items, int) and max_items > 0:
                sizes = sorted({s for s in (10, 100, 1000, 10000) if s <= max_items} | {max_items})
                claim = f"{method} {path} array field '{field_name}' allows large maxItems={max_items}"
            else:
                sizes = [10, 100, 1000, 10000]
                claim = f"{method} {path} array field '{field_name}' has no maxItems"
            out.append(
                Hypothesis(
                    id="",
                    source="rule",
                    rule_or_pattern_id=self.id,
                    field_or_param=field_name,
                    claim=claim,
                    endpoint=Endpoint(method, path, template=f.get("raw_path", "")),
                    probe=Probe(
                        kind="ramp",
                        steps=[Step(method=method, path=path, query=f["query"], json=f["json"])],
                        ramp_sizes=sizes,
                    ),
                    budget=Budget(max_requests=50, max_parallel=1),
                )
            )
        return out


class UnboundedStringRule:
    id = "unbounded-string"
    category = "strings"

    def apply(self, findings: list[dict[str, Any]], schema: dict[str, Any]) -> list[Hypothesis]:
        out: list[Hypothesis] = []
        for f in findings:
            if f["kind"] != "unbounded_string":
                continue
            method, path, field_name = f["method"], f["path"], f["field"]
            out.append(
                Hypothesis(
                    id="",
                    source="rule",
                    rule_or_pattern_id=self.id,
                    field_or_param=field_name,
                    claim=f"{method} {path} string field '{field_name}' has no maxLength",
                    endpoint=Endpoint(method, path, template=f.get("raw_path", "")),
                    probe=Probe(
                        kind="ramp",
                        steps=[Step(method=method, path=path, query=f["query"], json=f["json"])],
                        ramp_sizes=[100, 1000, 10000, 100000],
                    ),
                    budget=Budget(max_requests=50, max_parallel=1),
                )
            )
        return out


class UnboundedLimitNumberRule:
    id = "unbounded-limit-number"
    category = "pagination"

    def apply(self, findings: list[dict[str, Any]], schema: dict[str, Any]) -> list[Hypothesis]:
        out: list[Hypothesis] = []
        for f in findings:
            if f["kind"] != "unbounded_limit_number":
                continue
            method, path, field_name = f["method"], f["path"], f["field"]
            out.append(
                Hypothesis(
                    id="",
                    source="rule",
                    rule_or_pattern_id=self.id,
                    field_or_param=field_name,
                    claim=f"{method} {path} numeric field '{field_name}' has no maximum",
                    endpoint=Endpoint(method, path, template=f.get("raw_path", "")),
                    probe=Probe(
                        kind="ramp",
                        steps=[Step(method=method, path=path, query=f["query"], json=f["json"])],
                        ramp_sizes=[10, 100, 1000, 10000],
                    ),
                    budget=Budget(max_requests=50, max_parallel=1),
                )
            )
        return out


class UnpagedListRule:
    id = "unpaged-list"
    category = "pagination"

    def apply(self, findings: list[dict[str, Any]], schema: dict[str, Any]) -> list[Hypothesis]:
        out: list[Hypothesis] = []
        for f in findings:
            if f["kind"] != "unpaged_list":
                continue
            method, path = f["method"], f["path"]
            if f.get("post_path") is not None:
                probe = Probe(
                    kind="sequence",
                    steps=[
                        Step(
                            method="POST",
                            path=f["post_path"],
                            json=f["post_json"] or {},
                            repeat=200,
                            parallel=5,
                        ),
                        Step(method="GET", path=path, query=f["query"]),
                    ],
                )
                budget = Budget(max_requests=250, max_parallel=5)
            else:
                probe = Probe(
                    kind="single",
                    steps=[Step(method="GET", path=path, query=f["query"])],
                )
                budget = Budget(max_requests=10, max_parallel=1)
            out.append(
                Hypothesis(
                    id="",
                    source="rule",
                    rule_or_pattern_id=self.id,
                    field_or_param="",
                    claim=f"{method} {path} returns a list without pagination parameters",
                    endpoint=Endpoint(method, path, template=f.get("raw_path", "")),
                    probe=probe,
                    budget=budget,
                )
            )
        return out


class ConcurrentWriteRule:
    id = "concurrent-write"
    category = "concurrency"

    def apply(self, findings: list[dict[str, Any]], schema: dict[str, Any]) -> list[Hypothesis]:
        out: list[Hypothesis] = []
        for f in findings:
            if f["kind"] != "write":
                continue
            method, path = f["method"], f["path"]
            out.append(
                Hypothesis(
                    id="",
                    source="rule",
                    rule_or_pattern_id=self.id,
                    field_or_param="",
                    claim=f"{method} {path} under 20 concurrent requests",
                    endpoint=Endpoint(method, path, template=f.get("raw_path", "")),
                    probe=Probe(
                        kind="burst",
                        steps=[
                            Step(
                                method=method,
                                path=path,
                                query=f["query"],
                                json=f["json"],
                                repeat=20,
                                parallel=20,
                            )
                        ],
                    ),
                    budget=Budget(max_requests=25, max_parallel=20),
                )
            )
        return out


DEFAULT_RULE_REGISTRY = RuleRegistry(
    rules=[
        UnboundedArrayRule(),
        UnboundedStringRule(),
        UnboundedLimitNumberRule(),
        UnpagedListRule(),
        ConcurrentWriteRule(),
        DateRangeCrossFieldRule(),
        LifecycleRule(),
        DeepPaginationRule(),
        MixedConcurrencyRule(),
        RepeatedOperationsRule(),
        SustainedLoadRule(),
        BoundaryValuesRule(),
        WildcardSearchRule(),
        SameResourceContentionRule(),
        SetupMixedConcurrencyRule(),
        TransferDeadlockRule(),
        ReferenceArrayRule(),
    ]
)
