"""Regression tests for PR #4 review findings (C1-C4, H1-H7, D7) — §7 of pr-4-review.md."""

from __future__ import annotations

import argparse
import io
import json
import re
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from percuss.ai_planner import AIPlanRawResponse
from percuss.cli import execute_run
from percuss.models import BreakLimits, Endpoint, Hypothesis, Probe, Step
from percuss.policy import DeepenContext, create_policy
from percuss.runner import Runner
from percuss.scoring import ScoringState, build_default_score_registry
from percuss.storage import RunStore, allocate_run_dir, compute_fingerprints


class _LocalStubServer:
    def __init__(self, handler_cls: type[BaseHTTPRequestHandler]) -> None:
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        self.port = self._server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self) -> _LocalStubServer:
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)


def _make_args(schema_path: Path, limits_path: Path, url: str, **overrides: Any) -> argparse.Namespace:
    data: dict[str, Any] = {
        "schema": str(schema_path),
        "limits": str(limits_path),
        "url": url,
        "reset": "true",
        "reset_timeout": 10.0,
        "planner": "rules",
        "out": None,
        "name": None,
        "resume": None,
        "patterns": None,
        "scoring_config": None,
        "deepen_policy": None,
        "max_hypotheses": 20,
        "max_seconds": 30.0,
        "max_rounds": None,
        "round_size": None,
        "max_depth": 3,
        "max_children": 3,
        "max_ai_calls": 6,
        "max_unclear_retries": 3,
        "api_base_url": None,
        "api_key_env": None,
        "model": None,
    }
    data.update(overrides)
    return argparse.Namespace(**data)


def test_c1_deadline_cutoff_never_settles_flaky_or_not_confirmed() -> None:
    """§7 #1: time running out during 1st request or 2nd confirm try yields interrupted, never settled."""
    class _SlowHealthy(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            time.sleep(0.5)
            try:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"{}")
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, *_: object) -> None:
            return

    class _Always500SlowSecond(BaseHTTPRequestHandler):
        count = 0

        def do_GET(self) -> None:
            type(self).count += 1
            if type(self).count >= 2:
                time.sleep(0.5)
            try:
                self.send_response(500)
                self.end_headers()
                self.wfile.write(b'{"err":"boom"}')
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, *_: object) -> None:
            return

    limits = BreakLimits(hang_timeout_s=5.0, slow_threshold_s=1.0, slow_samples=5)

    with _LocalStubServer(_SlowHealthy) as svc:
        with Runner(svc.base_url, limits, "", deadline=time.monotonic() + 0.15) as runner:
            res = runner.run_hypothesis(
                Hypothesis("h1", "rule", "healthy slow", Endpoint("GET", "/ok"), Probe("single", [Step("GET", "/ok")]))
            )
    assert res.interrupted_reason == "time_limit"
    assert res.verdict == "running"

    with _LocalStubServer(_Always500SlowSecond) as svc:
        with Runner(svc.base_url, limits, "", deadline=time.monotonic() + 0.15) as runner:
            res2 = runner.run_hypothesis(
                Hypothesis("h2", "rule", "500 cutoff", Endpoint("GET", "/boom"), Probe("single", [Step("GET", "/boom")]))
            )
    assert res2.interrupted_reason == "time_limit"
    assert res2.verdict == "running"


def test_c4_network_retries_and_invalid_template_no_retry() -> None:
    """§7 #3: 2 dropped conns then 200 -> not_found; 4 dropped -> no reply crash; bad template -> invalid (0 retries)."""
    state = {"drops_left": 2}

    class _FlakyConn(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/drop-twice":
                if state["drops_left"] > 0:
                    state["drops_left"] -= 1
                    self.connection.close()
                    return
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"{}")
                return
            self.connection.close()

        def log_message(self, *_: object) -> None:
            return

    limits = BreakLimits(hang_timeout_s=2.0, slow_threshold_s=1.0, slow_samples=5)
    with _LocalStubServer(_FlakyConn) as svc:
        with Runner(svc.base_url, limits, "", deadline=time.monotonic() + 10.0) as runner:
            res_ok = runner.run_hypothesis(
                Hypothesis("h-ok", "rule", "drops twice", Endpoint("GET", "/drop-twice"), Probe("single", [Step("GET", "/drop-twice")])),
                max_unclear_retries=3,
            )
            assert res_ok.verdict == "not_found"
            assert any(a.phase == "unclear_retry" for a in res_ok.attempts)

            res_down = runner.run_hypothesis(
                Hypothesis("h-down", "rule", "always drops", Endpoint("GET", "/always-drop"), Probe("single", [Step("GET", "/always-drop")])),
                max_unclear_retries=3,
            )
            assert res_down.verdict == "confirmed"
            assert res_down.breaks == "crash"
            assert "the service did not reply" in res_down.verdict_reason
            assert len([a for a in res_down.attempts if a.phase == "unclear_retry"]) == 3

            res_tpl = runner.run_hypothesis(
                Hypothesis(
                    "h-tpl",
                    "ai",
                    "missing var",
                    Endpoint("GET", "/{missing_var}"),
                    Probe("single", [Step("GET", "/{missing_var}")]),
                ),
                max_unclear_retries=3,
            )
            assert res_tpl.verdict == "invalid"
            assert len(res_tpl.attempts) == 0


def test_c2_h2_resume_recovers_unfinished_phases(tmp_path: Path) -> None:
    """§7 #2: crash after preflight before baseline -> resume generates baseline and runs tests."""
    from percuss.patterns import load_patterns

    schema = {"openapi": "3.0.3", "paths": {"/health": {"get": {"responses": {"200": {"description": "ok"}}}}}}
    schema_text = json.dumps(schema)
    limits_text = "hang: 5s\nslow: 1s\n"
    _, patterns_text = load_patterns(None)
    schema_path = tmp_path / "openapi.json"
    limits_path = tmp_path / "LIMITS.md"
    schema_path.write_text(schema_text, encoding="utf-8")
    limits_path.write_text(limits_text, encoding="utf-8")

    class _Ok(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *_: object) -> None:
            return

    run_dir, run_id = allocate_run_dir(tmp_path / "runs" / "crash-preflight")
    with _LocalStubServer(_Ok) as svc:
        with RunStore(run_dir) as store:
            store.save_inputs(schema_text=schema_text, limits_text=limits_text, patterns_text=patterns_text)
            store.init_run(
                run_id=run_id,
                started_at="2026-12-31T00:00:00Z",
                planner="rules",
                target_url=svc.base_url,
                schema_path=str(schema_path),
                limits_path=str(limits_path),
                resolved_limits=BreakLimits(hang_timeout_s=5.0),
                model=None,
                fingerprints=compute_fingerprints(schema_text, limits_text, patterns_text),
                settings={"planner": "rules", "reset_cmd": "true", "deepen_policy": "never"},
            )
            store.mark_phase("preflight_done", True)
            # Simulate crash BEFORE baseline_done is saved!

        rc = execute_run(
            _make_args(schema_path, limits_path, svc.base_url, resume=str(run_dir)),
            stderr_stream=io.StringIO(),
        )
        assert rc == 0

    with RunStore(run_dir, resume=True) as store:
        assert store.get_phases()["baseline_done"] is True
        assert store.get_results(), "Resume must have generated and executed baseline ideas"
        meta = store.get_run_meta()
        assert meta["endpoint_coverage"] == {"total": 1, "tested": 1}


def test_c3_d7_h7_cheap_checks_exempt_and_run_before_ai(tmp_path: Path) -> None:
    """§7 #4: more cheap checks than max_hypotheses -> cheap checks run first, then AI & policy still run."""
    paths = {
        f"/r{i}": {
            "post": {
                "requestBody": {
                    "content": {
                        "application/json": {
                            "schema": {
                                "type": "object",
                                "properties": {"items": {"type": "array", "items": {"type": "string"}}},
                            }
                        }
                    }
                },
                "responses": {"200": {"description": "ok"}},
            }
        }
        for i in range(5)
    }
    schema_path = tmp_path / "openapi.json"
    limits_path = tmp_path / "LIMITS.md"
    schema_path.write_text(json.dumps({"openapi": "3.0.3", "paths": paths}), encoding="utf-8")
    limits_path.write_text("hang: 5s\nslow: 1s\n", encoding="utf-8")
    out_dir = tmp_path / "runs" / "d7"

    call_order: list[str] = []

    class _Ok(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("content-length") or 0)
            if length:
                self.rfile.read(length)
            call_order.append("http")
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *_: object) -> None:
            return

    class _FakeAI:
        model = "fake"

        def propose(self, ctx: Any) -> AIPlanRawResponse:
            call_order.append(f"ai:{ctx.phase}")
            return AIPlanRawResponse(
                content=json.dumps(
                    {
                        "order": [],
                        "hypotheses": [
                            {
                                "claim": "AI follow-up check",
                                "endpoint": {"method": "POST", "path": "/r0"},
                                "probe": {"kind": "single", "steps": [{"method": "POST", "path": "/r0", "json": {"items": ["a"]}}]},
                            }
                        ],
                    }
                ),
                model="fake",
                tokens={"input": 10, "output": 5, "total": 15},
            )

    with _LocalStubServer(_Ok) as svc:
        rc = execute_run(
            _make_args(
                schema_path,
                limits_path,
                svc.base_url,
                out=str(out_dir),
                planner="rules+ai",
                max_hypotheses=2,  # LESS than 5+ cheap baseline checks!
                deepen_policy="ai_decides",
            ),
            ai_client_override=_FakeAI(),
            stderr_stream=io.StringIO(),
        )
        assert rc == 0

    # HTTP cheap checks happened BEFORE the AI plan call (H7)
    first_ai = next(i for i, e in enumerate(call_order) if e.startswith("ai:"))
    assert first_ai > 0 and all(e == "http" for e in call_order[:first_ai])

    with RunStore(out_dir, resume=True) as store:
        results = store.get_results()
        assert len(results) >= 6  # all cheap checks + AI hypothesis ran!
        assert any(r["source"] == "ai" for r in results)


def test_c3_h5_five_confirmed_bugs_and_truncated_ai_preserves_raw(tmp_path: Path) -> None:
    """§7 #5: 5 confirmed bugs all get policy decisions (even with --planner rules); truncated AI preserves trace."""
    paths = {f"/b{i}": {"get": {"responses": {"200": {"description": "ok"}}}} for i in range(5)}
    schema_path = tmp_path / "openapi.json"
    limits_path = tmp_path / "LIMITS.md"
    schema_path.write_text(json.dumps({"openapi": "3.0.3", "paths": paths}), encoding="utf-8")
    limits_path.write_text("hang: 5s\nslow: 1s\n", encoding="utf-8")
    out_dir = tmp_path / "runs" / "c3-rules"

    class _Always500(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(500)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *_: object) -> None:
            return

    with _LocalStubServer(_Always500) as svc:
        rc = execute_run(
            _make_args(
                schema_path,
                limits_path,
                svc.base_url,
                out=str(out_dir),
                planner="rules",
                max_rounds=1,
                deepen_policy="fixed_depth",
            ),
            stderr_stream=io.StringIO(),
        )
        assert rc == 0

    with RunStore(out_dir, resume=True) as store:
        confirmed = [r for r in store.get_results() if r["verdict"] == "confirmed"]
        p_decs = store.get_policy_decisions()
        assert len(confirmed) >= 5
        assert len(p_decs) >= len(confirmed)

    # H5: truncated AI policy JSON keeps real raw_response, tokens, cost, and finish_reason
    class _TruncatedAI:
        model = "trunc"

        def propose(self, ctx: Any) -> AIPlanRawResponse:
            return AIPlanRawResponse(
                content='{"decisions": [{"parent_id":',
                model="trunc",
                tokens={"input": 100, "output": 50, "total": 150},
                cost_usd=0.002,
                finish_reason="length",
            )

    from percuss.models import Budget, StepObservation, HypothesisResult

    hyp = Hypothesis("p1", "rule", "c", Endpoint("GET", "/b0"), Probe("single", [Step("GET", "/b0")]))
    obs = StepObservation(requests_sent=1, status_counts={"500": 1})
    res = HypothesisResult(hyp, Budget(), 0.0, obs, obs, [], "confirmed", "500", "error", {}, None, None, None, 0.1)
    pol = create_policy("ai_decides", ai_client=_TruncatedAI())
    ctx = DeepenContext(2, 3, 3, 60.0, 5, 60.0, [res], [res], {}, {"paths": {}}, "hang: 5s")
    decs, trace, _ = pol.decide(ctx)
    assert decs and decs[0].policy_name == "fixed_depth"
    assert trace is not None
    assert trace.raw_response == '{"decisions": [{"parent_id":'
    assert trace.finish_reason == "length"
    assert trace.tokens["total"] == 150
    assert trace.cost_usd == 0.002


def test_h3_exact_resume_command_from_report_and_reject_different_url(tmp_path: Path) -> None:
    """§7 #6: exact `percuss run --resume <dir>` command printed in report.md works; wrong URL fails."""
    schema_path = tmp_path / "openapi.json"
    limits_path = tmp_path / "LIMITS.md"
    out_dir = tmp_path / "runs" / "h3-run"
    schema_path.write_text(json.dumps({"openapi": "3.0.3", "paths": {"/ok": {"get": {"responses": {"200": {}}}}}}), encoding="utf-8")
    limits_path.write_text("hang: 5s\nslow: 1s\n", encoding="utf-8")

    class _Ok(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *_: object) -> None:
            return

    stop_evt = threading.Event()
    stop_evt.set()
    with _LocalStubServer(_Ok) as svc:
        rc = execute_run(
            _make_args(schema_path, limits_path, svc.base_url, out=str(out_dir)),
            stderr_stream=io.StringIO(),
            stop_event=stop_evt,
        )
        assert rc == 0

        report_md = (out_dir / "report.md").read_text(encoding="utf-8")
        m = re.search(r"`(percuss run --resume [^`]+)`", report_md)
        assert m is not None, report_md
        cmd = [sys.executable, "-m", "percuss.cli", *m.group(1).split()[1:]]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        assert proc.returncode == 0, proc.stderr

        # Refuses resuming against a different URL
        bad = subprocess.run(
            [*cmd, "--url", "http://127.0.0.1:9"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert bad.returncode == 2
        assert "different url" in bad.stderr.lower()


def test_h4_h6_two_resource_preflight_and_family_scoped_newness() -> None:
    """§7 #7: preflight on 2 resources keeps separate IDs & runs DELETE last; 500 boosts chance without penalizing other families."""
    store: dict[str, set[str]] = {"accounts": set(), "orders": set()}
    call_log: list[tuple[str, str]] = []

    class _TwoResource(BaseHTTPRequestHandler):
        def _send(self, code: int, obj: Any) -> None:
            self.send_response(code)
            self.send_header("content-type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(obj).encode("utf-8"))

        def do_POST(self) -> None:
            call_log.append(("POST", self.path))
            res = self.path.strip("/").split("/")[0]
            rid = f"{res}-1"
            store[res].add(rid)
            self._send(201, {"id": rid})

        def do_GET(self) -> None:
            call_log.append(("GET", self.path))
            parts = self.path.strip("/").split("/")
            if len(parts) == 1:
                self._send(200, [{"id": rid} for rid in store.get(parts[0], set())])
            elif parts[1] in store.get(parts[0], set()):
                self._send(200, {"id": parts[1]})
            else:
                self._send(404, {"err": "missing"})

        def do_PUT(self) -> None:
            call_log.append(("PUT", self.path))
            parts = self.path.strip("/").split("/")
            if len(parts) == 2 and parts[1] in store.get(parts[0], set()):
                self._send(200, {"id": parts[1]})
            else:
                self._send(404, {"err": "missing"})

        def do_DELETE(self) -> None:
            call_log.append(("DELETE", self.path))
            parts = self.path.strip("/").split("/")
            if len(parts) == 2 and parts[1] in store.get(parts[0], set()):
                store[parts[0]].remove(parts[1])
                self._send(200, {"deleted": parts[1]})
            else:
                self._send(404, {"err": "missing"})

        def log_message(self, *_: object) -> None:
            return

    schema = {
        "openapi": "3.0.3",
        "paths": {
            "/accounts": {"post": {"responses": {"201": {}}}, "get": {"responses": {"200": {}}}},
            "/accounts/{id}": {
                "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "string"}}],
                "get": {"responses": {"200": {}}},
                "put": {"responses": {"200": {}}},
                "delete": {"responses": {"200": {}}},
            },
            "/orders": {"post": {"responses": {"201": {}}}, "get": {"responses": {"200": {}}}},
            "/orders/{id}": {
                "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "string"}}],
                "get": {"responses": {"200": {}}},
                "put": {"responses": {"200": {}}},
                "delete": {"responses": {"200": {}}},
            },
        },
    }
    limits = BreakLimits(hang_timeout_s=5.0)
    with _LocalStubServer(_TwoResource) as svc:
        with Runner(svc.base_url, limits, "", deadline=time.monotonic() + 10.0) as runner:
            recs = runner.run_preflight(schema)
    assert len(recs) == 10
    assert all(r.ok for r in recs), [(r.endpoint, r.status_code, r.request) for r in recs if not r.ok]
    delete_indices = [i for i, (m, _) in enumerate(call_log) if m == "DELETE"]
    assert delete_indices == [8, 9]

    # H6: confirmed 500 marks endpoint strange (chance=5) and only lowers newness for same family
    from percuss.models import Budget, StepObservation, HypothesisResult

    reg = build_default_score_registry()
    st = ScoringState()
    h1 = Hypothesis("h1", "rule", "c", Endpoint("POST", "/orders"), Probe("single", [Step("POST", "/orders")]), rule_or_pattern_id="fam-a")
    obs = StepObservation(requests_sent=1, status_counts={"500": 1})
    st.record_result(HypothesisResult(h1, Budget(), 0.0, obs, obs, [], "confirmed", "500", "error", {}, None, None, None, 0.1))

    same_fam = Hypothesis("h2", "rule", "c", Endpoint("POST", "/orders"), Probe("single", [Step("POST", "/orders")]), rule_or_pattern_id="fam-a")
    diff_fam = Hypothesis("h3", "rule", "c", Endpoint("POST", "/orders"), Probe("burst", [Step("POST", "/orders")]), rule_or_pattern_id="fam-b")
    s_same = {p.name: p.value for p in reg.score_idea(same_fam, st).parts}
    s_diff = {p.name: p.value for p in reg.score_idea(diff_fam, st).parts}
    assert s_same["chance"] == 5 and s_same["newness"] == 1
    assert s_diff["chance"] == 5 and s_diff["newness"] == 4
