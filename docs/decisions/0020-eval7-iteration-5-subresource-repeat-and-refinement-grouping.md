# 0020: Eval #7 Sub-Resource Enum-Repeat & Refinement Lineage Grouping

**Date:** 2027-01-01  
**Status:** Accepted

## Context
Blind evaluation #7 (`parcel-iter5-1`, 28 reported, 12 unique real of 13 known faults, 0 false positives, 16 duplicates) confirmed 2 additional faults (`F7`/`F8` repeated distinct writes, `F14` enum+nested lower-boundary `500`), leaving 1 unfound fault and high duplicate fragmentation:

1. **Bounded-resource exhaustion on parameterized sub-resources (`BL-29`):** `RepeatedOperationsRule` only probed top-level collection paths (`"{" not in raw_path`) and varied `{i}`, missing bounded internal resource exhaustion triggered by sequentially repeating the **exact same payload** against an existing parent resource across its enum/category values (`POST /{collection}/{id}/{sub}`).
2. **Refinement/bisection duplicates (`BL-31`):** `group_confirmed_findings` only walked `parent_id` lineage for `case:*` fallback `single` children of `value:*` ancestors, so AI narrowing/bisection children that changed probe kind (`single` <-> `ramp`), added `repeat=3`, narrowed ranges/counts, or hit `slow` before `500` split into separate groups (`F16`–`F28`).

## Decision
- **`BL-29` (`rules/workloads.py`, `percuss.yaml`):** extend `RepeatedOperationsRule` with configurable sub-resource sequential repeat probes (`include_subresource_enum_repeat: true`, `subresource_repeat: 40`, `max_subresource_enum_variants: 8`). For each parameterized write operation (`POST`/`PUT`/`PATCH` on `/{collection}/{param}/{sub}`) with a matching top-level `POST /{collection}` creator, create one real parent resource (`save: {"tid": pointer}`) and sequentially repeat the exact same body (`parallel: 1`, no `{i}` mutation) across each non-default/all enum values (or default body on non-terminal routes without enums) under a protected `<= 50`-request budget.
- **`BL-31` (`grouping.py`):** in `group_confirmed_findings`, walk `parent_id` up to the outermost confirmed ancestor sharing `operation_template` and compatible `failure_family` (`equal` or `{error, latency}`) and inherit its `FindingKey`; also match standalone `single` `case:*` peers when a confirmed `value:*` peer's non-empty query keys are a subset of the standalone probe's query keys.

## Consequences
- Every sub-resource enum variant stays inside the `D14` protected cheap baseline sweep (`budget.max_requests <= 250`) and remains YAML-configurable without hardcoding endpoints.
- Narrowing/bisection descendants on the same endpoint collapse back into their parent finding group while raw confirmations stay preserved in `run.sqlite`, `ledger.jsonl`, and `details.md`.

## Revisit when
After the next blind evaluation against the live target service.
