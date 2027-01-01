# 0017: Setup-Step Attribution & Grouping Fixes (Eval #4)

**Date:** 2027-01-01  
**Status:** Accepted

## Context
Blind evaluation #4 (`parcel-iter2-1`, 9 of 13 unique real faults confirmed, 0 false positives) uncovered 4 generic attribution and grouping bugs inside `grouping.py`:

1. **Setup-step endpoint misattribution:** when a `sequence` or `setup[]`-backed probe broke in an early setup step (e.g., `POST /shipments` before `GET /shipments/{id}`), `runner.py` recorded the truncated `reproducer.steps`, but `grouping.py` still read `record["endpoint"]` (the final step) and the full probe's axes — misattributing failures to the wrong endpoint and conflating them with real final-step bugs.
2. **Concurrent write-only `mixed`/`workload` axes:** `grouping.py` checked `max(parallel) > 1` instead of `sum(parallel) > 1`, so 2 concurrent `parallel=1` steps (`workload`/`mixed`) missed `concurrency`, and every `mixed` probe received `mixed-rw` even when all steps were writes (`POST` + `POST`).
3. **`wildcard-search` seed-count split:** `wildcard-search` inherited `stored-volume` from its `repeat > 1` seed step, splitting a bug into two findings when narrowed down to `repeat=1`.
4. **Standalone `single` peer duplicates:** standalone Round 1 AI `single` probes without `parent_id` fell back to `case:*` even when they stressed the exact same `(operation_template, failure_family, query_keys)` as a confirmed `value:*` finding.

## Decision
Fix all four strictly inside `src/percuss/grouping.py` (keeping raw records untouched in `run.sqlite`, `ledger.jsonl`, and `details.md`):

1. **`_effective_failing_probe(record)`:** when `reproducer.steps` is shorter than `probe.steps` on a `sequence` (or matches a prefix of `probe.setup` with empty `reproducer.setup`), attribute `operation_template` to `reproducer.steps[-1]` and extract stress axes solely from the failing `reproducer.steps`.
2. **Total concurrency & real `mixed-rw`:** add `"concurrency"` when `max_parallel > 1` (`burst`) or `sum(parallel) > 1` (`mixed`/`workload`); add `"mixed-rw"` only when `mixed`/`workload` includes both read (`GET`/`HEAD`) and write (`POST`/`PUT`/`PATCH`/`DELETE`) steps.
3. **`wildcard-search` axis:** omit `"stored-volume"` when `rule_id == "wildcard-search"` with `fields` present so seed-repeat narrowing stays under `pattern:<field>`.
4. **Exact peer `value:*` match:** if a `case:*` `single` probe has no ancestor match via `parent_id`, allow exact-match lookup against any confirmed `value:*` peer sharing the identical `operation_template`, `failure_family`, and non-empty query parameter key set.

## Consequences
- Zero raw records are deleted; every reproducer remains in `report.md` and `details.md`.
- Eliminates setup-step misattributions and shrinks near-identical duplicate rows in `report.md` without subset merging.

## Revisit when
The next blind evaluation reveals multi-step template-path normalization mismatches (e.g., filled `/shipments/shp-1` vs `/shipments/{id}` on setup steps) or cross-probe-kind body-parameter matching needs.
