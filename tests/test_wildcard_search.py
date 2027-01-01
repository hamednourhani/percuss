"""Tests for BL-19 wildcard-search rule and YAML rules.enabled / rules.settings (ADR 0012)."""

from __future__ import annotations

import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import yaml

from percuss.cli import _build_parser, execute_run
from percuss.config import load_config
from percuss.rules import generate_rule_hypotheses
from percuss.storage import RunStore


def _search_schema() -> dict[str, Any]:
    return {
        "openapi": "3.0.3",
        "info": {"title": "Notes Search", "version": "1.0.0"},
        "paths": {
            "/health": {"get": {"responses": {"200": {"description": "ok"}}}},
            "/orphan-search": {
                "get": {
                    "parameters": [{"name": "q", "in": "query", "schema": {"type": "string"}}],
                    "responses": {"200": {"description": "ok"}},
                }
            },
            "/notes-bug": {
                "post": {
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["body"],
                                    "properties": {"body": {"type": "string", "example": "hi"}},
                                }
                            }
                        },
                    },
                    "responses": {"201": {"description": "created"}},
                }
            },
            "/notes-bug/search": {
                "get": {
                    "parameters": [{"name": "q", "in": "query", "schema": {"type": "string", "example": "hi"}}],
                    "responses": {"200": {"description": "ok"}},
                }
            },
            "/notes-safe": {
                "post": {
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["body"],
                                    "properties": {"body": {"type": "string", "example": "hi"}},
                                }
                            }
                        },
                    },
                    "responses": {"201": {"description": "created"}},
                }
            },
            "/notes-safe/search": {
                "get": {
                    "parameters": [{"name": "q", "in": "query", "schema": {"type": "string", "example": "hi"}}],
                    "responses": {"200": {"description": "ok"}},
                }
            },
        },
    }


def test_rules_can_be_disabled_and_tuned_via_yaml_config(tmp_path: Path) -> None:
    schema = _search_schema()

    # Disable wildcard-search and boundary-values completely
    off_cfg = tmp_path / "off.yaml"
    off_cfg.write_text(
        yaml.safe_dump({"rules": {"enabled": {"wildcard-search": False, "boundary-values": False}}}),
        encoding="utf-8",
    )
    cfg_off = load_config(off_cfg)
    hyps_off = generate_rule_hypotheses(
        schema, enabled=cfg_off.rules.enabled, rule_settings=cfg_off.rules.settings
    )
    assert not any(h.rule_or_pattern_id == "wildcard-search" for h in hyps_off)
    assert not any(h.rule_or_pattern_id == "boundary-values" for h in hyps_off)
    # Other rules stay enabled
    assert any(h.rule_or_pattern_id == "concurrent-write" for h in hyps_off)

    # Tune wildcard-search seed_count and patterns via YAML
    tuned_cfg = tmp_path / "tuned.yaml"
    tuned_cfg.write_text(
        yaml.safe_dump(
            {
                "rules": {
                    "settings": {
                        "wildcard-search": {
                            "seed_count": 5,
                            "seed_text_length": 500,
                            "patterns": ["%x%"],
                        }
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    cfg_tuned = load_config(tuned_cfg)
    hyps_tuned = generate_rule_hypotheses(
        schema, enabled=cfg_tuned.rules.enabled, rule_settings=cfg_tuned.rules.settings
    )
    wc = [h for h in hyps_tuned if h.rule_or_pattern_id == "wildcard-search"]
    assert len(wc) == 2  # /notes-bug/search and /notes-safe/search; NOT /orphan-search
    for h in wc:
        assert h.probe.kind == "sequence"
        assert h.probe.steps[0].repeat == 5
        assert h.probe.steps[0].json["body"] == {"$text": {"of": "a", "count": 500}}
        assert h.probe.steps[1].query["q"] == "%x%"


def test_wildcard_search_skips_endpoints_without_companion_post() -> None:
    schema = _search_schema()
    hyps = generate_rule_hypotheses(schema)
    wc_paths = {h.endpoint.template for h in hyps if h.rule_or_pattern_id == "wildcard-search"}
    assert "/orphan-search" not in wc_paths
    assert wc_paths == {"/notes-bug/search", "/notes-safe/search"}


class _SearchServer(ThreadingHTTPServer):
    allow_reuse_address = True
    request_queue_size = 128


def test_wildcard_search_end_to_end_bug_and_healthy_twin(tmp_path: Path) -> None:
    lock = threading.Lock()
    notes_bug: list[str] = []
    notes_safe: list[str] = []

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
            q = (qs.get("q") or [""])[0]
            if parts.path == "/health":
                self._send(200, {"ok": True})
                return
            if parts.path == "/notes-bug/search":
                with lock:
                    long_count = sum(1 for n in notes_bug if len(n) >= 500)
                if long_count >= 10 and "%a%" in q:
                    self._send(500, {"error": "wildcard backtracking crash on seeded notes"})
                    return
                self._send(200, [])
                return
            if parts.path == "/notes-safe/search":
                self._send(200, [])
                return
            self._send(404, {"error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            if self.path == "/reset":
                with lock:
                    notes_bug.clear()
                    notes_safe.clear()
                self._send(200, {"reset": True})
                return
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            text = str(body.get("body", ""))
            if self.path == "/notes-bug":
                with lock:
                    notes_bug.append(text)
                self._send(201, {"ok": True})
                return
            if self.path == "/notes-safe":
                with lock:
                    notes_safe.append(text)
                self._send(201, {"ok": True})
                return
            self._send(404, {"error": "not found"})

    server = _SearchServer(("127.0.0.1", 0), Handler)
    host, port = server.server_address
    base_url = f"http://{host}:{port}"
    reset_cmd = f"python3 -c \"import urllib.request; urllib.request.urlopen(urllib.request.Request('{base_url}/reset', method='POST')).read()\""
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        schema_path = tmp_path / "openapi.json"
        limits_path = tmp_path / "LIMITS.md"
        cfg_path = tmp_path / "cfg.yaml"
        schema_path.write_text(json.dumps(_search_schema()), encoding="utf-8")
        limits_path.write_text("- hang: 1.5 s\n- error: any HTTP 5xx\n- slow: median of 5 sends over 0.2 s\n", encoding="utf-8")
        cfg_path.write_text(
            yaml.safe_dump(
                {
                    "rules": {
                        "enabled": {
                            "unbounded-string": False,
                            "concurrent-write": False,
                            "repeated-operations": False,
                            "boundary-values": False,
                            "wildcard-search": True,
                        },
                        "settings": {
                            "wildcard-search": {
                                "seed_count": 12,
                                "seed_text_length": 600,
                                "patterns": ["%a%a%a%a%a%"],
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
                "--schema",
                str(schema_path),
                "--limits",
                str(limits_path),
                "--url",
                base_url,
                "--reset",
                reset_cmd,
                "--config",
                str(cfg_path),
                "--max-seconds",
                "20",
                "--out",
                str(run_dir),
            ]
        )
        assert execute_run(args, stderr_stream=io.StringIO()) == 0
        with RunStore(run_dir, resume=True) as store:
            confirmed = {
                r["endpoint"].get("template") or r["endpoint"].get("path")
                for r in store.get_results()
                if r.get("verdict") == "confirmed"
            }
        assert confirmed == {"/notes-bug/search"}
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
