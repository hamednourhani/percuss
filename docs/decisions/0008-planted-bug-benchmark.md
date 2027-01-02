# 0008: Planted-Bug Benchmark

**Status:** Accepted

## Context
Changes to rules, scoring or judging need a repeatable check of what is found and what is wrongly reported.

## Decision
- `tests/benchmark_service.py` holds 12 planted bugs. Each has a healthy twin with the same schema shape.
- A healthy twin must never record a confirmed finding.
- `scripts/run_benchmark.py` runs several independent runs and reports hit rates and recall.

## Consequences
The benchmark guards against regressions. It does not predict results on an unfamiliar service.

## Revisit when
Recall stays at the maximum and harder pairs are needed.
