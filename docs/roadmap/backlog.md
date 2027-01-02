# Backlog (Deferred Improvements)

Items intentionally kept out of scope or pending approval. Each item has a concrete trigger for when to pull it into scope.

- **Decided items from PR #4 (`D1..D3, D6-core, D8, D12..D23`)** are locked in [ADR 0005](../decisions/0005-resumable-scored-engine.md).
- **Former Proposed & Open items (`D4`-`D11`, the 9 open questions, probe upgrades)** are all resolved: see ADRs [0006](../decisions/0006-d4-engine-defects.md)-[0014](../decisions/0014-runtime-durability-and-recovery.md). `D11` is tracked below as `BL-24`.

*(Note: per-hypothesis reset timing telemetry from early stage reviews was promoted into Stage 1 - see [ADR 0001](../decisions/0001-stage-1-foundation.md).)*

## Completed Milestone: 13 / 13 Fault Recall Verified (Eval #8: 100% Recall, 72% Precision)

Owner review of single-pass run `parcel-iter6-1`: **18 reported, 13 / 13 unique real faults found (100% recall, 72% precision/uniqueness, 0 false positives, 0 misattributions, 5 duplicates).** Next up for discussion: fresh held-out generalization (`BL-24`) and deferred architecture/hygiene items below.

| ID | Missed fault (generic) | Likely lost-at stage / next hypothesis | Status / Next action |
| --- | --- | --- | --- |
| BL-29 | Resource exhaustion under repeated operations (bounded resource drain on existing resource) | Sub-resource repeated sequential exact calls across enum/category values on one parent resource ([ADR 0020](../decisions/0020-eval7-iteration-5-subresource-repeat-and-refinement-grouping.md)) | **Verified on Eval #8 (`parcel-iter6-1` `F10`)** |
| BL-31 | Grouping, setup-step endpoint attribution & refinement duplicate collapsing | Setup attribution + `value:*` match ([ADR 0017](../decisions/0017-setup-attribution-and-grouping-fixes.md)) + outermost confirmed-ancestor lineage & query-superset merging ([ADR 0020](../decisions/0020-eval7-iteration-5-subresource-repeat-and-refinement-grouping.md)) | **Verified on Eval #8 (`parcel-iter6-1` - duplicates reduced 16 → 5, 72% precision, 0 misattributed)** |
| BL-25 | Lower-boundary & cross-field input combinations | Enum + nested lower-boundary combinations ([ADR 0019](../decisions/0019-eval6-iteration-4-remaining-gaps.md)) | **Verified on Eval #7 (`parcel-iter5-1` `F14`)** |
| BL-32 | Sustained cumulative load across distinct inputs | Distinct `$text.prefix` & `$seq` repeated/soak writes ([ADR 0019](../decisions/0019-eval6-iteration-4-remaining-gaps.md)) | **Verified on Eval #7 (`parcel-iter5-1` `F7`/`F8`)** |
| BL-30 | **Error** on an oversized array in a nested resource payload (manifest-style) | Cheap 1-ID `reference-array` `ramp` up to `10,000` ([ADR 0018](../decisions/0018-eval3-iteration-3-remaining-faults.md)) | **Verified on Eval #6 (`parcel-iter4-1` `F10`)** |
| BL-26 | Cancelling a resource that is in an in-flight/in-transit state | Chained `create -> progress(enum) -> terminal` workflows ([ADR 0016](../decisions/0016-eval3-missed-faults-iteration-2.md)) | **Verified on Eval #5 (`parcel-iter3-1` `F4`)** |
| BL-27 | Hang on a text-pattern/search parameter of a list endpoint | `maxLength`-capped seeding + glob/LIKE/regex defaults + dedupe fix ([ADR 0015](../decisions/0015-eval3-missed-faults-iteration-1.md)) | **Verified on Eval #5 (`parcel-iter3-1` `F11`)** |
| BL-28 | Deadlock on a two-resource transfer-style operation (concurrent opposite-direction calls) | `transfer-deadlock` `workload` rule (`A->B \|\| B->A`, [ADR 0016](../decisions/0016-eval3-missed-faults-iteration-2.md)) | **Verified on Eval #5 (`parcel-iter3-1` `F10`)** |

## Deferred Architecture & Platform Improvements

| ID | Improvement | Origin | Status / Pull into scope when... |
| --- | --- | --- | --- |
| BL-1 | Reset between each of the 5 `slow` confirmation sends | Stage 1 review Item 1 | Deferred (superseded for initial check by `D16` confirm-before-reset; revisit for post-reset double-check) |
| BL-2 | Deterministic pre-plan live `GET` smoke discovery | Stage 1 review Item 2 | Promoted into `D6` preflight ([ADR 0005](../decisions/0005-resumable-scored-engine.md)) |
| BL-3 | Gate against 6-run Schemathesis union + statistical tests | Stage 1 review Item 3 | Tracked as `BL-24` below (`D11`) |
| BL-4 | High-concurrency `runner` backend (process/async tuning or Go rewrite) | ADR 0001 | Python hits parallelism/latency-measurement limits during `burst` probes or Stage 4 load tests |
| BL-5 | Non-OpenAI native API adapters (e.g., native Anthropic Messages API) | ADR 0001 | A target model has no usable OpenAI-compatible endpoint |
| BL-6 | Normal-traffic range learning (push dimensions past observed traffic) | [Staged Plan](staged-plan.md#stage-4-grow-in-one-direction) | Stage 1-3 show blind schema bounds miss realistic production ranges |
| BL-15 | Local SQLite **cross-run** store (history & regression tracking across service versions) | [ADR 0003](../decisions/0003-extensibility-seams.md) | Deferred (distinct from `D19` **per-run** `run.sqlite` for state/resume in [ADR 0005](../decisions/0005-resumable-scored-engine.md)) |
| BL-16 | Local MCP server wrapper over Percuss runner + safety gate + ledger | [ADR 0003](../decisions/0003-extensibility-seams.md) | Exposing Percuss as a tool server to external coding agents (Stage 2 fallback path) |
| BL-17 | Tier 1 side-channel telemetry collectors (JVM JFR, cgroup CPU/memory, Prometheus) via `Observer` seam | [ADR 0003](../decisions/0003-extensibility-seams.md) | Edge HTTP gaps (BL-8..BL-14) are covered and we want to detect internal resource burning |
| BL-23 | Full per-round AI traces & decision audit | Post-Eval #2 diagnostics | **Expanded & Decided** as `D2`, `D3`, and `D22` (always-on, not debug-only) in [ADR 0005](../decisions/0005-resumable-scored-engine.md) |

## Coverage Gaps (Blind Evaluation)

> **Status updated after Blind Evaluation #2 review and architecture discussion.**
> - `BL-14` is **re-opened**: Eval #2 closed it using a coverage metric that compared filled paths (`/x/123/y`) against templates (`/x/{id}/y`) - Defect #6 in `D4`.
> - `BL-7..BL-13`, `BL-19`, `BL-20`, `BL-22` now include their **8-stage lost-at classification** from the Eval #2 review (§7.1).
> - The probe upgrades for these gaps are implemented in [ADR 0012](../decisions/0012-bl19-wildcard-search-and-rule-config.md) and [ADR 0013](../decisions/0013-coverage-probe-upgrades-and-m1.md).

### Blind Evaluation History

Recorded generically with no target-service details:

| Evaluation | Findings Reported | Verified True Positives | Precision (Correctness) | Uniqueness | False Positives | Duplicates |
| --- | --- | --- | --- | --- | --- | --- |
| Eval #1 (Stage 2 baseline) | 4 | 4 / 4 | 100% | 4 / 4 (100%) | 0 | 0 |
| Eval #2 (post-[ADR 0004](../decisions/0004-coverage-gap-closure.md)) | 7 | 7 / 7 real (4 unique) | 100% | 4 / 7 (57%) | 0 | 3 |
| Eval #3 (post-[ADR 0014](../decisions/0014-runtime-durability-and-recovery.md), run `parcel-final-1`) | 11 | 11 / 11 real (7 unique of 13 known faults; 6 if `F6` not counted) | 100% on unique | 7 / 11 (64%) | 0 | 4 |
| Eval #4 (post-[ADR 0016](../decisions/0016-eval3-missed-faults-iteration-2.md), run `parcel-iter2-1`) | 23 | 9 unique real of 13 known faults (plus 4 valid setup-step hangs attributed to target step; 23/23 real) | 100% on unique | 9 / 23 (39%) | 0 | 10 + 4 misattributed ([ADR 0017](../decisions/0017-setup-attribution-and-grouping-fixes.md)) |
| Eval #5 (post-[ADR 0017](../decisions/0017-setup-attribution-and-grouping-fixes.md), run `parcel-iter3-1`) | 11 | 9 unique real of 13 known faults (11/11 real) | 100% | 9 / 11 (82%) | 0 | 2 conservative cross-axis, 0 misattributed |
| Eval #6 (post-[ADR 0018](../decisions/0018-eval3-iteration-3-remaining-faults.md), run `parcel-iter4-1`) | 12 | 10 / 12 verified true positives (10 unique of 13 known) | 83% (100% on unique) | 10 / 12 (83%) | 0 | 2 |
| Eval #7 (post-[ADR 0019](../decisions/0019-eval6-iteration-4-remaining-gaps.md), run `parcel-iter5-1` resumed) | 28 | 12 / 28 verified true positives (12 unique of 13 known) | 43% (100% on unique) | 12 / 28 (43%) | 0 | 16 |
| Eval #8 (post-[ADR 0020](../decisions/0020-eval7-iteration-5-subresource-repeat-and-refinement-grouping.md), run `parcel-iter6-1`) | 18 | 13 / 18 verified true positives (13 / 13 unique, 100% recall) | 72% (100% on unique) | 13 / 18 (72%) | 0 | 5 |

*(Note: per Eval #2 review §5, Eval #2's 4/7 measures uniqueness rather than correctness - all 7 reported findings were real.)*

| ID | Gap Area | Lost-at Stage | Status | What to add |
| --- | --- | --- | --- | --- |
| BL-7 | Large collection / array scaling | Stage 4 / 5 | Implemented ([ADR 0013](../decisions/0013-coverage-probe-upgrades-and-m1.md)) | Distinct `{j}` array items + linear curve fit + `reference-array` (`BL-22`) |
| BL-8 | Lower-boundary & cross-field input combinations | Stage 2 | Implemented ([ADR 0013](../decisions/0013-coverage-probe-upgrades-and-m1.md)) | Single-field boundary changes first + `rules.settings.boundary-values` |
| BL-9 | Pagination & query latency scaling | Stage 2 / 5 | Implemented ([ADR 0013](../decisions/0013-coverage-probe-upgrades-and-m1.md)) | 4xx ramp bisection (`highest_accepted_size`) + `rules.settings.deep-pagination` |
| BL-10 | Multi-step stateful & lifecycle workflows | Stage 6 | Implemented ([ADR 0013](../decisions/0013-coverage-probe-upgrades-and-m1.md)) | Per-step judging + multi-action sub-route sequences (`rules.settings.lifecycle`) |
| BL-11 | Resource exhaustion under repeated operations | Stage 2 / 6 | Implemented ([ADR 0013](../decisions/0013-coverage-probe-upgrades-and-m1.md)) | Repeat-then-canary `sequence` (`rules.settings.repeated-operations`) |
| BL-12 | Asymmetric / non-uniform concurrency | Stage 4 / 5 | Implemented ([ADR 0013](../decisions/0013-coverage-probe-upgrades-and-m1.md)) | `setup-mixed-concurrency` `workload` rule |
| BL-13 | Sustained cumulative load across distinct inputs | Stage 2 / 6 | Implemented ([ADR 0013](../decisions/0013-coverage-probe-upgrades-and-m1.md)) | `rules.settings.sustained-load` + `planning.heavy_time_reserve_fraction` |
| BL-14 | Consistent depth across larger API surfaces | Stage 6 (metric bug) | Re-check pending ([ADR 0006](../decisions/0006-d4-engine-defects.md) fixed `Endpoint.template` matching) | Verify on next blind eval after `Endpoint.template` coverage fix |

### New Items (Blind Evaluation #2)

| ID | Improvement | Lost-at Stage | Status / Reconciliation |
| --- | --- | --- | --- |
| BL-18 | Confirmed finding deduplication & lineage collapsing | Stage 8 (Reported) | Implemented via `D17` (Case ID stops exact repeats), `D21` (narrow-down policy), and `D9` (strict exact-match grouping in `report.md`, [ADR 0010](../decisions/0010-d9-finding-grouping.md)) |
| BL-19 | Adversarial string & pattern input handling | Stage 1 (Generated) | Implemented via `wildcard-search` 2-step sequence rule + YAML `rules.enabled` / `rules.settings` ([ADR 0012](../decisions/0012-bl19-wildcard-search-and-rule-config.md)) |
| BL-20 | Write contention under concurrent requests | Stage 2 *(a)* / Stage 5 *(b)* | Implemented: **(a)** `concurrent-write` protected by `D14`; **(b)** `same-resource-contention` `workload` rule ([ADR 0013](../decisions/0013-coverage-probe-upgrades-and-m1.md)) |
| BL-21 | Budget-aware category scheduling | Stage 2 (Scheduled) | Implemented via `D14` protected cheap sweep + `D8`/`D12`/`D13` extendable scoring ([ADR 0005](../decisions/0005-resumable-scored-engine.md)) + `D7` component-nested `percuss.yaml` ([ADR 0009](../decisions/0009-d7-component-config-yaml.md)) |
| BL-22 | Storage-backed collection & query limit scaling | Stage 4 / 5 | Implemented via `reference-array` rule using `save_collect` ([ADR 0013](../decisions/0013-coverage-probe-upgrades-and-m1.md)) |
| BL-24 | Fresh blind comparison: Percuss vs. Schemathesis vs. plain coding agent (`D11`) | Evaluation | Deferred until a fresh held-out service is ready (5+ runs each, pass marks fixed before starting) |

## PR #4 Review Follow-Up (Cleanup / Hygiene)

Optional minor cleanup items moved from the former open-decisions list (origin: PR #4 review). None block running against real services.

| ID | Summary | Origin | Status / Pull into scope when... |
| --- | --- | --- | --- |
| `M2` | Persist monotonic run counter file + unique run UUID so deleting folders cannot reuse numbers | PR #4 review | Deferred - pull in if deleted run folders cause run-number reuse issues |
| `M5` | Remove or formally adopt AI `chance_hint` (currently accepted if AI sends it despite `D15`) | PR #4 review | Deferred - pull in when evaluating AI-guided scoring vs. plain-code scoring |
| `M7` | Persist scores for all waiting ideas (or on change), not only the picked idea | PR #4 review | Deferred - pull in when auditing why unpicked ideas stayed queued |
| `L1` | Further decompose `Orchestrator.run` into smaller helper steps | PR #4 review | Deferred - pull in during next orchestrator refactor |
| `L2` | Remove or archive unused legacy helpers (`compute_round_batches`, `build_review_prompt`, `validate_review_response`, `plan_hypotheses`, `write_report`) | PR #4 review | Deferred - pull in during code cleanup pass |
| `L5` | Export `run_meta` & `dropped_ai_items` in `percuss export`; hide `? ?` endpoint rows for invalid AI items in `report.md` | PR #4 review | Deferred - pull in if `percuss export` consumers or `report.md` review hit noise |
| `L6` | Skip duplicate initial reset right after a successful `post_confirm` reset | PR #4 review | Deferred - pull in if `--reset` overhead becomes measurable |

## Open Issues From Runs

Observed in Percuss itself during an evaluation run; not yet planned.

| ID | Issue | Suggested direction |
| --- | --- | --- |
| RB-2 | An AI sequence whose setup step returns `404` ends `unclear`, not `blocked` | Treat a failed AI setup as `blocked` |
| RB-3 | A narrowing child can end `unclear` because it ran out of request budget | Use a smaller step or larger budget, or retry it on `--resume` |
| RB-4 | The depth cap can stop narrowing before the smallest trigger is found | Make `max_depth` configurable per family and report such branches as not narrowed |
| RB-5 | Near-duplicate AI children use up the test budget | Show already-run siblings to the policy prompt |
| RB-6 | A run can stop at its test budget with ideas still waiting | Show the waiting count and a resume hint in `report.md` |
| RB-7 | The reported model name can differ from the requested one | Record both names |
