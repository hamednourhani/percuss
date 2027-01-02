# Percuss Agent Guide

Percuss is a service behavior explorer: rules and AI propose tests, plain code runs and judges them. The current version tests local HTTP services described by OpenAPI. Start with the [Architecture Overview](docs/architecture/overview.md).

## Guardrails

- **Test only inside the repository:** use `tests/fake_ai.py`, `tests/sample_service.py` and `tests/benchmark_service.py`. Keep external target services, Docker and target-specific logic out of development and tests.
- **Keep safety caps in code:** enforce the host allowlist (`localhost`/`127.0.0.1`), `follow_redirects=False` and fixed budgets inside `safety.py` and `runner.py`.
- **Keep modules isolated:** exchange plain dataclasses via `models.py` so any module can be replaced.
- **Treat AI output as untrusted data:** validate schema, paths, methods, probe kinds and budgets before execution; drop invalid entries with a logged reason.
- **Stream observability live:** flush `stderr` progress and every line of `events.jsonl` and `ledger.jsonl` during runs.
- **Stay extensible:** keep rules, scoring, deepening policies, storage and telemetry pluggable and configured, not hardcoded into core loops.
- **Keep a small, tested core:** `models.py`, `safety.py`, `judge.py`, `runner.py` and `orchestrator.py`.
- **Use plain hyphens:** never write long dashes (em or en dashes) in docs, code, comments, commit messages or PR text. Use `-`, and replace any you find in text you edit.

## Documentation

- Each fact has one home. Update the owning file and link to it instead of duplicating.
- Update docs in the same change as behavior, flags, schemas or decisions.
- Docs describe how Percuss works today. Keep working notes, run results and plans out of this repository.
- Finish with `python scripts/check_docs.py` passing, and keep `CLAUDE.md` a symlink to `AGENTS.md`.

## Where to look

| When working on... | Open |
| --- | --- |
| Flow, module boundaries, observability | [`docs/architecture/overview.md`](docs/architecture/overview.md) |
| A design decision | [`docs/decisions/README.md`](docs/decisions/README.md) |
| CLI flags, output files | [`docs/reference/cli.md`](docs/reference/cli.md) |
| File formats, probe language, rules, AI JSON | [`docs/reference/formats.md`](docs/reference/formats.md) |
| Safety limits, verdicts | [`docs/reference/judge-and-safety.md`](docs/reference/judge-and-safety.md) |
| Running | [`docs/how-to/run.md`](docs/how-to/run.md) |
| Tests and extending | [`docs/how-to/develop-and-test.md`](docs/how-to/develop-and-test.md) |
