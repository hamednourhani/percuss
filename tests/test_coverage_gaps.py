"""Tests covering BL-7 through BL-14 (ADR 0004)."""

from __future__ import annotations

import argparse
import io
import json
import time
from pathlib import Path

from percuss.ai_contract import build_planner_prompt, validate_and_merge_ai_plan
from percuss.cli import execute_run
from percuss.ledger import read_ledger
from percuss.limits import parse_limits_text
from percuss.models import BreakLimits, Budget, Endpoint, Hypothesis, Probe, Reproducer, Step
from percuss.patterns import load_patterns
from percuss.planner import deduplicate_and_order_baseline, interleave_by_endpoint
from percuss.rules import generate_rule_hypotheses
from percuss.runner import Runner, curve_is_rising
from percuss.safety import HARD_LIMITS
from percuss.signals import compute_curve_growth
from tests.sample_service import SAMPLE_LIMITS_MD, SampleService


# ---------------------------------------------------------------------------
# BL-7: Adaptive ramp escalation
# ---------------------------------------------------------------------------

def test_bl7_curve_is_rising_and_adaptive_ramp_auto_extends() -> None:
    assert curve_is_rising([{"size": 10, "median_ms": 2.0}, {"size": 40, "median_ms": 30.0}])
    assert not curve_is_rising([{"size": 10, "median_ms": 2.0}, {"size": 40, "median_ms": 5.0}])
    assert not curve_is_rising([{"size": 10, "median_ms": 2.0}])

    limits = BreakLimits(hang_timeout_s=2.0, slow_threshold_s=0.10, slow_samples=5)
    # 10 items -> ~10ms, 40 items -> ~40ms (4x, wait: use 10 and 60 -> 6x and >= 20ms -> auto-extends to 240 -> ~240ms -> slow!)
    with SampleService(linear_sleep_per_item_s=0.001, error_array_threshold=10000) as svc:
        with Runner(
            base_url=svc.base_url,
            limits=limits,
            reset_cmd=svc.reset_cmd,
            deadline=time.monotonic() + 30.0,
        ) as runner:
            res = runner.run_hypothesis(
                Hypothesis(
                    id="hyp-bl7",
                    source="rule",
                    claim="POST /items scales past initial ramp",
                    endpoint=Endpoint("POST", "/items"),
                    probe=Probe(
                        kind="ramp",
                        steps=[
                            Step(
                                method="POST",
                                path="/items",
                                json={"items": {"$list": {"of": {"sku": "x"}, "count": "{n}"}}},
                            )
                        ],
                        ramp_sizes=[10, 60],
                    ),
                )
            )
    assert res.verdict == "confirmed"
    assert res.breaks == "slow"
    assert res.tested_bounds["auto_extended"] >= 1
    assert 240 in res.tested_bounds["ramp_sizes_tested"]


# ---------------------------------------------------------------------------
# BL-8: Lower-boundary & cross-field rules
# ---------------------------------------------------------------------------

def test_bl8_boundary_and_date_range_cross_field_rules() -> None:
    schema = {
        "paths": {
            "/reports/daily": {
                "get": {
                    "parameters": [
                        {"name": "from", "in": "query", "schema": {"type": "string", "format": "date"}},
                        {"name": "to", "in": "query", "schema": {"type": "string", "format": "date"}},
                        {"name": "interval_minutes", "in": "query", "schema": {"type": "integer", "minimum": 1}},
                    ]
                }
            },
            "/orders": {
                "post": {
                    "requestBody": {
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "properties": {
                                        "qty": {"type": "integer", "minimum": 0},
                                        "items": {"type": "array", "items": {"type": "string"}},
                                        "note": {"type": "string"},
                                    },
                                }
                            }
                        }
                    }
                }
            },
        }
    }
    hyps = generate_rule_hypotheses(schema)
    cross = [h for h in hyps if h.rule_or_pattern_id == "date-range-cross-field"]
    assert len(cross) == 1
    q = cross[0].probe.steps[0].query
    assert q["from"] == "1970-01-01"
    assert q["to"] == "9999-12-31"
    assert q["interval_minutes"] == 1

    boundaries = [h for h in hyps if h.rule_or_pattern_id == "boundary-values"]
    assert any(h.probe.steps[0].json.get("items") == [] for h in boundaries)
    assert any(h.probe.steps[0].json.get("qty") == 0 for h in boundaries)
    assert any(h.probe.steps[0].query.get("interval_minutes") == 1 for h in boundaries)


# ---------------------------------------------------------------------------
# BL-9: Deep pagination rule
# ---------------------------------------------------------------------------

def test_bl9_deep_pagination_rule() -> None:
    schema = {
        "paths": {
            "/orders": {
                "post": {
                    "requestBody": {
                        "content": {
                            "application/json": {
                                "schema": {"type": "object", "properties": {"name": {"type": "string"}}}
                            }
                        }
                    }
                },
                "get": {
                    "parameters": [
                        {"name": "offset", "in": "query", "schema": {"type": "integer"}},
                        {"name": "limit", "in": "query", "schema": {"type": "integer", "maximum": 200}},
                    ]
                },
            }
        }
    }
    hyps = [h for h in generate_rule_hypotheses(schema) if h.rule_or_pattern_id == "deep-pagination"]
    assert len(hyps) == 2
    ramp = next(h for h in hyps if h.probe.kind == "ramp")
    seq = next(h for h in hyps if h.probe.kind == "sequence")
    assert ramp.probe.steps[0].query["limit"] == 200
    assert ramp.probe.steps[0].query["offset"] == "{n}"
    assert seq.probe.steps[0].method == "POST"
    assert seq.probe.steps[1].query["limit"] == 200
    assert seq.probe.steps[1].query["offset"] == 150


# ---------------------------------------------------------------------------
# BL-10: Lifecycle workflow rule & execution
# ---------------------------------------------------------------------------

def test_bl10_lifecycle_rule_and_execution() -> None:
    schema = {
        "paths": {
            "/records": {
                "post": {
                    "requestBody": {
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["name"],
                                    "properties": {"name": {"type": "string"}},
                                }
                            }
                        }
                    },
                    "responses": {
                        "201": {
                            "content": {
                                "application/json": {
                                    "schema": {"type": "object", "properties": {"id": {"type": "integer"}}}
                                }
                            }
                        }
                    },
                }
            },
            "/records/{id}": {
                "patch": {
                    "requestBody": {
                        "content": {
                            "application/json": {
                                "schema": {"type": "object", "properties": {"name": {"type": "string"}}}
                            }
                        }
                    }
                },
                "delete": {},
                "get": {},
            },
        }
    }
    hyps = [h for h in generate_rule_hypotheses(schema) if h.rule_or_pattern_id == "lifecycle"]
    assert len(hyps) == 1
    lc = hyps[0]
    assert [s.method for s in lc.probe.steps] == ["POST", "PATCH", "DELETE", "GET"]
    assert lc.probe.steps[0].save == {"tid": "/id"}

    # Execute against SampleService: read-after-delete returns expected 404 -> not_found (D4 #1)
    limits = parse_limits_text(SAMPLE_LIMITS_MD)
    with SampleService() as svc:
        with Runner(
            base_url=svc.base_url,
            limits=limits,
            reset_cmd=svc.reset_cmd,
            deadline=time.monotonic() + 30.0,
        ) as runner:
            res = runner.run_hypothesis(lc)
    assert res.verdict == "not_found"
    assert res.total_observation.requests_sent == 4


# ---------------------------------------------------------------------------
# BL-11: Repeated operations & quartile drift curve + dedupe preservation
# ---------------------------------------------------------------------------

def test_bl11_repeated_operations_quartile_curve_and_dedupe() -> None:
    limits = parse_limits_text(SAMPLE_LIMITS_MD)
    with SampleService() as svc:
        with Runner(
            base_url=svc.base_url,
            limits=limits,
            reset_cmd=svc.reset_cmd,
            deadline=time.monotonic() + 30.0,
        ) as runner:
            res = runner.run_hypothesis(
                Hypothesis(
                    id="hyp-rep",
                    source="rule",
                    rule_or_pattern_id="repeated-operations",
                    claim="24 sequential GET /health",
                    endpoint=Endpoint("GET", "/health"),
                    probe=Probe(kind="burst", steps=[Step("GET", "/health", repeat=24, parallel=1)]),
                    budget=Budget(max_requests=30, max_parallel=1),
                )
            )
    quartiles = [p for p in res.curve if "quartile" in p]
    assert len(quartiles) == 4
    assert [p["quartile"] for p in quartiles] == [1, 2, 3, 4]
    assert compute_curve_growth(res.curve) is not None

    # Dedupe must NOT let concurrent-duplicate-write overwrite repeated-operations
    rep = Hypothesis(
        id="rule-001",
        source="rule",
        rule_or_pattern_id="repeated-operations",
        claim="seq repeat",
        endpoint=Endpoint("POST", "/items"),
        probe=Probe("burst", [Step("POST", "/items", repeat=100, parallel=1)]),
    )
    pat = Hypothesis(
        id="pattern-001",
        source="pattern",
        rule_or_pattern_id="concurrent-duplicate-write",
        claim="conc burst",
        endpoint=Endpoint("POST", "/items"),
        probe=Probe("burst", [Step("POST", "/items", repeat=20, parallel=20)]),
    )
    merged = deduplicate_and_order_baseline([rep], [pat])
    ids = {h.rule_or_pattern_id for h in merged}
    assert "repeated-operations" in ids
    assert "concurrent-duplicate-write" in ids


# ---------------------------------------------------------------------------
# BL-12: mixed probe & concurrent reproducer replay + AI validation
# ---------------------------------------------------------------------------

def test_bl12_mixed_probe_and_concurrent_reproducer() -> None:
    limits = parse_limits_text(SAMPLE_LIMITS_MD)
    with SampleService(race_error=True) as svc:
        with Runner(
            base_url=svc.base_url,
            limits=limits,
            reset_cmd=svc.reset_cmd,
            deadline=time.monotonic() + 30.0,
        ) as runner:
            res = runner.run_hypothesis(
                Hypothesis(
                    id="hyp-mixed",
                    source="rule",
                    rule_or_pattern_id="mixed-concurrency",
                    claim="concurrent write + read on /race",
                    endpoint=Endpoint("GET", "/race"),
                    probe=Probe(
                        kind="mixed",
                        steps=[
                            Step("POST", "/race", json={"name": "r-{i}"}, repeat=6, parallel=3),
                            Step("GET", "/race", repeat=6, parallel=3),
                        ],
                    ),
                    budget=Budget(max_requests=20, max_parallel=6),
                )
            )
            assert res.verdict == "confirmed"
            assert res.breaks == "error"
            assert res.reproducer is not None
            assert res.reproducer.mode == "concurrent"

            # Round-trip reproducer JSON and replay standalone
            repro = Reproducer.from_dict(json.loads(json.dumps(res.reproducer.to_dict())))
            assert repro.mode == "concurrent"
            replay_obs = runner.replay(repro)
            assert int(replay_obs.status_counts.get("500", 0)) > 0

    # AI validation rejects mixed probe with < 2 steps
    _, dropped = validate_and_merge_ai_plan(
        json.dumps(
            {
                "hypotheses": [
                    {
                        "claim": "bad mixed",
                        "endpoint": {"method": "GET", "path": "/race"},
                        "probe": {"kind": "mixed", "steps": [{"method": "GET", "path": "/race"}]},
                    }
                ]
            }
        ),
        [],
        safety=HARD_LIMITS,
    )
    assert len(dropped) == 1
    assert "at least 2 steps" in dropped[0].reason


# ---------------------------------------------------------------------------
# BL-13: soak probe, slice curve, reproducer replay & duration clamping
# ---------------------------------------------------------------------------

def test_bl13_soak_probe_and_duration_clamp() -> None:
    limits = parse_limits_text(SAMPLE_LIMITS_MD)
    with SampleService(soak_fail_after=5) as svc:
        with Runner(
            base_url=svc.base_url,
            limits=limits,
            reset_cmd=svc.reset_cmd,
            deadline=time.monotonic() + 30.0,
        ) as runner:
            res = runner.run_hypothesis(
                Hypothesis(
                    id="hyp-soak",
                    source="rule",
                    rule_or_pattern_id="sustained-load",
                    claim="repeated soak calls exhaust /soak-fail",
                    endpoint=Endpoint("POST", "/soak-fail"),
                    probe=Probe(
                        kind="soak",
                        duration_s=0.6,
                        steps=[Step("POST", "/soak-fail", json={"k": "v-{i}"}, repeat=2, parallel=1)],
                    ),
                    budget=Budget(max_requests=50, max_parallel=2),
                )
            )
            assert res.verdict == "confirmed"
            assert res.breaks == "error"
            assert res.reproducer is not None
            assert res.reproducer.mode == "soak"
            assert res.reproducer.duration_s == 0.6
            assert any("slice" in p for p in res.curve)

            # Confirm replay works on a clean reset
            repro = Reproducer.from_dict(res.reproducer.to_dict())
            replay_obs = runner.replay(repro)
            assert int(replay_obs.status_counts.get("500", 0)) > 0

    # AI validation clamps duration_s > 60 down to HARD_LIMITS.max_soak_seconds
    merged, dropped = validate_and_merge_ai_plan(
        json.dumps(
            {
                "hypotheses": [
                    {
                        "claim": "long soak",
                        "endpoint": {"method": "GET", "path": "/health"},
                        "probe": {
                            "kind": "soak",
                            "duration_s": 999,
                            "steps": [{"method": "GET", "path": "/health", "repeat": 2, "parallel": 1}],
                        },
                    }
                ]
            }
        ),
        [],
        safety=HARD_LIMITS,
    )
    assert not dropped
    assert merged[0].probe.duration_s == HARD_LIMITS.max_soak_seconds


# ---------------------------------------------------------------------------
# BL-14: Breadth-first ordering, uncovered endpoints in prompt, coverage metric
# ---------------------------------------------------------------------------

def test_bl14_breadth_first_and_endpoint_coverage(tmp_path: Path) -> None:
    def _h(hid: str, method: str, path: str) -> Hypothesis:
        return Hypothesis(
            id=hid,
            source="rule",
            claim=hid,
            endpoint=Endpoint(method, path),
            probe=Probe("single", [Step(method, path)]),
        )

    interleaved = interleave_by_endpoint(
        [_h("a1", "GET", "/a"), _h("a2", "GET", "/a"), _h("b1", "GET", "/b"), _h("c1", "GET", "/c")]
    )
    assert [h.id for h in interleaved] == ["a1", "b1", "c1", "a2"]

    schema = {
        "openapi": "3.0.3",
        "paths": {
            "/health": {"get": {"responses": {"200": {"description": "ok"}}}},
            "/uncovered": {"get": {"responses": {"200": {"description": "ok"}}}},
        },
    }
    prompt = build_planner_prompt(
        schema=schema,
        limits_text=SAMPLE_LIMITS_MD,
        patterns_text=load_patterns()[1],
        existing_hypotheses=[_h("r1", "GET", "/health")],
        max_hypotheses=10,
    )
    assert "## Endpoints without baseline coverage" in prompt
    assert '"GET /uncovered"' in prompt

    # End-to-end rules run records endpoint_coverage in ledger.jsonl & report.md
    schema_path = tmp_path / "openapi.json"
    limits_path = tmp_path / "LIMITS.md"
    out_dir = tmp_path / "runs" / "bf"
    schema_path.write_text(json.dumps(schema), encoding="utf-8")
    limits_path.write_text(SAMPLE_LIMITS_MD, encoding="utf-8")

    with SampleService() as svc:
        args = argparse.Namespace(
            schema=str(schema_path),
            limits=str(limits_path),
            url=svc.base_url,
            reset=svc.reset_cmd,
            reset_timeout=15.0,
            planner="rules",
            out=str(out_dir),
            patterns=None,
            max_hypotheses=2,
            max_seconds=30.0,
            max_rounds=1,
            round_size=None,
            api_base_url=None,
            api_key_env=None,
            model=None,
        )
        rc = execute_run(args, stderr_stream=io.StringIO())
        assert rc == 0

    _, hyps, summary = read_ledger(out_dir / "ledger.jsonl")
    assert summary is not None
    assert summary["endpoint_coverage"] == {"total": 2, "tested": 2}
    assert {h["endpoint"]["path"] for h in hyps} == {"/health", "/uncovered"}
    report_text = (out_dir / "report.md").read_text(encoding="utf-8")
    assert "**Endpoint coverage:** 2 / 2" in report_text
