"""Tests for Eval #3 Iteration 1: BL-25, BL-27, BL-31, and RB-1 (ADR 0015)."""

from __future__ import annotations

import fnmatch
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import yaml

from percuss.ai_contract import validate_and_merge_ai_plan
from percuss.cli import _build_parser, execute_run
from percuss.grouping import group_confirmed_findings
from percuss.models import (
    Budget,
    Endpoint,
    Hypothesis,
    HypothesisResult,
    Probe,
    Step,
    StepObservation,
)
from percuss.rules.boundary import BoundaryValuesRule
from percuss.rules.search import WildcardSearchRule
from percuss.storage import RunStore


class _LocalHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    request_queue_size = 128


def _start_server(handler_cls: type[BaseHTTPRequestHandler]) -> tuple[_LocalHTTPServer, str, str, threading.Thread]:
    server = _LocalHTTPServer(("127.0.0.1", 0), handler_cls)
    host, port = server.server_address
    base_url = f"http://{host}:{port}"
    reset_cmd = (
        f"python3 -c \"import urllib.request; "
        f"urllib.request.urlopen(urllib.request.Request('{base_url}/reset', method='POST')).read()\""
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, base_url, reset_cmd, thread


# ---------------------------------------------------------------------------
# BL-25: nested object & array-of-object numeric boundaries + exclusiveMinimum
# ---------------------------------------------------------------------------

def _nested_boundary_schema() -> dict[str, Any]:
    body = {
        "type": "object",
        "required": ["dims", "items"],
        "properties": {
            "excl_pos": {"type": "number", "exclusiveMinimum": 0, "example": 1.5},
            "excl_oa30": {"type": "integer", "minimum": 0, "exclusiveMinimum": True, "example": 2},
            "dims": {
                "type": "object",
                "required": ["width"],
                "properties": {"width": {"type": "number", "minimum": 0, "example": 10.0}},
            },
            "items": {
                "type": "array",
                "minItems": 1,
                "items": {
                    "type": "object",
                    "required": ["weight_kg"],
                    "properties": {"weight_kg": {"type": "number", "minimum": 0, "example": 2.5}},
                },
            },
        },
    }
    return {
        "openapi": "3.1.0",
        "info": {"title": "Nested Bounds", "version": "1.0.0"},
        "paths": {
            "/health": {"get": {"responses": {"200": {"description": "ok"}}}},
            "/quote-bug": {
                "post": {
                    "requestBody": {"required": True, "content": {"application/json": {"schema": body}}},
                    "responses": {"200": {"description": "ok"}},
                }
            },
            "/quote-safe": {
                "post": {
                    "requestBody": {"required": True, "content": {"application/json": {"schema": body}}},
                    "responses": {"200": {"description": "ok"}},
                }
            },
        },
    }


def test_bl25_nested_boundary_respects_exclusive_min_and_toggle() -> None:
    schema = _nested_boundary_schema()
    rule = BoundaryValuesRule()
    hyps = rule.apply([], schema)
    bug_fields = {h.field_or_param for h in hyps if h.endpoint.template == "/quote-bug"}
    assert "dims.width" in bug_fields
    assert "items[].weight_kg" in bug_fields
    # ADR 0019: exclusiveMinimum fields now step strictly above the bound (not skipped)
    assert "excl_pos" in bug_fields
    assert "excl_oa30" in bug_fields
    pos_hyp = next(h for h in hyps if h.endpoint.template == "/quote-bug" and h.field_or_param == "excl_pos")
    oa30_hyp = next(h for h in hyps if h.endpoint.template == "/quote-bug" and h.field_or_param == "excl_oa30")
    assert pos_hyp.probe.steps[0].json["excl_pos"] > 0
    assert oa30_hyp.probe.steps[0].json["excl_oa30"] == 1

    rule_off = rule.with_settings({"include_nested": False})
    hyps_off = rule_off.apply([], schema)
    bug_fields_off = {h.field_or_param for h in hyps_off if h.endpoint.template == "/quote-bug"}
    assert "dims.width" not in bug_fields_off
    assert "items[].weight_kg" not in bug_fields_off


def test_bl25_nested_zero_divide_by_zero_end_to_end(tmp_path: Path) -> None:
    schema = _nested_boundary_schema()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send(self, code: int, obj: Any) -> None:
            raw = json.dumps(obj).encode("utf-8")
            try:
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_GET(self) -> None:  # noqa: N802
            self._send(200 if self.path == "/health" else 404, {"ok": self.path == "/health"})

        def do_POST(self) -> None:  # noqa: N802
            if self.path == "/reset":
                self._send(200, {"reset": True})
                return
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            if self.path == "/quote-bug":
                items = body.get("items") or []
                if items and float(items[0].get("weight_kg", 1)) == 0.0:
                    self._send(500, {"error": "ZeroDivisionError: division by zero"})
                    return
                self._send(200, {"price": 10.0})
                return
            if self.path == "/quote-safe":
                self._send(200, {"price": 10.0})
                return
            self._send(404, {"error": "not found"})

    server, base_url, reset_cmd, thread = _start_server(Handler)
    try:
        schema_path = tmp_path / "openapi.json"
        limits_path = tmp_path / "LIMITS.md"
        cfg_path = tmp_path / "cfg.yaml"
        schema_path.write_text(json.dumps(schema), encoding="utf-8")
        limits_path.write_text("- hang: 1.5 s\n- error: any HTTP 5xx\n- slow: median of 5 sends over 0.2 s\n", encoding="utf-8")
        cfg_path.write_text(
            yaml.safe_dump(
                {
                    "rules": {
                        "enabled": {
                            "unbounded-array": False,
                            "concurrent-write": False,
                            "repeated-operations": False,
                            "boundary-values": True,
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        run_dir = tmp_path / "run"
        args = _build_parser().parse_args(
            [
                "run",
                "--schema", str(schema_path),
                "--limits", str(limits_path),
                "--url", base_url,
                "--reset", reset_cmd,
                "--config", str(cfg_path),
                "--max-seconds", "20",
                "--out", str(run_dir),
            ]
        )
        assert execute_run(args, stderr_stream=io.StringIO()) == 0
        with RunStore(run_dir, resume=True) as store:
            confirmed = {
                r["endpoint"].get("template") or r["endpoint"].get("path")
                for r in store.get_results()
                if r.get("verdict") == "confirmed"
            }
        assert confirmed == {"/quote-bug"}
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


# ---------------------------------------------------------------------------
# BL-27: maxLength-capped, nested-field, token-matched glob/regex wildcard search
# ---------------------------------------------------------------------------

def _nested_search_schema() -> dict[str, Any]:
    post_body = {
        "type": "object",
        "required": ["label", "items"],
        "properties": {
            "label": {"type": "string", "maxLength": 20, "example": "order"},
            "items": {
                "type": "array",
                "minItems": 1,
                "items": {
                    "type": "object",
                    "required": ["description"],
                    "properties": {"description": {"type": "string", "maxLength": 120, "example": "box"}},
                },
            },
        },
    }
    search_get = {
        "parameters": [{"name": "text_pattern", "in": "query", "schema": {"type": "string", "example": "box"}}],
        "responses": {"200": {"description": "ok"}},
    }
    return {
        "openapi": "3.0.3",
        "info": {"title": "Nested Search", "version": "1.0.0"},
        "paths": {
            "/health": {"get": {"responses": {"200": {"description": "ok"}}}},
            "/orders-bug": {
                "post": {
                    "requestBody": {"required": True, "content": {"application/json": {"schema": post_body}}},
                    "responses": {"201": {"description": "created"}},
                },
                "get": search_get,
            },
            "/orders-safe": {
                "post": {
                    "requestBody": {"required": True, "content": {"application/json": {"schema": post_body}}},
                    "responses": {"201": {"description": "created"}},
                },
                "get": search_get,
            },
        },
    }


def test_bl27_wildcard_search_caps_maxlength_and_seeds_nested_and_glob_patterns(tmp_path: Path) -> None:
    schema = _nested_search_schema()
    rule = WildcardSearchRule()
    hyps = rule.apply([], schema)
    bug_hyps = [h for h in hyps if h.endpoint.template == "/orders-bug"]
    assert len(bug_hyps) == 3
    patterns = {h.probe.steps[1].query["text_pattern"] for h in bug_hyps}
    assert "*a*a*a*a*a*a*a*a*b" in patterns
    assert "%a%a%a%a%a%a%a%a%b" in patterns
    assert "(a+)+b" in patterns
    # Top-level label capped at maxLength=20, nested items[].description capped at maxLength=120
    seed_json = bug_hyps[0].probe.steps[0].json
    assert seed_json["label"] == {"$text": {"of": "a", "count": 20}}
    assert seed_json["items"][0]["description"] == {"$text": {"of": "a", "count": 120}}

    lock = threading.Lock()
    bug_descs: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send(self, code: int, obj: Any) -> None:
            raw = json.dumps(obj).encode("utf-8")
            try:
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_GET(self) -> None:  # noqa: N802
            parts = urlsplit(self.path)
            qs = parse_qs(parts.query)
            pat = (qs.get("text_pattern") or [""])[0]
            if parts.path == "/health":
                self._send(200, {"ok": True})
                return
            if parts.path == "/orders-bug":
                with lock:
                    descs = list(bug_descs)
                # Simulate glob backtracking failure on repeated '*' with non-matching tail
                if pat.count("*") >= 4 and pat.endswith("b") and any(len(d) >= 50 for d in descs):
                    _ = fnmatch.fnmatch("a" * 20, pat)
                    self._send(500, {"error": "glob backtracking timeout"})
                    return
                self._send(200, [])
                return
            if parts.path == "/orders-safe":
                self._send(200, [])
                return
            self._send(404, {"error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            if self.path == "/reset":
                with lock:
                    bug_descs.clear()
                self._send(200, {"reset": True})
                return
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            if len(str(body.get("label", ""))) > 20:
                self._send(400, {"error": "label exceeds maxLength"})
                return
            items = body.get("items") or []
            desc = str(items[0].get("description", "")) if items else ""
            if len(desc) > 120:
                self._send(400, {"error": "description exceeds maxLength"})
                return
            if self.path == "/orders-bug":
                with lock:
                    bug_descs.append(desc)
                self._send(201, {"ok": True})
                return
            if self.path == "/orders-safe":
                self._send(201, {"ok": True})
                return
            self._send(404, {"error": "not found"})

    server, base_url, reset_cmd, thread = _start_server(Handler)
    try:
        schema_path = tmp_path / "openapi.json"
        limits_path = tmp_path / "LIMITS.md"
        cfg_path = tmp_path / "cfg.yaml"
        schema_path.write_text(json.dumps(schema), encoding="utf-8")
        limits_path.write_text("- hang: 1.5 s\n- error: any HTTP 5xx\n- slow: median of 5 sends over 0.2 s\n", encoding="utf-8")
        cfg_path.write_text(
            yaml.safe_dump(
                {
                    "rules": {
                        "enabled": {
                            "unbounded-array": False,
                            "unbounded-string": False,
                            "concurrent-write": False,
                            "repeated-operations": False,
                            "boundary-values": False,
                            "mixed-concurrency": False,
                            "sustained-load": False,
                            "wildcard-search": True,
                        },
                        "settings": {
                            "wildcard-search": {
                                "seed_count": 5,
                                "seed_text_length": 2000,
                            }
                        },
                    }
                }
            ),
            encoding="utf-8",
        )
        run_dir = tmp_path / "run"
        args = _build_parser().parse_args(
            [
                "run",
                "--schema", str(schema_path),
                "--limits", str(limits_path),
                "--url", base_url,
                "--reset", reset_cmd,
                "--config", str(cfg_path),
                "--max-seconds", "20",
                "--out", str(run_dir),
            ]
        )
        assert execute_run(args, stderr_stream=io.StringIO()) == 0
        with RunStore(run_dir, resume=True) as store:
            confirmed = {
                r["endpoint"].get("template") or r["endpoint"].get("path")
                for r in store.get_results()
                if r.get("verdict") == "confirmed"
            }
        assert confirmed == {"/orders-bug"}
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


# ---------------------------------------------------------------------------
# BL-31: ledger field_or_param + lineage-preserving exact value:* grouping
# ---------------------------------------------------------------------------

def test_bl31_ledger_serializes_field_or_param_and_groups_value_lineage() -> None:
    hyp = Hypothesis(
        id="rule-018",
        source="rule",
        rule_or_pattern_id="date-range-cross-field",
        field_or_param="from,interval_minutes,to",
        claim="widest date range",
        endpoint=Endpoint("GET", "/reports/daily", template="/reports/daily"),
        probe=Probe(
            kind="single",
            steps=[Step("GET", "/reports/daily", query={"from": "1970-01-01", "to": "9999-12-31", "interval_minutes": 1})],
        ),
        budget=Budget(max_requests=5, max_parallel=1),
        case_id="c-root",
    )
    obs = StepObservation(requests_sent=1, connection_failures=1)
    res = HypothesisResult(
        hypothesis=hyp,
        budget_used=hyp.budget,
        reset_duration_s=0.0,
        total_observation=obs,
        final_step=obs,
        step_failures=[],
        verdict="confirmed",
        verdict_reason="crash",
        breaks="crash",
        tested_bounds={"requests_sent": 1},
        confirmation_replay=None,
        reproducer_path=None,
        reproducer=None,
        duration_s=0.1,
        case_id="c-root",
    )
    ledger_dict = res.to_ledger_dict()
    assert ledger_dict["field_or_param"] == "from,interval_minutes,to"
    assert ledger_dict["is_narrowing"] is False

    # 1 root + 4 AI-narrowed children with same query param set -> 1 group
    c1 = {
        "id": "ai-p2-rule-018-c1",
        "parent_id": "rule-018",
        "case_id": "c-1",
        "endpoint": {"method": "GET", "path": "/reports/daily", "template": "/reports/daily"},
        "breaks": "crash",
        "probe": {"kind": "single", "steps": [{"method": "GET", "path": "/reports/daily", "query": {"from": "2000-01-01", "to": "2050-01-01", "interval_minutes": 1}}]},
        "tested_bounds": {"requests_sent": 2},
    }
    c2 = {
        "id": "ai-p3-c1-c1",
        "parent_id": "ai-p2-rule-018-c1",
        "case_id": "c-2",
        "endpoint": {"method": "GET", "path": "/reports/daily", "template": "/reports/daily"},
        "breaks": "crash",
        "probe": {"kind": "single", "steps": [{"method": "GET", "path": "/reports/daily", "query": {"from": "2000-01-01", "to": "2010-01-01", "interval_minutes": 1}}]},
        "tested_bounds": {"requests_sent": 2},
    }
    # Different failure family MUST stay separate
    diff_family = {**c1, "id": "ai-err", "case_id": "c-err", "breaks": "error"}
    # Different query key set MUST stay separate
    diff_params = {
        "id": "ai-other-q",
        "parent_id": "rule-018",
        "case_id": "c-other",
        "endpoint": {"method": "GET", "path": "/reports/daily", "template": "/reports/daily"},
        "breaks": "crash",
        "probe": {"kind": "single", "steps": [{"method": "GET", "path": "/reports/daily", "query": {"bucket": "day"}}]},
        "tested_bounds": {"requests_sent": 2},
    }
    groups = group_confirmed_findings([ledger_dict, c1, c2, diff_family, diff_params])
    assert len(groups) == 3
    by_key = {g.key: [m["id"] for m in g.members] for g in groups}
    root_group_members = [v for k, v in by_key.items() if "rule-018" in v][0]
    assert set(root_group_members) == {"rule-018", "ai-p2-rule-018-c1", "ai-p3-c1-c1"}


# ---------------------------------------------------------------------------
# RB-1: static undefined template variable rejection in AI validation
# ---------------------------------------------------------------------------

def test_rb1_rejects_undefined_template_variable_and_allows_saved_setup() -> None:
    payload = json.dumps(
        {
            "order": [],
            "hypotheses": [
                {
                    "claim": "bad mixed probe using undefined sid",
                    "endpoint": {"method": "GET", "path": "/shipments/{id}/events"},
                    "probe": {
                        "kind": "mixed",
                        "steps": [
                            {"method": "POST", "path": "/shipments", "json": {}, "save": {"sid": "/id"}},
                            {"method": "GET", "path": "/shipments/{sid}/events"},
                        ],
                    },
                    "budget": {"max_requests": 10, "max_parallel": 2},
                },
                {
                    "claim": "good workload probe saving sid in setup",
                    "endpoint": {"method": "GET", "path": "/shipments/{id}/events"},
                    "probe": {
                        "kind": "workload",
                        "setup": [
                            {"method": "POST", "path": "/shipments", "json": {}, "save": {"sid": "/id"}},
                        ],
                        "steps": [
                            {"method": "GET", "path": "/shipments/{sid}/events"},
                        ],
                    },
                    "budget": {"max_requests": 10, "max_parallel": 2},
                },
            ],
        }
    )
    merged, dropped = validate_and_merge_ai_plan(payload, [])
    assert len(merged) == 1
    assert merged[0].probe.kind == "workload"
    assert len(dropped) == 1
    assert "sid" in dropped[0].reason
