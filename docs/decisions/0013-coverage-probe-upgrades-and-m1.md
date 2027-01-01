# 0013: Coverage Probe Upgrades (`BL-7..BL-13`, `BL-20b`, `BL-22`) & `M1` Narrowing Fix

**Date:** 2026-12-31  
**Status:** Accepted

## Context

With `D4` ([0006](0006-d4-engine-defects.md)), `D5` ([0007](0007-d5-planted-bug-benchmark.md)), `D6` ([0008](0008-d6-ai-fixture-repair.md)), `D7` ([0009](0009-d7-component-config-yaml.md)), `D9` ([0010](0010-d9-finding-grouping.md)), `D10` ([0011](0011-d10-unified-probe-language.md)), and `BL-19` ([0012](0012-bl19-wildcard-search-and-rule-config.md)) in place, all 9 remaining §3 coverage-gap probe upgrades and `M1` (preserve probe kind on narrowing) are ready to implement behind `percuss.yaml` configuration.

## Decision

Implement every remaining coverage-gap probe upgrade with full `rules.enabled.<id>` and `rules.settings.<id>` configurability in `percuss.yaml`:

1. **`BL-7` (distinct array items):** `unbounded_array` injects `{j}` into identifying/plain string item fields (skipping `enum` and strict `format` fields) so duplicate-rejecting APIs accept ramped arrays.
2. **`BL-8` (single-field boundaries first):** `BoundaryValuesRule` emits one hypothesis per field first (keeping siblings valid so one `422` cannot mask another field's `500`), then an optional combined probe (`single_field_first`, `include_combined`).
3. **`BL-9` (pagination bisection & seeded offsets):** `DeepPaginationRule` exposes `seed_count` and `offset_sizes`; `Runner._run_ramp` bisects up to 3 midpoints between the last accepted size and a `4xx`-rejected size and records `highest_accepted_size`.
4. **`BL-10` (multi-action lifecycle routes):** `LifecycleRule` discovers up to `max_action_routes` `POST /<res>/{id}/<action>` sub-routes and emits a dedicated `create -> action -> get` sequence per action.
5. **`BL-11` (repeated-ops canary):** `RepeatedOperationsRule` exposes `max_hypotheses`, `post_repeat`, `get_repeat`, and `canary_after`; when `POST + GET` exist and `canary_after=true`, emits a repeat-then-canary `sequence`.
6. **`BL-12` (`setup-mixed-concurrency`):** new pluggable rule emitting `workload` probes (`setup: [POST create] -> concurrent [MUTATE {tid}, GET {tid}]`, configurable `repeat`, `parallel`).
7. **`BL-13` (sustained load & heavy reserve):** `SustainedLoadRule` exposes `max_hypotheses` and `duration_s`; `planning.heavy_time_reserve_fraction` (default `0.0`) lets operators reserve wall-clock time for queued heavy/soak probes.
8. **`BL-20b` (`same-resource-contention`):** new pluggable rule emitting `workload` probes (`setup: [POST create] -> concurrent [MUTATE {tid}]`, configurable `repeat`, `parallel`).
9. **`BL-22` (`reference-array`):** new pluggable rule matching unbounded `*_ids` / `*Ids` array fields against matching `POST` creator paths (`<= 2` creators/field) and emitting `setup: [POST creator (repeat=seed_count, save_collect={"ref_ids": ptr})] -> POST target {field: "{ref_ids}"}`.
10. **`M1` (narrowing preserves kind & setup):** `_deterministic_narrow_children` preserves `setup`, keeps `mixed`/`workload` kind on concurrency/list narrowing, and keeps `soak` kind with halved `duration_s`.

## Consequences

- Every testing probe family in §3 is now implemented, pluggable, and individually toggleable/tunable in `percuss.yaml`.
- `Runner._run_ramp` finds failures hidden below hard `4xx` input ceilings with at most 3 extra sends.
- Narrowed `mixed`, `workload`, and `soak` findings remain replayable with the exact execution semantics that triggered them.
- `D5` planted-bug benchmark (`tests/test_benchmark.py`, `--planner rules`) climbed from `11/12 (91.7%)` to **`12/12 (100.0%)`** recall with **`0` healthy-twin false positives**, as `BL-22` (`reference-array`) unlocked `ref-array-500` via `D10` `save_collect`.

## Revisit when

- Real blind evaluations reveal which `rules.settings` values or `heavy_time_reserve_fraction` yield the highest recall per minute.
