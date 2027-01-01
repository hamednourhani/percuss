"""Tests for Eval #7 Iteration 5 upgrades: sub-resource enum repeat & config (ADR 0020)."""

from __future__ import annotations

from dataclasses import replace
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from percuss.config import load_config
from percuss.limits import parse_limits_text
from percuss.rules.workloads import RepeatedOperationsRule
from percuss.runner import Runner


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


def test_subresource_enum_repeat_generates_cheap_probes_and_catches_exhaustion() -> None:
    schema = {
        "openapi": "3.0.3",
        "info": {"title": "Subresource Drain", "version": "1.0.0"},
        "paths": {
            "/shipments": {
                "post": {
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "properties": {"code": {"type": "string", "example": "S1"}},
                                }
                            }
                        },
                    },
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
                                    "required": ["event_type"],
                                    "properties": {
                                        "event_type": {
                                            "type": "string",
                                            "enum": ["label_created", "picked_up", "out_for_delivery"],
                                        },
                                        "note": {"type": "string", "example": "ok"},
                                    },
                                }
                            }
                        },
                    },
                    "responses": {"201": {"description": "ok"}},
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
    hyps = RepeatedOperationsRule(subresource_repeat=25).apply([], schema)
    sub_hyps = [h for h in hyps if h.endpoint.template == "/shipments/{id}/events"]
    assert len(sub_hyps) == 3
    # Terminal /cancel without enum is skipped
    assert not any(h.endpoint.template == "/shipments/{id}/cancel" for h in hyps)

    for h in sub_hyps:
        assert h.probe.kind == "sequence"
        assert len(h.probe.steps) == 2
        assert h.probe.steps[0].save == {"tid": "/id"}
        assert h.probe.steps[1].path == "/shipments/{tid}/events"
        assert h.probe.steps[1].repeat == 25
        assert h.probe.steps[1].parallel == 1
        assert h.budget.max_requests <= 250  # stays within protected cheap tier

    # End-to-end: exact repeated calls with event_type='picked_up' exhaust a bounded counter at >= 15
    counts: dict[tuple[str, str], int] = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_: Any) -> None:
            return

        def _send(self, code: int, obj: Any) -> None:
            raw = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self) -> None:
            if self.path == "/reset":
                counts.clear()
                self._send(200, {"reset": True})
                return
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            if self.path == "/shipments":
                self._send(201, {"id": "shp-1"})
                return
            if self.path == "/shipments/shp-1/events":
                et = str(body.get("event_type") or "")
                key = ("shp-1", et)
                counts[key] = counts.get(key, 0) + 1
                if et == "picked_up" and counts[key] >= 15:
                    self._send(500, {"error": "resource exhausted"})
                    return
                self._send(201, {"ok": True})
                return
            self._send(404, {"error": "not found"})

    srv, base_url, reset_cmd, th = _start_server(Handler)
    try:
        limits = parse_limits_text("- hang: 1.5 s\n- error: any HTTP 5xx\n- slow: median of 5 sends over 1.0 s\n")
        verdicts: dict[str, str] = {}
        with Runner(base_url, limits, reset_cmd, time.monotonic() + 20.0) as runner:
            for idx, h in enumerate(sub_hyps):
                res = runner.run_hypothesis(replace(h, id=f"sub-{idx}"))
                verdicts[h.field_or_param] = res.verdict
        assert verdicts["event_type='picked_up'"] == "confirmed"
        assert verdicts["event_type='label_created'"] == "not_found"
        assert verdicts["event_type='out_for_delivery'"] == "not_found"
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(timeout=2)


def test_percuss_yaml_loads_iteration5_subresource_settings() -> None:
    cfg = load_config()
    rep = cfg.rules.settings["repeated-operations"]
    assert rep["include_subresource_enum_repeat"] is True
    assert rep["subresource_repeat"] == 40
    assert rep["max_subresource_enum_variants"] == 8
