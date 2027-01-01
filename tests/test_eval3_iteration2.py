"""Tests for Eval #3 Iteration 2: BL-25, BL-26, BL-28, BL-29, BL-30, RB-2 (ADR 0016)."""

from __future__ import annotations

import io
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import yaml

from percuss.ai_contract import build_planner_prompt
from percuss.cli import _build_parser, execute_run
from percuss.config import load_config
from percuss.models import PreflightRecord
from percuss.rules import generate_rule_hypotheses
from percuss.rules.boundary import BoundaryValuesRule
from percuss.rules.contention import TransferDeadlockRule
from percuss.rules.lifecycle import LifecycleRule
from percuss.rules.references import ReferenceArrayRule
from percuss.rules.workloads import RepeatedOperationsRule, SustainedLoadRule
from percuss.storage import RunStore


class _LocalHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    request_queue_size = 128


def _start_server(
    handler_cls: type[BaseHTTPRequestHandler],
) -> tuple[_LocalHTTPServer, str, str, threading.Thread]:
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
# BL-25 follow-up: 2-level nested numeric boundaries & equal field pairs
# ---------------------------------------------------------------------------

def test_bl25_two_level_nested_zero_and_equal_pairs_end_to_end(tmp_path: Path) -> None:
    body_schema = {
        "type": "object",
        "required": ["from_depot", "to_depot", "items"],
        "properties": {
            "from_depot": {"type": "string", "example": "DEP-A"},
            "to_depot": {"type": "string", "example": "DEP-B"},
            "items": {
                "type": "array",
                "minItems": 1,
                "items": {
                    "type": "object",
                    "required": ["dims"],
                    "properties": {
                        "dims": {
                            "type": "object",
                            "required": ["width", "height"],
                            "properties": {
                                "width": {"type": "number", "minimum": 0, "example": 5.0},
                                "height": {"type": "number", "minimum": 0, "example": 4.0},
                            },
                        }
                    },
                },
            },
        },
    }
    schema = {
        "openapi": "3.0.3",
        "info": {"title": "2-Level Quote Bounds", "version": "1.0.0"},
        "paths": {
            "/health": {"get": {"responses": {"200": {"description": "ok"}}}},
            "/q-nested-bug": {
                "post": {
                    "requestBody": {"required": True, "content": {"application/json": {"schema": body_schema}}},
                    "responses": {"200": {"description": "ok"}},
                }
            },
            "/q-equal-bug": {
                "post": {
                    "requestBody": {"required": True, "content": {"application/json": {"schema": body_schema}}},
                    "responses": {"200": {"description": "ok"}},
                }
            },
            "/q-safe": {
                "post": {
                    "requestBody": {"required": True, "content": {"application/json": {"schema": body_schema}}},
                    "responses": {"200": {"description": "ok"}},
                }
            },
        },
    }
    rule = BoundaryValuesRule()
    hyps = rule.apply([], schema)
    nested_fields = {h.field_or_param for h in hyps if h.endpoint.template == "/q-nested-bug"}
    assert "items[].dims.width" in nested_fields
    assert "items[].dims.height,items[].dims.width" in nested_fields
    assert "from_depot=to_depot" in nested_fields

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_: Any) -> None:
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

        def do_GET(self) -> None:
            self._send(200 if self.path == "/health" else 404, {"ok": self.path == "/health"})

        def do_POST(self) -> None:
            if self.path == "/reset":
                self._send(200, {"reset": True})
                return
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            if self.path == "/q-nested-bug":
                dims = ((body.get("items") or [{}])[0]).get("dims") or {}
                if float(dims.get("width", 1)) == 0.0 and float(dims.get("height", 1)) == 0.0:
                    self._send(500, {"error": "ZeroDivisionError on zero box area"})
                    return
                self._send(200, {"quote": 10})
                return
            if self.path == "/q-equal-bug":
                if body.get("from_depot") == body.get("to_depot"):
                    self._send(500, {"error": "ZeroDivisionError on zero distance"})
                    return
                self._send(200, {"quote": 10})
                return
            if self.path == "/q-safe":
                self._send(200, {"quote": 10})
                return
            self._send(404, {"error": "not found"})

    srv, base_url, reset_cmd, th = _start_server(Handler)
    try:
        sp, lp, cp = tmp_path / "s.json", tmp_path / "l.md", tmp_path / "c.yaml"
        sp.write_text(json.dumps(schema), encoding="utf-8")
        lp.write_text("- hang: 1.5 s\n- error: any HTTP 5xx\n- slow: median of 5 sends over 0.2 s\n", encoding="utf-8")
        cp.write_text(
            yaml.safe_dump(
                {
                    "rules": {
                        "enabled": {
                            "unbounded-array": False,
                            "concurrent-write": False,
                            "repeated-operations": False,
                            "sustained-load": False,
                            "boundary-values": True,
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        run_dir = tmp_path / "run"
        args = _build_parser().parse_args(
            ["run", "--schema", str(sp), "--limits", str(lp), "--url", base_url, "--reset", reset_cmd, "--config", str(cp), "--out", str(run_dir)]
        )
        assert execute_run(args, stderr_stream=io.StringIO()) == 0
        with RunStore(run_dir, resume=True) as store:
            confirmed = {r["endpoint"]["template"] for r in store.get_results() if r["verdict"] == "confirmed"}
        assert confirmed == {"/q-nested-bug", "/q-equal-bug"}
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(timeout=2)


# ---------------------------------------------------------------------------
# BL-26: chained state-advancing -> terminal action lifecycle
# ---------------------------------------------------------------------------

def test_bl26_chained_in_transit_cancel_caught(tmp_path: Path) -> None:
    schema = {
        "openapi": "3.0.3",
        "info": {"title": "Chained Lifecycle", "version": "1.0.0"},
        "paths": {
            "/health": {"get": {"responses": {"200": {"description": "ok"}}}},
            "/shipments": {
                "post": {
                    "requestBody": {"required": True, "content": {"application/json": {"schema": {"type": "object", "properties": {"dest": {"type": "string", "example": "NYC"}}}}}},
                    "responses": {"201": {"description": "ok"}},
                }
            },
            "/shipments/{id}/events": {
                "post": {
                    "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "string"}}],
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["status"],
                                    "properties": {"status": {"type": "string", "enum": ["CREATED", "IN_TRANSIT"]}},
                                }
                            }
                        },
                    },
                    "responses": {"200": {"description": "ok"}},
                }
            },
            "/shipments/{id}/cancel": {
                "post": {
                    "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "string"}}],
                    "responses": {"200": {"description": "ok"}},
                }
            },
        },
    }
    rule = LifecycleRule()
    hyps = rule.apply([], schema)
    chains = [h for h in hyps if h.field_or_param.startswith("chain")]
    assert chains
    assert any(
        len(h.probe.steps) == 3
        and h.probe.steps[1].json.get("status") == "IN_TRANSIT"
        and h.probe.steps[2].path.endswith("/cancel")
        for h in chains
    )

    lock = threading.Lock()
    states: dict[str, str] = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_: Any) -> None:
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

        def do_GET(self) -> None:
            self._send(200 if self.path == "/health" else 404, {"ok": self.path == "/health"})

        def do_POST(self) -> None:
            if self.path == "/reset":
                with lock:
                    states.clear()
                self._send(200, {"reset": True})
                return
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            if self.path == "/shipments":
                with lock:
                    sid = f"s-{len(states) + 1}"
                    states[sid] = "CREATED"
                self._send(201, {"id": sid})
                return
            parts = self.path.strip("/").split("/")
            if len(parts) == 3 and parts[0] == "shipments":
                sid, action = parts[1], parts[2]
                with lock:
                    if sid not in states:
                        self._send(404, {"error": "not found"})
                        return
                    if action == "events":
                        states[sid] = str(body.get("status", "CREATED"))
                        self._send(200, {"id": sid, "status": states[sid]})
                        return
                    if action == "cancel":
                        if states[sid] == "IN_TRANSIT":
                            self._send(500, {"error": "IllegalStateException canceling IN_TRANSIT"})
                            return
                        states[sid] = "CANCELLED"
                        self._send(200, {"id": sid, "status": "CANCELLED"})
                        return
            self._send(404, {"error": "not found"})

    srv, base_url, reset_cmd, th = _start_server(Handler)
    try:
        sp, lp, cp = tmp_path / "s.json", tmp_path / "l.md", tmp_path / "c.yaml"
        sp.write_text(json.dumps(schema), encoding="utf-8")
        lp.write_text("- hang: 1.5 s\n- error: any HTTP 5xx\n- slow: median of 5 sends over 0.2 s\n", encoding="utf-8")
        cp.write_text(
            yaml.safe_dump({"rules": {"enabled": {"concurrent-write": False, "repeated-operations": False, "boundary-values": False, "lifecycle": True}}}),
            encoding="utf-8",
        )
        run_dir = tmp_path / "run"
        args = _build_parser().parse_args(
            ["run", "--schema", str(sp), "--limits", str(lp), "--url", base_url, "--reset", reset_cmd, "--config", str(cp), "--out", str(run_dir)]
        )
        assert execute_run(args, stderr_stream=io.StringIO()) == 0
        with RunStore(run_dir, resume=True) as store:
            confirmed = {r["endpoint"]["template"] for r in store.get_results() if r["verdict"] == "confirmed"}
        assert confirmed == {"/shipments/{id}/cancel"}
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(timeout=2)


# ---------------------------------------------------------------------------
# BL-28: TransferDeadlockRule on POST-created & GET-listed resource pairs
# ---------------------------------------------------------------------------

def test_bl28_transfer_deadlock_catches_ab_ba_contention(tmp_path: Path) -> None:
    schema = {
        "openapi": "3.0.3",
        "info": {"title": "Transfers", "version": "1.0.0"},
        "paths": {
            "/health": {"get": {"responses": {"200": {"description": "ok"}}}},
            "/depots": {
                "get": {
                    "responses": {
                        "200": {
                            "description": "ok",
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "array",
                                        "items": {"type": "object", "properties": {"id": {"type": "string"}}},
                                    }
                                }
                            },
                        }
                    }
                }
            },
            "/transfers": {
                "post": {
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["from_depot_id", "to_depot_id", "count"],
                                    "properties": {
                                        "from_depot_id": {"type": "string", "example": "a"},
                                        "to_depot_id": {"type": "string", "example": "b"},
                                        "count": {"type": "integer", "example": 1},
                                    },
                                }
                            }
                        },
                    },
                    "responses": {"200": {"description": "ok"}},
                }
            },
        },
    }
    hyps = TransferDeadlockRule(repeat=12, parallel=6).apply([], schema)
    assert len(hyps) == 1
    assert hyps[0].probe.kind == "workload"
    assert hyps[0].probe.setup[0].save == {"res_a": "/0/id", "res_b": "/1/id"}
    assert hyps[0].probe.steps[0].json["from_depot_id"] == "{res_a}"
    assert hyps[0].probe.steps[1].json["from_depot_id"] == "{res_b}"

    lock = threading.Lock()
    inflight_pairs: list[tuple[str, str]] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_: Any) -> None:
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

        def do_GET(self) -> None:
            if self.path == "/health":
                self._send(200, {"ok": True})
                return
            if self.path == "/depots":
                self._send(200, [{"id": "DEP-1"}, {"id": "DEP-2"}])
                return
            self._send(404, {"error": "not found"})

        def do_POST(self) -> None:
            if self.path == "/reset":
                with lock:
                    inflight_pairs.clear()
                self._send(200, {"reset": True})
                return
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            if self.path == "/transfers":
                src, dst = str(body.get("from_depot_id", "")), str(body.get("to_depot_id", ""))
                if src not in {"DEP-1", "DEP-2"} or dst not in {"DEP-1", "DEP-2"} or src == dst:
                    self._send(400, {"error": "invalid depots"})
                    return
                pair = (src, dst)
                opp = (dst, src)
                with lock:
                    inflight_pairs.append(pair)
                    has_opp = opp in inflight_pairs
                time.sleep(0.03)
                with lock:
                    has_opp = has_opp or (opp in inflight_pairs)
                    inflight_pairs.remove(pair)
                if has_opp:
                    self._send(500, {"error": "DeadlockException on opposite depot locks"})
                    return
                self._send(200, {"ok": True})
                return
            self._send(404, {"error": "not found"})

    srv, base_url, reset_cmd, th = _start_server(Handler)
    try:
        sp, lp, cp = tmp_path / "s.json", tmp_path / "l.md", tmp_path / "c.yaml"
        sp.write_text(json.dumps(schema), encoding="utf-8")
        lp.write_text("- hang: 1.5 s\n- error: any HTTP 5xx\n- slow: median of 5 sends over 0.2 s\n", encoding="utf-8")
        cp.write_text(
            yaml.safe_dump(
                {
                    "rules": {
                        "enabled": {
                            "concurrent-write": False,
                            "repeated-operations": False,
                            "boundary-values": False,
                            "mixed-concurrency": False,
                            "sustained-load": False,
                            "transfer-deadlock": True,
                        },
                        "settings": {"transfer-deadlock": {"repeat": 12, "parallel": 6}},
                    }
                }
            ),
            encoding="utf-8",
        )
        run_dir = tmp_path / "run"
        args = _build_parser().parse_args(
            ["run", "--schema", str(sp), "--limits", str(lp), "--url", base_url, "--reset", reset_cmd, "--config", str(cp), "--out", str(run_dir)]
        )
        assert execute_run(args, stderr_stream=io.StringIO()) == 0
        with RunStore(run_dir, resume=True) as store:
            confirmed = {r["endpoint"]["template"] for r in store.get_results() if r["verdict"] == "confirmed"}
        assert confirmed == {"/transfers"}
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(timeout=2)


# ---------------------------------------------------------------------------
# BL-29 + BL-30 + RB-2: write-only repeated/soak, maxItems>=50 & nested *_id, AI baselines
# ---------------------------------------------------------------------------

def test_bl29_write_only_and_heavier_body() -> None:
    schema = {
        "openapi": "3.0.3",
        "info": {"title": "WriteOnly", "version": "1.0.0"},
        "paths": {
            "/manifests": {
                "post": {
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "properties": {
                                        "notes": {"type": "string", "maxLength": 120, "example": "ok"}
                                    },
                                }
                            }
                        },
                    },
                    "responses": {"201": {"description": "ok"}},
                }
            }
        },
    }
    rep = RepeatedOperationsRule().apply([], schema)
    assert len(rep) == 1
    assert rep[0].probe.steps[0].json["notes"] == {"$text": {"of": "a", "count": 120, "prefix": "u-{i}-"}}

    soak = SustainedLoadRule().apply([], schema)
    assert len(soak) == 1
    assert soak[0].probe.kind == "soak"
    assert soak[0].endpoint.method == "POST"


def test_bl30_clamped_max_items_and_nested_object_ref_ids() -> None:
    schema = {
        "openapi": "3.0.3",
        "info": {"title": "Nested Refs", "version": "1.0.0"},
        "paths": {
            "/shipments": {
                "post": {
                    "requestBody": {"required": True, "content": {"application/json": {"schema": {"type": "object", "properties": {"code": {"type": "string", "example": "S1"}}}}}},
                    "responses": {"201": {"description": "ok"}},
                }
            },
            "/manifests": {
                "post": {
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "properties": {
                                        "shipment_ids": {
                                            "type": "array",
                                            "maxItems": 200,
                                            "items": {"type": "string"},
                                        },
                                        "entries": {
                                            "type": "array",
                                            "items": {
                                                "type": "object",
                                                "properties": {
                                                    "shipment_id": {"type": "string"},
                                                    "bay": {"type": "integer", "example": 1},
                                                },
                                            },
                                        },
                                    },
                                }
                            }
                        },
                    },
                    "responses": {"201": {"description": "ok"}},
                }
            },
        },
    }
    hyps = generate_rule_hypotheses(schema)
    arr_hyps = [h for h in hyps if h.rule_or_pattern_id == "unbounded-array" and h.field_or_param == "shipment_ids"]
    assert arr_hyps and arr_hyps[0].probe.ramp_sizes == [10, 100, 200]

    ref_hyps = ReferenceArrayRule().apply([], schema)
    entries_hyps = [h for h in ref_hyps if h.field_or_param == "entries"]
    assert len(entries_hyps) == 3  # 50, 1050, and cheap 1-ID ramp
    single_entries = [h for h in entries_hyps if h.probe.kind == "single"]
    assert single_entries[0].probe.setup[0].save_collect == {"ref_ids": "/id"}
    assert single_entries[0].probe.steps[0].json["entries"]["$list"]["of"]["shipment_id"] == "{ref_ids[j]}"


def test_rb2_build_planner_prompt_includes_working_preflight_baselines() -> None:
    schema = {"openapi": "3.0.3", "info": {"title": "T", "version": "1.0.0"}, "paths": {"/health": {"get": {"responses": {"200": {"description": "ok"}}}}}}
    pf = {
        ("GET", "/health"): PreflightRecord(endpoint="GET /health", status_code=200, ok=True, request={"method": "GET", "path": "/health"}, saved_vars={"tid": "1"}),
        ("POST", "/bad"): PreflightRecord(endpoint="POST /bad", status_code=404, ok=False),
    }
    prompt = build_planner_prompt(schema=schema, limits_text="", patterns_text="", existing_hypotheses=[], max_hypotheses=10, preflight_map=pf)
    assert "Working preflight baselines" in prompt
    assert "GET /health" in prompt
    assert "POST /bad" not in prompt


def test_percuss_yaml_loads_iteration2_settings() -> None:
    cfg = load_config()
    assert cfg.rules.enabled["transfer-deadlock"] is True
    assert cfg.rules.settings["boundary-values"]["max_nested_depth"] == 2
    assert cfg.rules.settings["lifecycle"]["chain_actions"] is True
    assert cfg.rules.settings["repeated-operations"]["max_hypotheses"] == 8
    assert cfg.rules.settings["sustained-load"]["allow_write_only"] is True
    assert cfg.rules.settings["reference-array"]["seed_counts"] == [50, 1050]
