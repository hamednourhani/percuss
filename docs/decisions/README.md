# Architecture Decision Records (ADRs)

Short records of decisions we locked, why we made them, and what would cause us to revisit them.

## Index

| ADR | Status | Summary |
| --- | --- | --- |
| [0001](0001-stage-1-foundation.md) | Accepted | Stage 1 foundation: blind testing, Python + isolated modules, single-round OpenAI-compatible AI, observability, judge/safety rules |
| [0002](0002-stage-2-review-and-drilldown.md) | Accepted | Stage 2 multi-round review & drill-down: `signals.py`, `ai_contract.py` (`stage2-v1`), `orchestrator.py`, round budgets |
| [0003](0003-extensibility-seams.md) | Accepted | Extensibility seams: compact `schema_index.py`, modular `rules/` registry, `observers.py` seam; defer SQLite/MCP/JFR |
| [0004](0004-coverage-gap-closure.md) | Accepted | Coverage gap closure (BL-7..BL-14): adaptive ramp, new rules, `mixed`/`soak` probes, breadth-first planning |
| [0005](0005-resumable-scored-engine.md) | Accepted | Resumable scored engine (PR #4 Decided items): per-run SQLite, Case IDs, immutable folders, preflight, confirm-before-reset, scoring registry, deepening policy, dual reports |
| [0006](0006-d4-engine-defects.md) | Accepted | D4 engine defects: every-step judging & `expected_statuses`, setup breaks, `blocked` verdict, timeout floor, `Endpoint.template`, OpenAPI 3.1 normalization, linear ramp fit, per-step `soak` |
| [0007](0007-d5-planted-bug-benchmark.md) | Accepted | D5 planted-bug benchmark: 12 bug/healthy-twin pairs, 5-run recall harness, strict 0 healthy-twin false-positive gate |
| [0008](0008-d6-ai-fixture-repair.md) | Accepted | D6 AI fixture repair: single-batch `fixture-repair-v1` preflight repair module, strict validation, single retry before queue |
| [0009](0009-d7-component-config-yaml.md) | Accepted | D7 component-nested `percuss.yaml`: move `max_hypotheses` out of `HARD_LIMITS` and centralize tuning defaults |
| [0010](0010-d9-finding-grouping.md) | Accepted | D9 conservative finding grouping: exact-match `(operation_template, failure_family, stress_axes)` in `report.md` only; raw records untouched |
| [0011](0011-d10-unified-probe-language.md) | Accepted | D10 unified probe language: `{j}` element index, `{var[j]}`, `save_collect`, `Probe.setup` / `Reproducer.setup`, and `workload` |
| [0012](0012-bl19-wildcard-search-and-rule-config.md) | Accepted | BL-19 wildcard search sequence rule + YAML `rules.enabled` / `rules.settings` toggles for every built-in rule |
| [0013](0013-coverage-probe-upgrades-and-m1.md) | Accepted | All 9 remaining §3 coverage probe upgrades (`BL-7..BL-13`, `BL-20b`, `BL-22`) + `M1` narrowing kind preservation, all configurable in `percuss.yaml` |
| [0014](0014-runtime-durability-and-recovery.md) | Accepted | Runtime durability & crash recovery (`M3` `percuss report`, `M4` `unclear` retry cap on resume, `M6` code/config hashes & snapshots, `M8` pre-run child budget, `M9` `synchronous=FULL`) |
| [0015](0015-eval3-missed-faults-iteration-1.md) | Accepted | Eval #3 Iteration 1: nested `boundary-values` (`BL-25`), `maxLength`/nested/glob `wildcard-search` (`BL-27`), lineage-preserving `value:*` grouping (`BL-31`), and static undefined-var check (`RB-1`) |
| [0016](0016-eval3-missed-faults-iteration-2.md) | Accepted | Eval #3 Iteration 2: deep/equal-pair boundaries (`BL-25`), chained lifecycle states (`BL-26`), `transfer-deadlock` (`BL-28`), write-only/heavier `repeated-operations` & `sustained-load` (`BL-29`), nested/bounded `reference-array` (`BL-30`), preflight baselines in AI plan (`RB-2`) |
| [0017](0017-setup-attribution-and-grouping-fixes.md) | Accepted | Eval #4 attribution & grouping fixes: setup-step `reproducer` endpoint/axis attribution, `sum(parallel)` & true `mixed-rw`, `wildcard-search` `pattern:*` axis, and standalone `single` peer `value:*` matching |
| [0018](0018-eval3-iteration-3-remaining-faults.md) | Accepted | Eval #5 Iteration 3: `0`/enum/equal-range `boundary-values` (`BL-25`), heavier `sustained-load` & clean soak budget verdict (`BL-29`), and cheap real-ID `ramp` in `reference-array` (`BL-30`) |
| [0019](0019-eval6-iteration-4-remaining-gaps.md) | Accepted | Eval #6 Iteration 4: exact/suffix equal pairs, `exclusiveMinimum`, enum+nested boundaries (`BL-25`); `$text.prefix`, `$seq` macro, non-FK distinct inputs, stronger soak/repeated load & tail-slice soak judging (`BL-29`, `BL-32`) |
| [0020](0020-eval7-iteration-5-subresource-repeat-and-refinement-grouping.md) | Accepted | Eval #7 Iteration 5: sub-resource repeated exact payloads across enum variants (`BL-29`) and outermost confirmed-ancestor lineage & query-superset merging in `grouping.py` (`BL-31`) |
| [0022](0022-bundled-defaults-and-local-config.md) | Accepted | Ship default `percuss.yaml` and `patterns.yaml` inside the package; `./percuss.yaml` overrides them, custom patterns only via `--patterns` |

## Template

Create new records as `NNNN-short-title.md` with four short sections:

```markdown
# NNNN: Short title

**Date:** YYYY-MM-DD  
**Status:** Proposed | Accepted | Superseded by NNNN

## Context
Why this decision came up.

## Decision
What we chose (concise, concrete).

## Consequences
Trade-offs and constraints accepted.

## Revisit when
The concrete signal that justifies changing this decision.
```
