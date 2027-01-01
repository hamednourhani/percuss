# 0002: Stage 2 Multi-Round Review & Drill-Down

**Date:** 2026-12-30  
**Status:** Accepted

## Context

Stage 1 proved that a single-round OpenAI-compatible AI planner finds real failures that rules miss (and reproduces them cleanly after reset). However, Stage 1 stops before acting on what probes actually saw:

- Rising latency curves that stay just under `slow_threshold_s` are marked `not_found` and abandoned.
- Setup failures in multi-step sequences stop as `unclear` with no retry at lower concurrency or corrected fields.
- Clean `4xx` refusals hide the exact legal boundary (for example, `"limit must be <= 200"`).
- Redundant probes continue hitting already-confirmed crash paths instead of spending budget on untested endpoints.

Stage 2 adds a bounded **Plan → Run → Review** loop while keeping the core execution engine isolated and extendable.

## Decision

1. **Three isolated new modules (no hardcoded round logic):**
   - `signals.py` — pure extractor converting executed results into structured signals (per-size latency curves, growth ratios, setup failures, endpoint coverage, confirmed endpoints, truncated response snippets).
   - `ai_contract.py` — owns the versioned prompt and strict JSON input/output schemas + validation for both `plan` (Round 1) and `review` (Round 2..N).
   - `orchestrator.py` — generic multi-round loop (`1..max_rounds`) coordinating planning, batch execution, ledger recording, signal extraction, review, and early stop under one global deadline and hypothesis budget.
   - Core Stage 1 modules (`runner.py`, `judge.py`, `safety.py`, `template.py`, `rules.py`, `patterns.py`, `ledger.py`, `reporter.py`) remain decoupled; only small additive telemetry fields are added (`round`, `rationale`, per-size `curve`, and truncated `untrusted_response_snippet`).

2. **Versioned two-way AI review contract (`stage2-v1`):**
   - **Engine → AI:** compact JSON digest (never raw logs) containing `contract_version`, `round`, `max_rounds`, `remaining_budget`, `coverage`, `results` (with `curve`, `setup_failure`, `untrusted_response_snippet`), and `unrun_queue`.
   - **AI → Engine:** strictly validated JSON containing `stop`, `stop_reason`, `drop` (`[{id, reason}]`), `hypotheses` (with `parent_id` and `rationale`), and `order`.
   - Full schema and validation rules live in [`docs/reference/formats.md`](../reference/formats.md#9-stage-2-two-way-ai-review-contract-stage2-v1).

3. **Bounded round budgets (apples-to-apples):**
   - Total budget stays capped at `<= 20` hypotheses and `<= 600 s` wall-clock.
   - Add `--max-rounds` (hard cap `3`; defaults to `1` for `--planner rules`, `3` for `--planner rules+ai`) and optional `--round-size` (default distributes `max_hypotheses` across rounds, e.g., `8 / 6 / 6` for `20 / 3`).
   - Passing `--max-rounds 1` preserves exact Stage 1 single-round behavior so `rules` vs. `1-round AI` vs. `3-round AI` stay directly comparable.

4. **Untrusted response snippet safety boundary:**
   - Response snippets captured from `4xx`/`5xx` bodies are truncated to `<= 200` characters, control characters stripped, and wrapped explicitly as untrusted target output inside the prompt (`untrusted_response_snippet`) — never treated as instructions.
   - `parent_id` on review-proposed child hypotheses must be `""` or an already-executed hypothesis ID; invalid proposals or duplicates are dropped into `dropped_ai_items`.

5. **Blind development discipline continues:**
   - Build and test Stage 2 solely against `tests/sample_service.py` and a multi-round `tests/fake_ai.py` stub before running against real local services externally.

## Consequences

- New signal extractors (for example, load curves or Stage 4 telemetry) plug into `signals.py` without changing `orchestrator.py` or `runner.py`.
- AI providers remain swappable via the existing OpenAI-compatible client (`--api-base-url`, `--api-key-env`, `--model`).
- Slightly more ledger/event fields (all additive and backwards-compatible with Stage 1 ledgers).

## Revisit when

- Response snippets prove insufficient to diagnose validation boundaries or introduce noisy drill-downs.
- Stage 2 evaluation shows 3 rounds add no confirmed findings over 1 round within the same 10-minute budget (see [Staged Plan](../roadmap/staged-plan.md#stage-2-review-and-drill-down)).
