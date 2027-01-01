"""Tests for all 9 §3 coverage probe upgrades (BL-7..BL-13, BL-20b, BL-22) and M1 (ADR 0013)."""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

from percuss.limits import parse_limits_text
from percuss.models import (
    Budget,
    Endpoint,
    Hypothesis,
    HypothesisResult,
    Probe,
    Reproducer,
    Step,
    StepObservation,
)
from percuss.policy.builtins import _deterministic_narrow_children
from percuss.rules import generate_rule_hypotheses
from percuss.runner import Runner
from tests.benchmark_service import BENCHMARK_LIMITS_MD, BENCHMARK_OPENAPI, BenchmarkService


class _TestHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    request_queue_size = 128


def test_bl7_distinct_j_array_items() -> None:
    schema = {
        "openapi": "3.0.3",
        "paths": {
            "/orders": {
                "post": {
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["items"],
                                    "properties": {
                                        "items": {
                                            "type": "array",
                                            "items": {
                                                "type": "object",
                                                "required": ["sku"],
                                                "properties": {"sku": {"type": "string", "example": "A1"}},
                                            },
                                        }
                                    },
                                }
                            }
                        },
                    },
                    "responses": {"200": {"description": "ok"}},
                }
            }
        },
    }
    hyps = generate_rule_hypotheses(schema)
    arr = [h for h in hyps if h.rule_or_pattern_id == "unbounded-array"]
    assert len(arr) == 1
    assert arr[0].probe.steps[0].json["items"]["$list"]["of"]["sku"] == "A1-{j}"


def test_bl8_single_field_boundary_unmasks_500() -> None:
    schema = {
        "openapi": "3.0.3",
        "paths": {
            "/calc": {
                "post": {
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["a", "b"],
                                    "properties": {
                                        "a": {"type": "integer", "minimum": 0, "example": 5},
                                        "b": {"type": "integer", "minimum": 0, "example": 5},
                                    },
                                }
                            }
                        },
                    },
                    "responses": {"200": {"description": "ok"}},
                }
            }
        },
    }
    hyps = generate_rule_hypotheses(
        schema,
        rule_settings={"boundary-values": {"single_field_first": True, "include_combined": True}},
    )
    bnds = [h for h in hyps if h.rule_or_pattern_id == "boundary-values"]
    # Single-field probes for a and b come BEFORE combined (a,b)
    assert [h.field_or_param for h in bnds] == ["a", "b", "a,b"]
    assert bnds[0].probe.steps[0].json == {"a": 0, "b": 5}
    assert bnds[1].probe.steps[0].json == {"a": 5, "b": 0}
    assert bnds[2].probe.steps[0].json == {"a": 0, "b": 0}

    hyps_no_comb = generate_rule_hypotheses(
        schema,
        rule_settings={"boundary-values": {"single_field_first": True, "include_combined": False}},
    )
    assert [h.field_or_param for h in hyps_no_comb if h.rule_or_pattern_id == "boundary-values"] == ["a", "b"]


def test_bl9_ramp_bisects_4xx_cap_to_find_hidden_bug() -> None:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def do_GET(self) -> None:  # noqa: N802
            qs = parse_qs(urlsplit(self.path).query)
            offset = int((qs.get("offset") or ["0"])[0])
            if offset >= 100000:
                raw = b'{"error":"offset cap"}'
                self.send_response(422)
            elif offset >= 40000:
                raw = b'{"error":"offset overflow crash"}'
                self.send_response(500)
            else:
                raw = b'{"items":[]}'
                self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    server = _TestHTTPServer(("127.0.0.1", 0), Handler)
    host, port = server.server_address
    base_url = f"http://{host}:{port}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        limits = parse_limits_text("- hang: 2.0 s\n- error: any HTTP 5xx\n")
        hyp = Hypothesis(
            id="pg-001",
            source="rule",
            rule_or_pattern_id="deep-pagination",
            field_or_param="offset",
            claim="GET /rows offset ramp",
            endpoint=Endpoint("GET", "/rows", template="/rows"),
            probe=Probe(
                kind="ramp",
                steps=[Step("GET", "/rows", query={"offset": "{n}"})],
                ramp_sizes=[1000, 100000],
            ),
            budget=Budget(max_requests=20, max_parallel=1),
        )
        with Runner(base_url, limits, "", time.monotonic() + 15.0) as runner:
            res = runner.run_hypothesis(hyp)
        assert res.verdict == "confirmed", res.verdict_reason
        assert res.breaks == "error"
        assert 50500 in res.tested_bounds["ramp_sizes_tested"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_bl10_lifecycle_discovers_multiple_action_subroutes() -> None:
    schema = {
        "openapi": "3.0.3",
        "paths": {
            "/orders": {
                "post": {
                    "requestBody": {"content": {"application/json": {"schema": {"type": "object", "properties": {"name": {"type": "string"}}}}}},
                    "responses": {"201": {"content": {"application/json": {"schema": {"type": "object", "properties": {"id": {"type": "integer"}}}}}}},
                }
            },
            "/orders/{id}": {
                "get": {"responses": {"200": {"description": "ok"}}},
                "patch": {"responses": {"200": {"description": "ok"}}},
            },
            "/orders/{id}/approve": {"post": {"responses": {"200": {"description": "ok"}}}},
            "/orders/{id}/cancel": {"post": {"responses": {"200": {"description": "ok"}}}},
            "/orders/{id}/archive": {"post": {"responses": {"200": {"description": "ok"}}}},
        },
    }
    hyps = generate_rule_hypotheses(schema, rule_settings={"lifecycle": {"max_action_routes": 2}})
    lc_actions = [h for h in hyps if h.rule_or_pattern_id == "lifecycle" and h.field_or_param == "action"]
    assert len(lc_actions) == 2
    assert any("/approve" in h.claim for h in lc_actions)
    assert any("/archive" in h.claim for h in lc_actions)


def test_bl11_repeated_ops_canary_sequence() -> None:
    schema = {
        "openapi": "3.0.3",
        "paths": {
            "/items": {
                "post": {
                    "requestBody": {"content": {"application/json": {"schema": {"type": "object", "properties": {"name": {"type": "string"}}}}}},
                    "responses": {"201": {"description": "created"}},
                },
                "get": {"responses": {"200": {"description": "ok"}}},
            }
        },
    }
    hyps_on = generate_rule_hypotheses(
        schema,
        rule_settings={"repeated-operations": {"post_repeat": 12, "canary_after": True}},
    )
    rep_on = [h for h in hyps_on if h.rule_or_pattern_id == "repeated-operations"]
    assert len(rep_on) == 1
    assert rep_on[0].probe.kind == "sequence"
    assert rep_on[0].probe.steps[0].repeat == 12
    assert rep_on[0].probe.steps[1].method == "GET"

    hyps_off = generate_rule_hypotheses(
        schema,
        rule_settings={"repeated-operations": {"post_repeat": 12, "canary_after": False}},
    )
    rep_off = [h for h in hyps_off if h.rule_or_pattern_id == "repeated-operations"]
    assert rep_off[0].probe.kind == "burst"


def test_bl12_and_bl20b_contention_rules_configurable() -> None:
    schema = {
        "openapi": "3.0.3",
        "paths": {
            "/accounts": {
                "post": {
                    "requestBody": {"content": {"application/json": {"schema": {"type": "object", "properties": {"name": {"type": "string"}}}}}},
                    "responses": {"201": {"content": {"application/json": {"schema": {"type": "object", "properties": {"id": {"type": "integer"}}}}}}},
                }
            },
            "/accounts/{id}": {
                "get": {"responses": {"200": {"description": "ok"}}},
                "patch": {"responses": {"200": {"description": "ok"}}},
            },
        },
    }
    hyps = generate_rule_hypotheses(
        schema,
        rule_settings={
            "same-resource-contention": {"repeat": 10, "parallel": 10},
            "setup-mixed-concurrency": {"repeat": 8, "parallel": 4},
        },
    )
    sr = [h for h in hyps if h.rule_or_pattern_id == "same-resource-contention"]
    sm = [h for h in hyps if h.rule_or_pattern_id == "setup-mixed-concurrency"]
    assert len(sr) == 1 and sr[0].probe.kind == "workload"
    assert len(sr[0].probe.setup) == 1 and sr[0].probe.steps[0].parallel == 10
    assert len(sm) == 1 and sm[0].probe.kind == "workload"
    assert len(sm[0].probe.setup) == 1 and len(sm[0].probe.steps) == 2

    disabled = generate_rule_hypotheses(
        schema,
        enabled={"same-resource-contention": False, "setup-mixed-concurrency": False},
    )
    assert not any(h.rule_or_pattern_id in {"same-resource-contention", "setup-mixed-concurrency"} for h in disabled)


def test_bl22_reference_array_rule_unlocks_benchmark_ref_array() -> None:
    hyps = generate_rule_hypotheses(
        BENCHMARK_OPENAPI,
        enabled={k: (k == "reference-array") for k in ("reference-array",)},
        rule_settings={"reference-array": {"seed_count": 50}},
    )
    ref_hyps = [h for h in hyps if h.rule_or_pattern_id == "reference-array"]
    assert ref_hyps
    assert any(h.endpoint.template == "/bench/ref-array-bug" for h in ref_hyps)
    limits = parse_limits_text(BENCHMARK_LIMITS_MD)
    confirmed_bug = False
    confirmed_safe = False
    with BenchmarkService() as svc:
        with Runner(svc.base_url, limits, svc.reset_cmd, time.monotonic() + 20.0) as runner:
            for h in ref_hyps:
                res = runner.run_hypothesis(h)
                if res.verdict == "confirmed":
                    if h.endpoint.template == "/bench/ref-array-bug":
                        confirmed_bug = True
                    elif h.endpoint.template == "/bench/ref-array-safe":
                        confirmed_safe = True
    assert confirmed_bug is True
    assert confirmed_safe is False


def test_m1_narrowing_preserves_mixed_soak_and_workload_kinds() -> None:
    def _make_res(hyp: Hypothesis, breaks: str = "error") -> HypothesisResult:
        obs = StepObservation(requests_sent=10, status_counts={"500": 1}, latencies_ms=[10.0])
        return HypothesisResult(
            hypothesis=hyp,
            budget_used=hyp.budget,
            reset_duration_s=0.1,
            total_observation=obs,
            final_step=obs,
            step_failures=[],
            verdict="confirmed",
            verdict_reason="5xx",
            breaks=breaks,
            tested_bounds={},
            confirmation_replay=None,
            reproducer_path=None,
            reproducer=Reproducer(
                claim=hyp.claim,
                breaks=breaks,
                steps=list(hyp.probe.steps),
                mode="soak" if hyp.probe.kind == "soak" else "concurrent",
                duration_s=hyp.probe.duration_s,
                setup=list(hyp.probe.setup),
            ),
            duration_s=0.5,
        )

    wl = Hypothesis(
        id="wl-1",
        source="rule",
        claim="workload",
        endpoint=Endpoint("PATCH", "/a/{tid}", template="/a/{id}"),
        probe=Probe(
            kind="workload",
            setup=[Step("POST", "/a", save={"tid": "/id"})],
            steps=[
                Step("PATCH", "/a/{tid}", repeat=20, parallel=10),
                Step("GET", "/a/{tid}", repeat=20, parallel=10),
            ],
        ),
        budget=Budget(max_requests=50, max_parallel=20),
    )
    wl_kids = _deterministic_narrow_children(_make_res(wl), round_num=1, max_children=3)
    assert all(k.probe.kind == "workload" for k in wl_kids)
    assert all(len(k.probe.setup) == 1 for k in wl_kids)

    sk = Hypothesis(
        id="sk-1",
        source="rule",
        claim="soak",
        endpoint=Endpoint("GET", "/a"),
        probe=Probe(
            kind="soak",
            steps=[Step("POST", "/a", repeat=5, parallel=5), Step("GET", "/a", repeat=5, parallel=5)],
            duration_s=15.0,
        ),
        budget=Budget(max_requests=500, max_parallel=10),
    )
    sk_kids = _deterministic_narrow_children(_make_res(sk), round_num=1, max_children=3)
    assert len(sk_kids) == 1
    assert sk_kids[0].probe.kind == "soak"
    assert sk_kids[0].probe.duration_s == 7.5
