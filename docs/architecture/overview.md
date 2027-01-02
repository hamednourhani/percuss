# Architecture Overview

Percuss explores service behavior under valid interactions and targeted stress - surfacing latency curves, error rates, scaling limits, bottlenecks, and hidden faults against a `LIMITS.md` contract (`v1` ships with the local HTTP/OpenAPI runner; `models.py`, `runner.py`, and `observers.py` keep modular seams for additional protocols, remote targets, and side-channel telemetry). Load generators and fuzzers already exist; Percuss focuses on deciding where to look, keeping hard safety limits in code, and recording an honest, replayable ledger.

For stage goals and pass marks, see [Staged Plan](../roadmap/staged-plan.md). For locked choices and rationale, see the [ADR Index (0001-0020)](../decisions/README.md) (notably [ADR 0001](../decisions/0001-stage-1-foundation.md), [ADR 0002](../decisions/0002-stage-2-review-and-drilldown.md), [ADR 0005](../decisions/0005-resumable-scored-engine.md), [ADR 0009](../decisions/0009-d7-component-config-yaml.md), [ADR 0011](../decisions/0011-d10-unified-probe-language.md), [ADR 0013](../decisions/0013-coverage-probe-upgrades-and-m1.md), [ADR 0017](../decisions/0017-setup-attribution-and-grouping-fixes.md), [ADR 0018](../decisions/0018-eval3-iteration-3-remaining-faults.md), [ADR 0019](../decisions/0019-eval6-iteration-4-remaining-gaps.md), and [ADR 0020](../decisions/0020-eval7-iteration-5-subresource-repeat-and-refinement-grouping.md)).

## Core separation

- **AI planner / reviewer (`ai_contract.py`, `fixture_repair.py`, `policy/`):** proposes Round 1 ideas (with optional bounded `chance_hint`), optionally suggests single-batch `fixture-repair-v1` repairs for `4xx` preflight failures (`D6`), and decides post-failure branching (`explore`, `narrow_down`, or `stop`) within hard depth/child/time limits. It never sends an HTTP request, never decides a verdict, and **cannot drop or delay protected cheap checks (`D14`)**. All AI output and target response snippets are treated as untrusted data.
- **Plain code:** loads component-nested `percuss.yaml` defaults (`config.py`, `D7`), runs preflight working requests (`D6`), generates baseline hypotheses from 17 YAML-configurable rules in `rules/`, protects cheap checks, scores waiting ideas via `scoring/` (`D8`, `D12`, `D13`), enforces safety caps, executes 7 HTTP probe kinds (including `workload` with `setup`, `save_collect`, and `{j}`), confirms failures immediately before resetting (`D16`), retries unclear/no-reply results up to 3 times (bounded across `--resume`, `M4`), guards settled `case_id`s (`D17`), persists everything in per-run `run.sqlite` (`storage.py`, `PRAGMA synchronous=FULL`, `D19`/`D23`/`M9`), and renders dual reports (`report.md` with exact-match grouping via `grouping.py` + `details.md`, `D9`/`D22`).

## Execution flow (ADR 0005 single-pick resumable engine)

```mermaid
flowchart TD
    in["Inputs: openapi.json + LIMITS.md + --url + --reset<br/>(or --resume &lt;run-dir&gt;)"] --> lock["Immutable run folder + run.lock + run.sqlite<br/>(D19, D23; reject overwrite, verify resume fingerprints)"]
    lock --> pf["Preflight (D6 + optional AI fixture repair)<br/>1 normal request per endpoint, then reset once"]
    pf --> plan["Baseline rules/ + patterns.yaml (is_cheap=true)<br/>+ optional Round 1 AI Plan (trace saved immediately, D3)"]
    plan --> stop{"Stop check (D20)<br/>SIGINT / time / test budget / empty?"}
    stop -- "No" --> pick{"Any cheap check waiting? (D14)"}
    pick -- "Yes" --> cheap["Phase A: next cheap check<br/>(breadth-first; AI cannot block)"]
    pick -- "No" --> score["Phase B: ScoreRegistry pick (D8/D12/D13)<br/>chance + cost + newness, saved with reasons"]
    cheap --> dedupe{"case_id settled? (D17)"}
    score --> dedupe
    dedupe -- "Yes" --> skip["Mark duplicate, link settled ID"] --> stop
    dedupe -- "No" --> run["Execute probe (single/ramp/burst/sequence/mixed/soak/workload)<br/>save attempts to run.sqlite"]
    run --> broke{"Limit broke?"}
    broke -- "Yes" --> conf["Confirm immediately WITHOUT reset (D16)<br/>same/compatible kind -> confirmed; else flaky / not_confirmed"]
    conf --> reset["Reset target AFTER confirmation"] --> update["Persist result, disposition &amp; update scores"]
    broke -- "No" --> retry{"Unclear / no reply?"}
    retry -- "Yes (up to 3)" --> run
    retry -- "No" --> update
    update --> pol["DeepeningPolicy checkpoint (D21)<br/>never | fixed_depth | ai_decides (fallback: fixed_depth)<br/>enforces max_depth=3, max_children=3, child_time_fraction"]
    pol --> stop
    stop -- "Yes" --> out["Save stop state &amp; resumable flag<br/>write ledger.jsonl, report.md (bug paths), details.md"]
    out --> exp["Optional: percuss export / percuss report &lt;run-dir&gt;<br/>(read-only JSONL + CSV / crash report rebuild)"]
```

- Every generated idea ends with one recorded disposition (`D2`); total dispositions always equal total generated ideas.
- **No overwrite (`D23`):** fresh runs refuse existing folders; only `--resume` continues inside a saved folder, skipping settled `case_id`s (`D17`).
- `--planner rules` runs zero AI calls; `--planner rules+ai` saves every prompt, raw response, finish reason, duration, and before/after queue immediately (`D3`). Details of the earlier Stage 2 baseline live in [Stage 2 Blueprint](stage-2.md).

## Module isolation

Modules communicate through plain dataclasses in `models.py` so any piece - such as `runner` if Python hits concurrency limits - can be replaced or rewritten (for example in Go) without rewriting the rest of the pipeline:

```text
                        +---------------------------------------+
                        |                cli.py                 |
                        | run / --resume / --name / replay /    |
                        | export / report / --config / --deepen |
                        +-------------------+-------------------+
                                            |
                        +-------------------v-------------------+
                        |            orchestrator.py            |
                        | single-pick loop (D8/D14/D17/D18/D20) |
                        +--+----------+----------+-----------+--+
                           |          |          |           |
        +------------------+    +-----v----+     |     +-----v--------------+
        |                       |          |     |     |    scoring/        |
+-------v--------+     +--------v-------+  |     |     | ScoreRegistry      |
|   policy/      |     |   runner.py    |  |     |     | chance/cost/new +  |
| never / fixed  |     | preflight (D6) |  |     |     | YAML/JSON config   |
| ai_decides     |     | 7 probes + D16 |  |     |     +--------------------+
+-------+--------+     +--------+-------+  |     |
        |                       |          |     +-----v--------------+
+-------v--------+     +--------v-------+  |           |  signals.py  |
| ai_contract.py |     |   judge.py     |  |           | curves/extra |
| ai_planner.py  |     | (deterministic)|  |           +--------------+
+----------------+     +--------+-------+  |
                                |          |
                       +--------v----------v-----+
                       |  storage.py (run.sqlite)|
                       |  run.lock, inputs/,     |
                       |  ledger.jsonl, export   |
                       +--------+----------------+
                                |
                       +--------v----------------+
                       |       reporter.py       |
                       | report.md (bug paths)   |
                       | details.md (full audit) |
                       +-------------------------+
```

```text
                       +-----------------------+
                       |     Orchestrator      |
                       | (single-pick, resume) |
                       +--+-----+-------+---+--+
                          |     |       |   |
       +------------------+     |       |   +---------------------+
       v                        v       v                         v
[1. Hypothesis Sources]  [2. Runner]  [3. Observers]     [4. Scoring & Policy]
 - rules/ (RuleRegistry)  - preflight  - Tier 0 HTTP      - scoring/ (D8/D12/D13)
 - PatternCatalog         - single     - (Future: JFR,    - policy/ (D21)
 - AI Plan (stage2-v1)    - ramp         cgroup, Prom)    - signals.py &
   (compact context!)     - burst                           schema_index.py
                          - sequence
                          - mixed
                          - soak
                          - workload
```

| Module | Single responsibility | Touches network / disk? |
| --- | --- | --- |
| `models.py` | Shared dataclasses (`Hypothesis`, `Probe`, `Step`, `Observation`, `Reproducer`, records) | No |
| `safety.py` | Hard safety constants, URL validation, budget clamping, snippet cap | No |
| `limits.py` | Parse `LIMITS.md` into `BreakLimits` | Read file only |
| `config.py` *(D7)* | Load & validate component-nested `percuss.yaml` defaults and `--config` overrides ([ADR 0009](../decisions/0009-d7-component-config-yaml.md)) | Read file only |
| `template.py` | Expand `$list`, `$text`, `{var}`, `{var[j]}`, `{i}`, `{j}`, `{n}`; extract JSON Pointer `save` & `save_collect` | No |
| `judge.py` | Pure deterministic oracle: observation + replay -> verdict, `breaks`, reason | No |
| `events.py` | Line-flushed `events.jsonl` writer + timestamped `stderr` progress | Write file / stderr |
| `ledger.py` | Append-only `ledger.jsonl` writer/reader + reproducer file writer | Disk only |
| `observers.py` | Optional `Observer` hook seam (`before_hypothesis` / `after_hypothesis`) | Adapter-defined |
| `runner.py` | Reset execution, preflight & `run_preflight_repair`, 7 HTTP probes (`single`, `ramp`, `burst`, `sequence`, `mixed`, `soak`, `workload` with `setup`), 4xx ramp bisection, safety enforcement, confirmation replay, curve/snippet capture | Target HTTP + subprocess |
| `rules/` | Modular OpenAPI rule package (`openapi.py`, `registry.py`, `builtins.py`, `boundary.py`, `pagination.py`, `lifecycle.py`, `workloads.py`, `search.py`, `contention.py`, `references.py` - 17 YAML-configurable rules) | No |
| `schema_index.py` | Compact endpoint index, baseline coverage summary, patterns catalog summary | No |
| `patterns.py` | Load `patterns.yaml` and match against OpenAPI -> pattern hypotheses | Read file only |
| `ai_planner.py` | OpenAI-compatible HTTP client (transport only) | AI HTTP only |
| `planner.py` | Merge sources, deduplicate, breadth-first interleave across endpoints, cap at `max_hypotheses` | No |
| `signals.py` *(Stage 2)* | Pure extractor: results -> curves, setup failures, snippets, observer data, coverage digest | No |
| `ai_contract.py` *(Stage 2)* | Versioned `stage2-v1` plan/review prompts (using `schema_index.py`), schemas, and strict validators | No |
| `fixture_repair.py` *(D6)* | Pure `fixture-repair-v1` prompt builder, strict untrusted-data validator, and baseline fixture patcher for `4xx` preflight failures | No |
| `orchestrator.py` | Single-pick loop (ADR 0005): preflight -> protected cheap sweep -> scored picks -> deepening policy -> clean stop/resume | Orchestration |
| `storage.py` | Per-run SQLite (`run.sqlite`, `PRAGMA synchronous=FULL`), exclusive `run.lock`, immutable folders, `inputs/` snapshots (`percuss.yaml`, `scoring.yaml`), input/code/config fingerprints, `ledger.jsonl` writer, read-only `export_run` | Disk only |
| `scoring/` | Extendable `ScoreRegistry` (`chance`, `cost`, `newness`, YAML/JSON config, pluggable combiner) | Read config only |
| `policy/` | Pluggable `DeepeningPolicy` (`never`, `fixed_depth`, `ai_decides` with fallback) | AI HTTP (when `ai_decides`) |
| `grouping.py` *(D9)* | Pure strict exact-match grouping of confirmed findings for `report.md` ([ADR 0010](../decisions/0010-d9-finding-grouping.md)) | No |
| `reporter.py` | Render concise `report.md` (with root-to-leaf bug path trees) + `details.md` strictly from `run.sqlite` (and legacy `ledger.jsonl`) | Read/write files |
| `cli.py` | Argument parsing, `--config`, env fallback, SIGINT/SIGTERM handling, lifecycle wiring (`run`, `replay`, `export`, `report`) | Orchestration |

Exact contracts live in:
- [CLI Reference](../reference/cli.md)
- [Formats & Schemas](../reference/formats.md)
- [Judge & Safety](../reference/judge-and-safety.md)

## Observability model

Percuss records progress **while running**, not only at the end:

1. **Live `stderr` output:** timestamped progress lines for preflight, planning, each hypothesis, resets, probe steps/sizes + latency, immediate confirmation, policy checkpoints, and final verdict.
2. **Line-flushed `events.jsonl`:** every structured event is flushed immediately so a run can be watched with `tail -f` and inspected even if interrupted.
3. **Per-run SQLite (`run.sqlite`):** single source of truth committed after every state transition - ideas, dispositions, attempts, scores (with parts/reasons), AI traces (prompts & raw responses), policy decisions, preflight records, and stop/resume state.
4. **Readable exports & dual reports:** `ledger.jsonl`, concise `report.md` (with root-to-leaf bug path trees and reproducers), detailed `details.md` (full dispositions, scores, AI traces, time split), and on-demand `percuss export <run-dir>` JSONL/CSV files.

Event, ledger, and SQLite schemas live in [Formats & Schemas](../reference/formats.md).

## Blind development discipline

Percuss develops and tests exclusively against mocks, stubs (`tests/fake_ai.py`), and the in-repo sample/benchmark HTTP services (`tests/sample_service.py`, `tests/benchmark_service.py`). Real target services are tested **externally** so evaluations stay blind.
