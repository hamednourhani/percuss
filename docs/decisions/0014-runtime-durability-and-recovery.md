# 0014: Runtime Durability & Crash Recovery (`M3`, `M4`, `M6`, `M8`, `M9`)

**Date:** 2026-12-31  
**Status:** Accepted

## Context

After completing all §1 decisions and §3 coverage probe upgrades, 5 PR #4 review follow-up items remained that directly affect runtime budgets, crash recovery, and `--resume` integrity (`M3`, `M4`, `M6`, `M8`, `M9`).

## Decision

1. **`M3` (`percuss report <run-dir>`):** add a CLI subcommand that opens `run.sqlite` and rebuilds `ledger.jsonl`, `report.md`, and `details.md` after an abrupt crash without re-running any probe.
2. **`M4` (`unclear` lifecycle on `--resume`):** re-queue `unclear` ideas on resume only while recorded attempts `< max_unclear_retries`; once attempts reach the cap, keep `unclear` settled.
3. **`M6` (`code_sha256` & `config_sha256` resume checks + snapshots):** hash Percuss's own Python source (`code_sha256`) and resolved configuration (`config_sha256`) inside `compute_fingerprints` / `verify_resume_fingerprints`, and save `inputs/percuss.yaml` (plus `inputs/scoring.yaml` when `--scoring-config` is passed).
4. **`M8` (pre-run `child_time_budget` guard):** enforce `child_time_fraction` right before executing any queued child idea (`depth > 0`); when child time is spent, prefer non-child ideas or stop cleanly with `stopped_reason="child_time_budget"` and `resumable=True`, leaving remaining children `waiting`.
5. **`M9` (`PRAGMA synchronous=FULL`):** switch SQLite from `NORMAL` to `FULL` durability in `RunStore` so committed transactions survive power cuts.

## Consequences

- Abruptly killed runs can regenerate all readable reports immediately with `percuss report <run-dir>`.
- Transient `unclear` ideas retry deterministically on `--resume` up to the configured cap without infinite loops.
- Resuming after changing Percuss code or config fails fast with `ResumeMismatchError` instead of mixing incompatible results.
- Child deepening ideas can no longer overrun their configured time fraction.

## Revisit when

- `PRAGMA synchronous=FULL` causes measurable overhead on very high-frequency runs (no evidence of bottleneck today).
