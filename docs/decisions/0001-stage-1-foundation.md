# 0001: Stage 1 Foundation Decisions

**Date:** 2026-12-30  
**Status:** Accepted

## Context

Before writing Percuss Stage 1 code, we reviewed the staged plan and walked through every core design choice one step at a time. This ADR records the locked baseline so implementation and later stages share one source of truth. Prior review notes live in [`docs/history/staged-plan-review.md`](../history/staged-plan-review.md).

## Decision

1. **Blind Stage 1 development:** Build and finalize Stage 1 solely against mocks, stubs (`tests/fake_ai.py`), and an in-repo sample service (`tests/sample_service.py`). Run against real target services externally after Stage 1 is complete.
2. **Language & module isolation:** Start with **Python 3.12 + `uv`** (`httpx`, `pyyaml`, `pytest`). Keep every module strictly isolated via plain dataclasses in `models.py` so hot paths (such as `runner.py`) can be moved to processes, async workers, or Go later if concurrency limits are hit.
3. **Single-round AI in Stage 1:** Call the AI **once** during planning, before any HTTP request is sent. Feedback loops from probe results back to the model belong to Stage 2.
4. **OpenAI-compatible AI interface only:** Use a thin `httpx` client against any OpenAI-compatible Chat Completions endpoint. Read `--api-base-url`, `--model`, and `--api-key-env` (the **name** of the shell environment variable holding the secret key) so DeepSeek, Gemini, OpenRouter, OpenAI, etc. work with zero code changes.
5. **Consistent 5-send `slow` check:** On `single`, `ramp`, and `sequence` final steps (when `repeat == 1`), send each input once; if a send exceeds `slow_threshold_s` (`1.0 s`), send 4 more times to check the median of 5. Emit `"repeat": 5` on `slow` reproducers so each reproducer file is self-contained.
6. **Configurable reset timeout & timing:** Require `--reset` on `percuss run` with `--reset-timeout` defaulting to `60 s` (accommodating slow-starting services). Record `reset_duration_s` on every hypothesis record and emit reset events to `events.jsonl`.
7. **Live observability:** Stream timestamped progress lines to `stderr` and write line-flushed structured events to `events.jsonl` throughout the run, alongside the append-only `ledger.jsonl`.
8. **Deterministic judge edge cases:**
   - Only a `4xx` on the **final (target) step** counts as `refuted`, and on multi-send/burst final steps **all** sends must be `4xx`. A mixed `200` + `409`/`429` burst with no broken limit is `not_found`.
   - Any `4xx`, `5xx`, connection failure, timeout, or failed `save` JSON Pointer on an earlier setup step in a `sequence` records `unclear` with step index and reason.
   - A `ramp` that tests smaller sizes cleanly and then hits the 5 MB safety cap before sending the next size records `not_found` with `tested_bounds` (marking `unclear` if 0 requests were sent).
9. **1-based `{i}` counter:** In step templates, `{i}` starts at `1` (`1, 2, 3, ...`) so generated IDs and page numbers are positive by default.
10. **Apples-to-apples Stage 1 baseline gate:** Compare a 10-minute Percuss run against Schemathesis's best single 10-minute run while recording the 6-run Schemathesis union alongside it (per [Staged Plan](../roadmap/staged-plan.md#decide-after-stage-1)).

## Consequences

- Zero heavy AI SDKs and no provider lock-in; switching providers is a CLI flag / env-var change.
- Slightly higher Python overhead under extreme parallelism compared to Go, accepted for readability and speed of iteration in Stage 1.
- Runs remain observable live (`tail -f events.jsonl`) and auditable even if stopped mid-way.
- Exact contracts are kept in [`docs/reference/`](../reference/).

## Revisit when

- Python hits parallelism/throughput limits during `burst` or Stage 4 load probes (evaluate process pools or rewriting `runner` in Go — tracked in [Backlog](../roadmap/backlog.md)).
- Mutating `POST` probes flake across sequential 5-send `slow` checks.
- Stage 1 evaluation finishes and we move to Stage 2 multi-round review/drill-down.
