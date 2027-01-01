"""Tests for storage.py: per-run SQLite, immutable folders, locking, Case IDs, and export."""

from __future__ import annotations

import csv
import json
import sqlite3
from pathlib import Path

import pytest

from percuss.models import (
    AITraceRecord,
    AttemptRecord,
    BreakLimits,
    Endpoint,
    Hypothesis,
    PolicyDecisionRecord,
    Probe,
    ScoreBreakdown,
    ScorePart,
    Step,
    compute_case_id,
)
from percuss.storage import (
    ResumeMismatchError,
    RunExistsError,
    RunLockedError,
    RunStore,
    allocate_run_dir,
    compute_fingerprints,
    export_run,
)


def _sample_hyp(hid: str = "h1", claim: str = "c1", count: int = 10) -> Hypothesis:
    return Hypothesis(
        id=hid,
        source="rule",
        claim=claim,
        endpoint=Endpoint("POST", "/orders"),
        probe=Probe(
            kind="ramp",
            steps=[Step(method="POST", path="/orders", json={"n": count})],
            ramp_sizes=[count],
        ),
    )


def test_allocate_run_dir_monotonic_and_non_overwriting(tmp_path: Path) -> None:
    d1, id1 = allocate_run_dir(tmp_path, experiment_name="orders-test")
    d2, id2 = allocate_run_dir(tmp_path, experiment_name="orders-test")
    assert id1 == "orders-test-1"
    assert id2 == "orders-test-2"
    assert d1 != d2
    assert d1.is_dir() and d2.is_dir()

    # D23 done-when: second fresh run on existing folder fails without touching files
    exact_dir = tmp_path / "manual-run"
    exact_dir, _ = allocate_run_dir(exact_dir)
    sentinel = exact_dir / "report.md"
    sentinel.write_text("original-report", encoding="utf-8")
    with RunStore(exact_dir):
        pass
    db_bytes_before = (exact_dir / "run.sqlite").read_bytes()

    with pytest.raises(RunExistsError):
        allocate_run_dir(exact_dir)

    assert sentinel.read_text(encoding="utf-8") == "original-report"
    assert (exact_dir / "run.sqlite").read_bytes() == db_bytes_before


def test_run_store_lock_and_resume_fingerprints(tmp_path: Path) -> None:
    rdir, rid = allocate_run_dir(tmp_path / "locked")
    fp = compute_fingerprints('{"paths":{}}', "hang: 10s", "")
    with RunStore(rdir) as store:
        store.init_run(
            run_id=rid,
            started_at="2026-12-31T00:00:00Z",
            planner="rules",
            target_url="http://127.0.0.1:8000",
            schema_path="s.json",
            limits_path="L.md",
            resolved_limits=BreakLimits(),
            model=None,
            fingerprints=fp,
        )
        with pytest.raises(RunLockedError):
            RunStore(rdir, resume=True)

    with RunStore(rdir, resume=True) as resumed:
        resumed.verify_resume_fingerprints(fp)
        bad_fp = dict(fp, schema_sha256="changed")
        with pytest.raises(ResumeMismatchError, match="schema_sha256"):
            resumed.verify_resume_fingerprints(bad_fp)


def test_case_id_content_hashed_and_unique_attempts(tmp_path: Path) -> None:
    h1 = _sample_hyp("rule-001", claim="first wording", count=10)
    h2 = _sample_hyp("ai-009", claim="totally different wording", count=10)
    h3 = _sample_hyp("ai-010", claim="bigger load", count=20)
    c1 = compute_case_id(h1.endpoint, h1.probe)
    c2 = compute_case_id(h2.endpoint, h2.probe)
    c3 = compute_case_id(h3.endpoint, h3.probe)
    assert c1 == c2
    assert c1 != c3

    rdir, _ = allocate_run_dir(tmp_path / "cases")
    with RunStore(rdir) as store:
        store.upsert_idea(h1, status="confirmed")
        settled = store.find_settled_case(c1)
        assert settled is not None
        assert settled["id"] == "rule-001"
        assert store.find_settled_case(c3) is None

        n1 = store.next_attempt_num(c1)
        assert n1 == 1
        store.record_attempt(
            h1.id,
            AttemptRecord(
                attempt_id=f"{c1}-{n1}",
                case_id=c1,
                attempt_num=n1,
                phase="initial",
                breaks="error",
            ),
        )
        n2 = store.next_attempt_num(c1)
        assert n2 == 2
        store.record_attempt(
            h1.id,
            AttemptRecord(
                attempt_id=f"{c1}-{n2}",
                case_id=c1,
                attempt_num=n2,
                phase="confirm",
                breaks="error",
                confirmed_without_reset=True,
            ),
        )
        with pytest.raises(sqlite3.IntegrityError):
            store.record_attempt(
                h1.id,
                AttemptRecord(
                    attempt_id=f"{c1}-dup",
                    case_id=c1,
                    attempt_num=1,
                    phase="initial",
                ),
            )


def test_traces_scores_and_readonly_export(tmp_path: Path) -> None:
    rdir, rid = allocate_run_dir(tmp_path / "exp")
    hyp = _sample_hyp("h-parent")
    with RunStore(rdir) as store:
        store.init_run(
            run_id=rid,
            started_at="2026-12-31T00:00:00Z",
            planner="rules+ai",
            target_url="http://127.0.0.1:8000",
            schema_path="s.json",
            limits_path="L.md",
            resolved_limits=BreakLimits(),
            model="fake",
            fingerprints=compute_fingerprints("{}", "", ""),
        )
        store.upsert_idea(hyp, status="waiting")
        store.record_score(
            hyp.id,
            ScoreBreakdown(
                total=12.0,
                parts=[ScorePart("chance", 4, 1.0, "test")],
                computed_at="2026-12-31T00:00:01Z",
            ),
        )
        store.record_ai_trace(
            AITraceRecord(
                round=1,
                phase="plan",
                model="fake",
                prompt="PROMPT",
                raw_response="{}",
                finish_reason="stop",
                duration_s=0.1,
                tokens={"input": 10, "output": 5, "total": 15},
            )
        )
        store.record_policy_decision(
            PolicyDecisionRecord(
                round=2,
                parent_id=hyp.id,
                action="narrow_down",
                policy_name="fixed_depth",
                reason="confirmed error",
                children_proposed=1,
            )
        )
        store.write_ledger_jsonl(rdir / "ledger.jsonl")

    files = export_run(rdir)
    names = {p.name for p in files}
    assert "ideas.jsonl" in names and "ideas.csv" in names
    assert "scores.jsonl" in names and "scores.csv" in names
    assert "ai_traces.jsonl" in names
    assert "policy_decisions.jsonl" in names and "policy_decisions.csv" in names

    trace_rows = [
        json.loads(line)
        for line in (rdir / "exports" / "ai_traces.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert len(trace_rows) == 1
    assert trace_rows[0]["prompt"] == "PROMPT"

    with (rdir / "exports" / "ideas.csv").open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 1
    assert rows[0]["id"] == "h-parent"
    assert rows[0]["case_id"] == compute_case_id(hyp.endpoint, hyp.probe)
