"""Focused regression tests for all 8 D4 engine defects (ADR 0006)."""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from percuss.ai_contract import validate_and_merge_ai_plan
from percuss.judge import decide_verdict
from percuss.models import (
    BreakLimits,
    Budget,
    Endpoint,
    Hypothesis,
    HypothesisResult,
    Probe,
    ProbeExecution,
    Step,
    StepObservation,
)
from percuss.rules import generate_rule_hypotheses
from percuss.runner import Runner, curve_is_rising, predict_next_ramp_size
from percuss.schema_index import build_endpoint_index
from percuss.signals import build_review_digest
from percuss.storage import RunStore, allocate_run_dir


class _StubServer:
    def __init__(self, handler_cls: type[BaseHTTPRequestHandler]) -> None:
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        self.base_url = f"http://127.0.0.1:{self._server.server_address[1]}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self) -> _StubServer:
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)


def test_d4_1_and_2_lifecycle_expected_statuses_and_setup_5xx() -> None:
    """#1: healthy DELETE->GET(404) is not_found (not refuted). #2: setup 500 is confirmed at that step."""
    items: dict[str, dict[str, Any]] = {}

    class _Handler(BaseHTTPRequestHandler):
        def _json(self, code: int, body: Any) -> None:
            self.send_response(code)
            self.send_header("content-type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(body).encode("utf-8"))

        def do_POST(self) -> None:
            length = int(self.headers.get("content-length") or 0)
            if length:
                self.rfile.read(length)
            if self.path == "/fail-setup":
                self._json(500, {"err": "setup boom"})
                return
            items["1"] = {"id": "1"}
            self._json(201, {"id": "1"})

        def do_PUT(self) -> None:
            length = int(self.headers.get("content-length") or 0)
            if length:
                self.rfile.read(length)
            self._json(500, {"err": "update boom"})

        def do_DELETE(self) -> None:
            items.pop("1", None)
            self._json(200, {"deleted": True})

        def do_GET(self) -> None:
            if self.path == "/items/1" and "1" in items:
                self._json(200, items["1"])
            elif self.path == "/items/1":
                self._json(404, {"err": "gone"})
            else:
                self._json(200, list(items.values()))

        def log_message(self, *_: object) -> None:
            return

    limits = BreakLimits(hang_timeout_s=2.0, slow_threshold_s=1.0, slow_samples=5)
    with _StubServer(_Handler) as svc:
        with Runner(svc.base_url, limits, "", deadline=time.monotonic() + 15.0) as runner:
            # Healthy lifecycle: POST -> DELETE -> GET expecting 404/410
            ok_lc = runner.run_hypothesis(
                Hypothesis(
                    id="lc-ok",
                    source="rule",
                    claim="healthy lifecycle",
                    endpoint=Endpoint("GET", "/items/1", template="/items/{id}"),
                    probe=Probe(
                        kind="sequence",
                        steps=[
                            Step("POST", "/items", json={"name": "a"}, save={"tid": "/id"}),
                            Step("DELETE", "/items/{tid}"),
                            Step("GET", "/items/{tid}", expected_statuses=[404, 410]),
                        ],
                    ),
                )
            )
            assert ok_lc.verdict == "not_found"

            # Broken middle step: PUT returns 500 -> confirmed with 2-step reproducer
            bad_put = runner.run_hypothesis(
                Hypothesis(
                    id="lc-put-500",
                    source="rule",
                    claim="PUT step returns 500",
                    endpoint=Endpoint("GET", "/items/1", template="/items/{id}"),
                    probe=Probe(
                        kind="sequence",
                        steps=[
                            Step("POST", "/items", json={"name": "a"}, save={"tid": "/id"}),
                            Step("PUT", "/items/{tid}", json={"name": "b"}),
                            Step("DELETE", "/items/{tid}"),
                            Step("GET", "/items/{tid}", expected_statuses=[404, 410]),
                        ],
                    ),
                )
            )
            assert bad_put.verdict == "confirmed"
            assert bad_put.breaks == "error"
            assert bad_put.reproducer is not None
            assert len(bad_put.reproducer.steps) == 2

            # Setup step 0 returns 500 -> confirmed (not unclear!)
            bad_setup = runner.run_hypothesis(
                Hypothesis(
                    id="setup-500",
                    source="ai",
                    claim="setup 500",
                    endpoint=Endpoint("GET", "/items"),
                    probe=Probe(
                        kind="sequence",
                        steps=[
                            Step("POST", "/fail-setup", json={}),
                            Step("GET", "/items"),
                        ],
                    ),
                )
            )
            assert bad_setup.verdict == "confirmed"
            assert bad_setup.breaks == "error"
            assert bad_setup.reproducer is not None
            assert len(bad_setup.reproducer.steps) == 1


def test_d4_3_blocked_vs_refuted() -> None:
    """#3: 404 without working baseline -> blocked; 422 after working baseline -> refuted."""
    limits = BreakLimits()
    obs_404 = StepObservation(requests_sent=1, status_counts={"404": 1}, latencies_ms=[5.0])
    ex_blocked = ProbeExecution(
        total_observation=obs_404,
        final_step=obs_404,
        tested_bounds={"ramp_sizes_tested": [10]},
        completed_any_bound=True,
        baseline_ok=False,
    )
    assert decide_verdict(ex_blocked, None, limits)[0] == "blocked"

    # First-size 404 with unknown baseline -> blocked
    ex_first_404 = ProbeExecution(
        total_observation=obs_404,
        final_step=obs_404,
        tested_bounds={"ramp_sizes_tested": [10]},
        completed_any_bound=True,
        baseline_ok=None,
    )
    assert decide_verdict(ex_first_404, None, limits)[0] == "blocked"

    obs_422 = StepObservation(requests_sent=1, status_counts={"422": 1}, latencies_ms=[5.0])
    ex_refuted = ProbeExecution(
        total_observation=obs_422,
        final_step=obs_422,
        completed_any_bound=True,
        baseline_ok=True,
    )
    assert decide_verdict(ex_refuted, None, limits)[0] == "refuted"


def test_d4_4_timeout_floor_prevents_false_hang() -> None:
    """#4: short AI timeout_s is floored to hang_timeout_s in both validator and runner."""
    raw = json.dumps(
        {
            "order": ["ai-001"],
            "hypotheses": [
                {
                    "claim": "short timeout attempt",
                    "endpoint": {"method": "GET", "path": "/slow"},
                    "probe": {"kind": "single", "steps": [{"method": "GET", "path": "/slow"}]},
                    "budget": {"max_requests": 10, "max_parallel": 1, "timeout_s": 0.05},
                }
            ],
        }
    )
    limits = BreakLimits(hang_timeout_s=2.0, slow_threshold_s=1.0, slow_samples=5)
    merged, dropped = validate_and_merge_ai_plan(raw, [], break_limits=limits)
    assert not dropped
    assert merged[0].budget.timeout_s == 2.0

    class _SlowReply(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            time.sleep(0.15)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *_: object) -> None:
            return

    with _StubServer(_SlowReply) as svc:
        with Runner(svc.base_url, limits, "", deadline=time.monotonic() + 10.0) as runner:
            res = runner.run_hypothesis(
                Hypothesis(
                    id="h-to",
                    source="ai",
                    claim="0.15s endpoint with tiny requested timeout",
                    endpoint=Endpoint("GET", "/slow"),
                    probe=Probe("single", [Step("GET", "/slow")]),
                    budget=Budget(timeout_s=0.05),
                )
            )
    assert res.verdict == "not_found"
    assert res.breaks is None


def test_d4_5_template_path_coverage_matching(tmp_path: Path) -> None:
    """#5: Endpoint(/orders/123, template=/orders/{id}) matches GET /orders/{id} in coverage."""
    schema = {"openapi": "3.0.3", "paths": {"/orders/{id}": {"get": {"responses": {"200": {}}}}}}
    hyp = Hypothesis(
        id="h1",
        source="rule",
        claim="read order",
        endpoint=Endpoint("GET", "/orders/123", template="/orders/{id}"),
        probe=Probe("single", [Step("GET", "/orders/123")]),
    )
    obs = StepObservation(requests_sent=1, status_counts={"200": 1}, latencies_ms=[5.0])
    res = HypothesisResult(hyp, Budget(), 0.0, obs, obs, [], "not_found", "ok", None, {}, None, None, None, 0.01)

    digest = build_review_digest(
        round_num=2,
        max_rounds=3,
        hypotheses_left=5,
        seconds_left=60.0,
        batch_limit=5,
        schema=schema,
        executed=[res],
        unrun_queue=[],
    )
    assert digest["coverage"]["tested_endpoints"] == ["GET /orders/{id}"]
    assert digest["coverage"]["untested_endpoints"] == []

    rdir, _ = allocate_run_dir(tmp_path / "cov")
    with RunStore(rdir) as store:
        store.upsert_idea(hyp, status="no_bug_found")
        store.record_result(res)
        totals = store.compute_totals_from_results(1)
    assert totals["endpoint_coverage"] == {"total": 1, "tested": 1}


def test_d4_6_openapi_31_normalization() -> None:
    """#6: type arrays, nullable anyOf, and allOf bodies normalize cleanly without TypeError."""
    schema = {
        "openapi": "3.1.0",
        "paths": {
            "/widgets": {
                "post": {
                    "requestBody": {
                        "content": {
                            "application/json": {
                                "schema": {
                                    "allOf": [
                                        {
                                            "type": "object",
                                            "properties": {
                                                "tags": {"type": ["array", "null"], "items": {"type": "string"}},
                                            },
                                        },
                                        {
                                            "type": "object",
                                            "properties": {
                                                "note": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                                            },
                                        },
                                    ]
                                }
                            }
                        }
                    },
                    "responses": {"200": {"description": "ok"}},
                }
            }
        },
    }
    hyps = generate_rule_hypotheses(schema)
    fields = {h.field_or_param for h in hyps}
    assert "tags" in fields
    assert "note" in fields

    idx = build_endpoint_index(schema)
    assert idx[0]["body"]["properties"]["tags"]["type"] == "array"
    assert idx[0]["body"]["properties"]["note"]["type"] == "string"


def test_d4_7_linear_curve_fit_and_prediction() -> None:
    """#7: fixed overhead + linear growth (10->17ms, 60->66ms, 3.8x) is detected and predicts jump."""
    linear_curve = [
        {"size": 10, "median_ms": 17.0},
        {"size": 60, "median_ms": 66.0},
    ]
    assert curve_is_rising(linear_curve)
    nxt = predict_next_ramp_size(linear_curve, slow_threshold_s=1.0)
    assert nxt is not None and nxt >= 60 * 4

    flat_curve = [
        {"size": 10, "median_ms": 2.0},
        {"size": 40, "median_ms": 5.0},
    ]
    assert not curve_is_rising(flat_curve)


def test_d4_8_soak_judges_each_step_separately() -> None:
    """#8: fast route + slow route in one soak must confirm slow (not dilute median to not_found)."""
    class _FastAndSlow(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/slow":
                time.sleep(0.14)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *_: object) -> None:
            return

    limits = BreakLimits(hang_timeout_s=2.0, slow_threshold_s=0.10, slow_samples=5)
    with _StubServer(_FastAndSlow) as svc:
        with Runner(svc.base_url, limits, "", deadline=time.monotonic() + 15.0) as runner:
            res = runner.run_hypothesis(
                Hypothesis(
                    id="soak-sep",
                    source="rule",
                    claim="soak catches slow route despite fast sibling",
                    endpoint=Endpoint("GET", "/slow"),
                    probe=Probe(
                        kind="soak",
                        steps=[
                            Step("GET", "/fast", repeat=3, parallel=1),
                            Step("GET", "/slow", repeat=1, parallel=1),
                        ],
                        duration_s=1.2,
                    ),
                    budget=Budget(max_requests=200, max_parallel=2, timeout_s=2.0),
                )
            )
    assert res.verdict == "confirmed"
    assert res.breaks == "slow"
