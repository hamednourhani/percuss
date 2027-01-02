# Percuss Agent Guide

Percuss is a hypothesis-driven service stress & behavior explorer (v1 targeting live local HTTP services via OpenAPI to uncover latency curves, error rates, scaling limits, bottlenecks, and hidden faults). Under [ADRs 0005](docs/decisions/0005-resumable-scored-engine.md)-[0020](docs/decisions/0020-eval7-iteration-5-subresource-repeat-and-refinement-grouping.md), plain code loads component-nested `percuss.yaml` defaults (`config.py`), runs preflight checks with optional single-batch AI fixture repair (`fixture_repair.py`, `D6`), protects cheap baseline checks from 17 YAML-configurable rules in `rules/`, scores waiting ideas via an extendable `ScoreRegistry`, executes 7 probe kinds (`single`, `ramp`, `burst`, `sequence`, `mixed`, `soak`, `workload` with `setup`/`save_collect`/`{j}`), confirms failures immediately before resetting (`D16`), persists everything in per-run `run.sqlite` (`PRAGMA synchronous=FULL`) with resume/export/`percuss report` (`D18`/`D19`/`D23`/`M3`/`M6`/`M9`), invokes pluggable deepening policies (`D21`), and renders dual reports (`report.md` with exact-match grouped findings via `grouping.py` + `details.md`) plus `ledger.jsonl` and `events.jsonl`.

## Guardrails

- **Stay blind in Stage 1:** develop and test solely against mocks, stubs (`tests/fake_ai.py`), `tests/sample_service.py`, and `tests/benchmark_service.py`. Leave external target services and Docker out of development and tests.
- **Keep safety caps in code:** enforce host allowlist (`localhost`/`127.0.0.1`), `follow_redirects=False`, and fixed budgets inside `safety.py` and `runner.py`.
- **Keep modules isolated:** exchange plain dataclasses via `models.py` so any module (such as `runner.py`) can be swapped or rewritten later.
- **Treat AI output as untrusted data:** validate schema, paths, methods, probe kinds, and budgets before execution; drop invalid entries with a logged reason.
- **Stream observability live:** flush `stderr` progress and every line of `events.jsonl` and `ledger.jsonl` immediately during runs.
- **Maintain code quality, structure & extensibility:** periodically review module boundaries and code quality; keep rules (`rules/`), scoring (`scoring/`), deepening policies (`policy/`), storage (`storage.py`), and telemetry (`observers.py`) pluggable and config-driven (registries, protocols, settings files) instead of hardcoding behavior into core loops.
- **Keep separation of context & a small, safe, tested core:** isolate concerns and AI/runtime context strictly (each module/plugin sees only the data it needs); keep the core engine (`models.py`, `safety.py`, `judge.py`, `runner.py`, `orchestrator.py`) small, safe, and thoroughly tested while new capabilities plug in around it without bloating or altering core loops.
- **Use plain hyphens:** never write long dashes (em or en dashes) in docs, code, comments, commit messages or PR text. Use `-`, and replace any you find in text you edit.

## Documentation Priority (Required)

Docs are a first-class deliverable and stay **one home per fact** - update the single owning file and link to it instead of duplicating.

- **Design / discussion change:** update the owning doc *before* implementing.
- **Behavior, CLI flag, schema, decision, or roadmap change:** update the owning doc in the same turn/commit.
- **Completion criterion:** every doc edit or feature change finishes with `make check-docs` passing (0 errors) and `CLAUDE.md` remaining a symlink to `AGENTS.md`.

## Context Pointers

| When working on... | Open / update |
| --- | --- |
| Overall flow, module boundaries, observability | [`docs/architecture/overview.md`](docs/architecture/overview.md) |
| Stage 1 layout, build steps (1A/1B/1C), sample service | [`docs/architecture/stage-1.md`](docs/architecture/stage-1.md) |
| Stage 2 review & drill-down (`signals`, `ai_contract`, `orchestrator`, steps 2A/2B/2C) | [`docs/architecture/stage-2.md`](docs/architecture/stage-2.md) |
| Locking or changing a design decision | [`docs/decisions/README.md`](docs/decisions/README.md) (`0001`-`0020`) · [`0001`](docs/decisions/0001-stage-1-foundation.md) · [`0005`](docs/decisions/0005-resumable-scored-engine.md) · [`0009`](docs/decisions/0009-d7-component-config-yaml.md) · [`0011`](docs/decisions/0011-d10-unified-probe-language.md) · [`0013`](docs/decisions/0013-coverage-probe-upgrades-and-m1.md) · [`0017`](docs/decisions/0017-setup-attribution-and-grouping-fixes.md) · [`0018`](docs/decisions/0018-eval3-iteration-3-remaining-faults.md) · [`0019`](docs/decisions/0019-eval6-iteration-4-remaining-gaps.md) · [`0020`](docs/decisions/0020-eval7-iteration-5-subresource-repeat-and-refinement-grouping.md) |
| Evaluation gates, stages, or deferred/open work | [`docs/roadmap/staged-plan.md`](docs/roadmap/staged-plan.md) · [`backlog.md`](docs/roadmap/backlog.md) |
| CLI flags, env var names, output files, `report.md` | [`docs/reference/cli.md`](docs/reference/cli.md) |
| `ledger.jsonl`, `events.jsonl`, reproducer, DSL, `LIMITS.md`, rules, patterns, AI JSON | [`docs/reference/formats.md`](docs/reference/formats.md) |
| Hard safety limits, failure precedence, verdict rules | [`docs/reference/judge-and-safety.md`](docs/reference/judge-and-safety.md) |
| Running Percuss with DeepSeek / Gemini / OpenRouter or replaying | [`docs/how-to/run-stage-1.md`](docs/how-to/run-stage-1.md) |
| Dev setup, tests, extending rules/patterns/ADRs | [`docs/how-to/develop-and-test.md`](docs/how-to/develop-and-test.md) |
| Week 1 engineering journal | [`docs/history/v1-journey-journal.md`](docs/history/v1-journey-journal.md) |

## Helpers

- `make help` - list all targets.
- `make check-docs` - verify Markdown links, heading anchors, and the `CLAUDE.md -> AGENTS.md` symlink.
- `make setup` / `make test` / `make benchmark` - `uv sync` / `uv run pytest` / 5-run planted-bug recall benchmark ([ADR 0007](docs/decisions/0007-d5-planted-bug-benchmark.md)).
- `make run-rules`, `make run-ai`, `make replay` - parameterized CLI wrappers.
