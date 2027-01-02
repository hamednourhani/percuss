# 0006: Conservative Grouping of Findings

**Status:** Accepted

## Context
Several cases can confirm the same problem. Counting each inflates the report, while loose merging can hide a different problem.

## Decision
- Grouping affects only `report.md`. Raw records and every reproducer are kept.
- The key is the operation, the failure family (`crash`, `error`, or `slow`/`hang`) and the exact set of stress axes. A smaller set never merges into a larger one.
- A failure in a setup step is attributed to that step's endpoint.
- A narrowed child joins its confirmed ancestor on the same operation when the failure families are compatible.
- A single-request probe joins a confirmed value finding when that finding's query parameters are all part of the probe.
- When no stress axis can be determined, the finding stays separate.

## Consequences
Some duplicates remain when different kinds of stress hit one cause.

## Revisit when
Reports are too noisy to read, or a merge hides a distinct problem.
