"""In-repo planted-bug benchmark service for Percuss (ADR 0007 / D5).

Provides 12 planted failure modes across distinct families, each paired with a
healthy twin endpoint carrying the identical OpenAPI 3.1 schema shape.
Healthy twins must record strictly 0 confirmed false positives.
"""

from __future__ import annotations

import json
import shutil
import statistics
import tempfile
import threading
import time
from dataclasses import dataclass, field
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from percuss.storage import RunStore

BENCHMARK_LIMITS_MD = """# Benchmark Limits

- crash: connection refused or reset
- hang: request timeout 1.0 s
- error: any HTTP 5xx
- slow: median of 5 sends over 0.15 s
"""


@dataclass(frozen=True)
class PlantedBug:
    id: str
    family: str
    bug_path: str
    twin_path: str
    expected_failure: str
    obstacle: str
    description: str


PLANTED_BUGS: tuple[PlantedBug, ...] = (
    PlantedBug(
        id="arrays-slow",
        family="arrays",
        bug_path="/bench/arrays-bug",
        twin_path="/bench/arrays-safe",
        expected_failure="slow",
        obstacle="none",
        description="Unbounded array triggers linear latency (0.9ms/item).",
    ),
    PlantedBug(
        id="strings-500",
        family="strings",
        bug_path="/bench/strings-bug",
        twin_path="/bench/strings-safe",
        expected_failure="error",
        obstacle="hidden sibling tag max length <= 32 returns 422",
        description="Unbounded payload string returns 500 at >= 5000 chars.",
    ),
    PlantedBug(
        id="limit-slow",
        family="pagination",
        bug_path="/bench/paged-bug",
        twin_path="/bench/paged-safe",
        expected_failure="slow",
        obstacle="none",
        description="Unbounded query limit sleeps 90ms at >= 500.",
    ),
    PlantedBug(
        id="unpaged-list-slow",
        family="pagination",
        bug_path="/bench/list-bug",
        twin_path="/bench/list-safe",
        expected_failure="slow",
        obstacle="requires seeding >= 100 records before GET",
        description="Unpaged GET sleeps 90ms once >= 100 records exist.",
    ),
    PlantedBug(
        id="concurrent-write-500",
        family="concurrency",
        bug_path="/bench/writes-bug",
        twin_path="/bench/writes-safe",
        expected_failure="error",
        obstacle="only fails when >= 2 writes overlap in flight",
        description="Concurrent POST critical section returns 500 on overlap.",
    ),
    PlantedBug(
        id="boundary-zero-500",
        family="boundaries",
        bug_path="/bench/bounds-bug",
        twin_path="/bench/bounds-safe",
        expected_failure="error",
        obstacle="required non-empty label returns 422 if empty",
        description="Legal minimum quantity=0 returns 500.",
    ),
    PlantedBug(
        id="date-range-500",
        family="cross-field",
        bug_path="/bench/range-bug",
        twin_path="/bench/range-safe",
        expected_failure="error",
        obstacle="requires wide date span combined with small step_minutes",
        description="Date span > 365 days with step_minutes <= 5 returns 500.",
    ),
    PlantedBug(
        id="deep-offset-slow",
        family="pagination",
        bug_path="/bench/offset-bug",
        twin_path="/bench/offset-safe",
        expected_failure="slow",
        obstacle="limit is bounded; only deep offset triggers delay",
        description="Query offset >= 50000 sleeps 90ms.",
    ),
    PlantedBug(
        id="lifecycle-update-500",
        family="workflows",
        bug_path="/bench/items-bug",
        twin_path="/bench/items-safe",
        expected_failure="error",
        obstacle="requires real created ID (404 on unknown IDs)",
        description="PATCH on an existing resource returns 500; DELETE+GET 404 is healthy.",
    ),
    PlantedBug(
        id="oa31-nullable-array-500",
        family="arrays",
        bug_path="/bench/oa31-bug",
        twin_path="/bench/oa31-safe",
        expected_failure="error",
        obstacle="OpenAPI 3.1 type: ['array', 'null'] with $ref items",
        description="Nullable $ref array returns 500 at >= 500 items.",
    ),
    PlantedBug(
        id="mixed-rw-500",
        family="concurrency",
        bug_path="/bench/mixed-bug",
        twin_path="/bench/mixed-safe",
        expected_failure="error",
        obstacle="GET only fails while a POST write is in flight",
        description="Mixed concurrent read during active write returns 500.",
    ),
    PlantedBug(
        id="ref-array-500",
        family="arrays",
        bug_path="/bench/ref-array-bug",
        twin_path="/bench/ref-array-safe",
        expected_failure="error",
        obstacle="stretch (BL-7/D6/D10): every ID in item_ids must exist in /bench/items-safe",
        description="Returns 500 when >= 50 valid existing item IDs are submitted.",
    ),
)


def _pair_paths(bug_path: str, twin_path: str, item: dict[str, Any]) -> dict[str, dict[str, Any]]:
    import copy

    return {
        bug_path: copy.deepcopy(item),
        twin_path: copy.deepcopy(item),
    }


def _build_benchmark_openapi() -> dict[str, Any]:
    paths: dict[str, Any] = {
        "/health": {
            "get": {
                "summary": "Health check",
                "responses": {"200": {"description": "ok"}},
            }
        }
    }

    paths.update(
        _pair_paths(
            "/bench/arrays-bug",
            "/bench/arrays-safe",
            {
                "post": {
                    "summary": "Batch item processing",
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
                                                "required": ["sku"],
                                                "properties": {
                                                    "sku": {"type": "string", "example": "A1"}
                                                },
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
        )
    )

    paths.update(
        _pair_paths(
            "/bench/strings-bug",
            "/bench/strings-safe",
            {
                "post": {
                    "summary": "Store tagged note",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["payload", "tag"],
                                    "properties": {
                                        "payload": {"type": "string", "example": "hello"},
                                        "tag": {"type": "string", "example": "ok"},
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
        )
    )

    paths.update(
        _pair_paths(
            "/bench/paged-bug",
            "/bench/paged-safe",
            {
                "get": {
                    "summary": "Paged feed",
                    "parameters": [
                        {
                            "name": "limit",
                            "in": "query",
                            "required": False,
                            "schema": {"type": "integer", "minimum": 1, "example": 10},
                        }
                    ],
                    "responses": {"200": {"description": "ok"}},
                }
            },
        )
    )

    paths.update(
        _pair_paths(
            "/bench/list-bug",
            "/bench/list-safe",
            {
                "post": {
                    "summary": "Append entry",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["name"],
                                    "properties": {"name": {"type": "string", "example": "entry"}},
                                }
                            }
                        },
                    },
                    "responses": {"201": {"description": "created"}},
                },
                "get": {
                    "summary": "List entries without pagination",
                    "responses": {
                        "200": {
                            "description": "list",
                            "content": {
                                "application/json": {
                                    "schema": {"type": "array", "items": {"type": "object"}}
                                }
                            },
                        }
                    },
                },
            },
        )
    )

    paths.update(
        _pair_paths(
            "/bench/writes-bug",
            "/bench/writes-safe",
            {
                "post": {
                    "summary": "Submit concurrent write",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["code"],
                                    "properties": {"code": {"type": "string", "example": "w"}},
                                }
                            }
                        },
                    },
                    "responses": {
                        "200": {"description": "ok"},
                        "409": {"description": "conflict"},
                    },
                }
            },
        )
    )

    paths.update(
        _pair_paths(
            "/bench/bounds-bug",
            "/bench/bounds-safe",
            {
                "post": {
                    "summary": "Reserve quantity",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["quantity", "label"],
                                    "properties": {
                                        "quantity": {"type": "integer", "minimum": 0, "example": 5},
                                        "label": {"type": "string", "example": "ok"},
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
        )
    )

    paths.update(
        _pair_paths(
            "/bench/range-bug",
            "/bench/range-safe",
            {
                "get": {
                    "summary": "Aggregate metrics over date range",
                    "parameters": [
                        {
                            "name": "start_date",
                            "in": "query",
                            "required": True,
                            "schema": {"type": "string", "format": "date", "example": "2026-01-01"},
                        },
                        {
                            "name": "end_date",
                            "in": "query",
                            "required": True,
                            "schema": {"type": "string", "format": "date", "example": "2026-01-02"},
                        },
                        {
                            "name": "step_minutes",
                            "in": "query",
                            "required": True,
                            "schema": {"type": "integer", "minimum": 1, "example": 60},
                        },
                    ],
                    "responses": {
                        "200": {"description": "ok"},
                        "422": {"description": "range too wide"},
                    },
                }
            },
        )
    )

    paths.update(
        _pair_paths(
            "/bench/offset-bug",
            "/bench/offset-safe",
            {
                "get": {
                    "summary": "Offset-paged rows",
                    "parameters": [
                        {
                            "name": "offset",
                            "in": "query",
                            "required": False,
                            "schema": {"type": "integer", "minimum": 0, "example": 0},
                        },
                        {
                            "name": "limit",
                            "in": "query",
                            "required": False,
                            "schema": {"type": "integer", "minimum": 1, "maximum": 100, "example": 10},
                        },
                    ],
                    "responses": {"200": {"description": "ok"}},
                }
            },
        )
    )

    for collection_path in ("/bench/items-bug", "/bench/items-safe"):
        item_path = f"{collection_path}/{{id}}"
        paths[collection_path] = {
            "post": {
                "summary": "Create benchmark item",
                "requestBody": {
                    "required": True,
                    "content": {
                        "application/json": {
                            "schema": {
                                "type": "object",
                                "required": ["name"],
                                "properties": {"name": {"type": "string", "example": "item"}},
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
            }
        }
        paths[item_path] = {
            "parameters": [
                {
                    "name": "id",
                    "in": "path",
                    "required": True,
                    "schema": {"type": "integer", "example": 1},
                }
            ],
            "get": {
                "summary": "Get benchmark item",
                "responses": {
                    "200": {"description": "ok"},
                    "404": {"description": "not found"},
                },
            },
            "patch": {
                "summary": "Update benchmark item",
                "requestBody": {
                    "required": True,
                    "content": {
                        "application/json": {
                            "schema": {
                                "type": "object",
                                "required": ["name"],
                                "properties": {"name": {"type": "string", "example": "updated"}},
                            }
                        }
                    },
                },
                "responses": {
                    "200": {"description": "ok"},
                    "404": {"description": "not found"},
                },
            },
            "delete": {
                "summary": "Delete benchmark item",
                "responses": {
                    "200": {"description": "deleted"},
                    "404": {"description": "not found"},
                },
            },
        }

    paths.update(
        _pair_paths(
            "/bench/oa31-bug",
            "/bench/oa31-safe",
            {
                "post": {
                    "summary": "Assign nullable OpenAPI 3.1 tag array",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["tags"],
                                    "properties": {
                                        "tags": {
                                            "type": ["array", "null"],
                                            "items": {"$ref": "#/components/schemas/BenchTag"},
                                        }
                                    },
                                }
                            }
                        },
                    },
                    "responses": {
                        "200": {"description": "ok"},
                        "422": {"description": "too many tags"},
                    },
                }
            },
        )
    )

    paths.update(
        _pair_paths(
            "/bench/mixed-bug",
            "/bench/mixed-safe",
            {
                "post": {
                    "summary": "Write state record",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["name"],
                                    "properties": {"name": {"type": "string", "example": "m"}},
                                }
                            }
                        },
                    },
                    "responses": {"201": {"description": "created"}},
                },
                "get": {
                    "summary": "Read state snapshot",
                    "responses": {"200": {"description": "ok"}},
                },
            },
        )
    )

    paths.update(
        _pair_paths(
            "/bench/ref-array-bug",
            "/bench/ref-array-safe",
            {
                "post": {
                    "summary": "Bulk reference existing items from /bench/items-safe",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["item_ids"],
                                    "properties": {
                                        "item_ids": {
                                            "type": "array",
                                            "items": {"type": "integer", "example": 1},
                                        }
                                    },
                                }
                            }
                        },
                    },
                    "responses": {
                        "200": {"description": "ok"},
                        "404": {"description": "unknown item id"},
                    },
                }
            },
        )
    )

    return {
        "openapi": "3.1.0",
        "info": {"title": "Percuss Planted-Bug Benchmark", "version": "1.0.0"},
        "paths": paths,
        "components": {
            "schemas": {
                "BenchTag": {
                    "type": "object",
                    "required": ["key"],
                    "properties": {
                        "key": {"type": "string", "example": "t"},
                    },
                }
            }
        },
    }


BENCHMARK_OPENAPI: dict[str, Any] = _build_benchmark_openapi()


def _parse_query(path: str) -> tuple[str, dict[str, str]]:
    from urllib.parse import parse_qs, urlsplit

    parts = urlsplit(path)
    params = {k: v[-1] for k, v in parse_qs(parts.query).items() if v}
    return parts.path, params


class _BenchmarkHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer with a large listen backlog so 20-way bursts do not drop."""

    allow_reuse_address = True
    request_queue_size = 128


class BenchmarkService:
    """Thread-safe localhost HTTP server hosting all 12 planted-bug / healthy-twin pairs."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._writes_safe_lock = threading.Lock()
        self._mixed_safe_lock = threading.Lock()
        self._list_bug: list[dict[str, Any]] = []
        self._list_safe: list[dict[str, Any]] = []
        self._items_bug: dict[int, dict[str, Any]] = {}
        self._items_safe: dict[int, dict[str, Any]] = {}
        self._next_item_id = 1
        self._writes_bug_active = 0
        self._writes_safe_count = 0
        self._mixed_bug_writers = 0
        self._mixed_bug_count = 0
        self._mixed_safe_count = 0

        service = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def _send_json(self, code: int, payload: Any) -> None:
                raw = json.dumps(payload).encode("utf-8")
                try:
                    self.send_response(code)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def _read_json(self) -> Any:
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0:
                    return {}
                raw = self.rfile.read(length)
                return json.loads(raw.decode("utf-8")) if raw else {}

            def do_GET(self) -> None:  # noqa: N802
                route, qs = _parse_query(self.path)
                if route == "/health":
                    self._send_json(200, {"status": "ok"})
                    return

                if route in {"/bench/paged-bug", "/bench/paged-safe"}:
                    try:
                        limit = int(qs.get("limit", "10"))
                    except ValueError:
                        self._send_json(422, {"error": "invalid limit"})
                        return
                    if route == "/bench/paged-bug" and limit >= 500:
                        time.sleep(0.20)
                    self._send_json(200, {"limit": limit, "items": []})
                    return

                if route == "/bench/list-bug":
                    with service._lock:
                        cnt = len(service._list_bug)
                        snap = list(service._list_bug[:20])
                    if cnt >= 100:
                        time.sleep(0.20)
                    self._send_json(200, snap)
                    return

                if route == "/bench/list-safe":
                    with service._lock:
                        snap = list(service._list_safe[:20])
                    self._send_json(200, snap)
                    return

                if route in {"/bench/range-bug", "/bench/range-safe"}:
                    try:
                        start_d = date.fromisoformat(qs["start_date"])
                        end_d = date.fromisoformat(qs["end_date"])
                        step_m = int(qs["step_minutes"])
                    except (KeyError, ValueError):
                        self._send_json(422, {"error": "invalid range parameters"})
                        return
                    if (end_d - start_d).days > 365 and step_m <= 5:
                        if route == "/bench/range-bug":
                            self._send_json(500, {"error": "bucket explosion"})
                        else:
                            self._send_json(422, {"error": "range too wide for step"})
                        return
                    self._send_json(200, {"ok": True})
                    return

                if route in {"/bench/offset-bug", "/bench/offset-safe"}:
                    try:
                        offset = int(qs.get("offset", "0"))
                        limit = int(qs.get("limit", "10"))
                    except ValueError:
                        self._send_json(422, {"error": "invalid pagination"})
                        return
                    if limit > 100:
                        self._send_json(422, {"error": "limit too large"})
                        return
                    if route == "/bench/offset-bug" and offset >= 50000:
                        time.sleep(0.20)
                    self._send_json(200, {"offset": offset, "limit": limit, "items": []})
                    return

                for prefix, store in (
                    ("/bench/items-bug/", service._items_bug),
                    ("/bench/items-safe/", service._items_safe),
                ):
                    if route.startswith(prefix):
                        try:
                            item_id = int(route[len(prefix) :])
                        except ValueError:
                            self._send_json(404, {"error": "not found"})
                            return
                        with service._lock:
                            found = store.get(item_id)
                        if found is None:
                            self._send_json(404, {"error": "not found"})
                        else:
                            self._send_json(200, found)
                        return

                if route == "/bench/mixed-bug":
                    with service._lock:
                        writing = service._mixed_bug_writers > 0
                        cnt = service._mixed_bug_count
                    if writing:
                        self._send_json(500, {"error": "read during active write"})
                        return
                    self._send_json(200, {"count": cnt})
                    return

                if route == "/bench/mixed-safe":
                    with service._mixed_safe_lock:
                        cnt = service._mixed_safe_count
                    self._send_json(200, {"count": cnt})
                    return

                self._send_json(404, {"error": "unknown path"})

            def do_PATCH(self) -> None:  # noqa: N802
                route, _ = _parse_query(self.path)
                try:
                    body = self._read_json()
                except ValueError:
                    self._send_json(400, {"error": "invalid json"})
                    return
                for prefix, store, is_bug in (
                    ("/bench/items-bug/", service._items_bug, True),
                    ("/bench/items-safe/", service._items_safe, False),
                ):
                    if route.startswith(prefix):
                        try:
                            item_id = int(route[len(prefix) :])
                        except ValueError:
                            self._send_json(404, {"error": "not found"})
                            return
                        with service._lock:
                            found = store.get(item_id)
                            if found is None:
                                self._send_json(404, {"error": "not found"})
                                return
                            if is_bug:
                                self._send_json(500, {"error": "update crash on existing item"})
                                return
                            if isinstance(body, dict) and isinstance(body.get("name"), str):
                                found["name"] = body["name"]
                            self._send_json(200, found)
                        return
                self._send_json(404, {"error": "unknown path"})

            def do_DELETE(self) -> None:  # noqa: N802
                route, _ = _parse_query(self.path)
                for prefix, store in (
                    ("/bench/items-bug/", service._items_bug),
                    ("/bench/items-safe/", service._items_safe),
                ):
                    if route.startswith(prefix):
                        try:
                            item_id = int(route[len(prefix) :])
                        except ValueError:
                            self._send_json(404, {"error": "not found"})
                            return
                        with service._lock:
                            removed = store.pop(item_id, None)
                        if removed is None:
                            self._send_json(404, {"error": "not found"})
                        else:
                            self._send_json(200, {"deleted": True})
                        return
                self._send_json(404, {"error": "unknown path"})

            def do_POST(self) -> None:  # noqa: N802
                route, _ = _parse_query(self.path)
                if route == "/reset":
                    with service._lock:
                        service._list_bug.clear()
                        service._list_safe.clear()
                        service._items_bug.clear()
                        service._items_safe.clear()
                        service._next_item_id = 1
                        service._writes_bug_active = 0
                        service._writes_safe_count = 0
                        service._mixed_bug_writers = 0
                        service._mixed_bug_count = 0
                        service._mixed_safe_count = 0
                    self._send_json(200, {"reset": True})
                    return

                try:
                    body = self._read_json()
                except ValueError:
                    self._send_json(400, {"error": "invalid json"})
                    return
                if not isinstance(body, dict):
                    self._send_json(422, {"error": "expected object"})
                    return

                if route in {"/bench/arrays-bug", "/bench/arrays-safe"}:
                    items = body.get("items")
                    if not isinstance(items, list):
                        self._send_json(422, {"error": "items must be array"})
                        return
                    if route == "/bench/arrays-bug":
                        time.sleep(min(0.35, 0.0022 * len(items)))
                    self._send_json(200, {"accepted": len(items)})
                    return

                if route in {"/bench/strings-bug", "/bench/strings-safe"}:
                    payload = body.get("payload")
                    tag = body.get("tag")
                    if not isinstance(payload, str) or not isinstance(tag, str):
                        self._send_json(422, {"error": "payload and tag required"})
                        return
                    if len(tag) > 32:
                        self._send_json(422, {"error": "tag too long"})
                        return
                    if len(payload) >= 5000:
                        if route == "/bench/strings-bug":
                            self._send_json(500, {"error": "payload overflow"})
                        else:
                            self._send_json(422, {"error": "payload too long"})
                        return
                    self._send_json(200, {"ok": True})
                    return

                if route == "/bench/list-bug":
                    with service._lock:
                        service._list_bug.append({"name": body.get("name", "x")})
                    self._send_json(201, {"ok": True})
                    return

                if route == "/bench/list-safe":
                    with service._lock:
                        service._list_safe.append({"name": body.get("name", "x")})
                    self._send_json(201, {"ok": True})
                    return

                if route == "/bench/writes-bug":
                    with service._lock:
                        service._writes_bug_active += 1
                        overlap = service._writes_bug_active >= 2
                    try:
                        time.sleep(0.015)
                        if overlap:
                            self._send_json(500, {"error": "concurrent write corruption"})
                            return
                        self._send_json(200, {"ok": True})
                    finally:
                        with service._lock:
                            service._writes_bug_active -= 1
                    return

                if route == "/bench/writes-safe":
                    with service._writes_safe_lock:
                        service._writes_safe_count += 1
                        cnt = service._writes_safe_count
                    self._send_json(409 if cnt % 2 == 0 else 200, {"ok": cnt % 2 != 0})
                    return

                if route in {"/bench/bounds-bug", "/bench/bounds-safe"}:
                    label = body.get("label")
                    qty = body.get("quantity")
                    if not isinstance(label, str) or not label:
                        self._send_json(422, {"error": "label must be non-empty"})
                        return
                    if not isinstance(qty, int) or isinstance(qty, bool) or qty < 0:
                        self._send_json(422, {"error": "invalid quantity"})
                        return
                    if route == "/bench/bounds-bug" and qty == 0:
                        self._send_json(500, {"error": "division by zero"})
                        return
                    self._send_json(200, {"quantity": qty})
                    return

                for collection_path, store in (
                    ("/bench/items-bug", service._items_bug),
                    ("/bench/items-safe", service._items_safe),
                ):
                    if route == collection_path:
                        name = body.get("name")
                        if not isinstance(name, str) or not name:
                            self._send_json(422, {"error": "name required"})
                            return
                        with service._lock:
                            rec_id = service._next_item_id
                            service._next_item_id += 1
                            rec = {"id": rec_id, "name": name}
                            store[rec_id] = rec
                        self._send_json(201, rec)
                        return

                if route in {"/bench/oa31-bug", "/bench/oa31-safe"}:
                    tags = body.get("tags")
                    if tags is None:
                        self._send_json(200, {"count": 0})
                        return
                    if not isinstance(tags, list):
                        self._send_json(422, {"error": "tags must be array or null"})
                        return
                    if len(tags) >= 500:
                        if route == "/bench/oa31-bug":
                            self._send_json(500, {"error": "too many tags crash"})
                        else:
                            self._send_json(422, {"error": "too many tags"})
                        return
                    self._send_json(200, {"count": len(tags)})
                    return

                if route == "/bench/mixed-bug":
                    with service._lock:
                        service._mixed_bug_writers += 1
                    try:
                        time.sleep(0.02)
                        with service._lock:
                            service._mixed_bug_count += 1
                    finally:
                        with service._lock:
                            service._mixed_bug_writers -= 1
                    self._send_json(201, {"ok": True})
                    return

                if route == "/bench/mixed-safe":
                    with service._mixed_safe_lock:
                        service._mixed_safe_count += 1
                    self._send_json(201, {"ok": True})
                    return

                if route in {"/bench/ref-array-bug", "/bench/ref-array-safe"}:
                    item_ids = body.get("item_ids")
                    if not isinstance(item_ids, list):
                        self._send_json(422, {"error": "item_ids must be array"})
                        return
                    with service._lock:
                        missing = [x for x in item_ids if not isinstance(x, int) or x not in service._items_safe]
                    if missing:
                        self._send_json(404, {"error": "unknown item id"})
                        return
                    if route == "/bench/ref-array-bug" and len(item_ids) >= 50:
                        self._send_json(500, {"error": "bulk ref overload"})
                        return
                    self._send_json(200, {"resolved": len(item_ids)})
                    return

                self._send_json(404, {"error": "unknown path"})

        self._server = _BenchmarkHTTPServer(("127.0.0.1", 0), Handler)
        host, port = self._server.server_address
        self.base_url = f"http://{host}:{port}"
        if shutil.which("curl"):
            self.reset_cmd = f"curl -sf -X POST {self.base_url}/reset > /dev/null"
        else:
            self.reset_cmd = (
                f"python3 -c \"import urllib.request; "
                f"urllib.request.urlopen(urllib.request.Request('{self.base_url}/reset', method='POST')).read()\""
            )
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self) -> BenchmarkService:
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2)


@dataclass
class BenchmarkRunScore:
    run_index: int
    run_dir: Path
    confirmed_bugs: set[str] = field(default_factory=set)
    twin_false_positives: set[str] = field(default_factory=set)
    total_bugs: int = len(PLANTED_BUGS)
    elapsed_s: float = 0.0

    @property
    def recall(self) -> float:
        return (len(self.confirmed_bugs) / self.total_bugs) if self.total_bugs else 0.0


@dataclass
class BenchmarkSummary:
    runs: int
    total_bugs: int
    bug_hits: dict[str, int]
    median_recall: float
    mean_recall: float
    union_recall: float
    union_bugs: set[str]
    total_twin_false_positives: int
    twin_false_positive_ids: set[str]
    scores: list[BenchmarkRunScore]


def _matches_base(endpoint_path: str, base_path: str) -> bool:
    return endpoint_path == base_path or endpoint_path.startswith(base_path + "/")


def score_benchmark_run(
    run_dir: str | Path,
    *,
    run_index: int = 1,
    elapsed_s: float = 0.0,
) -> BenchmarkRunScore:
    """Read confirmed verdicts from ``run.sqlite`` and score bugs vs. healthy twins."""
    path = Path(run_dir)
    confirmed_bugs: set[str] = set()
    twin_fps: set[str] = set()
    with RunStore(path, resume=True) as store:
        results = store.get_results()

    for res in results:
        if res.get("verdict") != "confirmed":
            continue
        endpoint = res.get("endpoint") or {}
        ep_path = str(endpoint.get("template") or endpoint.get("path") or "")
        for bug in PLANTED_BUGS:
            if _matches_base(ep_path, bug.bug_path):
                confirmed_bugs.add(bug.id)
            elif _matches_base(ep_path, bug.twin_path):
                twin_fps.add(bug.id)

    return BenchmarkRunScore(
        run_index=run_index,
        run_dir=path,
        confirmed_bugs=confirmed_bugs,
        twin_false_positives=twin_fps,
        total_bugs=len(PLANTED_BUGS),
        elapsed_s=elapsed_s,
    )


def aggregate_benchmark_runs(scores: list[BenchmarkRunScore]) -> BenchmarkSummary:
    """Compute per-bug hit counts, median/mean/union recall, and total twin FPs."""
    if not scores:
        raise ValueError("scores must not be empty")
    total_bugs = scores[0].total_bugs
    bug_hits: dict[str, int] = {bug.id: 0 for bug in PLANTED_BUGS}
    union_bugs: set[str] = set()
    twin_fp_ids: set[str] = set()
    recalls: list[float] = []

    for sc in scores:
        recalls.append(sc.recall)
        union_bugs.update(sc.confirmed_bugs)
        twin_fp_ids.update(sc.twin_false_positives)
        for bug_id in sc.confirmed_bugs:
            bug_hits[bug_id] = bug_hits.get(bug_id, 0) + 1

    return BenchmarkSummary(
        runs=len(scores),
        total_bugs=total_bugs,
        bug_hits=bug_hits,
        median_recall=statistics.median(recalls),
        mean_recall=statistics.mean(recalls),
        union_recall=(len(union_bugs) / total_bugs) if total_bugs else 0.0,
        union_bugs=union_bugs,
        total_twin_false_positives=sum(len(sc.twin_false_positives) for sc in scores),
        twin_false_positive_ids=twin_fp_ids,
        scores=list(scores),
    )


def format_benchmark_report(summary: BenchmarkSummary) -> str:
    """Format a human-readable benchmark table."""
    lines = [
        f"Percuss D5 Planted-Bug Benchmark ({summary.runs} run(s), {summary.total_bugs} bugs + {summary.total_bugs} healthy twins)",
        "",
        f"{'Bug ID':<26} {'Family':<13} {'Hits':>6} {'Expected':>8}  Obstacle",
        "-" * 92,
    ]
    for bug in PLANTED_BUGS:
        hits = summary.bug_hits.get(bug.id, 0)
        lines.append(
            f"{bug.id:<26} {bug.family:<13} {hits:>2}/{summary.runs:<3} {bug.expected_failure:>8}  {bug.obstacle}"
        )
    lines.extend(
        [
            "-" * 92,
            f"Median recall : {summary.median_recall * 100:.1f}%",
            f"Mean recall   : {summary.mean_recall * 100:.1f}%",
            f"Union recall  : {summary.union_recall * 100:.1f}% ({len(summary.union_bugs)}/{summary.total_bugs})",
            f"Twin FPs      : {summary.total_twin_false_positives} ({sorted(summary.twin_false_positive_ids)})",
        ]
    )
    return "\n".join(lines)


def execute_benchmark_run(
    out_dir: str | Path,
    *,
    planner: str = "rules",
    max_seconds: float = 25.0,
    max_hypotheses: int = 20,
    run_index: int = 1,
) -> BenchmarkRunScore:
    """Run Percuss once against a fresh BenchmarkService and return its score."""
    import io

    from percuss.cli import _build_parser, execute_run

    run_path = Path(out_dir)
    with tempfile.TemporaryDirectory(prefix="percuss-bench-inputs-") as inp_tmp:
        inp_dir = Path(inp_tmp)
        schema_path = inp_dir / "openapi.json"
        limits_path = inp_dir / "LIMITS.md"
        schema_path.write_text(json.dumps(BENCHMARK_OPENAPI, indent=2), encoding="utf-8")
        limits_path.write_text(BENCHMARK_LIMITS_MD, encoding="utf-8")

        with BenchmarkService() as svc:
            parser = _build_parser()
            args = parser.parse_args(
                [
                    "run",
                    "--schema",
                    str(schema_path),
                    "--limits",
                    str(limits_path),
                    "--url",
                    svc.base_url,
                    "--reset",
                    svc.reset_cmd,
                    "--planner",
                    planner,
                    "--max-seconds",
                    str(max_seconds),
                    "--max-hypotheses",
                    str(max_hypotheses),
                    "--out",
                    str(run_path),
                ]
            )
            start = time.monotonic()
            execute_run(args, stderr_stream=io.StringIO())
            elapsed = time.monotonic() - start

    return score_benchmark_run(run_path, run_index=run_index, elapsed_s=elapsed)
