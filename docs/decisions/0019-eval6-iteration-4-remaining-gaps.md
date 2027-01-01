# 0019: Eval #6 Remaining Coverage Gaps — Iteration 4 (BL-25, BL-29, BL-32)

**Date:** 2027-01-01  
**Status:** Accepted

## Context
Blind evaluation #6 (`parcel-iter4-1`, 12 reported, 10 unique real of 13 known, 0 false positives, 2 duplicates) verified `BL-30` (`F10`), leaving 3 general coverage gaps:

1. **Lower-boundary & cross-field combinations (`BL-25`):** `BoundaryValuesRule` emitted prefix-only equal pairs (missing exact names like `from`/`to` and suffix pairs like `window_start`/`window_end`, as well as `GET` query pairs), skipped `exclusiveMinimum` lower bounds, only picked `_legal_min_value` in nested collectors, capped enum variants across an entire endpoint instead of per field, and did not combine enum variants with nested lower-boundary groups.
2. **Resource exhaustion under repeated operations (`BL-29`):** `_pad_body` could pick foreign-key string fields like `depot_id` (causing `404`), soak/repeated defaults (`duration_s: 15.0`, `payload_string_length: 2000`, `post_repeat: 100`) were too light for slower write endpoints, and `_run_soak` judged only cumulative latency across all slices—hiding late-slice degradation.
3. **Sustained cumulative load across distinct inputs (`BL-32`):** `SustainedLoadRule` and `RepeatedOperationsRule` repeated static payloads on endpoints lacking literal `name`/`title`/`key`/`code`/`email` fields instead of varying free-text, `$text` prefixes, or numeric `$seq` fields per send `{i}`.

## Decision
- **`BL-25` (`rules/boundary.py`):** add exact and suffix equal-field pair detection across both request bodies and `GET` query parameters, compute legal step values for `exclusiveMinimum` (`m + 1` for integers, `m + 0.0001` for floats), enumerate all `_legal_boundary_values` inside nested objects/arrays, cap `max_enum_variants` per enum property (`2 * max_enum_variants` per endpoint), and pair enum variants with both top-level and nested combined lower-boundary groups.
- **DSL (`template.py`, `docs/reference/formats.md`):** add optional `"prefix"` to `$text` (supporting `{i}` distinct prefixes clamped to `count` and checked against `max_payload_bytes`), plus the `$seq` numeric sequence macro (`{"$seq": {"start": ..., "step": ..., "mod": ...}}`) driven by 1-based `{i}`.
- **`BL-29` & `BL-32` (`rules/workloads.py`, `runner.py`, `percuss.yaml`):** exclude `*_id`/`*_ids` foreign keys from `_pad_body` and `_unique`; vary `*_code`/`*_key`/`*_name`/`*_ref`/`*_label`/free-text fields with `{i}`, `$text.prefix`, and `$seq` numeric fallback; raise `repeated-operations` (`post_repeat: 200`, `payload_string_length: 4000`) and `sustained-load` (`max_hypotheses: 6`, `duration_s: 25.0`, `payload_string_length: 16000`, `max_requests: 2000`); and evaluate last-slice per-step observations alongside full-soak `per_step` in both `_run_soak` and `replay(mode="soak")`.

## Consequences
- Every capability uses general OpenAPI schema mechanics and remains configurable via `percuss.yaml` without target-specific rules.
- `soak` probes detect late memory/GC/queue degradation when the final slice breaches `slow_threshold_s` with `>= slow_samples`.

## Revisit when
After the next blind evaluation against the live target service.
