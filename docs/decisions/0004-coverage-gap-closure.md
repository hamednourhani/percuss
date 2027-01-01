# 0004: Coverage Gap Closure (BL-7..BL-14)

**Date:** 2026-12-31  
**Status:** Accepted

## Context

A blind evaluation of the first Stage 2 run reported 100% precision but listed eight general coverage gaps (recorded as `BL-7`..`BL-14` in [`backlog.md`](../roadmap/backlog.md)). All of them are about *where Percuss looks*, not about how it judges, so they extend hypothesis sources and probe shapes while the deterministic judge, safety gate, ledger, and `stage2-v1` contract stay unchanged.

## Decision

| Gap | Mechanism (all generic, no target-specific logic) |
| --- | --- |
| BL-7 Array scaling | **Adaptive ramp escalation:** after the last planned size, if the latency curve is rising (last median >= 5x first and >= 20 ms) the runner appends up to 3 more sizes (x4 each) until a limit breaks, the 5 MB payload cap stops the next size, or the budget ends. `tested_bounds.auto_extended` records how many sizes were added. |
| BL-8 Boundaries & cross-field | Rules `boundary-values` (legal minimum, zero, empty array/string) and `date-range-cross-field` (widest legal date range combined with the smallest legal numeric step on the same endpoint). |
| BL-9 Pagination & query scaling | Rule `deep-pagination`: `offset` ramp with `limit` at its legal maximum; plus a grow-then-page sequence when a matching `POST` exists. |
| BL-10 Lifecycle workflows | Rule `lifecycle`: create (saves the id) -> update/transition -> delete -> read-after-delete sequence, built from the resource's path structure; setup failures stay `unclear`. |
| BL-11 Repeated operations | Rule `repeated-operations`: sequential repeats (`burst` with `parallel: 1`) without reset. Runner records a **quartile latency curve** so drift is visible to `signals.py` as a signal (not a verdict). |
| BL-12 Asymmetric concurrency | New probe kind **`mixed`**: all steps run concurrently, each with its own `repeat`/`parallel`; each step is judged separately and the worst one by failure precedence is the result. Total parallelism is scaled to the safety cap. Rule `mixed-concurrency` pairs a read and a write on the same resource. |
| BL-13 Sustained load | New probe kind **`soak`**: `duration_s` (hard cap 60 s) of rotating step execution with varying `{i}` inputs, recorded in 6 time **slices** (slice curve). Rule `sustained-load`. |
| BL-14 Breadth | Planner orders baseline **breadth-first** (round-robin across endpoints before a second hypothesis on any endpoint). The AI plan prompt lists endpoints without baseline coverage. `run` summary records `endpoint_coverage` (`total`, `tested`). |

Reproducers gain optional `mode` (`sequential` default, `concurrent`, `soak`) and `duration_s`; defaults keep every existing reproducer valid. AI proposals may use `mixed` and `soak` and go through the same strict validation and clamping.

## Consequences

- New hypothesis families are plugins on the existing `RuleRegistry`; nothing in `judge.py`, `ledger.py`, or the AI contract version changes.
- Total run time stays bounded by the same 600 s deadline; `soak` adds at most 60 s per hypothesis (twice with confirmation replay).
- Drift is a signal for the Stage 2 reviewer, not a verdict, so the false-alarm bar is unchanged.

## Revisit when

- Drift or soak findings need a first-class verdict (add a judged `drift` kind only with a fixed pass mark).
- Soak load needs more than one process (see `BL-4`).
