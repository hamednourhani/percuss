# 0002: Resumable, Scored Run Engine

**Status:** Accepted

## Context
A run has a limited budget. Important checks must not be starved, and an interrupted run must not lose or repeat work.

## Decision
- **Run folder:** each run owns one folder with an exclusive lock. An existing run is never overwritten, only resumed.
- **State:** `run.sqlite` with `PRAGMA synchronous=FULL` is the single source of truth. Ledger and reports are generated from it.
- **Case ID:** a hash of method, path and probe. A settled case never runs again in the same run.
- **Order:** cheap rule and pattern checks run first, breadth first, and do not count towards the test budget. Other ideas are scored by chance, cost and newness. The AI may only hint at the chance.
- **Deepening:** a pluggable policy (`never`, `fixed_depth`, `ai_decides`) adds child ideas within limits on depth, children and time.
- **Dispositions:** every generated idea ends with one recorded status.
- **Resume:** refused if inputs, configuration or Percuss code changed. Unclear ideas are retried up to the configured cap.
- **Recovery:** `percuss report` rebuilds the reports after a crash, and `percuss export` writes JSONL and CSV.

## Consequences
- Only standard library storage.
- One process per run folder.

## Revisit when
Results must be compared across runs, or shared filesystems show locking problems.
