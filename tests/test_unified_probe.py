"""Tests for D10 unified probe language (ADR 0011): {j}, {var[j]}, save_collect, setup, workload."""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from percuss.ai_contract import validate_and_merge_ai_plan
from percuss.judge import check_limit_break
from percuss.limits import parse_limits_text
from percuss.models import Budget, Endpoint, Hypothesis, Probe, Step
from percuss.runner import Runner
from percuss.safety import HARD_LIMITS, PayloadTooLargeError
from percuss.template import TemplateError, render_value


def test_template_j_index_and_indexed_list_lookup() -> None:
    tpl = {"$list": {"of": {"sku": "sku-{j}", "idx": "{j}", "ref": "{ids[j]}"}, "count": 4}}
    rendered = render_value(tpl, {"ids": [101, 102, 103, 104]}, send_index=1)
    assert rendered == [
        {"sku": "sku-0", "idx": 0, "ref": 101},
        {"sku": "sku-1", "idx": 1, "ref": 102},
        {"sku": "sku-2", "idx": 2, "ref": 103},
        {"sku": "sku-3", "idx": 3, "ref": 104},
    ]

    assert render_value("{ids[2]}", {"ids": [10, 20, 30]}, send_index=1) == 30

    with pytest.raises(TemplateError):
        render_value("{j}", {}, send_index=1)
    with pytest.raises(TemplateError):
        render_value("{ids[5]}", {"ids": [10, 20]}, send_index=1)

    # Dual-end size check catches growing {j} length before allocating
    grow_tpl = {"$list": {"of": {"k": "a-{j}"}, "count": 1000}}
    with pytest.raises(PayloadTooLargeError):
        render_value(grow_tpl, {}, send_index=1, max_payload_bytes=12000)


def test_ai_contract_validates_workload_setup_and_save_collect() -> None:
    raw = json.dumps(
        {
            "order": [],
            "hypotheses": [
                {
                    "claim": "same-account contention",
                    "endpoint": {"method": "PATCH", "path": "/accounts/{aid}"},
                    "probe": {
                        "kind": "workload",
                        "setup": [
                            {
                                "method": "POST",
                                "path": "/accounts",
                                "json": {"name": "a-{i}"},
                                "repeat": 2,
                                "parallel": 1,
                                "save": {"aid": "/id"},
                                "save_collect": {"ids": "/id"},
                            }
                        ],
                        "steps": [
                            {
                                "method": "PATCH",
                                "path": "/accounts/{aid}",
                                "json": {"name": "u-{i}"},
                                "repeat": 20,
                                "parallel": 20,
                            }
                        ],
                    },
                },
                {
                    "claim": "too many total steps",
                    "endpoint": {"method": "GET", "path": "/x"},
                    "probe": {
                        "kind": "workload",
                        "setup": [{"method": "POST", "path": "/a"}] * 3,
                        "steps": [{"method": "GET", "path": "/b"}] * 3,
                    },
                },
                {
                    "claim": "bad save_collect pointer",
                    "endpoint": {"method": "GET", "path": "/x"},
                    "probe": {
                        "kind": "single",
                        "steps": [
                            {"method": "POST", "path": "/a", "save_collect": {"ids": "missing-slash"}}
                        ],
                    },
                },
            ],
        }
    )
    limits = parse_limits_text("- hang: 2.0 s\n- error: any HTTP 5xx\n")
    merged, dropped = validate_and_merge_ai_plan(
        raw, [], safety=HARD_LIMITS, break_limits=limits
    )
    assert len(merged) == 1
    assert merged[0].probe.kind == "workload"
    assert len(merged[0].probe.setup) == 1
    assert merged[0].probe.setup[0].save_collect == {"ids": "/id"}
    assert len(dropped) == 2


class _UnifiedServer(ThreadingHTTPServer):
    allow_reuse_address = True
    request_queue_size = 128


def _start_d10_service():
    lock = threading.Lock()
    state: dict[str, Any] = {
        "next_id": 1,
        "accounts": set(),
        "account_inflight": {},
        "things": set(),
        "docs": set(),
        "doc_writers": {},
    }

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

        def _read_json(self) -> Any:
            length = int(self.headers.get("Content-Length", "0"))
            return json.loads(self.rfile.read(length).decode("utf-8")) if length else {}

        def do_POST(self) -> None:  # noqa: N802
            if self.path == "/reset":
                with lock:
                    state["next_id"] = 1
                    state["accounts"].clear()
                    state["account_inflight"].clear()
                    state["things"].clear()
                    state["docs"].clear()
                    state["doc_writers"].clear()
                self._send(200, {"reset": True})
                return
            body = self._read_json()
            if self.path == "/accounts":
                with lock:
                    aid = state["next_id"]
                    state["next_id"] += 1
                    state["accounts"].add(aid)
                self._send(201, {"id": aid})
                return
            if self.path == "/things":
                with lock:
                    tid = state["next_id"]
                    state["next_id"] += 1
                    state["things"].add(tid)
                self._send(201, {"id": tid})
                return
            if self.path == "/bulk":
                ids = body.get("item_ids") or []
                if not isinstance(ids, list):
                    self._send(422, {"error": "list required"})
                    return
                if len(set(ids)) != len(ids):
                    self._send(422, {"error": "duplicate ids forbidden"})
                    return
                with lock:
                    if any(x not in state["things"] for x in ids):
                        self._send(404, {"error": "unknown id"})
                        return
                if len(ids) >= 20:
                    self._send(500, {"error": "bulk distinct ref crash"})
                    return
                self._send(200, {"count": len(ids)})
                return
            if self.path == "/docs":
                with lock:
                    did = state["next_id"]
                    state["next_id"] += 1
                    state["docs"].add(did)
                self._send(201, {"id": did})
                return
            self._send(404, {"error": "not found"})

        def do_PATCH(self) -> None:  # noqa: N802
            if self.path.startswith("/accounts/"):
                aid = int(self.path.split("/", 2)[2])
                with lock:
                    if aid not in state["accounts"]:
                        self._send(404, {"error": "unknown account"})
                        return
                    cur = state["account_inflight"].get(aid, 0) + 1
                    state["account_inflight"][aid] = cur
                    overlap = cur >= 2
                try:
                    time.sleep(0.02)
                    if overlap:
                        self._send(500, {"error": "same-account contention"})
                        return
                    self._send(200, {"id": aid})
                finally:
                    with lock:
                        state["account_inflight"][aid] -= 1
                return
            if self.path.startswith("/docs/"):
                did = int(self.path.split("/", 2)[2])
                with lock:
                    if did not in state["docs"]:
                        self._send(404, {"error": "unknown doc"})
                        return
                    state["doc_writers"][did] = state["doc_writers"].get(did, 0) + 1
                try:
                    time.sleep(0.025)
                    self._send(200, {"id": did})
                finally:
                    with lock:
                        state["doc_writers"][did] -= 1
                return
            self._send(404, {"error": "not found"})

        def do_GET(self) -> None:  # noqa: N802
            if self.path.startswith("/docs/"):
                did = int(self.path.split("/", 2)[2])
                with lock:
                    if did not in state["docs"]:
                        self._send(404, {"error": "unknown doc"})
                        return
                    writing = state["doc_writers"].get(did, 0) > 0
                if writing:
                    self._send(500, {"error": "read during active write on same doc"})
                    return
                self._send(200, {"id": did})
                return
            self._send(404, {"error": "not found"})

    server = _UnifiedServer(("127.0.0.1", 0), Handler)
    host, port = server.server_address
    base_url = f"http://{host}:{port}"
    reset_cmd = f"python3 -c \"import urllib.request; urllib.request.urlopen(urllib.request.Request('{base_url}/reset', method='POST')).read()\""
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, base_url, reset_cmd, thread


def test_workload_setup_same_resource_contention_and_replay() -> None:
    server, base_url, reset_cmd, thread = _start_d10_service()
    try:
        limits = parse_limits_text("- hang: 2.0 s\n- error: any HTTP 5xx\n")
        hyp = Hypothesis(
            id="wl-001",
            source="ai",
            claim="same-account concurrent PATCH",
            endpoint=Endpoint("PATCH", "/accounts/{aid}", template="/accounts/{id}"),
            probe=Probe(
                kind="workload",
                setup=[Step("POST", "/accounts", json={"name": "seed"}, save={"aid": "/id"})],
                steps=[Step("PATCH", "/accounts/{aid}", json={"name": "u-{i}"}, repeat=20, parallel=20)],
            ),
            budget=Budget(max_requests=30, max_parallel=20),
        )
        with Runner(base_url, limits, reset_cmd, time.monotonic() + 20.0) as runner:
            res = runner.run_hypothesis(hyp)
            assert res.verdict == "confirmed", res.verdict_reason
            assert res.breaks == "error"
            assert res.reproducer is not None
            assert len(res.reproducer.setup) == 1
            runner._run_reset("test", phase="manual")
            replay_obs = runner.replay(res.reproducer)
            assert check_limit_break(replay_obs, limits)[0] == "error"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_setup_save_collect_distinct_reference_array_and_replay() -> None:
    server, base_url, reset_cmd, thread = _start_d10_service()
    try:
        limits = parse_limits_text("- hang: 2.0 s\n- error: any HTTP 5xx\n")
        hyp = Hypothesis(
            id="sc-001",
            source="ai",
            claim="bulk 25 distinct real IDs",
            endpoint=Endpoint("POST", "/bulk", template="/bulk"),
            probe=Probe(
                kind="single",
                setup=[
                    Step(
                        "POST",
                        "/things",
                        json={"name": "t-{i}"},
                        repeat=25,
                        parallel=1,
                        save_collect={"ids": "/id"},
                    )
                ],
                steps=[Step("POST", "/bulk", json={"item_ids": "{ids}"})],
            ),
            budget=Budget(max_requests=40, max_parallel=1),
        )
        with Runner(base_url, limits, reset_cmd, time.monotonic() + 20.0) as runner:
            res = runner.run_hypothesis(hyp)
            assert res.verdict == "confirmed", res.verdict_reason
            assert res.breaks == "error"
            assert res.reproducer is not None
            assert res.reproducer.setup[0].save_collect == {"ids": "/id"}
            runner._run_reset("test", phase="manual")
            replay_obs = runner.replay(res.reproducer)
            assert check_limit_break(replay_obs, limits)[0] == "error"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_setup_plus_mixed_concurrency_judges_each_step() -> None:
    server, base_url, reset_cmd, thread = _start_d10_service()
    try:
        limits = parse_limits_text("- hang: 2.0 s\n- error: any HTTP 5xx\n")
        hyp = Hypothesis(
            id="mx-001",
            source="ai",
            claim="same-doc read during active write",
            endpoint=Endpoint("GET", "/docs/{did}", template="/docs/{id}"),
            probe=Probe(
                kind="workload",
                setup=[Step("POST", "/docs", json={"title": "d"}, save={"did": "/id"})],
                steps=[
                    Step("PATCH", "/docs/{did}", json={"title": "u-{i}"}, repeat=20, parallel=10),
                    Step("GET", "/docs/{did}", repeat=20, parallel=10),
                ],
            ),
            budget=Budget(max_requests=60, max_parallel=20),
        )
        with Runner(base_url, limits, reset_cmd, time.monotonic() + 20.0) as runner:
            res = runner.run_hypothesis(hyp)
            assert res.verdict == "confirmed", res.verdict_reason
            assert res.breaks == "error"
            assert res.reproducer is not None
            assert res.reproducer.mode == "concurrent"
            assert len(res.reproducer.setup) == 1
            runner._run_reset("test", phase="manual")
            replay_obs = runner.replay(res.reproducer)
            assert check_limit_break(replay_obs, limits)[0] == "error"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
