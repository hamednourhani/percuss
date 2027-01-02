# 0003: Extensibility Seams (Compact Index, Rule Registry, Observer Hook)

**Date:** 2026-12-31  
**Status:** Accepted

## Context

As Percuss grows beyond Stage 1-2 (more rules for `BL-8..BL-14`, larger OpenAPI schemas, and possible future telemetry such as JVM JFR or container metrics), three scaling pressures appear:

1. **Prompt bloat:** passing raw `openapi.json`, raw `patterns.yaml`, and every baseline hypothesis into AI prompts pollutes context and wastes tokens.
2. **Monolithic rules:** adding new rule families into a single `rules.py` file creates unnecessary coupling.
3. **Future telemetry correlation:** detecting "internal burning" (GC storms, heap growth, CPU spikes without external HTTP symptoms) requires correlating `(started_at, finished_at)` windows with side-channel collectors.

At the same time, introducing a local SQLite database + MCP server right now would flip Percuss's deterministic, bounded 1-3 round orchestrator into a slower, noisier tool-calling loop with unneeded plumbing for single runs.

## Decision

1. **Defer SQLite, MCP, and telemetry collectors to [`backlog.md`](../roadmap/backlog.md) (`BL-15`, `BL-16`, `BL-17`):**
   - Keep append-only JSONL + `events.jsonl` as the single-run source of truth.
   - Keep Percuss's deterministic `Orchestrator` owning the loop and calling the AI behind the strict `stage2-v1` JSON contract.
2. **Introduce three lightweight, high-leverage seams now:**
   - **Compact Endpoint Index & Baseline Coverage Summary (`schema_index.py`):** AI prompts receive a compact normalized endpoint index (method, path, params, body field types/bounds, response codes - stripping verbose descriptions), a compact patterns summary, and baseline coverage grouped by endpoint instead of raw `openapi.json` / `patterns.yaml` dumps.
   - **Modular Rule Registry (`rules/` package):** split `rules.py` into `openapi.py` (schema resolution & finding extraction), `registry.py` (`Rule` protocol + `RuleRegistry`), and `builtins.py` (the 5 Stage 1 rules registered on `DEFAULT_RULE_REGISTRY`). Existing imports stay backwards compatible via `rules/__init__.py`.
   - **Hypothesis Time Windows + Optional `Observer` Seam (`observers.py`):** record UTC `started_at` and `finished_at` on every `HypothesisResult`, and add an optional `Observer` hook (`before_hypothesis`, `after_hypothesis`) on `Runner` that attaches `observer_data` (flowing into `ledger.jsonl` and `signals.py` when non-empty). Observer errors are isolated and never crash or alter verdicts.

## Consequences

- Adding a new rule family means writing one small `Rule` class and registering it - zero changes to `orchestrator.py`, `runner.py`, or `ai_contract.py`.
- AI prompts stay compact and focused on uncovered gaps as rules and APIs grow.
- Future JFR, cgroup, or Prometheus collectors attach cleanly as `Observer` adapters without touching `runner.py` or `judge.py`.
- Zero extra runtime dependencies.

## Revisit when

- Comparing 10+ historical runs across versions justifies `BL-15` (SQLite cross-run index).
- We expose Percuss directly to external coding agents (`BL-16` MCP wrapper).
- HTTP edge coverage gaps (`BL-8..BL-14`) are addressed and we begin `BL-17` (Tier 1 telemetry adapters).
