#!/usr/bin/env python3
"""Run Percuss against the in-repo D5 planted-bug benchmark across N runs."""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.benchmark_service import (  # noqa: E402
    aggregate_benchmark_runs,
    execute_benchmark_run,
    format_benchmark_report,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Percuss D5 planted-bug benchmark")
    parser.add_argument("--runs", type=int, default=5, help="Number of independent runs (default: 5)")
    parser.add_argument("--planner", choices=("rules", "rules+ai"), default="rules")
    parser.add_argument("--max-seconds", type=float, default=25.0)
    parser.add_argument("--max-hypotheses", type=int, default=20)
    parser.add_argument(
        "--out-root",
        default=None,
        help="Optional directory to keep run artifacts (defaults to a temporary directory)",
    )
    args = parser.parse_args(argv)

    def _run_all(base_dir: Path) -> int:
        scores = []
        for idx in range(1, args.runs + 1):
            run_dir = base_dir / f"run-{idx:02d}"
            score = execute_benchmark_run(
                run_dir,
                planner=args.planner,
                max_seconds=args.max_seconds,
                max_hypotheses=args.max_hypotheses,
                run_index=idx,
            )
            scores.append(score)
            print(
                f"[run {idx}/{args.runs}] recall={score.recall * 100:.1f}% "
                f"({len(score.confirmed_bugs)}/{score.total_bugs}) "
                f"twin_fps={len(score.twin_false_positives)} elapsed={score.elapsed_s:.2f}s",
                file=sys.stderr,
                flush=True,
            )
        summary = aggregate_benchmark_runs(scores)
        print(format_benchmark_report(summary))
        if summary.total_twin_false_positives > 0:
            print(
                f"FAIL: healthy twin false positives detected: {sorted(summary.twin_false_positive_ids)}",
                file=sys.stderr,
            )
            return 1
        return 0

    if args.out_root:
        out_root = Path(args.out_root)
        out_root.mkdir(parents=True, exist_ok=True)
        return _run_all(out_root)

    with tempfile.TemporaryDirectory(prefix="percuss-d5-bench-") as tmp:
        return _run_all(Path(tmp))


if __name__ == "__main__":
    raise SystemExit(main())
