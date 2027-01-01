# 0009: D7 Component-Nested YAML Config (`percuss.yaml`)

**Date:** 2026-12-31  
**Status:** Accepted

## Context

Under [ADR 0005](0005-resumable-scored-engine.md) (`D7`), cheap baseline checks were exempted from the 20-hypothesis limit. However, two problems remained:

1. `max_hypotheses: int = 20` was still trapped inside `HARD_LIMITS` (`src/percuss/safety.py`), silently clamping `--max-hypotheses 40` back down to `20`.
2. Non-safety tuning defaults (`max_depth`, `max_children_per_idea`, `child_time_fraction`, `cheap_max_planned_requests`, `reset_timeout_s`, `max_unclear_retries`, `ai.max_calls_per_part`, `ai.timeout_s`, `ai.temperature`, `fixture_repair.*`, and `scoring.*`) were scattered across Python modules instead of one configurable file.

## Decision

1. **Remove `max_hypotheses` from `HARD_LIMITS`:** `SafetyLimits` keeps only real blast-radius safety ceilings (`allowed_hosts`, `allowed_schemes`, `follow_redirects`, `max_payload_bytes`, `max_requests_per_hypothesis`, `max_parallel`, `max_sequence_steps`, `max_run_seconds`, `max_rounds`, `max_response_snippet_chars`, `max_soak_seconds`).
2. **Add component-nested `percuss.yaml`:** place a bundled defaults file at repo root alongside `patterns.yaml` with nested sections per component: `planning`, `runner`, `deepening`, `ai`, `fixture_repair`, and `scoring`.
3. **Add pure config loader (`src/percuss/config.py`):** loads bundled `percuss.yaml` as base, deep-merges an optional `--config <file.yaml>` override, rejects unknown top-level sections or keys with a clear `ValueError`, and validates numeric bounds.
4. **Clear precedence & resume snapshot:** `CLI flag > --config <file> (and --scoring-config) > bundled percuss.yaml > dataclass defaults`. Fresh runs save the resolved config dictionary in `run_meta.settings["config"]` so `--resume` restores the same configuration.

## Consequences

- Operators can tune planning, runner, deepening, AI, fixture repair, and scoring defaults by editing YAML without modifying code.
- Larger APIs can run `--max-hypotheses 40` (or set `planning.max_hypotheses: 40`) while all hard safety ceilings remain strictly enforced in `safety.py`.
- Unknown YAML keys fail fast instead of silently doing nothing.

## Revisit when

- Additional pluggable components (e.g., observers or protocol adapters) need their own top-level section in `percuss.yaml`.
