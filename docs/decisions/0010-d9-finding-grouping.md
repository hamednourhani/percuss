# 0010: D9 Conservative Exact-Match Finding Grouping

**Date:** 2026-12-31  
**Status:** Accepted

## Context

Two different `case_id`s can legitimately confirm the same bug — for example, a parent failing with `items = 10,000` and its narrowing child failing with `items = 5,000`, or a rule and pattern both ramping the same array field. Without grouping, `report.md` inflates the headline bug count.

At the same time, aggressive subset merging risks hiding **different** problems on the same endpoint (for example, an array-size bug vs. a concurrency bug vs. a boundary-value bug, or ambiguous custom probes).

## Decision

Add a pure, isolated module (`src/percuss/grouping.py`) that groups confirmed findings **only for presentation in `report.md`** (never deleting records from `run.sqlite`, `ledger.jsonl`, or `details.md`):

1. **Strict exact match key:** `(operation_template, failure_family, stress_axes)`
   - `operation_template`: `METHOD <endpoint.template or endpoint.path>`
   - `failure_family`: `crash`, `error` (`5xx`), or `latency` (`slow` / `hang`)
   - `stress_axes`: exact sorted tuple of axes (`size:<field>`, `concurrency`, `mixed-rw`, `soak`, `repeated`, `stored-volume`, `workflow`, `value:<field>`).
2. **No subset merging:** `{size:items}` never merges with `{concurrency}` or `{size:items, concurrency}`.
3. **Safe fallback for ambiguity:** when no stress axis can be determined (for example, an arbitrary custom `single` probe), fall back to `case:<case_id or id>` so unknown findings never falsely merge.
4. **Never hide a real problem or reproducer:** pick the tightest/smallest bound as `primary`, list **every** grouped confirmation ID right in the main table, and still render **every** confirmed reproducer in `### Confirmed Reproducers` tagged with its finding group (`F1`, `F2`, ...).

## Consequences

- `report.md` gives an honest unique-finding count alongside the raw confirmation count (e.g. `2 unique (3 raw confirmations)`).
- Distinct bugs on the same endpoint or ambiguous custom probes stay strictly separate.
- `run.sqlite`, `ledger.jsonl`, and `details.md` retain 100% of raw confirmed records untouched.

## Revisit when

- `D10` introduces the unified probe shape and richer axis metadata (e.g. distinct same-resource contention vs. generic concurrency).
