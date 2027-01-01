# Architecture Review: Blind Eval #2 and the BL-7..BL-23 Plan

31 December 2026. Response to [eval-2-review-prompt.md](eval-2-review-prompt.md). This is a review, not live spec: accepted points should move to an ADR or the [backlog](../roadmap/backlog.md).

**Basis.** I read the code and docs, analysed the five recorded ledgers under `runs/`, and reproduced suspected engine defects against throwaway local services. Labels used below:

- **[Verified]**: reproduced locally, or read directly from code or a ledger.
- **[Inferred]**: my interpretation. Failure groupings are mine, not the service owner's.

Target details are deliberately left generic to respect the blind-development rule.

---

## 1. Verdict

The foundation is right: AI proposes, code judges, and nothing counts without a replay. Keep it. The Eval #2 diagnosis, however, is only partly right, and following it literally would cost recall.

1. **Several "coverage gaps" are things Percuss already found and then lost.** Three failure types confirmed in earlier recorded runs are missing from Eval #2, and they line up with the three "new" gaps (BL-19, BL-20, BL-22).
2. **Duplicates were not the main waste.** They used 3 of 20 slots. Refuted probes used 7, and 5 of those died on their first request.
3. **The hypothesis cap was the limit, not time.** The run ended at 350 s of 600 s with 20 hypotheses unrun.
4. **Some probes cannot succeed as built.** The lifecycle rule and the flagship oversized-array pattern are the clearest examples.
5. **One run per version cannot show progress.** Run-to-run variation is as large as the effect being measured.

**Main recommendation:** before adding rule families, make each probe start from a request known to work, run the cheap deterministic probes outside the AI's budget, and record what happened to every hypothesis.

---

## 2. What the recorded runs show

### 2.1 Failures were lost, not undiscovered

| Failure type | Rules only | AI, 1 round | Stage 2, run 1 | Stage 2, run 2 | Eval #2 run | Why Eval #2 missed it |
| --- | --- | --- | --- | --- | --- | --- |
| Wide date range × small step → crash | – | yes | yes | yes | yes | |
| Large nested array → slow | – | – | – | yes | yes | |
| Concurrent create with an array body → slow | – | – | yes | yes | yes | |
| Concurrent create with a large body → hang | – | yes | – | – | yes | |
| Concurrent write → 5xx | yes | yes | yes | yes | **no** | Queued; never ran, never dropped |
| Wildcard search over seeded text → slow/hang | – | – | yes | yes | **no** | No such probe was recorded; no rule covers it |
| Very large reference array → 5xx | – | – | – | yes | **no** | Rule used a non-existent ID, got 404 at size 10 |

**[Verified]** from ledgers; the grouping is **[Inferred]**. The rules-only run found the concurrent-write failure in a run lasting **1.3 seconds**. Eval #2 had 250 seconds left and did not try it.

Mapping: BL-20 ≈ row 5, BL-19 ≈ row 6, BL-22 ≈ row 7. Confirm this with the owner, but do not treat them as missing capabilities until you have.

Stage 2 run 2 has 9 confirmed records, about 6 distinct by my grouping, and is absent from the evaluation history. It also already shows the duplicate problem, before ADR 0004. Eval #2 has 4 distinct failures. This does not prove ADR 0004 caused a regression, but there is no evidence that it improved recall.

### 2.2 Where the Eval #2 budget went

| Use of the 20 slots | Slots |
| --- | --- |
| Distinct confirmed failures | 4 |
| Duplicates | 3 |
| Refuted | 7 (5 after a single request) |
| Not found | 6 |

| Use of the 350 s | Seconds |
| --- | --- |
| Outside hypotheses, almost all waiting for the AI | 219 |
| Confirmed hypotheses, including replay | 119 |
| All 13 other hypotheses together | 12.5, of which about 11 was one reset |

Duplicates cost about 80 s, so they matter for time. But a cheap probe costs roughly a tenth of a second and still uses 1/20 of the budget.

### 2.3 Corrections to the stated diagnosis

| Claim in the prompt | Evidence |
| --- | --- |
| `_PRIORITY_RANK` starved the lower-ranked rules | **Mostly no.** In AI mode, the AI's `order` replaces baseline order (`validate_and_merge_ai_plan`). A second probe for one endpoint ran 8th, which is impossible under breadth-first order across 12 endpoint groups. **A scheduler placed before the AI step will simply be overridden.** |
| Deep pagination never ran | It ran once and was refuted on an offset the service rejects. The seeded variants never ran. |
| Drill-down on confirmed endpoints is the waste | Partly. Of 5 drill-downs, 3 were duplicates and 1 found a new failure. |
| Per-round prompts are not persisted | The Round 1 prompt is, in the run summary. Review prompts, all raw responses and the unrun queue are not. |
| 65 tests passing | On this machine `test_bl7_curve_is_rising_and_adaptive_ramp_auto_extends` fails every time. See §3, item 8. |

---

## 3. Defects to fix first

Each can hide a failure, mislabel one, or lose a run. All are **[Verified]**.

| # | Defect | Consequence | Fix |
| --- | --- | --- | --- |
| 1 | **Lifecycle cannot report what it looks for.** Only the last step is judged, usually a read after delete. | A healthy service returns 404 → `refuted`. A 500 on the update step → `unclear`. | Judge every step; let steps declare expected statuses. |
| 2 | **A 5xx in a setup step is `unclear`.** | An earlier run hit a real HTTP 500 on a valid create and never reported it as a failure. | Treat a setup crash, hang or 5xx as a candidate break and replay up to that step. |
| 3 | **`refuted` conflates different things.** A 404 for an invented ID, an invalid sample and a properly enforced limit look identical. | The origin-incident pattern was refuted at size 10 in all three recorded runs where it ran. It never tested array size. | Add `blocked` (precondition not met); reserve `refuted` for an enforced limit after a working baseline. |
| 4 | **Replay accepts any failure.** It checks `rep_breaks is not None`, not the same kind or step. | A 5xx was "confirmed" by a replay whose *setup* step crashed. | Require the same step and a compatible kind (`slow`/`hang` are compatible). |
| 5 | **A short AI timeout becomes a "hang".** The AI may set `timeout_s: 1`, and the judge reports ">= 10 s". | A 1.5 s response was confirmed as `hang`; its replay said `slow`. | Do not let the AI lower the judged timeout, or judge against the timeout actually used. |
| 6 | **Coverage compares different path forms.** Filled paths (`/x/123/y`) are compared with templates (`/x/{id}/y`). | The AI is told tested endpoints are untested. BL-14 was closed using this metric. | Store the operation's template path on `Endpoint`; use it everywhere. |
| 7 | **Common schema forms break the rules.** `type: ["array","null"]` raises `TypeError`; nullable `anyOf` and `allOf` bodies are silently skipped. | Rules see no fields on many OpenAPI 3.1 schemas. | Normalise schemas once, before rules and the AI index. |
| 8 | **The rising-curve gate needs 5x growth.** Fixed overhead hides linear growth: 10 → 60 items gave 17 → 66 ms (3.8x). | Ramps stop early; a test depends on machine speed. | Fit `overhead + slope × size`, predict the breaking size, jump there. Test with a fake clock. |
| 9 | **A Round 1 AI timeout aborts the run.** The call is unguarded, though review calls are. | The Eval #2 plan call took 76 s against a 90 s timeout. A little slower and there is no run. | Fall back to the baseline queue; cap AI calls by remaining run time. |
| 10 | **Soak pools all routes into one median.** | With 45% of requests taking 1.2 s, the verdict was `not_found`. | Judge each step separately, as `mixed` does. |

---

## 4. Structural changes that would empower the system

### 4.1 Establish a working request first (highest leverage)

Before stressing an endpoint, send its unmodified request and require a 2xx. If it fails:

1. Get real IDs from list endpoints, or create the resource.
2. Use schema examples and defaults.
3. Ask the AI to repair the request from the error message.
4. Otherwise mark the endpoint `blocked` and say so in the report.

Stress probes then become *known-good request + one mutation*, so a later 4xx has a clear meaning. This is the shared root of BL-7, BL-10, BL-20 and BL-22. It is still black-box and adds no target-specific logic.

**Then treat a 4xx as information.** If size 1,000 is refused but the baseline works, bisect to the real limit and test there. Every long-string ramp in the recorded runs was abandoned after one request.

### 4.2 Split the run into a sweep and an investigation

```text
Preflight  known-good request per endpoint
Sweep      all cheap baseline probes, budgeted by time; AI cannot drop them
           (the AI can plan at the same time)
Investigate  AI gets sweep results and spends its own budget on leads
Heavy      soak and long repeats, last, with reserved time
```

- The AI's first decision then uses evidence, not just the schema.
- `rules+ai` runs every cheap probe that `rules` runs. Eval #2 broke that expectation.
- Rule starvation (BL-21) largely disappears, so no elaborate category scheduler is needed.

Keep the 600 s, 2,000-request, 50-parallel and 5 MB limits: they protect the target. **The 20-hypothesis cap is a planning budget, not a safety limit**, and should move out of `HARD_LIMITS` through an ADR.

### 4.3 Extend the probe language where it blocks known gaps

| Missing ability | Evidence | Blocks |
| --- | --- | --- |
| Setup, then different requests in parallel | `mixed` runs with no saved variables; using `{tid}` gives `unclear` | BL-12, BL-20 |
| Distinct elements inside one array | `{i}` in `$list` gives the same value for every element | BL-7, BL-22 |
| Save many IDs, not one | `save` keeps only the last successful response | BL-10, BL-22 |
| Judge any step | Only the last step is judged | BL-10 |

One shape covers them: `setup[] → workload[] (parallel) → judge each step`. Existing kinds can become presets of it. Add `{j}` for the element index and a collecting `save`. This is better than a seventh and eighth probe kind.

### 4.4 Give the AI the context it lacks

The compact index saved tokens but dropped useful facts. **[Verified]** missing: response body shapes (needed to write `save` pointers), examples and defaults (needed for valid IDs), and `pattern`. The review digest also omits each result's claim and rule family, so the reviewer cannot see which categories have been tried. Restore these before tuning prompt wording.

Output tokens are about twice input (49k vs 25k) in Eval #2, so input is not the expensive part.

---

## 5. Answers to the six questions

**1. Sequencing.** Change it. Tracing first is right, but make it a small always-on step. Then fix §3, add preflight and the sweep, and only then deduplicate. BL-21 as designed would be overridden by the AI order.

**2. Budget.** Yes, the fixed cap is the bottleneck. Budget by time and requests, with a reserve for confirmation. Skip abstract cost weights: measured duration is enough.

**3. Deduplication.** Use neither lineage nor endpoint alone. In Stage 2 run 2, a *confirmed slow* parent produced a child that found a *distinct 5xx* on the same endpoint. **Lineage collapsing would hide it, and a ban on re-testing confirmed endpoints could prevent it.**

Use this key: `operation template + failure family + stress axes`

- Failure family: `latency` (slow, hang), `error` (5xx), `crash`.
- Stress axes: what differs from the known-good request, such as `size:field`, `concurrency`, `stored-volume`, `value:field`.
- Merge when the endpoint and family match and one axis set contains the other.

Applied by hand, this gives 4 findings for Eval #2, matching the owner's count, and 6 for Stage 2 run 2, keeping the distinct 5xx. It is still a heuristic: two bugs can share a key. Always list merged records under the primary. Later, confirm causes by removing one axis at a time (for example, parallel → 1) and replaying.

Also stop calling 4/7 "precision". Correctness was 7/7 and uniqueness 4/7. Track both, or removing duplicates will look like better detection.

**4. Rules or AI.** If it can be derived from the schema, make it a rule. If it needs meaning or evidence, use the AI.

| Item | Rules | AI |
| --- | --- | --- |
| BL-8 boundaries | All of it; change one field at a time first | – |
| BL-10 workflows | Create/update/delete and enum values | Business order of actions |
| BL-19 strings | Fixed payload set | Choose which field feeds which search |
| BL-20 contention | Same-resource update/delete | Unusual pairings |
| BL-22 stored volume | Seed, then list/filter/sort | Which aggregate to target |

**5. Judge and signals.** Any 5xx already breaks a limit, so partial 5xx is covered on judged steps; the hole is setup steps. Keep drift as a signal until a benchmark supports a threshold. Add p95 and max: a median hides a burst where 40% of requests stall. Report burst slowness with its single-request latency, because 20 queued 60 ms requests exceed 1 s without any other defect.

**6. Blind spots and over-engineering.** Blind spots: evaluation noise (§7.3), service health after a reset (a hang can affect the next probe), and repeated tuning against one target. Avoid for now: category quotas, configurable round counts, more probe kinds, MCP and SQLite. More rounds add AI waiting time, already 63% of the run.

---

## 6. Backlog item by item

| Item | Position | Change |
| --- | --- | --- |
| BL-23 traces | Agree, first | Always on, not a debug flag. Extend to every hypothesis (§7) |
| BL-18 duplicates | Change | Use the key in answer 3; group in the report, never delete records |
| BL-21 scheduling | Replace | Sweep plus investigation (§4.2) |
| BL-19 strings | Agree, raise priority | Must be a **sequence**: seed long text, then search it. Both recorded successes did that; a single request would likely miss it |
| BL-20 contention | Split | (a) Run the existing rule every time. (b) Same-resource contention needs §4.3 |
| BL-22 / BL-7 volume | Split | Valid references and `{j}` for arrays; separate seeded volume for queries |
| BL-9 pagination | Agree | Bisect the accepted offset; compare the same query before and after seeding |
| BL-8 boundaries | Agree, simplify | Combining all minimums lets one invalid field mask the rest |
| BL-10 workflows | Redesign | Fix step judging before adding sub-route discovery |
| BL-11 repeated use | Defer thresholds | Compare a fixed canary request before and after the load |
| BL-12 asymmetric | After §4.3 | Needs setup before parallel work |
| BL-13 sustained | Keep late | Reserve time; 15 s first, longer only on drift |
| BL-14 breadth | Re-open | Recheck after the coverage fix |

---

## 7. Process and observability: why was a case not found?

Today Percuss explains what it *did*. It cannot explain what it *did not do*. For the misses in §2.1, I had to rebuild the queue from the Round 1 prompt text, because unrun hypotheses are only stored as a count.

### 7.1 Classify every miss by where it was lost

Every failure passes the same stages, and each loss has a different owner and fix:

| Stage | Question | If lost here, fix |
| --- | --- | --- |
| 1. Generated | Did any rule or the AI propose it? | Rules, AI context |
| 2. Scheduled | Did it get a slot? | Budget, ordering |
| 3. Kept | Did the reviewer drop it, and was the reason valid? | Review contract |
| 4. Reached | Did the unmodified request work? | Fixtures, sample data |
| 5. Stressed | Did the probe go far enough? | Sizes, concurrency, seeding |
| 6. Detected | Did the judge see the break? | Judge |
| 7. Confirmed | Did it replay? | Reset, flakiness |
| 8. Reported | Was it shown as its own finding? | Deduplication |

Applied to Eval #2:

| Missed failure | Lost at | Meaning |
| --- | --- | --- |
| Concurrent write → 5xx | 2, Scheduled | The rule works; a new rule would not help |
| Wildcard search → slow | 1, Generated (no such probe recorded) | A new rule is justified |
| Large reference array → 5xx | 4, Reached | The data was wrong, not the sizes |

Three misses, three different fixes. A backlog that only says "coverage gap" cannot show this.

### 7.2 What to record

**a. One final disposition per hypothesis**, including those never run (values below are illustrative):

```json
{"type": "disposition", "id": "pattern-010", "family": "concurrent-write",
 "operation": "POST /things/{id}", "state": "not_scheduled",
 "reason": "hypothesis_cap", "queue_position_by_round": [14, 11, 9],
 "ordered_by": "ai"}
```

Suggested states: `executed`, `blocked`, `not_scheduled`, `dropped_by_ai`, `invalid`, `duplicate`. Their total must equal the number generated; test that.

**b. AI traces, always on:** `ai_traces/round-N-<phase>.json` with prompt, raw response, finish reason, duration, parsed decision, rejected items, and queue before and after. Write each one **as it happens**; the Round 1 prompt is currently saved only at the end, so an aborted run loses it. The API key is a header and never enters the prompt, but traces do contain target data, so keep them in the ignored `runs/` folder.

**c. Probe quality:** baseline status, the exact mutation, highest value *accepted*, p50/p95/max latency, and distance to the limit ("reached 82% of the slow threshold"). A near miss should not look like a healthy endpoint.

**d. Run identity:** git commit, prompt hash, schema and pattern hashes, model, temperature and budgets. Without these, two runs cannot be compared.

**e. Rule silence:** when a rule produces nothing for an operation, record why ("no array field", "unsupported schema form"). This would have exposed item 7 in §3.

**f. Time split:** AI, reset, probe, confirmation, unused.

### 7.3 How to see it

1. **Coverage matrix in `report.md`:** operations × families. Each cell shows `confirmed`, `tested`, `blocked`, `not scheduled` or `not applicable`. This is the most useful single view, and endpoint coverage alone hides it.
2. **`percuss explain <run> --operation "POST /x" --family concurrency`:** prints the path through the eight stages.
3. **`percuss compare <runA> <runB>`:** failures gained and lost, and the stage where each was lost. This would have shown the concurrent-write loss immediately.
4. **AI response replay:** rerun planning from saved responses, with no model call. Scheduler and validation changes can then be tested offline for free.

These can all be built from the ledger, so they do not need a UI or a database.

### 7.4 How to improve the process

1. **Build an in-repo benchmark of planted failures.** Extend `tests/sample_service.py` with about a dozen, one per family, each with a *healthy twin* that must stay quiet. Include realistic obstacles: required existing IDs, hidden length limits, nullable fields. It respects the blind rule and gives a recall number on every change.
2. **Repeat runs.** Use at least 5 per version, as the [staged plan](../roadmap/staged-plan.md) already requires. Report how often each failure is found, the median and the union, not one run.
3. **Change one thing at a time.** ADR 0004 landed next to the compact schema index, so their effects cannot be separated.
4. **Require a stage before a backlog item.** Each gap names the stage from §7.1 and the evidence. No stage, no new rule.
5. **Ask the owner better questions.** For each gap category: was it found in an earlier run? Is it one failure or several? This reveals no target details.
6. **Keep a held-out service.** Feedback from the same target has now shaped rules twice, so it is becoming a training set. Use a fresh service for pass/fail decisions.
7. **Run the promised comparison.** I found no recorded result against Schemathesis or a plain coding agent. That is the project's central bet, and it matters more than closing every BL item.

---

## 8. Recommended order

| Step | Work | Done when |
| --- | --- | --- |
| 1 | Dispositions, AI traces, run identity (§7.2 a, b, d) | Every generated hypothesis has one final state |
| 2 | Defects in §3 | Each has a regression test; the suite passes on a slow machine |
| 3 | Planted-failure benchmark | A baseline recall over 5 runs is recorded |
| 4 | Preflight, `blocked`, limit bisection | No stress probe runs without a working baseline |
| 5 | Sweep plus investigation, AI order limited to its own budget | `rules+ai` never runs fewer cheap probes than `rules` |
| 6 | Finding key and grouped report | Expected groupings hold on the recorded ledgers |
| 7 | Probe language (§4.3), then BL-19, BL-20b, BL-22, BL-10 | Each raises benchmark recall with no healthy twin flagged |
| 8 | Fresh blind evaluation with competitors | Pass marks fixed before the run |

Steps 4 and 5 are design changes and need an ADR first.

**If you do only three things:** record a disposition for every hypothesis, require a working request before stressing it, and always run the cheap deterministic sweep.

---

## 9. What to keep

- Code-only verdicts and replay after reset. All 7 reported Eval #2 findings were real.
- Safety limits in code, and strict validation of AI output.
- The append-only ledger. It made this review possible.
- The rule registry, which makes most fixes above local.
- The habit of writing pass marks before runs. Apply it to the next evaluation.

## 10. Limits of this review

- There is one run per configuration, so all recall comparisons are weak evidence.
- The earlier runs may have used a different target build; I could not check.
- I matched Eval #1 and Eval #2 to ledgers by their finding counts, and gap categories to failures by name.
- I did not run Percuss against the external service or call an AI model.
