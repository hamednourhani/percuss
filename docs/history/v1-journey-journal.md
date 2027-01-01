# Percuss v1 Engineering Journal — From Zero to 13 / 13 Blind Fault Recall

**Period covered:** 2026-12-30 to 2027-01-01 (Week 1 Milestone)  
**Outcome:** `13 / 13` (`100%`) unique fault recall, `0` false positives, `0` misattributions, `72%` precision (`5` cross-axis duplicates across `18` grouped findings) on a live, blind held-out HTTP service tested solely from `openapi.json`, `LIMITS.md`, and `--reset`.

> [!NOTE]
> This journal is a retrospective narrative of Percuss's first version (`v1`) written for engineering review and daily technical posts. Live contract details remain in their owning documents: [Architecture Overview](../architecture/overview.md), [ADR Index (0001–0020)](../decisions/README.md), and [Backlog](../roadmap/backlog.md).

---

## 1. Executive Summary

Percuss tests a live local HTTP service for **valid inputs and operating conditions that break it** — crashes, timeouts/hangs, `5xx` errors, and latency threshold violations — without reading the target service's source code.

At the end of Week 1, knowing **only**:
- an OpenAPI contract (`openapi.json`),
- a markdown SLA/limits spec (`LIMITS.md`), and
- a clean-state reset hook (`--reset`),

Percuss reached **`13 / 13` planted-fault recall (`100%`)** in a single unresumed run (`1,205.99 s`, `13,106` HTTP requests, `12 / 12` endpoint coverage, `6` bounded AI calls, `queue_empty` stop) with **zero false positives**.

| Snapshot Metric | Final v1 (`83c7cad`) |
| --- | --- |
| Blind held-out recall | `13 / 13` unique faults (`100%`) |
| False positives / misattributions | `0` / `0` |
| Precision / duplicates | `72%` (`13 / 18` reported, `5` cross-axis duplicates) |
| Architecture Decision Records | `20` accepted (`0001`–`0020`) |
| YAML-configurable built-in rules | `17` rules + `patterns.yaml` catalog |
| Probe execution primitives | `7` (`single`, `ramp`, `burst`, `sequence`, `mixed`, `soak`, `workload`) |
| Automated unit/integration tests | `160` passing + `12`-pair planted-bug benchmark (`D5`) |

---

## 2. How We Started & Built Percuss (Phase by Phase)

```mermaid
flowchart LR
    P0["Phase 0: Docs & Guardrails<br/>Blind rules + staged plan<br/>(2026-12-30)"] --> P1["Phase 1: Stage 1 Core<br/>Runner + judge + single-round AI<br/>(ADR 0001)"]
    P1 --> P2["Phase 2: Stage 2 & Seams<br/>Multi-round review + adaptive ramp/soak<br/>(ADRs 0002-0004)"]
    P2 --> P3["Phase 3: Resumable Scored Engine<br/>SQLite + Case IDs + D4-D10 + YAML<br/>(ADRs 0005-0014, PR #4)"]
    P3 --> P4["Phase 4: 5 Blind Iterations<br/>7/13 -> 9/13 -> 10/13 -> 12/13 -> 13/13<br/>(ADRs 0015-0020)"]
```

### Phase 0 — Design-First Foundation & Strict Blindness (`2026-12-30`)
- Started with written design notes, independent architectural reviews, and an explicit rule to keep the agent **blind to external target implementations** during development ([staged-plan.md](../roadmap/staged-plan.md)).
- Developed solely against in-process local test harnesses (`tests/sample_service.py`, `tests/fake_ai.py`), avoiding Docker or external service coupling in tests.
- Locked a **docs-first workflow** enforced by automated CI checks (`make check-docs`): every behavioral or architectural decision lives in one owning file and gets documented cleanly.

### Phase 1 — Stage 1 Foundation (`ADR 0001`, `2026-12-30`)
- Implemented pure isolated core modules exchanging dataclasses via `models.py`: safety allowlists & caps (`safety.py`), deterministic failure precedence (`crash > hang > error > slow` in `judge.py`), template macro expansion (`template.py`), HTTP runner (`runner.py`), baseline rules (`rules/`), and a single-round OpenAI-compatible AI planner.
- Enforced **live observability from day one**: flushed `events.jsonl` and `stderr` progress immediately alongside standalone JSON reproducers (`reproducers/<id>.json`).

### Phase 2 — Stage 2 Drill-Down & Extensibility Seams (`ADRs 0002–0004`, `2026-12-31`)
- Added `signals.py` (linear latency curve fits and quartiles) and Stage 2 multi-round review (`stage2-v1`) so AI reviewers could propose targeted drill-down hypotheses around observed slowdowns or crashes ([Stage 2 Blueprint](../architecture/stage-2.md)).
- Introduced extensibility seams before scaling rules: compact `schema_index.py` summaries, `RuleRegistry`, and `Observer` telemetry hooks ([ADR 0003](../decisions/0003-extensibility-seams.md)).
- Closed first-pass coverage gaps (`BL-7..BL-14`) with adaptive `ramp` sizing, `mixed` read/write concurrency, and timed `soak` probes ([ADR 0004](../decisions/0004-coverage-gap-closure.md)).

### Phase 3 — Resumable Scored Engine, Durability & Fixes (`ADRs 0005–0014`, `2026-12-31`)
An intensive blind evaluation review ([eval-2-review.md](eval-2-review.md), [eval-2-discussion.md](eval-2-discussion.md)) and code audit ([pr-4-review.md](pr-4-review.md)) triggered a major architectural upgrade:
- **Resumable single-pick engine ([ADR 0005](../decisions/0005-resumable-scored-engine.md)):** Replaced fixed rounds with per-run `run.sqlite` (`PRAGMA synchronous=FULL`), immutable run folders (`run.lock`), SHA-256 code/config resume checks, deduplicating `Case IDs` (`D17`), `D6` preflight with single-batch AI fixture repair ([ADR 0008](../decisions/0008-d6-ai-fixture-repair.md)), **`D14` protected cheap checks** (breadth sweep AI cannot starve), **`D16` confirm-before-reset** (re-test suspected state/leak bugs *before* wiping server state), extendable `scoring/` (`ScoreRegistry`), and pluggable `policy/` deepening.
- **Engine defect & DSL upgrades ([ADRs 0006–0014](../decisions/README.md)):** Fixed 8 core runner/schema defects (`D4`), built a **12-pair planted-bug vs. healthy-twin benchmark** (`D5`, strictly gating `0` healthy-twin false positives), moved defaults into component-nested `percuss.yaml` (`D7`), added conservative exact-match grouping in `report.md` (`D9`), unified multi-step probes under `setup` / `save_collect` / `{j}` / `workload` (`D10`), and made all 17 rules individually toggleable/tunable in YAML (`ADR 0012`–`0013`).

### Phase 4 — Five Focused Blind Iterations (`7 / 13` → `13 / 13`, `2026-12-31` to `2027-01-01`)
Starting from `7 / 13` on our first blind run against the held-out `13`-fault service, we resisted adding target-specific shortcuts and solved every missed bug as a **general schema/probe capability**:

| Eval | Context / ADR | Reported | Unique Real (of 13) | Recall | Precision / Uniqueness | Duplicates | False Positives | Key Breakthrough |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **Eval #1** | Stage 2 baseline | `4` | `4 / 4` (v0 target) | — | `100%` | `0` | `0` | Baseline validation on early service |
| **Eval #2** | Post-[ADR 0004](../decisions/0004-coverage-gap-closure.md) | `7` | `4` unique | — | `57%` | `3` | `0` | Identified 8-stage lost-at gaps & duplicate collapsing need |
| **Eval #3** | Post-[ADR 0014](../decisions/0014-runtime-durability-and-recovery.md) | `11` | `7 / 13` | `54%` | `64%` | `4` | `0` | First benchmark against the 13-fault held-out target |
| **Eval #4** | Iteration 2 ([ADR 0016](../decisions/0016-eval3-missed-faults-iteration-2.md)) | `23` | `9 / 13` | `69%` | `39%` | `10` (+4 misattributed) | `0` | Caught chained lifecycle `500` & AB/BA transfer deadlock (`workload`); exposed setup-step attribution bug |
| **Eval #5** | Attribution fix ([ADR 0017](../decisions/0017-setup-attribution-and-grouping-fixes.md)) | `11` | `9 / 13` | `69%` | `82%` | `2` | `0` | Setup-step `reproducer` truncation & grouping eliminated all `4` misattributions & dropped duplicates `14 -> 2` |
| **Eval #6** | Iteration 3 ([ADR 0018](../decisions/0018-eval3-iteration-3-remaining-faults.md)) | `12` | `10 / 13` | `77%` | `83%` | `2` | `0` | Caught oversized reference-array `500` via cheap 1-ID setup + `ramp` to `10k` |
| **Eval #7** | Iteration 4 ([ADR 0019](../decisions/0019-eval6-iteration-4-remaining-gaps.md)) | `28` | `12 / 13` | `92%` | `43%` | `16` | `0` | Caught enum+nested lower-boundary `500` & cumulative distinct-write crash (`$text.prefix` + `25s` soak) |
| **Eval #8** | Iteration 5 ([ADR 0020](../decisions/0020-eval7-iteration-5-subresource-repeat-and-refinement-grouping.md)) | `18` | **`13 / 13`** | **`100%`** | **`72%`** | **`5`** | **`0`** | Caught 13th fault via sub-resource enum-repeat sequential drain; two-pass refinement grouping cut duplicates `16 -> 5` |

---

## 3. How We Reasoned About & Measured Progress

Rather than eyeballing run logs, we measured every iteration across three strict lenses:

1. **8-Stage Failure-Loss Classification ([eval-2-review.md](eval-2-review.md)):** Every missed bug was classified by where it was lost across 8 pipeline stages — *(1) Generated, (2) Scheduled, (3) Executed safely, (4) Reached threshold, (5) Distinct inputs, (6) State preserved, (7) Judged accurately, (8) Grouped without hiding or duplicating*.
   - Example: When a `25s` soak missed cumulative leaks on Iteration 3, inspecting `run.sqlite` showed `15s` ended before exhausting limits and the cumulative median diluted tail-slice slowdowns — leading to `$text.prefix` + `$seq` distinct-input macros and `last_slice_per_step` tail-slice judging ([ADR 0019](../decisions/0019-eval6-iteration-4-remaining-gaps.md)).
   - When the 13th fault still escaped in Eval #7, we realized parameterized sub-resources (`POST /{collection}/{id}/{sub}`) were skipped by top-level repeated-write rules and needed exact payload repetition per enum variant against one parent resource ([ADR 0020](../decisions/0020-eval7-iteration-5-subresource-repeat-and-refinement-grouping.md)).
2. **Recall vs. Uniqueness (Precision) Separation:** Blind reports counted `confirmed / reported` separately from `unique planted faults / 13`. Separating **0 false positives** (every report broke an actual `LIMITS.md` contract) from **uniqueness** (deduplicating bisecting children) let us fix precision aggressively (`39% -> 82%`, `43% -> 72%`) without ever merging distinct bugs.
3. **Dual-Gate Verification (`pytest` + `D5` Benchmark):** Every rule or judge change had to pass both the `160`-test deterministic suite and the `12`-pair internal planted-bug vs. healthy-twin benchmark ([ADR 0007](../decisions/0007-d5-planted-bug-benchmark.md)) with **zero healthy-twin false positives**.

---

## 4. Current System Architecture & Where AI Sits

Percuss intentionally keeps a **small, deterministic, safety-enforcing core** and restricts LLM usage to **three bounded, untrusted advisory roles**:

```mermaid
flowchart LR
    subgraph Advisory["Unprivileged AI Layer (Untrusted JSON Output)"]
        AI1["1. Fixture Repair (D6)<br/>fixture-repair-v1<br/>Patches 4xx preflight payloads"]
        AI2["2. Round-1 Broad Plan<br/>stage2-v1<br/>Proposes schema-gap hypotheses"]
        AI3["3. Deepening Policy<br/>ai_decides (D21)<br/>Bisects confirmed breaks / explores"]
    end

    subgraph Core["Deterministic Plain-Code Core"]
        CFG["percuss.yaml + Safety Gate<br/>(localhost only, 5MB, <=2k reqs, <=1800s)"]
        RULES["17 YAML Rules + patterns.yaml<br/>Protected Cheap Sweep (D14)"]
        SCORE["ScoreRegistry (chance + cost + newness)"]
        EXEC["Runner + Template DSL ($list/$text/$seq/{tid}/{j})<br/>+ Confirm-Without-Reset (D16)"]
        JUDGE["Judge + SQLite Store + Grouping<br/>(crash>hang>error>slow, 2-pass lineage, reports)"]
    end

    CFG --> RULES --> SCORE --> EXEC --> JUDGE
    AI1 -. "validated once" .-> RULES
    AI2 -. "validated & clamped" .-> SCORE
    JUDGE -. "compact ledger signals" .-> AI3
    AI3 -. "depth<=3, <=3 children" .-> SCORE
```

### Important Architectural Facts
- **AI never executes HTTP calls, sets budgets, or decides verdicts:** Every AI suggestion is strictly schema-validated (methods, relative paths, probe kinds, undefined `{var}` static checks, and `safety.py` caps) and invalid items are logged to `dropped_ai_items` and skipped.
- **Deterministic baseline cannot be starved (`D14`):** All `is_cheap` rule and pattern checks run first in breadth-first order; AI hypotheses and deepening children only compete afterward via `ScoreRegistry`.
- **Preflight + confirm-before-reset (`D6`, `D16`):** Preflight verifies clean `2xx` baselines before stress begins; whenever any step trips `LIMITS.md`, `runner.py` re-runs the suspect request *immediately without resetting* first so stateful exhaustion, leaks, and deterministic errors confirm accurately before `--reset` cleans up.
- **Crash-safe persistence & config-driven extensions:** Every hypothesis attempt, score decision, and AI prompt/response trace (`D3`) lands immediately in per-run `run.sqlite` (`PRAGMA synchronous=FULL`, resumable via `--resume`, rebuildable via `percuss report` / `percuss export`). All runtime tuning lives in component-nested [percuss.yaml](../../src/percuss/defaults/percuss.yaml).

---

## 5. Identified Areas for Improvement & Next Roadmap

Reaching `13 / 13` on our first held-out service proves the architecture works — and exposes clear next steps tracked in [Backlog](../roadmap/backlog.md):

1. **Multi-Service Generalization Gate (`BL-24` / `D11`):** Validate Percuss across fresh, unseen target services (and compare head-to-head against Schemathesis and plain coding agents under fixed statistical pass marks).
2. **Collapse the Remaining `5` Cross-Axis Duplicates:** The remaining duplicates in Eval #8 stem from orthogonal probe views hitting the same root fault (e.g., `200`-request sequential crash vs. `25s` soak crash, `525`-item stored-volume slowdown vs. concurrent write contention, or full-payload stress vs. single-field `size` ramps).
3. **Side-Channel Resource Observability (`BL-17`):** Attach Tier 1 `Observer` collectors (cgroup memory/CPU, heap growth, Prometheus metrics) so resource leaks are detected *before* causing a full process crash or timeout.
4. **High-Concurrency Runner & Cross-Run History (`BL-4`, `BL-15`, `BL-16`):** Port or optimize `runner.py` if Python hits concurrency limits on heavier targets, add cross-run SQLite regression tracking, and optionally expose Percuss as an MCP server for coding agents.
5. **Code & Storage Hygiene (`M2`, `M5`, `M7`, `L1`, `L2`, `L5`, `L6`):** Monotonic run IDs, removing legacy dead helpers, cleaner `? ?` filtering in reports, and skipping redundant back-to-back resets (`L6`).

---

## 6. Daily Post Series Outline (Ready to Share)

| Post # | Theme | Hook / Core Story | Concrete Numbers from Percuss v1 |
| --- | --- | --- | --- |
| **Post 1** | *Why "fuzzing until 500" isn't enough* | Breaking live HTTP APIs with valid requests & contracts, while keeping AI strictly blind to target code. | Inputs: only `openapi.json`, `LIMITS.md`, `--reset`. Hard safety caps enforced in plain Python. |
| **Post 2** | *Where AI should (and shouldn't) sit in test agents* | Putting AI in 3 bounded advisory boxes instead of giving it `curl` and the judge gavel. | `6` AI calls vs. `13,106` HTTP requests; `17` YAML-driven deterministic rules protected by `D14`. |
| **Post 3** | *Confirm-before-reset & deterministic failure judging* | Why resetting *before* confirming breaks state-leak detection (`D16`), plus strict `run.sqlite` resumability. | Precedence `crash > hang > error > slow`; `0` false positives across all `8` blind evals. |
| **Post 4** | *Diagnosing misses systematically (Eval #3 → #6)* | Using an 8-stage lost-at taxonomy + setup-step reproducer attribution (`ADR 0017`) to fix blind spots generally. | Jump `7/13 -> 10/13`; dropped misattributions `4 -> 0` and spiked precision `39% -> 83%`. |
| **Post 5** | *Catching leaks & cross-field edges (`ADR 0019`)* | Adding `$text.prefix`, `$seq` numeric variation, tail-slice soak judging, and enum+nested boundary combinations. | `10/13 -> 12/13` in one pass with cumulative distinct writes & boundary combinations. |
| **Post 6** | *The 13th bug & fighting duplicate findings (`ADR 0020`)* | Why sub-resource exact payload repetition (`rule-044`) caught the last fault, and how two-pass lineage grouping fixed precision. | `12/13 -> 13/13 (100% recall)`; duplicates cut `16 -> 5` (`43% -> 72%` precision). |
| **Post 7** | *What's next after v1* | Held-out multi-service generalization (`BL-24`), container memory observers (`BL-17`), and cross-run regression stores (`BL-15`). | `20` ADRs, `160` tests, `12`-pair internal benchmark guarding every change. |
