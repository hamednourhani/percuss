"""Tests for reporter.py rendering report.md strictly from ledger.jsonl."""

from __future__ import annotations

import json
from pathlib import Path

from percuss.reporter import render_report


def test_render_report_contains_all_six_sections(tmp_path: Path) -> None:
    ledger = tmp_path / "ledger.jsonl"
    records = [
        {
            "type": "run_started",
            "run_id": "run-test",
            "planner": "rules+ai",
            "target_url": "http://localhost:8000",
            "model": "deepseek-flash",
        },
        {
            "type": "hypothesis",
            "id": "hyp-001",
            "source": "pattern",
            "claim": "POST /items breaks at 100",
            "endpoint": {"method": "POST", "path": "/items"},
            "verdict": "confirmed",
            "breaks": "slow",
            "verdict_reason": "slow median > 0.12s",
            "reproducer_path": "reproducers/hyp-001.json",
            "reproducer": {
                "claim": "POST /items breaks at 100",
                "breaks": "slow",
                "steps": [{"method": "POST", "path": "/items", "query": {}, "json": {}, "repeat": 5, "parallel": 1, "save": {}}],
            },
            "tested_bounds": {"ramp_sizes_tested": [10, 100]},
        },
        {
            "type": "hypothesis",
            "id": "hyp-002",
            "source": "rule",
            "claim": "POST /strict rejects long text",
            "endpoint": {"method": "POST", "path": "/strict"},
            "verdict": "refuted",
            "breaks": None,
            "verdict_reason": "HTTP [422]",
            "tested_bounds": {"ramp_sizes_tested": [10, 100]},
        },
        {
            "type": "hypothesis",
            "id": "hyp-003",
            "source": "rule",
            "claim": "GET /health",
            "endpoint": {"method": "GET", "path": "/health"},
            "verdict": "not_found",
            "breaks": None,
            "verdict_reason": "no limit broken",
            "tested_bounds": {"requests_sent": 1, "max_parallel": 1, "max_payload_bytes_sent": 0},
        },
        {
            "type": "hypothesis",
            "id": "hyp-004",
            "source": "ai",
            "claim": "setup broken",
            "endpoint": {"method": "GET", "path": "/records"},
            "verdict": "unclear",
            "breaks": None,
            "verdict_reason": "setup step 0 failed",
            "tested_bounds": {},
        },
        {
            "type": "run",
            "run_id": "run-test",
            "planner": "rules+ai",
            "target_url": "http://localhost:8000",
            "model": "deepseek-flash",
            "duration_s": 4.2,
            "requests_sent": 15,
            "tokens": {"input": 100, "output": 50, "total": 150},
            "cost_usd": None,
            "stopped_reason": "completed",
            "verdict_counts": {"confirmed": 1, "refuted": 1, "not_found": 1, "unclear": 1},
            "dropped_ai_items": [{"index": 2, "reason": "unknown probe kind 'fuzz'"}],
            "max_rounds": 2,
            "rounds_completed": 2,
            "dropped_branches": [{"id": "pattern-009", "round": 2, "reason": "redundant"}],
        },
    ]
    ledger.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")

    md = render_report(ledger)
    assert "## 1. Run Summary" in md
    assert "**Rounds:** 2 / 2" in md
    assert "## 2. Confirmed Failures" in md
    assert "[`reproducers/hyp-001.json`](reproducers/hyp-001.json)" in md
    assert "### Confirmed Reproducers" in md
    assert '"breaks": "slow"' in md
    assert "## 3. Refuted" in md
    assert "## 4. Not Found (with Tested Bounds)" in md
    assert "requests=1" in md
    assert "## 5. Unclear / Incomplete" in md
    assert "## 6. Dropped AI Proposals & Branches" in md
    assert "unknown probe kind 'fuzz'" in md
    assert "pattern-009" in md
