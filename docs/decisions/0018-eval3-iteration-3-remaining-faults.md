# 0018: Eval #5 Remaining Faults - Iteration 3 (BL-25, BL-29, BL-30)

**Date:** 2027-01-01  
**Status:** Accepted

## Context
Blind evaluation #5 (`parcel-iter3-1`, 11 reported, 9 unique real of 13 known, 0 false positives, 0 misattributions) left 4 unfound faults, including 3 concrete rule/runner gaps:

1. **`BL-25` (zero / enum / equal-range boundaries):** `_legal_min_value()` tested `minimum` without explicit `0` when `minimum < 0`, `BoundaryValuesRule` only used `enum[0]` instead of combining non-default enum modes with numeric zeros, and numeric `min_*`/`max_*` / `low_*`/`high_*` equal pairs were not emitted.
2. **`BL-30` (large valid reference arrays):** `ReferenceArrayRule` tested `50` and `1,050` distinct created IDs, while larger array error thresholds (`2,000`-`10,000`) remained beyond `1,050` and unreachable with fake IDs (`404`/`400`).
3. **`BL-29` (sustained memory growth & soak `unclear`):** `SustainedLoadRule` sent tiny 1-item payloads, and `_run_soak` marked a soak run that reached its `max_requests` cap (`note == "request budget exhausted"`) as `unclear` instead of `not_found`.

## Decision
- **`BL-25` (`rules/boundary.py`, `percuss.yaml`):** replace `_legal_min_value()` usage in `BoundaryValuesRule` with `_legal_boundary_values()` (testing both `minimum` and `0` when `minimum < 0`), add `min`/`max` and `low`/`high` equal pairs, and add `include_enum_variants: true` (`max_enum_variants: 4`) to probe non-default enum variants both alone and paired with numeric zeros.
- **`BL-30` (`rules/references.py`, `percuss.yaml`):** add configurable `include_repeat_id_ramp: true` (`ramp_sizes: [100, 1000, 5000, 10000]`, clamped to `maxItems` when set) that saves 1 real ID in `setup` and ramps `$list` up to `10,000` items under a tiny `50`-request budget.
- **`BL-29` (`rules/workloads.py`, `runner.py`, `percuss.yaml`):** add `heavier_body: true` (`payload_string_length: 2000`, `payload_array_items: 20`) to `SustainedLoadRule` (capped cleanly to `maxLength`/`maxItems`), and mark `_run_soak` `execution.completed_any_bound = True` when `overall.requests_sent > 0` and `note == "request budget exhausted"` so bounded healthy soaks resolve to `not_found` instead of `unclear`.

## Consequences
- All new settings remain YAML-configurable in `percuss.yaml` without changing core orchestrator loops.
- Next blind evaluation will measure whether `BL-25`, `BL-29`, `BL-30`, and the 4th remaining unknown fault (`BL-32`) surface cleanly.

## Revisit when
After the next blind evaluation against the live target service.
