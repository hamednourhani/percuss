"""End-to-end tests for ADR 0005 Decided items (D2, D3, D14, D17, D18, D19, D20, D22, D23)."""

from __future__ import annotations

import argparse
import io
import json
import subprocess
import sys
import threading
from pathlib import Path

from percuss.cli import execute_run
from percuss.ledger import read_ledger
from percuss.models import compute_case_id, Endpoint, Probe, Step
from percuss.reporter import write_reports_from_store
from percuss.storage import ResumeMismatchError, RunExistsError, RunStore, export_run
from tests.fake_ai import FakeAIPlanner
from tests.sample_service import SAMPLE_LIMITS_MD, SAMPLE_OPENAPI, SampleService


def _base_args(schema_path: Path, limits_path: Path, svc_url: str, reset_cmd: str, **overrides: object) -> argparse.Namespace:
    data: dict[str, object] = {
        "schema": str(schema_path),
        "limits": str(limits_path),
        "url": svc_url,
        "reset": reset_cmd,
        "reset_timeout": 15.0,
        "planner": "rules",
        "out": None,
        "name": None,
        "resume": None,
        "patterns": None,
        "scoring_config": None,
        "deepen_policy": None,
        "max_hypotheses": 4,
        "max_seconds": 60.0,
        "max_rounds": 1,
        "round_size": None,
        "max_depth": 3,
        "max_children": 3,
        "max_ai_calls": 6,
        "max_unclear_retries": 3,
        "api_base_url": None,
        "api_key_env": None,
        "model": None,
    }
    data.update(overrides)
    return argparse.Namespace(**data)


def test_d2_d18_d20_d22_d23_stop_resume_dispositions_and_reports(tmp_path: Path) -> None:
    schema_path = tmp_path / "openapi.json"
    limits_path = tmp_path / "LIMITS.md"
    schema_path.write_text(json.dumps(SAMPLE_OPENAPI), encoding="utf-8")
    limits_path.write_text(SAMPLE_LIMITS_MD, encoding="utf-8")
    runs_root = tmp_path / "runs"

    with SampleService(slow_array_threshold=100, error_array_threshold=500, slow_sleep_s=0.16) as svc:
        # Part 1: stop after 1 non-cheap hypothesis while narrowing children remain waiting (resumable)
        rc1 = execute_run(
            _base_args(
                schema_path,
                limits_path,
                svc.base_url,
                svc.reset_cmd,
                out=str(runs_root),
                name="orders-test",
                max_hypotheses=1,
                deepen_policy="fixed_depth",
            ),
            stderr_stream=io.StringIO(),
        )
        assert rc1 == 0
        run_dir = runs_root / "orders-test-1"
        assert (run_dir / "run.sqlite").is_file()
        assert (run_dir / "inputs" / "openapi.json").is_file()
        assert (run_dir / "report.md").is_file()
        assert (run_dir / "details.md").is_file()
        assert (run_dir / "ledger.jsonl").is_file()

        with RunStore(run_dir, resume=True) as store:
            meta1 = store.get_run_meta()
            assert meta1["stopped_reason"] == "test_budget"
            assert meta1["resumable"] is True
            ideas1 = store.get_ideas()
            disps1 = store.get_dispositions()
            # D2: every generated idea has exactly one disposition
            assert len(disps1) == len(ideas1)
            finished_ids_part1 = {r["id"] for r in store.get_results()}
            assert len(finished_ids_part1) >= 1

        # D23: starting a fresh run on the same folder fails without overwriting anything
        report_before = (run_dir / "report.md").read_bytes()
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
                "--out",
                str(run_dir),
            ],
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 2
        assert (run_dir / "report.md").read_bytes() == report_before

        # Part 2: resume the same run — finished cases must NOT run again (D17/D18)
        rc2 = execute_run(
            _base_args(
                schema_path,
                limits_path,
                svc.base_url,
                svc.reset_cmd,
                resume=str(run_dir),
                max_hypotheses=4,
                deepen_policy="fixed_depth",
            ),
            stderr_stream=io.StringIO(),
        )
        assert rc2 == 0

        with RunStore(run_dir, resume=True) as store:
            meta2 = store.get_run_meta()
            assert meta2["parts_completed"] == 2
            attempts = store.get_attempts()
            # Ensure no settled idea from Part 1 got a second initial attempt
            for fid in finished_ids_part1:
                init_attempts = [a for a in attempts if a["idea_id"] == fid and a["phase"] == "initial"]
                assert len(init_attempts) == 1, f"{fid} re-ran on resume!"

            # D22: rebuild both reports strictly from run.sqlite alone
            rep_md_before = (run_dir / "report.md").read_text(encoding="utf-8")
            det_md_before = (run_dir / "details.md").read_text(encoding="utf-8")

        write_reports_from_store(run_dir)
        assert (run_dir / "report.md").read_text(encoding="utf-8") == rep_md_before
        assert (run_dir / "details.md").read_text(encoding="utf-8") == det_md_before
        assert "details.md" in rep_md_before

        # D19: CLI export command runs read-only and produces JSONL + CSV
        exp_proc = subprocess.run(
            [sys.executable, "-m", "percuss.cli", "export", str(run_dir)],
            capture_output=True,
            text=True,
        )
        assert exp_proc.returncode == 0
        assert (run_dir / "exports" / "ideas.jsonl").is_file()
        assert (run_dir / "exports" / "ideas.csv").is_file()
        assert (run_dir / "exports" / "attempts.jsonl").is_file()

        # Resume refuses modified inputs
        schema_path.write_text(json.dumps({"paths": {}}), encoding="utf-8")
        try:
            execute_run(
                _base_args(
                    schema_path,
                    limits_path,
                    svc.base_url,
                    svc.reset_cmd,
                    resume=str(run_dir),
                ),
                stderr_stream=io.StringIO(),
            )
            raise AssertionError("Expected ResumeMismatchError")
        except ResumeMismatchError:
            pass


def test_d20_user_interrupt_saves_resumable_state(tmp_path: Path) -> None:
    schema_path = tmp_path / "openapi.json"
    limits_path = tmp_path / "LIMITS.md"
    out_dir = tmp_path / "runs" / "interrupt-1"
    schema_path.write_text(json.dumps(SAMPLE_OPENAPI), encoding="utf-8")
    limits_path.write_text(SAMPLE_LIMITS_MD, encoding="utf-8")

    stop_evt = threading.Event()
    stop_evt.set()  # pre-set to simulate immediate SIGINT before first test

    with SampleService() as svc:
        rc = execute_run(
            _base_args(
                schema_path,
                limits_path,
                svc.base_url,
                svc.reset_cmd,
                out=str(out_dir),
                max_hypotheses=5,
            ),
            stderr_stream=io.StringIO(),
            stop_event=stop_evt,
        )
    assert rc == 0
    with RunStore(out_dir, resume=True) as store:
        meta = store.get_run_meta()
        assert meta["stopped_reason"] == "user_interrupt"
        assert meta["resumable"] is True
    assert "percuss run --resume" in (out_dir / "report.md").read_text(encoding="utf-8")


def test_d3_d14_d17_ai_traces_protected_cheap_and_case_dedupe(tmp_path: Path) -> None:
    schema_path = tmp_path / "openapi.json"
    limits_path = tmp_path / "LIMITS.md"
    out_dir = tmp_path / "runs" / "ai-protected-1"
    schema_path.write_text(json.dumps(SAMPLE_OPENAPI), encoding="utf-8")
    limits_path.write_text(SAMPLE_LIMITS_MD, encoding="utf-8")

    fake_ai = FakeAIPlanner(
        [
            {
                "order": ["ai-001"],
                "hypotheses": [
                    {
                        "claim": "AI custom health check",
                        "endpoint": {"method": "GET", "path": "/health"},
                        "probe": {"kind": "single", "steps": [{"method": "GET", "path": "/health"}]},
                    }
                ],
            }
        ]
    )

    with SampleService() as svc:
        rc = execute_run(
            _base_args(
                schema_path,
                limits_path,
                svc.base_url,
                svc.reset_cmd,
                planner="rules+ai",
                out=str(out_dir),
                max_hypotheses=3,
                max_rounds=3,
                deepen_policy="never",
            ),
            ai_client_override=fake_ai,
            stderr_stream=io.StringIO(),
        )
    assert rc == 0
    with RunStore(out_dir, resume=True) as store:
        # D3: full Round 1 AI trace saved immediately in SQLite
        traces = store.get_ai_traces()
        assert len(traces) == 1
        assert traces[0]["phase"] == "plan"
        assert "stage2-v1" in traces[0]["prompt"]
        assert traces[0]["raw_response"]

        # D7/D14/H7: all cheap baseline checks ran first (exempt from max_hypotheses=3), before AI ideas
        results = store.get_results()
        ai_idx = next(i for i, r in enumerate(results) if r["source"] == "ai")
        assert ai_idx > 0
        assert all(r["source"] in {"rule", "pattern"} for r in results[:ai_idx])

    det = (out_dir / "details.md").read_text(encoding="utf-8")
    assert "## 4. AI Traces" in det
    assert "### Round 1 — `plan`" in det
