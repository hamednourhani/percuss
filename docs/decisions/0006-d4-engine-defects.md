# 0006: D4 Engine Defect Fixes

**Date:** 2026-12-31  
**Status:** Accepted

## Context

Following [PR #4](0005-resumable-scored-engine.md), we walked through the (since removed) open-decisions list one item at a time. The first item, **`D4`** (the 8 remaining verified engine defects from [`eval-2-review.md §3`](../history/eval-2-review.md#3-defects-to-fix-first)), was approved to fix immediately. *(Compatible-kind confirmation matching and Round 1 AI error fallback from the original 10 were already fixed in PR #4.)*

## Decision

Fix all 8 remaining defects without changing the core safety ceilings or AI contract version:

1. **Judge every sequence step + `Step.expected_statuses`:** check limit breaks on every step of a sequence, and let steps declare expected statuses (e.g. `GET` after `DELETE` in `LifecycleRule` expects `[404, 410]`) so healthy deletes are not mislabeled `refuted`.
2. **Confirm setup-step breaks:** a `crash`, `hang`, or `5xx` in a sequence setup step becomes a candidate break confirmed by replaying up to and including that step (`steps[:idx + 1]`).
3. **Separate `blocked` from `refuted`:** return `blocked` when a final step returns `4xx` with `baseline_ok is False`, or on a first-size `404` without a working baseline. Reserve `refuted` for clean `4xx` limit rejection after a working baseline.
4. **Timeout floor (`hang_timeout_s`):** do not allow probe or AI `timeout_s` to fall below `limits.hang_timeout_s` so a short AI timeout cannot manufacture a false `10 s` `hang`.
5. **Template paths on `Endpoint`:** store OpenAPI template path in `Endpoint.template` (with `op_key()` returning `METHOD <template or path>`) and use it everywhere for coverage comparisons (`signals.py`, `schema_index.py`, `storage.py`, `orchestrator.py`).
6. **OpenAPI 3.1 schema normalization:** add `normalize_schema` inside `rules/openapi.py` (invoked by `resolve_schema`) to handle `type: ["array", "null"]`, nullable `anyOf`/`oneOf`, and merged `allOf` branches before rules and `schema_index.py` inspect them.
7. **Linear-fit adaptive ramp escalation:** replace the rigid `5x` median jump gate with ordinary-least-squares `overhead + slope * size` fit (`fit_linear_curve`) and predicted next size (`predict_next_ramp_size`, clamped to `[last * 4, last * 16]`).
8. **Per-step `soak` judging:** track a `StepObservation` per step in `_soak_loop` and judge `soak` by the worst step (`_pick_worst`) instead of pooling fast and slow routes into one median.

## Consequences

- `test_bl7_curve_is_rising_and_adaptive_ramp_auto_extends` passes reliably across machine speeds.
- Lifecycle `5xx` errors and setup `5xx` errors are surfaced and confirmed instead of hidden as `unclear`.
- Missing fixtures return `blocked` instead of pretending an API limit was `refuted`.
- Coverage metrics match filled request URLs against their OpenAPI templates (`BL-14` unblocked for re-verification).

## Revisit when

- `D10` introduces the unified `setup[] -> workload[] (parallel) -> judge each step` probe language.
- Real blind evaluations reveal non-linear (e.g. quadratic) ramp curves that justify extending `predict_next_ramp_size`.
