# 0007: D5 Planted-Bug Benchmark

**Date:** 2026-12-31  
**Status:** Accepted

## Context

Following [`D4`](0006-d4-engine-defects.md), we need an objective, blind-safe way inside the repo to measure how reliably Percuss finds real failures and whether it ever flags healthy endpoints ([`eval-2-review.md §7.4`](../history/eval-2-review.md#74-how-to-improve-the-process), `D5`). Testing solely against external targets violates the blind rule and mixes target changes with Percuss changes.

## Decision

Add a dedicated in-repo planted-bug benchmark without modifying `tests/sample_service.py`:

1. **12 planted-bug / healthy-twin pairs (`tests/benchmark_service.py`):** every planted failure has a healthy twin with the exact same OpenAPI 3.1 schema shape. Realistic obstacles are built in:
   - Required existing IDs (`lifecycle-update-500`, `404` on unknown IDs)
   - Undeclared sibling length limit (`strings-500`, sibling `tag` rejects `> 32` chars with `422`)
   - OpenAPI 3.1 nullable array + `$ref` (`oa31-nullable-array-500`, `type: ["array", "null"]`)
   - Stretch cross-endpoint reference array (`ref-array-500`, every element of `item_ids` must exist in `/bench/items-safe`)
2. **Strict zero-false-positive gate:** every healthy twin must record **0** confirmed findings across every benchmark run.
3. **5-run harness (`scripts/run_benchmark.py`, `make benchmark`):** executes 5 independent runs against fresh `BenchmarkService` instances and reports per-bug hit rate (`hits/5`), median recall, mean recall, union recall, and healthy-twin false positives.
4. **Fast pytest guard (`tests/test_benchmark.py`):** validates schema twin symmetry, aggregation math, and one live `rules` run with `0` healthy-twin false positives.

## Baseline Results (`--planner rules`, 5 runs)

Measured via `make benchmark` (`RUNS=5 MAX_SECONDS=25`, `--planner rules`, ~25.1 s/run):

| Bug ID | Family | Hits | Expected | Obstacle |
| --- | --- | --- | --- | --- |
| `arrays-slow` | arrays | 5/5 | slow | none |
| `strings-500` | strings | 5/5 | error | hidden sibling tag max length <= 32 returns 422 |
| `limit-slow` | pagination | 5/5 | slow | none |
| `unpaged-list-slow` | pagination | 5/5 | slow | requires seeding >= 100 records before GET |
| `concurrent-write-500` | concurrency | 5/5 | error | only fails when >= 2 writes overlap in flight |
| `boundary-zero-500` | boundaries | 5/5 | error | required non-empty label returns 422 if empty |
| `date-range-500` | cross-field | 5/5 | error | requires wide date span combined with small step_minutes |
| `deep-offset-slow` | pagination | 5/5 | slow | limit is bounded; only deep offset triggers delay |
| `lifecycle-update-500` | workflows | 5/5 | error | requires real created ID (404 on unknown IDs) |
| `oa31-nullable-array-500` | arrays | 5/5 | error | OpenAPI 3.1 `type: ['array', 'null']` with `$ref` items |
| `mixed-rw-500` | concurrency | 5/5 | error | GET only fails while a POST write is in flight |
| `ref-array-500` | arrays | 0/5 | error | stretch (`BL-7`/`D6`/`D10`): every ID in `item_ids` must exist in `/bench/items-safe` |

- **Median recall:** `91.7%`
- **Mean recall:** `91.7%`
- **Union recall:** `91.7%` (`11/12`)
- **Healthy-twin false positives:** `0`

Calibration notes discovered on the first run: `BenchmarkService` sets `request_queue_size = 128` (Python's default `5` drops 20-way bursts into false `hang` timeouts) and uses `slow: 0.15 s` in `BENCHMARK_LIMITS_MD` to stay >3× above `ThreadingHTTPServer` 20-way burst overhead (~45 ms).

## Consequences

- Every rule, scoring, preflight, or AI-planning change can be measured against a repeatable recall and precision baseline while staying 100% blind.
- `tests/sample_service.py` stays small and untouched for existing unit/integration tests.
- Stretch bugs (`ref-array-500`) stay visible as `0/5` until `D6`/`D10` unlock cross-endpoint distinct reference arrays.

## Revisit when

- `D10` lands and unlocks `ref-array-500`, `BL-10` action sub-routes, or same-resource contention — extend the benchmark with matching bug/twin pairs.
- Recall saturates near `12/12` on `rules` and we want harder stateful or AI-planning-only pairs.
