# 0016: Eval #3 Missed Faults — Iteration 2 (BL-25, BL-26, BL-28, BL-29, BL-30, RB-2, RB-8)

**Date:** 2026-12-31  
**Status:** Accepted

## Context
Iteration 1 ([ADR 0015](0015-eval3-missed-faults-iteration-1.md)) resolved `BL-27`, `BL-31`, and `RB-1`, leaving the remaining missed-fault classes and fixture gaps from blind evaluation #3 (`BL-25` follow-up, `BL-26`, `BL-28`, `BL-29`, `BL-30`, `RB-2`, `RB-8`).

## Decision
Implement generic, schema-driven, YAML-configurable extensions across the existing pluggable rule modules and AI planning prompt without complicating core engine loops:

1. **`BL-25` follow-up (`rules/boundary.py`, `percuss.yaml`):** extend `BoundaryValuesRule` with recursive `max_nested_depth: 2` numeric boundary extraction (covering `object -> object`, `array -> object`, `array -> object -> object`, plus combined-zero probes per multi-field container) and `include_equal_pairs: true` to test identical source/destination pairs (`from_*`/`to_*`, `origin_*`/`destination_*`, `source_*`/`target_*`, `start_*`/`end_*`).
2. **`BL-26` (`rules/lifecycle.py`, `percuss.yaml`):** extend `LifecycleRule` (`chain_actions: true`, `max_chained_pairs: 6`) to discover action routes even when no item `GET/PUT/PATCH/DELETE` exists, partition actions into progressing vs. terminal (`cancel`/`close`/`archive`/`void`/`refund`/`revoke`/`abort`/`terminate`/`delete`), extract enum variants (`status`/`state`/`type`/`event_type`/`action`), and emit multi-action chains `create -> progress(enum_variant) -> terminal` (including 2-step state-advancing chains before terminal).
3. **`BL-28` (`rules/contention.py`, `rules/builtins.py`, `percuss.yaml`):** add configurable `TransferDeadlockRule` (`transfer-deadlock`, registered on `DEFAULT_RULE_REGISTRY`) detecting same-resource two-endpoint reference pairs (`from_`/`to_`, `source_`/`destination_`, `source_`/`target_`, `src_`/`dst_`, `sender_`/`receiver_`, `debit_`/`credit_`, `origin_`/`destination_`), seeding two distinct real IDs (`res_a`, `res_b`) from matching `POST` creators or `GET` list endpoints, and firing concurrent opposite-direction calls (`A -> B` || `B -> A`) in a `workload` probe.
4. **`BL-29` (`rules/workloads.py`, `percuss.yaml`):** raise `RepeatedOperationsRule` default `max_hypotheses` to `8` and add `heavier_body: true` (`payload_string_length: 500`, `maxLength`-capped); raise `SustainedLoadRule` default `max_hypotheses` to `4` and add `allow_write_only: true` so `POST`-only resources receive sustained load.
5. **`BL-30` (`rules/openapi.py`, `rules/builtins.py`, `rules/references.py`, `percuss.yaml`):** test arrays with large explicit bounds (`maxItems >= 50`, clamping `ramp_sizes` to `<= maxItems`) and 1-level nested arrays in `UnboundedArrayRule`; upgrade `ReferenceArrayRule` with configurable `seed_counts: [50, 1050]` and `setup_parallel: 10`, large `maxItems >= 20`, plural resource-name array fields, and arrays of objects containing `*_id`/`*Id` fields filled via `{ref_ids[j]}`. Keep distinct `resolved_case_id()`s in `planner.py` for `lifecycle` and `reference-array`.
6. **`RB-2` & `RB-8` (`ai_contract.py`, `orchestrator.py`, `tests/test_pr4_review_regressions.py`):** pass verified working preflight baselines (requests and saved variables) into `build_planner_prompt` so Round 1 AI ideas reuse valid fixtures; silence benign `BrokenPipeError`/`ConnectionResetError` tracebacks in the regression mock handler.

## Consequences
- All 17 built-in rules remain modular, toggleable (`rules.enabled.<id>`), and tunable (`rules.settings.<id>`) via `percuss.yaml`.
- Next blind evaluation will verify `BL-25`, `BL-26`, `BL-28`, `BL-29`, and `BL-30` against the live service.

## Revisit when
The next blind evaluation reveals missed faults in multi-hop state workflows beyond 4 steps, deeper nesting (> 2 levels), or AI fixture repair gaps on non-baseline AI ideas (`RB-2`).
