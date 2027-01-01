"""Tests for Eval #5 Iteration 3: BL-25, BL-29, BL-30 upgrades (ADR 0018)."""

from __future__ import annotations

import io
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import yaml

from percuss.cli import _build_parser, execute_run
from percuss.config import load_config
from percuss.limits import parse_limits_text
from percuss.models import Budget, Endpoint, Hypothesis, Probe, Step
from percuss.rules.boundary import BoundaryValuesRule
from percuss.rules.references import ReferenceArrayRule
from percuss.rules.workloads import SustainedLoadRule
from percuss.runner import Runner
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
# BL-25: negative minimum tests 0, enum variants + zero, numeric equal pairs
# ---------------------------------------------------------------------------

def test_bl25_negative_min_zero_enum_variant_and_numeric_equal_pairs(tmp_path: Path) -> None:
    body_schema = {
        "type": "object",
        "required": ["mode", "discount", "min_weight", "max_weight"],
        "properties": {
            "mode": {"type": "string", "enum": ["flat", "ratio"]},
            "discount": {"type": "number", "minimum": -10.0, "example": 1.0},
            "min_weight": {"type": "number", "minimum": 1.0, "example": 2.0},
            "max_weight": {"type": "number", "minimum": 5.0, "example": 10.0},
        },
    }
    schema = {
        "openapi": "3.0.3",
        "info": {"title": "Pricing Edge", "version": "1.0.0"},
        "paths": {
            "/health": {"get": {"responses": {"200": {"description": "ok"}}}},
            "/q-enum-bug": {
                "post": {
                    "requestBody": {"required": True, "content": {"application/json": {"schema": body_schema}}},
                    "responses": {"200": {"description": "ok"}},
                }
            },
            "/q-range-bug": {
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
    hyps = BoundaryValuesRule().apply([], schema)
    enum_bug_hyps = [h for h in hyps if h.endpoint.template == "/q-enum-bug"]
    # Negative minimum -> tests BOTH -10.0 and 0.0
    assert any(h.probe.steps[0].json["discount"] == -10.0 for h in enum_bug_hyps)
    assert any(h.probe.steps[0].json["discount"] == 0.0 for h in enum_bug_hyps)
    # Enum + zero combo
    assert any(
        h.probe.steps[0].json["mode"] == "ratio" and h.probe.steps[0].json["discount"] == 0.0
        for h in enum_bug_hyps
    )
    # Equal numeric pair: min_weight=max_weight
    assert any(
        h.field_or_param == "max_weight=min_weight"
        or (h.probe.steps[0].json["max_weight"] == h.probe.steps[0].json["min_weight"])
        for h in enum_bug_hyps
    )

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
            if self.path == "/q-enum-bug":
                if body.get("mode") == "ratio" and float(body.get("discount", 1)) == 0.0:
                    self._send(500, {"error": "ZeroDivisionError in ratio pricing"})
                    return
                self._send(200, {"total": 10})
                return
            if self.path == "/q-range-bug":
                if float(body.get("max_weight", 2)) == float(body.get("min_weight", 1)):
                    self._send(500, {"error": "ZeroDivisionError in weight span"})
                    return
                self._send(200, {"total": 10})
                return
            if self.path == "/q-safe":
                self._send(200, {"total": 10})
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
        assert confirmed == {"/q-enum-bug", "/q-range-bug"}
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(timeout=2)


# ---------------------------------------------------------------------------
# BL-30: ReferenceArrayRule cheap real-ID ramp up to 10k
# ---------------------------------------------------------------------------

def test_bl30_reference_array_real_id_ramp_catches_overflow(tmp_path: Path) -> None:
    schema = {
        "openapi": "3.0.3",
        "info": {"title": "Ref Ramp", "version": "1.0.0"},
        "paths": {
            "/health": {"get": {"responses": {"200": {"description": "ok"}}}},
            "/items": {
                "post": {
                    "requestBody": {"required": True, "content": {"application/json": {"schema": {"type": "object", "properties": {"name": {"type": "string", "example": "i"}}}}}},
                    "responses": {"201": {"description": "ok"}},
                }
            },
            "/bundles-bug": {
                "post": {
                    "requestBody": {"required": True, "content": {"application/json": {"schema": {"type": "object", "properties": {"item_ids": {"type": "array", "items": {"type": "string"}}}}}}},
                    "responses": {"201": {"description": "ok"}},
                }
            },
            "/bundles-safe": {
                "post": {
                    "requestBody": {"required": True, "content": {"application/json": {"schema": {"type": "object", "properties": {"item_ids": {"type": "array", "items": {"type": "string"}}}}}}},
                    "responses": {"201": {"description": "ok"}},
                }
            },
        },
    }
    hyps = ReferenceArrayRule(seed_counts=(10,)).apply([], schema)
    ramps = [h for h in hyps if h.probe.kind == "ramp" and h.endpoint.template == "/bundles-bug"]
    assert len(ramps) == 1
    assert ramps[0].probe.setup[0].save == {"ref_id": "/id"}
    assert ramps[0].probe.ramp_sizes == [100, 1000, 5000, 10000]

    lock = threading.Lock()
    valid_ids: set[str] = set()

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
                    valid_ids.clear()
                self._send(200, {"reset": True})
                return
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            if self.path == "/items":
                with lock:
                    iid = f"id-{len(valid_ids) + 1}"
                    valid_ids.add(iid)
                self._send(201, {"id": iid})
                return
            if self.path in {"/bundles-bug", "/bundles-safe"}:
                ids = body.get("item_ids") or []
                with lock:
                    if not ids or not all(x in valid_ids for x in ids):
                        self._send(404, {"error": "unknown item id"})
                        return
                if self.path == "/bundles-bug" and len(ids) >= 2000:
                    self._send(500, {"error": "SQL parameter overflow > 2000"})
                    return
                self._send(201, {"ok": True})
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
                            "boundary-values": False,
                            "reference-array": True,
                        },
                        "settings": {"reference-array": {"seed_counts": [10]}},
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
        assert confirmed == {"/bundles-bug"}
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(timeout=2)


# ---------------------------------------------------------------------------
# BL-29: SustainedLoadRule heavier_body & _run_soak request-budget -> not_found
# ---------------------------------------------------------------------------

def test_bl29_heavier_soak_catches_leak_and_healthy_budget_is_not_found() -> None:
    schema = {
        "openapi": "3.0.3",
        "info": {"title": "Soak", "version": "1.0.0"},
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
                                        "notes": {"type": "string", "maxLength": 1000, "example": "a"},
                                        "tags": {"type": "array", "maxItems": 10, "items": {"type": "string"}},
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
    hyps = SustainedLoadRule(heavier_body=True, payload_string_length=2000, payload_array_items=20).apply([], schema)
    assert len(hyps) == 1
    body = hyps[0].probe.steps[0].json
    assert body["notes"] == {"$text": {"of": "a", "count": 1000, "prefix": "u-{i}-"}}
    assert body["tags"] == {"$list": {"of": "x", "count": 10}}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_: Any) -> None:
            return

        def do_GET(self) -> None:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def do_POST(self) -> None:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"reset":true}')

    srv, base_url, reset_cmd, th = _start_server(Handler)
    try:
        limits = parse_limits_text("- hang: 1.5 s\n- error: any HTTP 5xx\n- slow: median of 5 sends over 1.0 s\n")
        hyp = Hypothesis(
            id="soak-cap",
            source="rule",
            claim="soak cap healthy",
            endpoint=Endpoint("GET", "/ok"),
            probe=Probe(kind="soak", steps=[Step("GET", "/ok")], duration_s=5.0),
            budget=Budget(max_requests=10, max_parallel=1),
        )
        with Runner(base_url, limits, reset_cmd, time.monotonic() + 10.0) as runner:
            res = runner.run_hypothesis(hyp)
        assert res.verdict == "not_found"
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(timeout=2)


def test_percuss_yaml_loads_iteration3_settings() -> None:
    cfg = load_config()
    assert cfg.rules.settings["boundary-values"]["include_enum_variants"] is True
    assert cfg.rules.settings["sustained-load"]["heavier_body"] is True
    assert cfg.rules.settings["sustained-load"]["payload_string_length"] == 16000
    assert cfg.rules.settings["reference-array"]["include_repeat_id_ramp"] is True
    assert cfg.rules.settings["reference-array"]["ramp_sizes"] == [100, 1000, 5000, 10000]
