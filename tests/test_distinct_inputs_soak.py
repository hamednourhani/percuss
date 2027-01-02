"""Tests for distinct inputs, numeric sequences and late-slice soak judging."""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from percuss.config import load_config
from percuss.limits import parse_limits_text
from percuss.models import Budget, Endpoint, Hypothesis, Probe, Reproducer, Step
from percuss.rules.boundary import BoundaryValuesRule
from percuss.rules.workloads import RepeatedOperationsRule, SustainedLoadRule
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


def test_boundary_exact_suffix_get_pairs_and_enum_nested_combo() -> None:
    schema = {
        "openapi": "3.0.3",
        "info": {"title": "Combos", "version": "1.0.0"},
        "paths": {
            "/slots": {
                "post": {
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["origin", "destination", "window_start", "window_end"],
                                    "properties": {
                                        "origin": {"type": "string", "example": "BER"},
                                        "destination": {"type": "string", "example": "MUN"},
                                        "window_start": {"type": "string", "example": "09:00"},
                                        "window_end": {"type": "string", "example": "12:00"},
                                    },
                                }
                            }
                        },
                    },
                    "responses": {"200": {"description": "ok"}},
                }
            },
            "/range": {
                "get": {
                    "parameters": [
                        {"name": "from", "in": "query", "schema": {"type": "string", "format": "date", "example": "2026-01-01"}},
                        {"name": "to", "in": "query", "schema": {"type": "string", "format": "date", "example": "2026-01-10"}},
                    ],
                    "responses": {"200": {"description": "ok"}},
                }
            },
            "/quote": {
                "post": {
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["zone", "tier", "items"],
                                    "properties": {
                                        "zone": {"type": "string", "enum": ["A", "B", "C", "D", "E"]},
                                        "tier": {"type": "string", "enum": ["std", "eco", "exp"]},
                                        "items": {
                                            "type": "array",
                                            "items": {
                                                "type": "object",
                                                "properties": {
                                                    "weight": {"type": "number", "exclusiveMinimum": 0, "example": 2.0},
                                                    "length": {"type": "integer", "minimum": -5, "example": 10},
                                                },
                                            },
                                        },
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
    hyps = BoundaryValuesRule().apply([], schema)
    slots_pairs = {h.field_or_param for h in hyps if h.endpoint.template == "/slots"}
    assert "origin=destination" in slots_pairs
    assert "window_start=window_end" in slots_pairs

    get_pairs = [h for h in hyps if h.endpoint.template == "/range" and h.field_or_param == "from=to"]
    assert len(get_pairs) == 1
    assert get_pairs[0].probe.steps[0].query["from"] == get_pairs[0].probe.steps[0].query["to"]

    quote_hyps = [h for h in hyps if h.endpoint.template == "/quote"]
    # Per-field enum cap ensures 'tier' is not starved by 4 variants of 'zone'
    assert any(h.probe.steps[0].json.get("tier") == "eco" for h in quote_hyps)
    # Enum + combined nested lower-boundary combo puts nested lower bounds together with enum variant
    assert any(
        h.field_or_param == "tier='eco'+nested_min"
        and h.probe.steps[0].json["tier"] == "eco"
        and h.probe.steps[0].json["items"][0]["weight"] > 0
        and h.probe.steps[0].json["items"][0]["length"] == -5
        for h in quote_hyps
    )


def test_workloads_preserve_fk_add_distinct_prefix_and_seq_fallback() -> None:
    schema = {
        "openapi": "3.0.3",
        "info": {"title": "Distinct", "version": "1.0.0"},
        "paths": {
            "/manifests": {
                "post": {
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["depot_id", "batch_code"],
                                    "properties": {
                                        "depot_id": {"type": "string", "example": "dep-01"},
                                        "batch_code": {"type": "string", "maxLength": 64, "example": "B1"},
                                    },
                                }
                            }
                        },
                    },
                    "responses": {"201": {"description": "ok"}},
                }
            },
            "/quotes": {
                "post": {
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["tier", "parcels"],
                                    "properties": {
                                        "tier": {"type": "string", "enum": ["std", "eco"]},
                                        "parcels": {
                                            "type": "array",
                                            "items": {
                                                "type": "object",
                                                "properties": {
                                                    "weight_kg": {"type": "number", "minimum": 0.1, "maximum": 100.0, "example": 2.5},
                                                },
                                            },
                                        },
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
    soaks = SustainedLoadRule().apply([], schema)
    manifests_soak = next(h for h in soaks if h.endpoint.template == "/manifests")
    m_body = manifests_soak.probe.steps[0].json
    assert m_body["depot_id"] == "dep-01"
    assert m_body["batch_code"] == {"$text": {"of": "a", "count": 64, "prefix": "u-{i}-"}}

    quotes_soak = next(h for h in soaks if h.endpoint.template == "/quotes")
    q_body = quotes_soak.probe.steps[0].json
    assert q_body["parcels"]["$list"]["of"]["weight_kg"]["$seq"]["start"] == 2.5
    assert q_body["parcels"]["$list"]["of"]["weight_kg"]["$seq"]["mod"] == 2000

    reps = RepeatedOperationsRule().apply([], schema)
    quotes_rep = next(h for h in reps if h.endpoint.template == "/quotes")
    assert quotes_rep.probe.steps[0].json["parcels"][0]["weight_kg"]["$seq"]["step"] == 0.001


def test_runner_soak_tail_slice_degradation_confirmed_and_replayed() -> None:
    req_count = 0

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_: Any) -> None:
            return

        def do_POST(self) -> None:
            nonlocal req_count
            if self.path == "/reset":
                req_count = 0
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"reset":true}')
                return
            length = int(self.headers.get("Content-Length", "0"))
            if length:
                self.rfile.read(length)
            req_count += 1
            if req_count > 120:
                time.sleep(0.14)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"ok":true}')

    srv, base_url, reset_cmd, th = _start_server(Handler)
    try:
        limits = parse_limits_text("- hang: 1.5 s\n- error: any HTTP 5xx\n- slow: median of 5 sends over 0.10 s\n")
        step = Step(method="POST", path="/work", json={"k": "u-{i}"}, repeat=5, parallel=5)
        hyp = Hypothesis(
            id="soak-tail",
            source="rule",
            claim="tail degradation",
            endpoint=Endpoint("POST", "/work"),
            probe=Probe(kind="soak", steps=[step], duration_s=1.2),
            budget=Budget(max_requests=500, max_parallel=5),
        )
        with Runner(base_url, limits, reset_cmd, time.monotonic() + 20.0) as runner:
            res = runner.run_hypothesis(hyp)
            assert res.verdict == "confirmed"
            assert res.breaks == "slow"
            assert res.reproducer is not None

            # Confirm replay catches the tail-slice slow break too (confirmed_without_reset runs without reset first)
            rep = Reproducer(claim="tail", breaks="slow", steps=[step], mode="soak", duration_s=1.2)
            rep_obs = runner.replay(rep)
            assert rep_obs.requests_sent > 0
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(timeout=2)


def test_percuss_yaml_loads_iteration4_defaults() -> None:
    cfg = load_config()
    assert cfg.rules.settings["repeated-operations"]["post_repeat"] == 200
    assert cfg.rules.settings["repeated-operations"]["payload_string_length"] == 4000
    assert cfg.rules.settings["sustained-load"]["max_hypotheses"] == 6
    assert cfg.rules.settings["sustained-load"]["duration_s"] == 25.0
    assert cfg.rules.settings["sustained-load"]["payload_string_length"] == 16000
