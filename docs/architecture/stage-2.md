# Stage 2 Blueprint: Review & Drill-Down

**Status:** Implemented (Steps 2A, 2B, and 2C complete; evolved by [ADR 0005](../decisions/0005-resumable-scored-engine.md) into the single-pick scored orchestrator with per-run SQLite, protected cheap checks, and pluggable deepening policies).

Stage 2 turns Percuss from a single-round planner into an extendable, bounded **Plan → Run → Review** engine (up to `3` rounds inside the same `20`-hypothesis, `10`-minute budget). See [Staged Plan](../roadmap/staged-plan.md#stage-2-review-and-drill-down) for evaluation gates.

## What Stage 2 adds over Stage 1

1. **Follow rising latency curves:** drill past `not_found` when latency climbs across ramp sizes or bursts (spawning a child hypothesis linked by `parent_id`).
2. **Recover from `unclear` setup failures:** spot why a sequence setup step failed and propose a gentler or corrected child hypothesis.
3. **Learn legal `4xx` boundaries:** surface a sanitized `<= 200`-char `untrusted_response_snippet` so Round 2+ can test right at the real boundary (e.g., `limit=200`).
4. **Drop dead branches:** skip redundant hypotheses targeting already-confirmed crash paths or healthy endpoints, saving budget for untested coverage.

## Module wiring diagram

Stage 2 layers `orchestrator.py`, `signals.py`, and `ai_contract.py` around the existing Stage 1 core. See the full module architecture diagram in [Architecture Overview](overview.md#module-isolation).

## Multi-round control flow

```text
Round 1 (max_rounds >= 1)
  rules.py + patterns.yaml -> baseline queue
  if rules+ai: ai_contract (plan) -> validate -> merge & order
  orchestrator picks batch_1 (e.g. 8 of 20)
    -> runner executes batch_1 (reset -> probe -> judge -> confirm replay)
    -> ledger.jsonl + events.jsonl flushed live

if round < max_rounds and remaining_budget > 0 and unrun_or_results_exist:
  signals.py builds compact digest (curves, setup_failure, snippets, coverage)
  ai_contract (review, stage2-v1) sends digest -> AI returns JSON:
    - stop: true?          -> exit loop early (reason recorded)
    - drop: [...]          -> mark matching unrun IDs dropped & log
    - hypotheses: [...]    -> validate (parent_id, safety, dedupe) -> child hyps
    - order: [...]         -> prioritize next batch
  orchestrator picks batch_2 (e.g. 6 of remaining) -> run -> record -> repeat

After final round:
  write ledger.jsonl "run" summary -> render report.md (with parent_id tree)
```

Passing `--max-rounds 1` runs Round 1 only (exact Stage 1 behavior).

## Incremental build plan

Each step stays small, readable, and tested before moving on:

| Step | What we build | Goal | Verified by |
| --- | --- | --- | --- |
| **2A - Signals & Curve Telemetry** | Additive `curve` & `response_snippet` (sanitized `<= 200` chars) in `models.py` / `runner.py` / `safety.py`; new pure `signals.py` | Capture per-size latency curves and safe error snippets without changing verdicts or breaking Stage 1 | Unit tests in `tests/test_signals.py` + existing 43 tests green |
| **2B - AI Contract & Review Validator** | `ai_contract.py` (version `stage2-v1` plan + review digest builder, prompt, strict response validator for `stop`/`drop`/`hypotheses`/`parent_id`/`rationale`/`order`); wire `ai_planner.py` | One clean, versioned, testable contract for talking to any OpenAI-compatible model | Unit tests in `tests/test_ai_contract.py` covering valid reviews, bad `parent_id`, invalid JSON, oversized snippets, duplicates, early stop |
| **2C - Orchestrator, CLI, Report Tree & Tests** | `orchestrator.py`, `--max-rounds` & `--round-size` in `cli.py`, Stage 2 `events.jsonl` / `ledger.jsonl` fields, lineage & dropped-branch sections in `reporter.py`, multi-round `tests/fake_ai.py` | End-to-end bounded multi-round loop that drills into curves, fixes setup failures, respects `4xx` hints, and stops early | End-to-end tests in `tests/test_orchestrator.py` against `tests/sample_service.py` (including `--max-rounds 1` parity) |

## Blind test scenarios (`tests/sample_service.py` + multi-round `FakeAIPlanner`)

- **Curve drill-down:** Round 1 ramp tests `[10, 50, 90]` (`not_found`, latency rising); Round 2 sees `curve` and spawns child (`parent_id` set) pushing to `150` → `confirmed` (`slow`).
- **Setup recovery:** Round 1 sequence fails in setup (`unclear` with `setup_failure`); Round 2 fixes setup step and confirms the target endpoint.
- **`4xx` boundary hint:** Round 1 hits `422` with body `"max count is 10"`; Round 2 receives `untrusted_response_snippet` (truncated `<= 200` chars, control chars stripped) and avoids invalid repeat probes.
- **Branch dropping & early stop:** Round 2 drops a redundant queued hypothesis and records it in `ledger.jsonl` + `report.md`; `stop: true` exits before Round 3.
- **Stage 1 parity:** `--max-rounds 1` performs exactly 1 AI call and matches Stage 1 behavior.
