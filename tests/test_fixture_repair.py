"""Tests for D6 AI fixture repair (ADR 0008 / fixture-repair-v1)."""

from __future__ import annotations

import io
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from percuss.ai_planner import AIPlanContext, AIPlanRawResponse
from percuss.events import EventStream
from percuss.fixture_repair import (
    apply_repaired_fixtures,
    build_fixture_repair_prompt,
    select_repairable_preflights,
    validate_fixture_repairs,
)
from percuss.ledger import Ledger
from percuss.limits import parse_limits_text
from percuss.models import Budget, Endpoint, Hypothesis, PreflightRecord, Probe, Step
from percuss.orchestrator import Orchestrator
from percuss.patterns import load_patterns
from percuss.runner import Runner
from percuss.storage import RunStore
from tests.benchmark_service import BENCHMARK_LIMITS_MD, BENCHMARK_OPENAPI, BenchmarkService


class _RoutingFakeAI:
    """Stub AI client returning responses keyed by ``ctx.phase``."""

    def __init__(self, responses_by_phase: dict[str, str | dict[str, Any]]) -> None:
        self.model = "fake-repair-model"
        self._responses = {
            k: (v if isinstance(v, str) else json.dumps(v))
            for k, v in responses_by_phase.items()
        }
        self.calls: list[AIPlanContext] = []

    def propose(self, ctx: AIPlanContext) -> AIPlanRawResponse:
        self.calls.append(ctx)
        content = self._responses.get(ctx.phase, json.dumps({"order": [], "hypotheses": []}))
        return AIPlanRawResponse(
            content=content,
            model=self.model,
            tokens={"input": 100, "output": 50, "total": 150},
            cost_usd=0.001,
            finish_reason="stop",
        )


def _orders_service():
    """Mini localhost service: POST /orders needs currency=='USD' and 500s at >=100 items."""
    state = {"count": 0}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send(self, code: int, obj: Any) -> None:
            raw = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/health":
                self._send(200, {"ok": True})
                return
            self._send(404, {"error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            if self.path == "/reset":
                state["count"] = 0
                self._send(200, {"reset": True})
                return
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            if self.path == "/orders":
                if body.get("currency") != "USD":
                    self._send(422, {"error": "currency must be USD"})
                    return
                items = body.get("items")
                if not isinstance(items, list):
                    self._send(422, {"error": "items must be list"})
                    return
                state["count"] += 1
                if len(items) >= 100:
                    self._send(500, {"error": "order batch crash"})
                    return
                self._send(200, {"accepted": len(items)})
                return
            self._send(404, {"error": "not found"})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    host, port = server.server_address
    base_url = f"http://{host}:{port}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, base_url, thread


def _orders_schema() -> dict[str, Any]:
    return {
        "openapi": "3.0.3",
        "info": {"title": "Orders", "version": "1.0.0"},
        "paths": {
            "/health": {
                "get": {"summary": "health", "responses": {"200": {"description": "ok"}}}
            },
            "/orders": {
                "post": {
                    "summary": "Create order",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["currency", "items"],
                                    "properties": {
                                        "currency": {"type": "string"},
                                        "items": {
                                            "type": "array",
                                            "items": {
                                                "type": "object",
                                                "required": ["sku"],
                                                "properties": {"sku": {"type": "string"}},
                                            },
                                        },
                                    },
                                }
                            }
                        },
                    },
                    "responses": {"200": {"description": "ok"}, "422": {"description": "bad"}},
                }
            },
        },
    }


def test_validate_fixture_repairs_and_prompt_isolation() -> None:
    schema = {
        "openapi": "3.0.3",
        "paths": {
            "/ok": {"get": {"responses": {"200": {"description": "ok"}}}},
            "/orders": {
                "post": {
                    "requestBody": {
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "properties": {"currency": {"type": "string"}, "secret_unrelated": {"type": "string"}},
                                }
                            }
                        }
                    },
                    "responses": {"200": {"description": "ok"}},
                }
            },
            "/items": {"post": {"responses": {"201": {"description": "created"}}}},
            "/unrelated": {
                "post": {
                    "requestBody": {
                        "content": {
                            "application/json": {
                                "schema": {"type": "object", "properties": {"hidden_field_xyz": {"type": "string"}}}
                            }
                        }
                    }
                }
            },
        },
    }
    pf_map = {
        ("GET", "/ok"): PreflightRecord(endpoint="GET /ok", status_code=200, ok=True, saved_vars={"id": 1}),
        ("POST", "/orders"): PreflightRecord(
            endpoint="POST /orders",
            status_code=422,
            ok=False,
            request={"method": "POST", "path": "/orders", "query": {}, "json": {"currency": "x"}},
            response_snippet='{"error":"currency must be USD"}',
        ),
        ("POST", "/boom"): PreflightRecord(endpoint="POST /boom", status_code=500, ok=False),
    }

    failed = select_repairable_preflights(pf_map)
    assert [r.endpoint for r in failed] == ["POST /orders"]

    prompt = build_fixture_repair_prompt(failed, schema, pf_map)
    assert "POST /orders" in prompt
    assert "currency must be USD" in prompt
    assert "GET /ok" in prompt
    # Strict context separation: unrelated endpoint schema is excluded
    assert "hidden_field_xyz" not in prompt

    raw = json.dumps(
        {
            "repairs": [
                {
                    "endpoint": "POST /orders",
                    "setup_steps": [
                        {"method": "POST", "path": "/items", "json": {"name": "seed"}, "save": {"item_id": "/id"}}
                    ],
                    "path": "/orders",
                    "query": {},
                    "json": {"currency": "USD"},
                    "reason": "valid currency and seed",
                },
                {"endpoint": "POST /orders", "path": "/orders", "json": {"currency": "EUR"}},
                {"endpoint": "POST /unrelated", "path": "/unrelated", "json": {}},
                {"endpoint": "POST /orders", "path": "http://evil.example/x", "json": {}},
                {
                    "endpoint": "POST /orders",
                    "setup_steps": [
                        {"method": "POST", "path": "/items"},
                        {"method": "POST", "path": "/items"},
                        {"method": "POST", "path": "/items"},
                    ],
                    "path": "/orders",
                    "json": {},
                },
                {
                    "endpoint": "POST /orders",
                    "setup_steps": [{"method": "POST", "path": "/missing-path"}],
                    "path": "/orders",
                    "json": {},
                },
                {
                    "endpoint": "POST /orders",
                    "setup_steps": [{"method": "POST", "path": "/items", "save": {"x": "no-slash"}}],
                    "path": "/orders",
                    "json": {},
                },
            ]
        }
    )
    valid, drops = validate_fixture_repairs(raw, failed_records=failed, schema=schema)
    assert len(valid) == 1
    assert valid[0].endpoint == "POST /orders"
    assert valid[0].json == {"currency": "USD"}
    assert len(valid[0].setup_steps) == 1
    assert valid[0].setup_steps[0].repeat == 1
    assert valid[0].setup_steps[0].parallel == 1
    assert len(drops) == 6

    bad_valid, bad_drops = validate_fixture_repairs("not json at all", failed_records=failed, schema=schema)
    assert bad_valid == []
    assert any("invalid JSON" in d for d in bad_drops)


def test_apply_repaired_fixtures_preserves_stress_templates_and_boundaries() -> None:
    pf_map = {
        ("POST", "/orders"): PreflightRecord(
            endpoint="POST /orders",
            status_code=200,
            ok=True,
            request={
                "method": "POST",
                "path": "/orders",
                "query": {"region": "eu"},
                "json": {"currency": "USD", "quantity": 5, "items": ["{item_id}"]},
                "setup_steps": [
                    {"method": "POST", "path": "/items", "json": {"name": "s"}, "save": {"item_id": "/id"}}
                ],
                "repaired": True,
            },
        )
    }
    ramp_hyp = Hypothesis(
        id="rule-001",
        source="rule",
        rule_or_pattern_id="unbounded-array",
        field_or_param="items",
        claim="POST /orders unbounded items",
        endpoint=Endpoint("POST", "/orders", template="/orders"),
        probe=Probe(
            kind="ramp",
            steps=[
                Step(
                    method="POST",
                    path="/orders",
                    query={},
                    json={"currency": "x", "quantity": 1, "items": {"$list": {"of": 1, "count": "{n}"}}},
                )
            ],
            ramp_sizes=[10, 100],
        ),
        budget=Budget(max_requests=50, max_parallel=1),
    )
    boundary_hyp = Hypothesis(
        id="rule-002",
        source="rule",
        rule_or_pattern_id="boundary-values",
        field_or_param="quantity",
        claim="POST /orders quantity=0",
        endpoint=Endpoint("POST", "/orders", template="/orders"),
        probe=Probe(
            kind="single",
            steps=[Step(method="POST", path="/orders", query={}, json={"currency": "x", "quantity": 0})],
        ),
        budget=Budget(max_requests=10, max_parallel=1),
    )

    patched = apply_repaired_fixtures([ramp_hyp, boundary_hyp], pf_map)
    r_patched, b_patched = patched
    # Ramp got setup_steps prepended, currency fixed, query fixed, $list.of updated
    assert r_patched.probe.kind == "ramp"
    assert len(r_patched.probe.steps) == 2
    assert r_patched.probe.steps[0].save == {"item_id": "/id"}
    assert r_patched.probe.steps[1].json["currency"] == "USD"
    assert r_patched.probe.steps[1].query == {"region": "eu"}
    assert r_patched.probe.steps[1].json["items"] == {"$list": {"of": "{item_id}", "count": "{n}"}}
    assert r_patched.budget.max_requests == 51
    # Boundary hypothesis kept quantity=0 untouched while still fixing currency and converting single->sequence
    assert b_patched.probe.kind == "sequence"
    assert len(b_patched.probe.steps) == 2
    assert b_patched.probe.steps[1].json["currency"] == "USD"
    assert b_patched.probe.steps[1].json["quantity"] == 0


def test_fixture_repair_unlocks_orders_500_end_to_end(tmp_path: Path) -> None:
    server, base_url, thread = _orders_service()
    try:
        schema = _orders_schema()
        limits_text = "- hang: 1.5 s\n- error: any HTTP 5xx\n- slow: median of 5 sends over 0.2 s\n"
        limits = parse_limits_text(limits_text)
        patterns, patterns_text = load_patterns(None)
        reset_cmd = f"python3 -c \"import urllib.request; urllib.request.urlopen(urllib.request.Request('{base_url}/reset', method='POST')).read()\""

        # 1. Without AI: POST /orders stays blocked, never confirmed
        run_no_ai = tmp_path / "no-ai"
        run_no_ai.mkdir()
        deadline = time.monotonic() + 30.0
        with (
            RunStore(run_no_ai) as store,
            Runner(base_url, limits, reset_cmd, deadline) as runner,
            Ledger(run_no_ai / "ledger.jsonl") as ledger,
            EventStream(run_no_ai / "events.jsonl", "orders-no-ai", stderr_stream=io.StringIO()) as events,
        ):
            res_no_ai = Orchestrator().run(
                schema=schema,
                patterns=patterns,
                limits_text=limits_text,
                patterns_text=patterns_text,
                break_limits=limits,
                max_hypotheses=20,
                max_rounds=1,
                round_size=None,
                deadline=deadline,
                runner=runner,
                ledger=ledger,
                events=events,
                store=store,
            )
        assert not any(r.verdict == "confirmed" for r in res_no_ai.executed)
        assert any(r.verdict == "blocked" for r in res_no_ai.executed)

        # 2. With AI fixture repair: 1 batch call repairs preflight and confirms 500 bug
        ai = _RoutingFakeAI(
            {
                "fixture_repair": {
                    "repairs": [
                        {
                            "endpoint": "POST /orders",
                            "path": "/orders",
                            "query": {},
                            "json": {"currency": "USD", "items": [{"sku": "A"}]},
                            "reason": "currency must be USD",
                        }
                    ]
                },
                "plan": {"order": [], "hypotheses": []},
            }
        )
        run_ai = tmp_path / "with-ai"
        run_ai.mkdir()
        with (
            RunStore(run_ai) as store,
            Runner(base_url, limits, reset_cmd, deadline) as runner,
            Ledger(run_ai / "ledger.jsonl") as ledger,
            EventStream(run_ai / "events.jsonl", "orders-ai", stderr_stream=io.StringIO()) as events,
        ):
            res_ai = Orchestrator().run(
                schema=schema,
                patterns=patterns,
                limits_text=limits_text,
                patterns_text=patterns_text,
                break_limits=limits,
                max_hypotheses=20,
                max_rounds=1,
                round_size=None,
                deadline=deadline,
                runner=runner,
                ledger=ledger,
                events=events,
                ai_client=ai,
                store=store,
            )
            traces = store.get_ai_traces()

        assert [c.phase for c in ai.calls][:2] == ["fixture_repair", "plan"]
        assert any(t["phase"] == "fixture_repair" for t in traces)
        confirmed = [r for r in res_ai.executed if r.verdict == "confirmed" and r.breaks == "error"]
        assert confirmed, f"expected confirmed 500 on POST /orders, got {[(r.hypothesis.id, r.verdict, r.breaks) for r in res_ai.executed]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_fixture_repair_unlocks_benchmark_ref_array_with_zero_twin_fps(tmp_path: Path) -> None:
    subset_schema = {
        "openapi": "3.1.0",
        "info": {"title": "Ref Array Subset", "version": "1.0.0"},
        "paths": {
            "/health": BENCHMARK_OPENAPI["paths"]["/health"],
            "/bench/items-bug": BENCHMARK_OPENAPI["paths"]["/bench/items-bug"],
            "/bench/items-safe": BENCHMARK_OPENAPI["paths"]["/bench/items-safe"],
            "/bench/ref-array-bug": BENCHMARK_OPENAPI["paths"]["/bench/ref-array-bug"],
            "/bench/ref-array-safe": BENCHMARK_OPENAPI["paths"]["/bench/ref-array-safe"],
        },
    }
    ai = _RoutingFakeAI(
        {
            "fixture_repair": {
                "repairs": [
                    {
                        "endpoint": "POST /bench/ref-array-bug",
                        "setup_steps": [
                            {"method": "POST", "path": "/bench/items-safe", "json": {"name": "seed"}, "save": {"item_id": "/id"}}
                        ],
                        "path": "/bench/ref-array-bug",
                        "query": {},
                        "json": {"item_ids": ["{item_id}"]},
                        "reason": "must reference an existing item id",
                    },
                    {
                        "endpoint": "POST /bench/ref-array-safe",
                        "setup_steps": [
                            {"method": "POST", "path": "/bench/items-safe", "json": {"name": "seed"}, "save": {"item_id": "/id"}}
                        ],
                        "path": "/bench/ref-array-safe",
                        "query": {},
                        "json": {"item_ids": ["{item_id}"]},
                        "reason": "must reference an existing item id",
                    },
                ]
            },
            "plan": {"order": [], "hypotheses": []},
        }
    )
    limits = parse_limits_text(BENCHMARK_LIMITS_MD)
    patterns, patterns_text = load_patterns(None)
    run_dir = tmp_path / "ref-array-repair"
    run_dir.mkdir()
    deadline = time.monotonic() + 30.0
    with BenchmarkService() as svc:
        with (
            RunStore(run_dir) as store,
            Runner(svc.base_url, limits, svc.reset_cmd, deadline) as runner,
            Ledger(run_dir / "ledger.jsonl") as ledger,
            EventStream(run_dir / "events.jsonl", "ref-array", stderr_stream=io.StringIO()) as events,
        ):
            res = Orchestrator().run(
                schema=subset_schema,
                patterns=patterns,
                limits_text=BENCHMARK_LIMITS_MD,
                patterns_text=patterns_text,
                break_limits=limits,
                max_hypotheses=20,
                max_rounds=1,
                round_size=None,
                deadline=deadline,
                runner=runner,
                ledger=ledger,
                events=events,
                ai_client=ai,
                store=store,
            )
    confirmed_paths = {
        r.hypothesis.endpoint.template or r.hypothesis.endpoint.path
        for r in res.executed
        if r.verdict == "confirmed"
    }
    assert "/bench/ref-array-bug" in confirmed_paths
    assert "/bench/ref-array-safe" not in confirmed_paths


def test_fixture_repair_invalid_response_degrades_safely(tmp_path: Path) -> None:
    server, base_url, thread = _orders_service()
    try:
        schema = _orders_schema()
        limits_text = "- hang: 1.5 s\n- error: any HTTP 5xx\n- slow: median of 5 sends over 0.2 s\n"
        limits = parse_limits_text(limits_text)
        patterns, patterns_text = load_patterns(None)
        ai = _RoutingFakeAI(
            {
                "fixture_repair": "not valid json",
                "plan": {"order": [], "hypotheses": []},
            }
        )
        run_dir = tmp_path / "bad-repair"
        run_dir.mkdir()
        deadline = time.monotonic() + 30.0
        with (
            RunStore(run_dir) as store,
            Runner(base_url, limits, "", deadline) as runner,
            Ledger(run_dir / "ledger.jsonl") as ledger,
            EventStream(run_dir / "events.jsonl", "bad-repair", stderr_stream=io.StringIO()) as events,
        ):
            res = Orchestrator().run(
                schema=schema,
                patterns=patterns,
                limits_text=limits_text,
                patterns_text=patterns_text,
                break_limits=limits,
                max_hypotheses=20,
                max_rounds=1,
                round_size=None,
                deadline=deadline,
                runner=runner,
                ledger=ledger,
                events=events,
                ai_client=ai,
                store=store,
            )
        assert not any(r.verdict == "confirmed" for r in res.executed)
        assert any(r.verdict == "blocked" for r in res.executed)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
