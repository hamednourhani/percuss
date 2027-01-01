"""Tests for M3, M4, M6, M8, and M9 runtime durability & crash recovery (ADR 0014)."""

from __future__ import annotations

import io
import json
import sqlite3
import time
from pathlib import Path

import pytest

from percuss.cli import _build_parser, execute_run, main
from percuss.events import EventStream
from percuss.ledger import Ledger
from percuss.limits import parse_limits_text
from percuss.models import (
    AttemptRecord,
    BreakLimits,
    Budget,
    Endpoint,
    Hypothesis,
    HypothesisResult,
    Probe,
    Step,
    StepObservation,
)
from percuss.orchestrator import Orchestrator
from percuss.patterns import load_patterns
from percuss.runner import Runner
from percuss.storage import ResumeMismatchError, RunStore, compute_fingerprints
from tests.sample_service import SAMPLE_LIMITS_MD, SAMPLE_OPENAPI, SampleService


def test_m9_sqlite_uses_synchronous_full(tmp_path: Path) -> None:
    run_dir = tmp_path / "sync-full"
    with RunStore(run_dir) as store:
        row = store._conn.execute("PRAGMA synchronous").fetchone()
    assert row is not None and int(row[0]) == 2  # 2 == FULL


def test_m6_fingerprints_check_code_and_config_and_save_snapshots(tmp_path: Path) -> None:
    fps = compute_fingerprints("schema", "limits", "patterns", config_text="planning:\n  max_hypotheses: 20\n")
    assert "code_sha256" in fps and len(fps["code_sha256"]) == 16
    assert "config_sha256" in fps and len(fps["config_sha256"]) == 16

    run_dir = tmp_path / "fp-run"
    with RunStore(run_dir) as store:
        store.save_inputs(
            schema_text="schema",
            limits_text="limits",
            patterns_text="patterns",
            config_text="planning:\n  max_hypotheses: 20\n",
            scoring_config_text="weights:\n  chance: 2.0\n",
        )
        store.init_run(
            run_id="r1",
            started_at="2026-12-31T21:00:00Z",
            planner="rules",
            target_url="http://127.0.0.1:8000",
            schema_path="openapi.json",
            limits_path="LIMITS.md",
            resolved_limits=BreakLimits(),
            model=None,
            fingerprints=fps,
            settings={},
        )
        assert (run_dir / "inputs" / "percuss.yaml").is_file()
        assert (run_dir / "inputs" / "scoring.yaml").is_file()

        # Identical fingerprints pass
        store.verify_resume_fingerprints(fps)

        # Changed code_sha256 fails
        with pytest.raises(ResumeMismatchError, match="code_sha256"):
            store.verify_resume_fingerprints({**fps, "code_sha256": "deadbeefdeadbeef"})

        # Changed config_sha256 fails
        with pytest.raises(ResumeMismatchError, match="config_sha256"):
            store.verify_resume_fingerprints({**fps, "config_sha256": "0000111122223333"})


def test_m3_cli_report_rebuilds_reports_after_crash(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    run_dir = tmp_path / "crashed-run"
    with RunStore(run_dir) as store:
        store.init_run(
            run_id="crash-1",
            started_at="2026-12-31T21:00:00Z",
            planner="rules",
            target_url="http://127.0.0.1:8000",
            schema_path="openapi.json",
            limits_path="LIMITS.md",
            resolved_limits=BreakLimits(),
            model=None,
            fingerprints=compute_fingerprints("{}", "", ""),
            settings={},
        )
        hyp = Hypothesis(
            id="rule-001",
            source="rule",
            claim="GET /health",
            endpoint=Endpoint("GET", "/health", template="/health"),
            probe=Probe(kind="single", steps=[Step("GET", "/health")]),
            budget=Budget(max_requests=5, max_parallel=1),
            case_id="c1",
        )
        store.upsert_idea(hyp, status="no_bug_found")
        obs = StepObservation(requests_sent=1, status_counts={"200": 1}, latencies_ms=[2.0])
        store.record_result(
            HypothesisResult(
                hypothesis=hyp,
                budget_used=hyp.budget,
                reset_duration_s=0.0,
                total_observation=obs,
                final_step=obs,
                step_failures=[],
                verdict="not_found",
                verdict_reason="ok",
                breaks=None,
                tested_bounds={"requests_sent": 1},
                confirmation_replay=None,
                reproducer_path=None,
                reproducer=None,
                duration_s=0.05,
                case_id="c1",
            )
        )

    assert not (run_dir / "report.md").exists()
    assert not (run_dir / "details.md").exists()
    assert not (run_dir / "ledger.jsonl").exists()

    rc = main(["report", str(run_dir)])
    assert rc == 0
    assert (run_dir / "ledger.jsonl").is_file()
    assert (run_dir / "report.md").is_file()
    assert (run_dir / "details.md").is_file()
    assert "crash-1" in (run_dir / "report.md").read_text(encoding="utf-8")
    out = capsys.readouterr().out
    assert "report.md" in out and "details.md" in out


def test_m4_resume_retries_unclear_under_cap_and_settles_at_cap(tmp_path: Path) -> None:
    limits = parse_limits_text(SAMPLE_LIMITS_MD)
    patterns, patterns_text = load_patterns(None)
    run_dir = tmp_path / "m4-run"
    run_dir.mkdir()
    fps = compute_fingerprints(json.dumps(SAMPLE_OPENAPI), SAMPLE_LIMITS_MD, patterns_text)

    h_retry = Hypothesis(
        id="unc-retry",
        source="rule",
        claim="GET /health under cap",
        endpoint=Endpoint("GET", "/health", template="/health"),
        probe=Probe(kind="single", steps=[Step("GET", "/health")]),
        budget=Budget(max_requests=5, max_parallel=1),
        case_id="case-unc-retry",
    )
    h_settled = Hypothesis(
        id="unc-settled",
        source="rule",
        claim="GET /health at cap",
        endpoint=Endpoint("GET", "/health", template="/health"),
        probe=Probe(kind="single", steps=[Step("GET", "/health", query={"x": "1"})]),
        budget=Budget(max_requests=5, max_parallel=1),
        case_id="case-unc-settled",
    )

    with RunStore(run_dir) as store:
        store.init_run(
            run_id="m4",
            started_at="2026-12-31T21:00:00Z",
            planner="rules",
            target_url="http://127.0.0.1:8000",
            schema_path="openapi.json",
            limits_path="LIMITS.md",
            resolved_limits=limits,
            model=None,
            fingerprints=fps,
            settings={},
        )
        store.mark_phase("preflight_done", True)
        store.mark_phase("baseline_done", True)
        store.mark_phase("ai_plan_done", True)
        for h in (h_retry, h_settled):
            store.upsert_idea(h, status="unclear")
            obs = StepObservation(requests_sent=0, errors=["blip"])
            store.record_result(
                HypothesisResult(
                    hypothesis=h,
                    budget_used=h.budget,
                    reset_duration_s=0.0,
                    total_observation=obs,
                    final_step=obs,
                    step_failures=[],
                    verdict="unclear",
                    verdict_reason="blip",
                    breaks=None,
                    tested_bounds={},
                    confirmation_replay=None,
                    reproducer_path=None,
                    reproducer=None,
                    duration_s=0.01,
                    case_id=h.case_id,
                )
            )
        # h_retry has 1 prior attempt (< 2); h_settled has 2 prior attempts (== 2)
        store.record_attempt(
            h_retry.id,
            AttemptRecord(
                attempt_id=f"{h_retry.case_id}-1",
                case_id=h_retry.case_id,
                attempt_num=1,
                phase="initial",
                verdict_hint="unclear",
            ),
        )
        store.record_attempt(
            h_settled.id,
            AttemptRecord(
                attempt_id=f"{h_settled.case_id}-1",
                case_id=h_settled.case_id,
                attempt_num=1,
                phase="initial",
                verdict_hint="unclear",
            ),
        )
        store.record_attempt(
            h_settled.id,
            AttemptRecord(
                attempt_id=f"{h_settled.case_id}-2",
                case_id=h_settled.case_id,
                attempt_num=2,
                phase="unclear_retry",
                verdict_hint="unclear",
            ),
        )

    with SampleService() as svc:
        with (
            RunStore(run_dir, resume=True) as store,
            Runner(svc.base_url, limits, svc.reset_cmd, time.monotonic() + 20.0) as runner,
            Ledger(run_dir / "ledger.jsonl") as ledger,
            EventStream(run_dir / "events.jsonl", "m4", stderr_stream=io.StringIO()) as events,
        ):
            Orchestrator().run(
                schema=SAMPLE_OPENAPI,
                patterns=patterns,
                limits_text=SAMPLE_LIMITS_MD,
                patterns_text=patterns_text,
                break_limits=limits,
                max_hypotheses=10,
                max_rounds=1,
                round_size=None,
                deadline=time.monotonic() + 20.0,
                runner=runner,
                ledger=ledger,
                events=events,
                store=store,
                resume=True,
                max_unclear_retries=2,
            )
            ideas = {row["id"]: row for row in store.get_ideas()}
            retry_attempts = store.get_attempts(h_retry.id)
            settled_attempts = store.get_attempts(h_settled.id)

    assert ideas[h_retry.id]["status"] == "no_bug_found"
    assert len(retry_attempts) == 2
    assert ideas[h_settled.id]["status"] == "unclear"
    assert len(settled_attempts) == 2


def test_m8_child_time_budget_blocks_over_budget_children_and_keeps_waiting(tmp_path: Path) -> None:
    limits = parse_limits_text(SAMPLE_LIMITS_MD)
    patterns, patterns_text = load_patterns(None)
    run_dir = tmp_path / "m8-run"
    run_dir.mkdir()
    fps = compute_fingerprints(json.dumps(SAMPLE_OPENAPI), SAMPLE_LIMITS_MD, patterns_text)

    child = Hypothesis(
        id="child-001",
        source="policy",
        parent_id="root-001",
        depth=1,
        is_cheap=False,
        is_narrowing=True,
        claim="child over budget",
        endpoint=Endpoint("GET", "/health", template="/health"),
        probe=Probe(kind="single", steps=[Step("GET", "/health")]),
        budget=Budget(max_requests=5, max_parallel=1),
        case_id="case-child-001",
    )

    with RunStore(run_dir) as store:
        store.init_run(
            run_id="m8",
            started_at="2026-12-31T21:00:00Z",
            planner="rules",
            target_url="http://127.0.0.1:8000",
            schema_path="openapi.json",
            limits_path="LIMITS.md",
            resolved_limits=limits,
            model=None,
            fingerprints=fps,
            settings={},
        )
        store.mark_phase("preflight_done", True)
        store.mark_phase("baseline_done", True)
        store.mark_phase("ai_plan_done", True)
        store.upsert_idea(child, status="waiting")

    with SampleService() as svc:
        with (
            RunStore(run_dir, resume=True) as store,
            Runner(svc.base_url, limits, svc.reset_cmd, time.monotonic() + 20.0) as runner,
            Ledger(run_dir / "ledger.jsonl") as ledger,
            EventStream(run_dir / "events.jsonl", "m8", stderr_stream=io.StringIO()) as events,
        ):
            # Seed child_s_in_part already >= child_time_budget_part by running 1 child with tiny fraction
            child2 = Hypothesis(
                id="child-002",
                source="policy",
                parent_id="root-001",
                depth=1,
                is_cheap=False,
                is_narrowing=True,
                claim="second child must stay waiting",
                endpoint=Endpoint("GET", "/health", template="/health"),
                probe=Probe(kind="single", steps=[Step("GET", "/health", query={"k": "2"})]),
                budget=Budget(max_requests=5, max_parallel=1),
                case_id="case-child-002",
            )
            store.upsert_idea(child2, status="waiting")
            res = Orchestrator().run(
                schema=SAMPLE_OPENAPI,
                patterns=patterns,
                limits_text=SAMPLE_LIMITS_MD,
                patterns_text=patterns_text,
                break_limits=limits,
                max_hypotheses=10,
                max_rounds=1,
                round_size=None,
                deadline=time.monotonic() + 20.0,
                runner=runner,
                ledger=ledger,
                events=events,
                store=store,
                resume=True,
                child_time_fraction=0.0001,
                run_budget_seconds=1.0,
            )
            ideas = {row["id"]: row for row in store.get_ideas()}

    assert res.stopped_reason == "child_time_budget"
    assert res.resumable is True
    assert ideas["child-002"]["status"] == "waiting"
