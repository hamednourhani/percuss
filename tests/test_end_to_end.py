"""End-to-end CLI tests for `percuss run` (`rules` and `rules+ai`) and `percuss replay`."""

from __future__ import annotations

import argparse
import io
import json
import subprocess
import sys
from pathlib import Path

from percuss.cli import execute_run
from percuss.ledger import read_ledger
from tests.fake_ai import FakeAIPlanner
from tests.sample_service import SAMPLE_LIMITS_MD, SAMPLE_OPENAPI, SampleService


def test_cli_rules_baseline_and_replay_on_fresh_service(tmp_path: Path) -> None:
    schema_path = tmp_path / "openapi.json"
    limits_path = tmp_path / "LIMITS.md"
    out_dir = tmp_path / "runs" / "001"
    schema_path.write_text(json.dumps(SAMPLE_OPENAPI), encoding="utf-8")
    limits_path.write_text(SAMPLE_LIMITS_MD, encoding="utf-8")

    with SampleService(slow_array_threshold=100, error_array_threshold=500, slow_sleep_s=0.16) as svc:
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "percuss.cli",
                "run",
                "--schema",
                str(schema_path),
                "--limits",
                str(limits_path),
                "--url",
                svc.base_url,
                "--reset",
                svc.reset_cmd,
                "--reset-timeout",
                "15",
                "--planner",
                "rules",
                "--max-hypotheses",
                "6",
                "--out",
                str(out_dir),
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert proc.returncode == 0, proc.stderr

    # Verify all output artifacts exist
    assert (out_dir / "events.jsonl").is_file()
    assert (out_dir / "ledger.jsonl").is_file()
    assert (out_dir / "report.md").is_file()

    run_started, hyps, run_summary = read_ledger(out_dir / "ledger.jsonl")
    assert run_started is not None
    assert run_summary is not None
    assert run_summary["planner"] == "rules"
    assert run_summary["model"] is None
    assert run_summary["stopped_reason"] == "queue_empty"
    # D7: cheap baseline checks run exempt from --max-hypotheses 6
    assert len(hyps) >= 6

    confirmed = [h for h in hyps if h["verdict"] == "confirmed"]
    assert confirmed, f"Expected at least one confirmed finding, got {[h['verdict'] for h in hyps]}"
    repro_rel = confirmed[0]["reproducer_path"]
    assert repro_rel is not None
    repro_file = out_dir / repro_rel
    assert repro_file.is_file()

    report_text = (out_dir / "report.md").read_text(encoding="utf-8")
    assert "## 2. Confirmed Failures" in report_text
    assert repro_rel in report_text

    # Replay the emitted reproducer against a brand-new service instance
    with SampleService(slow_array_threshold=100, error_array_threshold=500, slow_sleep_s=0.16) as fresh_svc:
        rep_proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "percuss.cli",
                "replay",
                "--url",
                fresh_svc.base_url,
                "--limits",
                str(limits_path),
                "--reproducer",
                str(repro_file),
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert rep_proc.returncode == 0, rep_proc.stdout + rep_proc.stderr
        assert "REPRODUCED" in rep_proc.stdout


def test_cli_refuses_non_local_url(tmp_path: Path) -> None:
    schema_path = tmp_path / "openapi.json"
    limits_path = tmp_path / "LIMITS.md"
    minimal_schema = {
        "openapi": "3.0.3",
        "paths": {
            "/health": {"get": {"responses": {"200": {"description": "ok"}}}},
            "/records": {"get": {"responses": {"200": {"description": "list"}}}},
        },
    }
    schema_path.write_text(json.dumps(minimal_schema), encoding="utf-8")
    limits_path.write_text(SAMPLE_LIMITS_MD, encoding="utf-8")

    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "percuss.cli",
            "run",
            "--schema",
            str(schema_path),
            "--limits",
            str(limits_path),
            "--url",
            "http://example.com",
            "--reset",
            "true",
            "--out",
            str(tmp_path / "out"),
        ],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 2
    assert "non-local" in proc.stderr.lower()


def test_rules_plus_ai_with_fake_ai_drops_bad_items_and_finds_stateful_bug(
    tmp_path: Path,
) -> None:
    schema_path = tmp_path / "openapi.json"
    limits_path = tmp_path / "LIMITS.md"
    out_dir = tmp_path / "runs" / "002"
    minimal_schema = {
        "openapi": "3.0.3",
        "paths": {
            "/health": {"get": {"responses": {"200": {"description": "ok"}}}},
            "/records": {"get": {"responses": {"200": {"description": "list"}}}},
        },
    }
    schema_path.write_text(json.dumps(minimal_schema), encoding="utf-8")
    limits_path.write_text(SAMPLE_LIMITS_MD, encoding="utf-8")

    fake_ai = FakeAIPlanner(
        {
            "order": ["ai-001", "pattern-001"],
            "hypotheses": [
                {
                    "claim": "AI hypothesis: 4 records make GET /records slow",
                    "endpoint": {"method": "GET", "path": "/records"},
                    "probe": {
                        "kind": "sequence",
                        "steps": [
                            {
                                "method": "POST",
                                "path": "/records",
                                "json": {"name": "rec-{i}"},
                                "repeat": 4,
                                "save": {"tid": "/id"},
                            },
                            {"method": "GET", "path": "/records"},
                        ],
                        "ramp_sizes": [],
                    },
                    "budget": {"max_requests": 20, "max_parallel": 1},
                },
                {
                    "claim": "broken proposal should be dropped",
                    "endpoint": {"method": "GET", "path": "/health"},
                    "probe": {"kind": "invalid_kind", "steps": []},
                },
            ],
        },
        model="fake-deepseek-flash",
    )

    stderr_buf = io.StringIO()
    with SampleService(
        slow_array_threshold=100,
        error_array_threshold=500,
        slow_after_records=3,
        slow_sleep_s=0.16,
    ) as svc:
        args = argparse.Namespace(
            schema=str(schema_path),
            limits=str(limits_path),
            url=svc.base_url,
            reset=svc.reset_cmd,
            reset_timeout=15.0,
            planner="rules+ai",
            out=str(out_dir),
            patterns=None,
            max_hypotheses=6,
            max_seconds=60.0,
            max_rounds=1,
            round_size=None,
            deepen_policy="never",
            api_base_url=None,
            api_key_env=None,
            model=None,
        )
        rc = execute_run(args, ai_client_override=fake_ai, stderr_stream=stderr_buf)
        assert rc == 0

    assert len(fake_ai.calls) == 1  # single AI round only

    _, hyps, run_summary = read_ledger(out_dir / "ledger.jsonl")
    assert run_summary is not None
    assert run_summary["planner"] == "rules+ai"
    assert run_summary["model"] == "fake-deepseek-flash"
    assert run_summary["tokens"]["total"] == 430
    assert run_summary["cost_usd"] == 0.001
    assert len(run_summary["dropped_ai_items"]) == 1
    assert "invalid_kind" in run_summary["dropped_ai_items"][0]["reason"]
    assert run_summary["prompt"] != ""

    # D14: cheap baseline checks ran BEFORE the AI hypothesis
    ai_idx = next(i for i, h in enumerate(hyps) if h["id"] == "ai-001")
    assert ai_idx > 0
    assert all(h["source"] in {"rule", "pattern"} for h in hyps[:ai_idx])
    ai_hyp = hyps[ai_idx]
    assert ai_hyp["source"] == "ai"
    assert ai_hyp["verdict"] == "confirmed"
    assert ai_hyp["breaks"] == "slow"

    details_text = (out_dir / "details.md").read_text(encoding="utf-8")
    assert "invalid_kind" in details_text
    assert "ai-001" in details_text
    assert "CONFIRMED" in stderr_buf.getvalue()


def test_cli_rules_plus_ai_missing_env_key_errors_cleanly_without_leak(tmp_path: Path) -> None:
    schema_path = tmp_path / "openapi.json"
    limits_path = tmp_path / "LIMITS.md"
    minimal_schema = {
        "openapi": "3.0.3",
        "paths": {
            "/health": {"get": {"responses": {"200": {"description": "ok"}}}},
            "/records": {"get": {"responses": {"200": {"description": "list"}}}},
        },
    }
    schema_path.write_text(json.dumps(minimal_schema), encoding="utf-8")
    limits_path.write_text(SAMPLE_LIMITS_MD, encoding="utf-8")

    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "percuss.cli",
            "run",
            "--schema",
            str(schema_path),
            "--limits",
            str(limits_path),
            "--url",
            "http://127.0.0.1:9999",
            "--reset",
            "true",
            "--planner",
            "rules+ai",
            "--api-base-url",
            "https://api.deepseek.com/v1",
            "--api-key-env",
            "PERCUSS_DEFINITELY_UNSET_KEY",
            "--model",
            "deepseek-flash",
            "--out",
            str(tmp_path / "out"),
        ],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 2
    assert "PERCUSS_DEFINITELY_UNSET_KEY" in proc.stderr
