# 0008: D6 AI Fixture Repair for Preflight

**Date:** 2026-12-31  
**Status:** Accepted

## Context

Under [ADR 0005](0005-resumable-scored-engine.md) (`D6` core), plain code runs one normal preflight request per endpoint before stress probes. Under [ADR 0006](0006-d4-engine-defects.md) (`D4`), endpoints whose baseline fails with `4xx` are marked `blocked` rather than `refuted`.

However, endpoints with undeclared validation rules (for example enum values, future dates, or cross-endpoint existing IDs) still fail plain-code preflight with `400`/`404`/`422` and stay `blocked` - preventing downstream stress probes from ever reaching the endpoint logic.

## Decision

Add a pure, isolated AI fixture repair module (`src/percuss/fixture_repair.py`) implementing the `fixture-repair-v1` contract:

1. **One batch call right after preflight:** runs at most once per run (only in `rules+ai` mode, only when at least one endpoint failed preflight with `4xx`, and only while `--max-ai-calls` and run deadline permit). Counts as 1 call toward `--max-ai-calls` and writes a lossless `AITraceRecord` (`phase="fixture_repair"`) to `run.sqlite`.
2. **Strict context separation:** the prompt sees only the `4xx`-failed endpoints' OpenAPI specs, failing requests, fenced `untrusted_response_snippet` error bodies, and a compact list of already-working endpoints + saved IDs for optional prerequisite setup steps.
3. **Treat AI output as untrusted data:** `validate_fixture_repairs` verifies JSON structure, restricts targets to the failed endpoints, checks `validate_relative_path`, caps `setup_steps` at `2` (schema paths only, forced `repeat=1, parallel=1`), validates RFC 6901 JSON pointers on `save`, and drops invalid items with logged reasons.
4. **Single retry & patch before the single priority queue:** each valid proposal is retried once via `Runner.run_preflight_repair`. Successful repairs are persisted in `preflight_results` and applied to matching baseline hypotheses via `apply_repaired_fixtures` (preserving `$list`/`$text`/`{n}`/`{i}` templates and `field_or_param` stress targets, updating `$list.of` from repaired sample elements, and prepending `setup_steps` when needed). Stress tests run **once** against the repaired baseline. Endpoints that still fail with `4xx` remain `blocked`.

## Consequences

- Endpoints blocked by undeclared `4xx` validation rules or cross-endpoint ID references (such as the D5 benchmark stretch bug `ref-array-500`) can be unlocked in a single AI call without adding a second queue or retrying stress tests.
- Existing `rules`-only runs and `rules+ai` runs where preflight succeeds make zero extra AI calls.
- Invalid AI JSON or unsuccessful retries degrade safely to `blocked`.

## Revisit when

- Real blind evaluations show endpoints requiring >2 setup steps or multi-turn repair retries.
- A cheaper/faster model is configured specifically for the `fixture_repair` phase separate from planning/deepening.
