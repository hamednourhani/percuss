# Architecture Overview

Percuss explores how a service behaves under valid interactions and targeted stress: latency curves, error rates, scaling limits and hidden faults, measured against a `LIMITS.md` contract. The current version tests local HTTP services described by OpenAPI. Rules find where to look, AI takes it further, and plain code confirms every finding.

Load generators and fuzzers already exist. Percuss concentrates on deciding where to look, keeping hard safety limits in code, and recording an honest, replayable account of what was tried.

## Principles

- **AI proposes, plain code decides.** The AI suggests ideas. It never sends a request and never gives a verdict. Everything it returns is treated as untrusted data.
- **A finding must be replayable.** Every confirmed failure has a standalone reproducer.
- **"Nothing found" is a result with bounds.** It records what was tried, at what size and load.
- **Safety lives in code,** not in prompts or configuration.

## Core separation

- **AI (`ai_contract.py`, `fixture_repair.py`, `policy/`):** proposes ideas, optionally repairs failed preflight requests, and decides whether to `explore`, `narrow_down` or `stop` after a failure, within depth, child and time limits. It cannot drop or delay the cheap baseline checks.
- **Plain code:** loads configuration, runs preflight requests, generates baseline ideas from 17 configurable rules and a pattern catalog, scores waiting ideas, enforces safety limits, runs 7 probe kinds, confirms failures, stores state in `run.sqlite` and renders the reports.

## How a run works

```mermaid
flowchart TD
    in["Inputs: openapi.json + LIMITS.md + --url + --reset<br/>(or --resume &lt;run-dir&gt;)"] --> lock["Own run folder + run.lock + run.sqlite"]
    lock --> pf["Preflight: one normal request per endpoint, then reset<br/>(optional AI repair of 4xx requests)"]
    pf --> plan["Baseline ideas from rules and patterns<br/>+ optional AI plan"]
    plan --> stop{"Stop?<br/>signal / time / test budget / empty"}
    stop -- "No" --> pick{"Cheap check waiting?"}
    pick -- "Yes" --> cheap["Next cheap check (breadth first)"]
    pick -- "No" --> score["Highest score:<br/>chance + cost + newness"]
    cheap --> dedupe{"Case already settled?"}
    score --> dedupe
    dedupe -- "Yes" --> stop
    dedupe -- "No" --> run["Run probe, save attempts"]
    run --> broke{"Limit broken?"}
    broke -- "Yes" --> conf["Confirm at once, without reset"]
    conf --> reset["Reset the target"] --> update["Save result, update scores"]
    broke -- "No" --> retry{"Unclear or no reply?"}
    retry -- "Yes (up to 3)" --> run
    retry -- "No" --> update
    update --> pol["Deepening policy:<br/>add child ideas or not"]
    pol --> stop
    stop -- "Yes" --> out["Write ledger.jsonl, report.md, details.md"]
```

- Every generated idea ends with one recorded disposition.
- A new run refuses a folder that already holds one. `--resume` continues it and skips settled cases.
- `--planner rules` makes no AI calls. `--planner rules+ai` saves every prompt and raw response.

## Modules

Modules exchange plain dataclasses from `models.py`, so one part, such as the runner, can be replaced without rewriting the rest.

| Module | Single responsibility | Touches network or disk? |
| --- | --- | --- |
| `cli.py` | Arguments, environment fallbacks, signals, wiring for `run`, `replay`, `export`, `report` | Orchestration |
| `orchestrator.py` | Preflight, cheap checks, scored picks, deepening, stop and resume | Orchestration |
| `models.py` | Shared dataclasses (`Hypothesis`, `Probe`, `Step`, `Observation`, `Reproducer`) | No |
| `safety.py` | Hard limits, URL and path validation, budget clamping | No |
| `limits.py` | Parse `LIMITS.md` | Reads a file |
| `config.py` | Load and validate `percuss.yaml` and `--config` | Reads files |
| `rules/` | Ideas from the OpenAPI schema | No |
| `patterns.py` | Ideas from the failure pattern catalog | Reads a file |
| `planner.py` | Merge, deduplicate and order baseline ideas | No |
| `schema_index.py` | Compact endpoint summary for AI prompts | No |
| `signals.py` | Turn results into curves, setup failures and coverage | No |
| `ai_contract.py` | Versioned prompts, response schemas and validators | No |
| `ai_planner.py` | OpenAI-compatible HTTP client | AI HTTP |
| `fixture_repair.py` | Prompt, validator and patcher for preflight repair | No |
| `scoring/` | `ScoreRegistry`: chance, cost, newness | Reads config |
| `policy/` | Deepening policies: `never`, `fixed_depth`, `ai_decides` | AI HTTP for `ai_decides` |
| `runner.py` | Reset, preflight, probes, confirmation, safety enforcement | Target HTTP and subprocess |
| `judge.py` | Observation and confirmation to verdict | No |
| `template.py` | Expand `$list`, `$text`, `$seq` and variables | No |
| `storage.py` | `run.sqlite`, run lock, input snapshots, export | Disk |
| `events.py` | Line-flushed `events.jsonl` and progress on `stderr` | Disk |
| `ledger.py` | `ledger.jsonl` and reproducer files | Disk |
| `observers.py` | Optional hook before and after each hypothesis, for telemetry | Adapter-defined |
| `grouping.py` | Group related findings in `report.md` | No |
| `reporter.py` | Render `report.md` and `details.md` from `run.sqlite` | Disk |

Contracts: [CLI](../reference/cli.md), [Formats & Schemas](../reference/formats.md), [Judge & Safety](../reference/judge-and-safety.md). Reasons: [Decisions](../decisions/README.md).

## Observability

A run records progress while it runs:

1. Timestamped progress lines on `stderr`.
2. `events.jsonl`, flushed line by line, so `tail -f` works and an interrupted run can be inspected.
3. `run.sqlite`, committed after every state change: ideas, attempts, scores with reasons, AI traces and policy decisions.
4. `report.md` for the findings and `details.md` for the full audit.

## Known limits

- **Confirmation runs without a reset,** so a second failure can reflect state left by the first. Use `percuss replay` on a fresh service to check.
- **No authentication or custom headers** can be sent to the target.
- **A failed setup step ends `unclear`,** including an AI-proposed sequence whose setup returns `404`.
- **Narrowing can stop early:** a child idea may run out of request budget, or the depth limit may be reached before the smallest trigger is found.
- **AI child ideas can be near duplicates** and use up part of the test budget.
- **A run can stop at its test budget with ideas still waiting.** Use `--resume` to continue.
- **One finding can appear more than once** when different kinds of stress hit the same cause.
- **The model name a provider reports** can differ from the one requested.
- **Run folders rely on file locks and SQLite.** Test shared or network filesystems before relying on them.
