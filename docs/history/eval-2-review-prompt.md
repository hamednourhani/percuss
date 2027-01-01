# Review Request: Percuss Architecture, Blind Eval #2 Findings, and Next-Step Plan (BL-7..BL-23)

I'm building **Percuss**, a CLI tool that tests a live local HTTP service (`localhost`/`127.0.0.1` only) to find **valid inputs and conditions** that break it (crashes, hangs, 5xx errors, or severe latency slowdowns).

Before we start implementing fixes for the issues surfaced in our second blind evaluation, I want a critical architecture and design review: challenge our root-cause diagnosis, our prioritization, and the proposed direction under each backlog item below.

---

## 1. System Design & What We Have Implemented So Far

### Core Separation & Guardrails
- **AI planner/reviewer** operates behind a strict versioned JSON contract (`stage2-v1`). It proposes hypotheses, orders the queue, drops dead branches, and spawns child drill-down hypotheses from structured signals. It **never** sends HTTP requests and **never** decides verdicts. All AI output and target response snippets (`<= 200` chars, control chars stripped) are treated as untrusted data.
- **Plain code** generates baseline hypotheses, enforces hard safety caps, executes HTTP probes, resets the target service between hypotheses (`--reset`), judges verdicts deterministically, replays breaks to confirm them, extracts signals, streams live `events.jsonl` + `stderr`, writes append-only `ledger.jsonl`, and renders `report.md` with standalone replayable `reproducers/<id>.json` files.
- **Blind development discipline:** Percuss is developed and tested solely against mocks, `tests/fake_ai.py`, and an in-repo `tests/sample_service.py` (65 offline `pytest` tests passing). External target services are only ever tested black-box; no target-specific logic is allowed in code, prompts, or rules.

### Hard Safety Caps & Judge (`safety.py`, `judge.py`)
- Host allowlist: `localhost` / `127.0.0.1`, `follow_redirects=False`.
- Caps: `5 MB` max payload per request, `2,000` max requests per hypothesis, `50` max parallel sends, `5` max sequence steps, `20` max hypotheses per run, `600 s` wall-clock deadline, `3` max review rounds, `60 s` max `soak` duration.
- **Failure precedence on final step:** `crash` (connection failure) > `hang` (timeout, default `10s`) > `error` (HTTP `5xx`) > `slow` (median of 5 sends > `1.0s`).
- **Verdict rules:** Only `confirmed` if a limit breaks **and** breaks again after `--reset` + replay; otherwise `unclear` (flaky/setup error/reset error/timeout), `refuted` (all final sends `4xx`), or `not_found` (with `tested_bounds`).

### Milestones Completed
1. **Stage 1 Foundation (ADR 0001):**
   - Modular Python 3.12 architecture (`models.py`, `safety.py`, `limits.py`, `template.py`, `judge.py`, `events.py`, `ledger.py`, `runner.py`, `patterns.py`, `planner.py`, `ai_planner.py`, `reporter.py`, `cli.py`).
   - Template DSL (`$list`, `$text`, `{var}`, `{i}`, `{n}`, JSON Pointer `save` extraction across multi-step sequences).
   - OpenAI-compatible AI client (`--api-base-url`, `--api-key-env`, `--model`).
2. **Stage 2 Multi-Round Review & Drill-Down (ADR 0002):**
   - `orchestrator.py`: 1–3 rounds inside the shared `<= 20` hypothesis / `<= 600s` budget (default batch split `[8, 6, 6]`).
   - `signals.py`: compact review digest with latency curves, growth ratios, parent working `probe` + `tested_bounds`, setup failures, sanitized `<= 200`-char response snippets, coverage, and unrun queue.
   - `ai_contract.py`: `stage2-v1` plan/review prompts and strict validation (`stop`, `drop`, `hypotheses` with `parent_id` + `rationale`, `order`, duplicate filtering).
   - `reporter.py`: renders confirmed reproducer blocks, dropped branches, and drill-down lineage.
3. **Extensibility Seams (ADR 0003):**
   - `schema_index.py`: compact normalized endpoint index (strips descriptions) + baseline coverage summary + patterns catalog summary so prompts stay small.
   - Modular `rules/` package (`openapi.py`, `registry.py`, `builtins.py`, plus rule modules) with `RuleRegistry`.
   - `observers.py`: optional `Observer` hook (`before_hypothesis` / `after_hypothesis`) + UTC time windows on results for future side-channel telemetry (JVM JFR, cgroups, Prometheus — deferred as `BL-17`). Also deferred local SQLite cross-run store (`BL-15`) and MCP wrapper (`BL-16`).
4. **Coverage Gap Closure Pass 1 (ADR 0004 — targeting `BL-7..BL-14`):**
   - 6 probe kinds total: `single`, `ramp`, `burst`, `sequence`, `mixed` (heterogeneous concurrent steps with proportional parallel scaling), and `soak` (time-boxed rotating steps up to 60s, recorded in 6 time slices).
   - **Adaptive ramp escalation:** if a ramp's latency curve rises (`last median >= 5x first` and `>= 20ms`), runner appends up to 3 extra sizes (`x4` each) until break, 5 MB cap, or budget end.
   - **Quartile drift curve** on sequential repeat probes (exposed as signal, not verdict).
   - **12 built-in rules:** `unbounded-array`, `unbounded-string`, `unbounded-limit-number`, `unpaged-list`, `concurrent-write`, `date-range-cross-field`, `lifecycle`, `deep-pagination`, `mixed-concurrency`, `repeated-operations`, `sustained-load`, `boundary-values`.
   - **Breadth-first endpoint interleaving** (`interleave_by_endpoint`) so every endpoint gets 1 hypothesis before any gets a 2nd; uncovered endpoints are highlighted in the Round 1 AI prompt; `endpoint_coverage` recorded in ledger/report.

---

## 2. Blind Evaluation Results & Diagnosis

We ran two blind black-box evaluations against an external HTTP service (tested with `rules+ai`, 3 rounds, 20-hypothesis cap):

| Evaluation | Findings Reported | Verified True Positives | Precision | False Positives | Duplicates |
| --- | --- | --- | --- | --- | --- |
| **Eval #1** (Stage 2 baseline) | 4 | 4 / 4 | 100% | 0 | 0 |
| **Eval #2** (post-ADR 0004) | 7 | 4 / 7 | 57% | 0 | 3 |

### Reported Blind Evaluation #2 Feedback (from target service owner)
- **0 false positives**, but **3 of 7 confirmed findings were duplicates** (4 unique verified true positives).
- **Closed gap:** `BL-14` (Consistent depth across larger API surfaces) is no longer reported as a gap.
- **Remaining / newly reported general coverage gaps:**
  - Pagination & query latency scaling
  - Write contention under concurrent requests
  - Resource exhaustion under repeated operations
  - Lower-boundary & cross-field input combinations
  - Multi-step stateful & lifecycle workflows
  - Adversarial string / pattern input handling
  - Asymmetric / non-uniform concurrency
  - Sustained cumulative load across distinct inputs
  - Large collection / array scaling (specifically storage query limits)

### Our Current Root-Cause Diagnosis
1. **Why we got 3 duplicates (57% precision):** Round 2 and Round 3 review kept spawning escalated drill-down hypotheses on endpoints that had *already* produced a `confirmed` finding (e.g., pushing an already-confirmed `slow` endpoint further), and `reporter.py` emitted every confirmed child hypothesis as a separate top-level finding. This both inflated duplicate counts and burned Round 2–3 hypothesis slots that should have explored other categories/endpoints.
2. **Why `BL-8..BL-13` remained gaps despite adding rules in ADR 0004:** With 12 rules + `patterns.yaml` + Round 1 AI proposals, the candidate queue grows to ~40+ hypotheses, while the run cap is `20` hypotheses total (split `[8, 6, 6]`). Global `_PRIORITY_RANK` + Round 2–3 drill-downs caused lower-ranked rule categories (`repeated-operations`, `sustained-load`, `boundary-values`, `mixed-concurrency`, `deep-pagination`, `lifecycle`) to be starved and never execute.
3. **Why some gaps aren't covered even if scheduled:** We currently lack probes/rules for adversarial string/regex/wildcard patterns (`BL-19`), richer same-resource / cross-request write contention (`BL-20`), and populating large enough stored datasets to hit storage-backed query/collection limits (`BL-22`).
4. **Why we aren't 100% sure how much is budget vs. prompt vs. code bugs:** Today, `ledger.jsonl` and `events.jsonl` record aggregate token counts, `AIRoundRecord` summaries, and dropped invalid items, but do **not** persist the exact per-round AI inputs (full prompt, digest, schema index), raw AI responses, or full decision rationale across rounds (`BL-23`).

---

## 3. Backlog Items & Our Proposed Direction for Each

Please review our planned direction for each active item below and tell us where you agree, disagree, or see a cleaner/higher-leverage design:

### Diagnostics & Control Plane (Proposed First)
- **`BL-23` — Full per-round AI traces & decision audit (debug mode)**
  - *Direction:* Audit what is currently logged per round, then add a `--debug-ai` / trace mode (writing e.g. `ai_traces/round-<N>-<phase>.json` or structured trace lines, strictly redacting API keys) that records the full system/user prompt, compact `schema_index`, `review_digest`, raw AI response, parsed decision, validation drops with exact reasons, and queue before/after each round. Also allow experimenting with higher `--max-rounds` / `--max-hypotheses` ceilings (or configurable test caps) to separate "too few rounds/hypotheses" from "prompt/architecture weakness" or "flow bugs".

- **`BL-18` — Confirmed finding deduplication & lineage collapsing**
  - *Direction:* Two-part fix:
    1. **Orchestrator / Review Contract:** Pass already-confirmed `(endpoint, failure_kind, root_hypothesis_id)` clearly in the review digest and instruct (and/or enforce in validation) that Round 2+ review must **not** re-escalate an already-confirmed endpoint unless targeting a demonstrably distinct failure mode / field / probe class.
    2. **Reporter / Ledger Presentation:** Group or collapse confirmed findings that share a `parent_id` lineage (or same endpoint + same root cause/probe family) into a single primary finding in `report.md` (keeping the strongest reproducer as primary and listing related/escalated children under it rather than reporting them as separate findings).

- **`BL-21` — Budget-aware category scheduling (prevent rule starvation)**
  - *Direction:* Replace pure global `_PRIORITY_RANK` truncation with a two-level scheduler: **category-fair + endpoint-breadth** selection so each rule family (`arrays`, `pagination`, `boundaries`, `lifecycle`, `concurrency`, `mixed-concurrency`, `repeated-ops`, `soak`, `adversarial-strings`) is guaranteed representation within the budget instead of letting 1–2 high-rank families plus duplicate drill-downs consume all 20 slots. Also consider whether `max_hypotheses=20` is fundamentally too tight once 12+ categories exist across a multi-endpoint API (e.g., increasing default budget or splitting fast cheap probes vs. heavy probes).

### New / Re-opened Coverage Gaps (Proposed Next)
- **`BL-19` — Adversarial string & pattern input handling (New)**
  - *Direction:* Add a dedicated deterministic rule (`adversarial-strings`, targeting string query params & body fields like search/filter/pattern/regex/name) + `patterns.yaml` entries sending legal-but-pathological strings (nested quantifiers / backtracking-prone regex/wildcard patterns, repeated wildcards `%`/`*`, deeply escaped/delimiter-heavy strings, Unicode/combining-char/special-char sequences, long tokens within `maxLength`), plus mention this class in the AI planner prompt.

- **`BL-20` — Write contention under concurrent requests (New)**
  - *Direction:* Current `concurrent-write` sends 20 identical requests to a single `POST`/`PUT` route. Expand to cover: (a) create-then-concurrent-mutate on the **same created resource ID** (e.g., `POST` saving `{id}` followed by concurrent `PUT`/`PATCH`/`POST` action/transition or `DELETE` on `/{id}`), and (b) concurrent writes with distinct `{i}` payloads hitting shared collection/storage state.

- **`BL-22` & `BL-7` — Storage-backed collection & query limit scaling (New / Re-opened)**
  - *Direction:* `BL-7` adaptive ramp handles large *single-request* arrays well, but misses limits triggered when *stored* data grows and is then queried/aggregated/exported. Add a multi-step populate-then-query pattern/rule (bulk-insert or batched `POST` seeding using `$list` or repeated writes, followed by `GET` list/search/aggregate/export endpoints) and let Stage 2 drill-down scale the seed volume when latency grows.

- **`BL-9` — Pagination & query latency scaling (Re-opened)**
  - *Direction:* Current `deep-pagination` only runs if not starved, and may seed too few rows to make `offset`/`sort`/`filter` slow. Pair larger deterministic seeding (within request/payload caps) with deep `offset`, max `limit`, `sort`/`order`, and filter query combinations; emit growth signals across offsets so Round 2 can scale seed size or offset depth.

- **`BL-8` — Lower-boundary & cross-field input combinations (Re-opened)**
  - *Direction:* Ensure `boundary-values` and `date-range-cross-field` actually get scheduled (`BL-21`), and expand cross-field combinations beyond date+step (e.g., min/zero/negative numeric values, empty collections/strings, inverted ranges `start > end` or `min > max` if schema-legal, conflicting/combined query filters + sort + limit).

- **`BL-10` — Multi-step stateful & lifecycle workflows (Re-opened)**
  - *Direction:* Current `lifecycle` rule is static (`POST -> PUT/PATCH -> DELETE -> GET`) and fails cleanly as `unclear` when path/body transitions need domain values (e.g., status enums or action sub-routes like `/cancel`, `/confirm`, `/approve`). Improve both: (a) deterministic discovery of action sub-routes and enum state transitions from OpenAPI, and (b) explicitly steer Round 1/2 AI to author multi-step stateful chains passing multiple `save` variables (and verify setup steps don't silently waste budget).

- **`BL-11` — Resource exhaustion under repeated operations (Re-opened)**
  - *Direction:* Ensure `repeated-operations` runs (`BL-21`), test whether 20–50 repeats without reset is enough to surface leaks/pool exhaustion or if we need higher repeat counts (within the 2,000-request cap) and stronger signals (e.g., monotonic latency slope, error-rate increase in later quartiles, connection errors after N calls). Also decide whether sustained latency drift should remain a Round 2 drill-down signal or get an explicit judged threshold.

- **`BL-12` — Asymmetric / non-uniform concurrency (Re-opened)**
  - *Direction:* Ensure `mixed-concurrency` runs (`BL-21`) and expand beyond generic `GET + POST`: support heterogeneous concurrent mixes like `heavy query + writes`, `concurrent updates + deletes on same resource`, or `distinct payloads across different endpoints`, and make sure `signals.py` reports per-step breakdown clearly so Round 2 can escalate the contending pair.

- **`BL-13` — Sustained cumulative load across distinct inputs (Re-opened)**
  - *Direction:* Ensure `sustained-load` (`soak` probe) runs (`BL-21`), make sure `{i}` varies inputs meaningfully (avoiding cache hits / identical idempotency keys that mask cumulative state growth), and consider whether `soak` should run late in the plan (or with shorter exploratory probes like 15–20s first, then 60s on drill-down) so it doesn't eat the 600s wall-clock budget too early.

---

## 4. What I'd Like Feedback On

1. **Architecture & Sequencing:** Is starting with `BL-23` (AI decision traces) -> `BL-18` (dedupe/stop re-escalating confirmed endpoints) -> `BL-21` (budget-aware scheduling) the right order, or is there a deeper structural flaw in the 3-round / 20-hypothesis orchestrator design that we should fix first?
2. **Budget Model:** With 12+ rule families across multi-endpoint APIs, is a fixed `max_hypotheses = 20` cap (where a 5ms boundary check costs the same "1 slot" as a 60s soak test) a fundamental bottleneck? Should we move to a tiered/cost-weighted budget (e.g., cheap fast checks vs. heavy probes, or separate deterministic sweep + AI deep-dive budgets)?
3. **Deduplication Semantics (`BL-18`):** What is the cleanest rule for distinguishing a **duplicate** (same underlying bug escalated further) from a **genuinely distinct bug** on the same endpoint (e.g., `POST /x` has both a slow array-scaling bug and a 500 concurrent-write bug)?
4. **Rules vs. AI Division of Labor:** For `BL-8`, `BL-10`, `BL-19`, `BL-20`, and `BL-22`, where should we invest in deterministic OpenAPI rules vs. improving the AI planner/reviewer contract and signals?
5. **Judge & Signal Gaps:** Should monotonic latency drift (`BL-11`/`BL-13`) or partial 5xx/contention errors stay signals for drill-down, or are any of our current judge rules (like `slow` = median of 5 > 1s, or `refuted` = all 4xx) hiding real failures or causing missed confirmations?
6. **Blind Spots / Over-Engineering Risks:** What are we missing, and where does the plan above risk adding complexity without actually improving recall or precision in blind evaluations?
