"""Tiny in-process HTTP service for Percuss tests (no Docker, no external targets)."""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

SAMPLE_LIMITS_MD = """# Test Limits

- crash: connection refused or reset
- hang: request timeout 1.5 s
- error: any HTTP 5xx
- slow: median of 5 sends over 0.12 s
"""

SAMPLE_OPENAPI: dict[str, Any] = {
    "openapi": "3.0.3",
    "info": {"title": "Sample Percuss Service", "version": "0.1.0"},
    "paths": {
        "/health": {
            "get": {
                "summary": "Health check",
                "responses": {"200": {"description": "ok"}},
            }
        },
        "/items": {
            "post": {
                "summary": "Process items (unbounded array weak point)",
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
                                            "properties": {"sku": {"type": "string"}},
                                            "required": ["sku"],
                                        },
                                    }
                                },
                            }
                        }
                    },
                },
                "responses": {"200": {"description": "ok"}},
            }
        },
        "/strict": {
            "post": {
                "summary": "Strictly validated endpoint",
                "requestBody": {
                    "required": True,
                    "content": {
                        "application/json": {
                            "schema": {
                                "type": "object",
                                "required": ["text"],
                                "properties": {
                                    "text": {"type": "string"},
                                    "count": {"type": "integer"},
                                },
                            }
                        }
                    },
                },
                "responses": {
                    "200": {"description": "ok"},
                    "422": {"description": "validation error"},
                },
            }
        },
        "/records": {
            "post": {
                "summary": "Create a record",
                "requestBody": {
                    "required": True,
                    "content": {
                        "application/json": {
                            "schema": {
                                "type": "object",
                                "required": ["name"],
                                "properties": {"name": {"type": "string"}},
                            }
                        }
                    },
                },
                "responses": {
                    "201": {
                        "description": "created",
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "properties": {"id": {"type": "integer"}},
                                }
                            }
                        },
                    }
                },
            },
            "get": {
                "summary": "List all records (unpaged)",
                "responses": {
                    "200": {
                        "description": "list",
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "array",
                                    "items": {"type": "object"},
                                }
                            }
                        },
                    }
                },
            },
        },
        "/burst-ok": {
            "post": {
                "summary": "Concurrency-safe endpoint returning 200 or 409",
                "responses": {
                    "200": {"description": "ok"},
                    "409": {"description": "conflict"},
                },
            }
        },
    },
}


class SampleService:
    """Thread-safe localhost HTTP service with predictable test endpoints."""

    def __init__(
        self,
        *,
        slow_array_threshold: int = 100,
        error_array_threshold: int = 500,
        slow_sleep_s: float = 0.16,
        linear_sleep_per_item_s: float = 0.0,
        slow_after_records: int | None = None,
        flaky_once: bool = False,
        soak_fail_after: int | None = None,
        race_error: bool = False,
    ) -> None:
        self.slow_array_threshold = slow_array_threshold
        self.error_array_threshold = error_array_threshold
        self.slow_sleep_s = slow_sleep_s
        self.linear_sleep_per_item_s = linear_sleep_per_item_s
        self.slow_after_records = slow_after_records
        self.flaky_once = flaky_once
        self.soak_fail_after = soak_fail_after
        self.race_error = race_error

        self._lock = threading.Lock()
        self.records: list[dict[str, Any]] = []
        self._next_id = 1
        self._burst_counter = 0
        self._soak_counter = 0
        self._flaky_triggered = False

        service = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def _send_json(self, code: int, payload: Any) -> None:
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _read_json(self) -> Any:
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0:
                    return {}
                raw = self.rfile.read(length)
                if not raw:
                    return {}
                return json.loads(raw.decode("utf-8"))

            def do_GET(self) -> None:  # noqa: N802
                path = self.path.split("?", 1)[0]
                if path == "/health":
                    self._send_json(200, {"status": "ok"})
                    return
                if path == "/redirect":
                    self.send_response(302)
                    self.send_header("Location", "http://example.com/blocked")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if path == "/hang":
                    time.sleep(2.5)
                    self._send_json(200, {"status": "too late"})
                    return
                if path == "/records":
                    with service._lock:
                        count = len(service.records)
                        snapshot = list(service.records)
                    if service.slow_after_records is not None and count >= service.slow_after_records:
                        time.sleep(service.slow_sleep_s)
                    self._send_json(200, snapshot)
                    return
                if path.startswith("/records/"):
                    rec_id_str = path.split("/", 2)[2]
                    with service._lock:
                        found = next(
                            (r for r in service.records if str(r["id"]) == rec_id_str),
                            None,
                        )
                    if found is None:
                        self._send_json(404, {"error": "not found"})
                    else:
                        self._send_json(200, found)
                    return
                if path == "/race":
                    if service.race_error:
                        self._send_json(500, {"error": "race read error"})
                        return
                    self._send_json(200, {"ok": True})
                    return
                self._send_json(404, {"error": "unknown path"})

            def do_PATCH(self) -> None:  # noqa: N802
                path = self.path.split("?", 1)[0]
                if path.startswith("/records/"):
                    rec_id_str = path.split("/", 2)[2]
                    try:
                        body = self._read_json()
                    except ValueError:
                        self._send_json(400, {"error": "invalid json"})
                        return
                    with service._lock:
                        found = next(
                            (r for r in service.records if str(r["id"]) == rec_id_str),
                            None,
                        )
                        if found is not None and isinstance(body, dict):
                            found.update(body)
                    if found is None:
                        self._send_json(404, {"error": "not found"})
                    else:
                        self._send_json(200, found)
                    return
                self._send_json(404, {"error": "unknown path"})

            def do_DELETE(self) -> None:  # noqa: N802
                path = self.path.split("?", 1)[0]
                if path.startswith("/records/"):
                    rec_id_str = path.split("/", 2)[2]
                    with service._lock:
                        before = len(service.records)
                        service.records = [
                            r for r in service.records if str(r["id"]) != rec_id_str
                        ]
                        deleted = len(service.records) < before
                    if not deleted:
                        self._send_json(404, {"error": "not found"})
                    else:
                        self._send_json(200, {"deleted": True})
                    return
                self._send_json(404, {"error": "unknown path"})

            def do_POST(self) -> None:  # noqa: N802
                path = self.path.split("?", 1)[0]
                if path == "/reset":
                    with service._lock:
                        service.records.clear()
                        service._next_id = 1
                        service._burst_counter = 0
                        service._soak_counter = 0
                    self._send_json(200, {"reset": True})
                    return

                try:
                    body = self._read_json()
                except ValueError:
                    self._send_json(400, {"error": "invalid json"})
                    return

                if path == "/items":
                    items = body.get("items") if isinstance(body, dict) else None
                    if not isinstance(items, list):
                        self._send_json(400, {"error": "items must be a list"})
                        return
                    if len(items) >= service.error_array_threshold:
                        self._send_json(500, {"error": "internal overload"})
                        return
                    if service.linear_sleep_per_item_s > 0:
                        time.sleep(len(items) * service.linear_sleep_per_item_s)
                    elif len(items) >= service.slow_array_threshold:
                        time.sleep(service.slow_sleep_s)
                    self._send_json(200, {"accepted": len(items)})
                    return

                if path == "/strict":
                    if not isinstance(body, dict):
                        self._send_json(422, {"error": "expected object"})
                        return
                    text = body.get("text", "")
                    count = body.get("count", 0)
                    if isinstance(text, str) and len(text) > 50:
                        self._send_json(422, {"error": "text too long"})
                        return
                    if isinstance(count, (int, float)) and count > 10:
                        self._send_json(422, {"error": "count too large"})
                        return
                    self._send_json(200, {"ok": True})
                    return

                if path == "/records":
                    if not isinstance(body, dict) or "name" not in body:
                        self._send_json(422, {"error": "name required"})
                        return
                    with service._lock:
                        rec_id = service._next_id
                        service._next_id += 1
                        record = {"id": rec_id, "name": body["name"]}
                        service.records.append(record)
                    self._send_json(201, record)
                    return

                if path == "/burst-ok":
                    with service._lock:
                        service._burst_counter += 1
                        idx = service._burst_counter
                    if idx % 2 == 0:
                        self._send_json(409, {"error": "conflict"})
                    else:
                        self._send_json(200, {"ok": True})
                    return

                if path == "/flaky":
                    with service._lock:
                        if service.flaky_once and not service._flaky_triggered:
                            service._flaky_triggered = True
                            self._send_json(500, {"error": "transient blip"})
                            return
                    self._send_json(200, {"ok": True})
                    return

                if path == "/race":
                    self._send_json(200, {"ok": True})
                    return

                if path == "/soak-fail":
                    with service._lock:
                        service._soak_counter += 1
                        cnt = service._soak_counter
                    if service.soak_fail_after is not None and cnt >= service.soak_fail_after:
                        self._send_json(500, {"error": "exhausted after repeated calls"})
                        return
                    self._send_json(200, {"count": cnt})
                    return

                self._send_json(404, {"error": "unknown path"})

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        host, port = self._server.server_address
        self.base_url = f"http://{host}:{port}"
        self.reset_cmd = (
            f"python3 -c \"import urllib.request; "
            f"urllib.request.urlopen(urllib.request.Request('{self.base_url}/reset', method='POST')).read()\""
        )
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self) -> SampleService:
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2)
