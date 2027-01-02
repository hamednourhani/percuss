# Stage 1 Blueprint

**Status:** Implemented (Steps 1A, 1B, and 1C complete and verified against `tests/sample_service.py` and `tests/fake_ai.py`).

Stage 1 builds the smallest Percuss that answers one question: **does a single-round AI planner find weak points that deterministic schema rules and `patterns.yaml` miss?**

See [Staged Plan](../roadmap/staged-plan.md#stage-1-the-first-percuss) for the evaluation table and pass marks, and [ADR 0001](../decisions/0001-stage-1-foundation.md) for every locked choice.

## Scope

- **In scope:** 5 schema rules, `patterns.yaml` (up to 6 patterns), single-round OpenAI-compatible AI planner, 4 probes (`single`, `ramp`, `burst`, `sequence`), hard safety limits, deterministic judge, confirmation replay, live `events.jsonl` + `stderr` progress, append-only `ledger.jsonl`, standalone `reproducers/*.json`, `report.md`, and `percuss replay`.
- **Out of scope:** feedback loop to the model / automatic drill-down, `k6`, `Schemathesis` inside Percuss, source-code reading, URL-only discovery, memory telemetry, parallel probes, UI, plugin system, wrong business results, Docker commands in tests.

## Proposed repository layout (Python 3.12 + `uv`)

Runtime dependencies: `httpx`, `pyyaml`. Dev dependency: `pytest`.

```text
percuss/
├── pyproject.toml
├── patterns.yaml                 # 6 starter patterns (led by 10k-item array)
├── src/
│   └── percuss/
│       ├── __init__.py
│       ├── models.py
│       ├── safety.py
│       ├── limits.py
│       ├── template.py
│       ├── judge.py
│       ├── events.py
│       ├── ledger.py
│       ├── runner.py
│       ├── rules.py
│       ├── patterns.py
│       ├── ai_planner.py
│       ├── planner.py
│       ├── reporter.py
│       └── cli.py
└── tests/
    ├── sample_service.py         # Tiny localhost HTTP service for tests
    ├── fake_ai.py                # Deterministic AI stub (valid + invalid outputs)
    ├── test_safety.py
    ├── test_template.py
    ├── test_judge.py
    ├── test_runner.py
    ├── test_rules_patterns.py
    ├── test_ai_planner.py
    ├── test_reporter.py
    └── test_end_to_end.py
```

Module responsibilities live in [Architecture Overview](overview.md#module-isolation).

## Incremental build plan

Each step lands in small, readable commits with passing tests before moving on:

| Step | What we build | Goal | Verified by |
| --- | --- | --- | --- |
| **1A - Core Engine** | `pyproject.toml`, `models.py`, `safety.py`, `limits.py`, `template.py`, `judge.py`, `events.py`, `ledger.py`, `runner.py`, `tests/sample_service.py` | Safe, observable, deterministic execution, judging, reset+replay confirmation, and append-only ledger | Unit + integration tests against `sample_service.py` |
| **1B - Non-AI Baseline** | `patterns.yaml`, `rules.py`, `patterns.py`, `planner.py`, `reporter.py`, `cli.py` | Working `percuss run --planner rules` and `percuss replay` producing `events.jsonl`, `ledger.jsonl`, `report.md`, `reproducers/` | End-to-end CLI test against `sample_service.py`; report rendered solely from `ledger.jsonl` |
| **1C - AI Planner** | `ai_planner.py`, wire into `planner.py` and `cli.py`, `tests/fake_ai.py` | Single-round OpenAI-compatible AI planning with strict validation, drop logging, prompt/token/cost recording | Tests with `fake_ai.py` covering valid additions/ordering plus malformed JSON, invalid probes, non-relative paths, and oversized budgets |

## In-repo sample service (`tests/sample_service.py`)

Runs purely in-process on `127.0.0.1` with an ephemeral port (no Docker, no external files):

| Endpoint | Purpose in tests |
| --- | --- |
| `POST /items` | Obvious weak point: unbounded `items[]` (triggers `slow` or `500` past a small test threshold) |
| `POST /strict` | Cleanly refused field: rejects oversized input with `400`/`422` (`refuted`) |
| `GET /health` | Healthy fast endpoint (`not_found` with explicit `tested_bounds`) |
| `POST /records` + `GET /records` | Stateful setup/target pair for testing `sequence` and `save` JSON Pointer |
| `POST /reset` | Clears in-memory state |
| `GET /redirect` | Returns `302` to an external host to verify redirects are never followed |

## Required test coverage

- Weak point is `confirmed` and its standalone reproducer breaks a freshly started `sample_service.py`.
- Cleanly refused field is `refuted` (final step `4xx`).
- Earlier setup-step `4xx` or failed `save` pointer in a `sequence` is `unclear` (never `refuted`).
- Healthy endpoint is `not_found` with explicit `tested_bounds`.
- Every hard safety cap stops a probe, and non-local URLs / redirects are refused.
- `events.jsonl` and `ledger.jsonl` are flushed line-by-line during execution, including `reset_duration_s`.
- Broken AI output is dropped and logged into `dropped_ai_items`, and the run continues cleanly.
- All tests use `fake_ai.py` (zero cost, deterministic).
