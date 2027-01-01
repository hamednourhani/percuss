"""Tests for the D5 planted-bug benchmark (ADR 0007)."""

from __future__ import annotations

from pathlib import Path

from tests.benchmark_service import (
    BENCHMARK_OPENAPI,
    PLANTED_BUGS,
    BenchmarkRunScore,
    aggregate_benchmark_runs,
    execute_benchmark_run,
    format_benchmark_report,
)


def test_benchmark_schema_has_exact_healthy_twins() -> None:
    paths = BENCHMARK_OPENAPI["paths"]
    assert len(PLANTED_BUGS) == 12
    for bug in PLANTED_BUGS:
        assert bug.bug_path in paths, f"missing bug path {bug.bug_path}"
        assert bug.twin_path in paths, f"missing twin path {bug.twin_path}"
        assert paths[bug.bug_path] == paths[bug.twin_path], (
            f"schema mismatch between {bug.bug_path} and {bug.twin_path}"
        )
    # Lifecycle item paths must also match exactly.
    assert paths["/bench/items-bug/{id}"] == paths["/bench/items-safe/{id}"]


def test_benchmark_aggregate_metrics() -> None:
    scores = [
        BenchmarkRunScore(run_index=1, run_dir=Path("r1"), confirmed_bugs={"arrays-slow", "strings-500"}, total_bugs=12),
        BenchmarkRunScore(run_index=2, run_dir=Path("r2"), confirmed_bugs={"arrays-slow", "limit-slow"}, total_bugs=12),
        BenchmarkRunScore(run_index=3, run_dir=Path("r3"), confirmed_bugs={"arrays-slow", "strings-500", "limit-slow"}, total_bugs=12),
        BenchmarkRunScore(run_index=4, run_dir=Path("r4"), confirmed_bugs={"arrays-slow"}, total_bugs=12),
        BenchmarkRunScore(run_index=5, run_dir=Path("r5"), confirmed_bugs={"arrays-slow", "boundary-zero-500"}, total_bugs=12),
    ]
    summary = aggregate_benchmark_runs(scores)
    assert summary.runs == 5
    assert summary.bug_hits["arrays-slow"] == 5
    assert summary.bug_hits["strings-500"] == 2
    assert summary.bug_hits["ref-array-500"] == 0
    assert summary.median_recall == 2 / 12
    assert summary.union_recall == 4 / 12
    assert summary.total_twin_false_positives == 0
    rendered = format_benchmark_report(summary)
    assert "Median recall" in rendered
    assert "Twin FPs      : 0" in rendered


def test_benchmark_single_run_recall_and_zero_false_positives(tmp_path: Path) -> None:
    score = execute_benchmark_run(
        tmp_path / "bench-run-1",
        planner="rules",
        max_seconds=25.0,
        max_hypotheses=20,
        run_index=1,
    )
    assert score.twin_false_positives == set(), (
        f"healthy twins falsely confirmed: {sorted(score.twin_false_positives)}"
    )
    assert len(score.confirmed_bugs) >= 9, (
        f"expected >= 9/12 bugs confirmed, got {len(score.confirmed_bugs)}: {sorted(score.confirmed_bugs)}"
    )
    assert "lifecycle-update-500" in score.confirmed_bugs
    assert "oa31-nullable-array-500" in score.confirmed_bugs
