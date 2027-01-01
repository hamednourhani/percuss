# 0015: Eval #3 Missed Faults — Iteration 1 (BL-25, BL-27, BL-31, RB-1)

**Date:** 2026-12-31  
**Status:** Accepted

## Context
Owner review of blind run `parcel-final-1` reported **11 findings: 7 of 13 unique faults found, 4 duplicates, 0 false positives, and 6 missed faults**. Four of the generic root causes are pure, isolated, low-risk fixes that fit cleanly in existing pluggable modules without changing the core engine loop:

1. **`BL-25` (nested numeric zero / divide-by-zero):** `BoundaryValuesRule` only checked top-level body and query numbers, missing legal minimums / zeros inside nested objects (`dims.width`) or object arrays (`items[].weight_kg`).
2. **`BL-27` (wildcard / glob / regex search hang):** `WildcardSearchRule` only seeded top-level strings (ignoring `maxLength` and nested string fields), only matched exact query parameter names, and only sent SQL `LIKE` (`%a%...%`) and partial regex patterns without glob (`*a*...*b`) or classic catastrophic-backtracking regex (`(a+)+b`).
3. **`BL-31` (same-axis narrowing duplicates on `single` probes):** `HypothesisResult.to_ledger_dict()` dropped `field_or_param`, and `group_confirmed_findings` could not link AI-narrowed `single` children (which lack `rule_or_pattern_id` / `field_or_param`) back to their `value:*` ancestor when both stress the exact same query/body parameter set.
4. **`RB-1` (undefined template variables in AI output):** AI validation checked macro syntax but not whether `{var}` placeholders were actually saved by a preceding `setup` or sequence step, allowing invalid AI ideas to waste slots at runtime.

## Decision
- **`BL-25` (`rules/boundary.py`, `percuss.yaml`):** add `_legal_min_value()` (respecting OpenAPI 3.0/3.1 `exclusiveMinimum` so invalid values are skipped), plus configurable `include_nested: true` and `max_nested_fields: 8` scanning 1-level nested objects and object-array items with single-field boundary probes.
- **`BL-27` (`rules/search.py`, `percuss.yaml`):** update default `wildcard-search` patterns to `["*a*a*a*a*a*a*a*a*b", "%a%a%a%a%a%a%a%a%b", "(a+)+b"]`, broaden query parameter matching with `_SEARCH_PARAM_TOKENS`, cap seeded text to schema `maxLength` (when present), and seed both the best top-level and best 1-level nested string field.
- **`BL-31` (`models.py`, `grouping.py`):** serialize `field_or_param` and `is_narrowing` in `HypothesisResult.to_ledger_dict()`. In `group_confirmed_findings()`, preserve strict no-subset-merging semantics while allowing a `case:*` fallback child to inherit its ancestor's exact `value:*` `FindingKey` **only** when `operation_template`, `failure_family`, and the `single` probe's query/body parameter key sets match identically.
- **`RB-1` (`template.py`, `ai_contract.py`):** add pure `find_undefined_variables(setup, steps, kind=...)` and reject AI hypotheses referencing undefined `{var}` placeholders into `dropped_ai_items` before execution.

## Consequences
- `BL-25`, `BL-27`, `BL-31`, and `RB-1` stay schema-driven, YAML-configurable, and isolated from core engine loops.
- Raw records in `run.sqlite`, `ledger.jsonl`, and `details.md` remain completely untouched; grouping still happens strictly at render time in `report.md`.
- `BL-26`, `BL-28`, `BL-29`, and `BL-30` remain queued for Iteration 2.

## Revisit when
The next blind evaluation shows missed faults in nested-depth > 1 schemas, search endpoints without companion `POST` creators, or additional AI template/fixture errors.
