"""Tests for compact schema_index.py summaries."""

from __future__ import annotations

from percuss.models import Endpoint, Hypothesis, Probe, Step
from percuss.schema_index import (
    build_endpoint_index,
    summarize_baseline_coverage,
    summarize_patterns_catalog,
)


def test_build_endpoint_index_preserves_constraints_and_strips_descriptions() -> None:
    schema = {
        "components": {
            "schemas": {
                "Item": {
                    "type": "object",
                    "description": "Verbose component doc",
                    "required": ["sku"],
                    "properties": {
                        "sku": {"type": "string", "maxLength": 32, "description": "SKU doc"},
                    },
                }
            }
        },
        "paths": {
            "/orders/{id}": {
                "parameters": [
                    {"name": "id", "in": "path", "required": True, "schema": {"type": "string"}}
                ],
                "post": {
                    "description": "LONG_PROSE_REMOVED",
                    "parameters": [
                        {
                            "name": "limit",
                            "in": "query",
                            "schema": {"type": "integer", "minimum": 1, "maximum": 100},
                        }
                    ],
                    "requestBody": {
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["items"],
                                    "properties": {
                                        "items": {
                                            "type": "array",
                                            "items": {"$ref": "#/components/schemas/Item"},
                                        }
                                    },
                                }
                            }
                        }
                    },
                    "responses": {"201": {"description": "created"}, "400": {"description": "bad"}},
                },
            }
        },
    }

    index = build_endpoint_index(schema)
    assert len(index) == 1
    ep = index[0]
    assert ep["method"] == "POST"
    assert ep["path"] == "/orders/{id}"
    assert ep["path_params"] == [{"name": "id", "required": True, "type": "string"}]
    assert ep["query_params"] == [{"name": "limit", "type": "integer", "minimum": 1, "maximum": 100}]
    assert ep["body"]["properties"]["items"]["items"]["properties"]["sku"]["maxLength"] == 32
    assert ep["responses"] == ["201", "400"]
    assert "LONG_PROSE_REMOVED" not in str(index)
    assert "Verbose component doc" not in str(index)


def test_summarize_baseline_coverage_and_patterns() -> None:
    hyps = [
        Hypothesis(
            id="pattern-001",
            source="pattern",
            rule_or_pattern_id="oversized-array-neighbor",
            field_or_param="items",
            claim="items ramp",
            endpoint=Endpoint("POST", "/items"),
            probe=Probe("ramp", [Step("POST", "/items")], ramp_sizes=[10, 100]),
        ),
        Hypothesis(
            id="pattern-002",
            source="pattern",
            rule_or_pattern_id="concurrent-duplicate-write",
            field_or_param="",
            claim="items burst",
            endpoint=Endpoint("POST", "/items"),
            probe=Probe("burst", [Step("POST", "/items", repeat=20, parallel=20)]),
        ),
    ]
    cov = summarize_baseline_coverage(hyps)
    assert len(cov) == 1
    assert cov[0]["endpoint"] == "POST /items"
    assert [c["id"] for c in cov[0]["covered_by"]] == ["pattern-001", "pattern-002"]

    yaml_text = """
patterns:
  - id: oversized-array-neighbor
    match: has_unbounded_array
    probe_kind: ramp
    title: Oversized array
    description: Very long prose omitted
"""
    pats = summarize_patterns_catalog(yaml_text)
    assert pats == [
        {
            "id": "oversized-array-neighbor",
            "match": "has_unbounded_array",
            "probe_kind": "ramp",
            "title": "Oversized array",
        }
    ]
