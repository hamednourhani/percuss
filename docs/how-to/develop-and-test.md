# How to Develop & Test

## 1. Blind Stage 1 rule

Build and finalize Stage 1 using **only** mocks, stubs (`tests/fake_ai.py`), `tests/sample_service.py`, and `tests/benchmark_service.py`. Do not read target service source code or run Docker inside tests. Run against real services externally once Stage 1 is built (see [ADR 0001](../decisions/0001-stage-1-foundation.md)).

## 2. Environment & test commands

```bash
make setup       # uv sync
make test        # uv run pytest
./scripts/check.sh   # docs, tests and install smoke check (what CI runs)
make benchmark   # 5-run planted-bug recall benchmark (tests/benchmark_service.py)
make check-docs  # verify docs links, anchors, and CLAUDE.md symlink
```

`make benchmark` spins up fresh in-process `tests/benchmark_service.py` instances (12 planted bugs, each paired with an identical healthy twin), reports per-bug hit rate, median/mean/union recall, and exits non-zero if any healthy twin records a confirmed false positive (see [ADR 0007](../decisions/0007-d5-planted-bug-benchmark.md)).

`make check-docs` works immediately with Python 3 stdlib (zero extra dependencies).

## 3. Keeping modules isolated

Follow the boundaries in [Architecture Overview](../architecture/overview.md#module-isolation):
- Keep `judge.py`, `safety.py`, `template.py`, `config.py`, `fixture_repair.py`, `grouping.py`, `rules/`, and `scoring/` pure (no network I/O).
- Pass data between modules via dataclasses in `models.py`.
- Keep provider-specific HTTP code inside `ai_planner.py`.

## 4. Extending Percuss

- **Add a decision:** copy the template in [decisions/README.md](../decisions/README.md) into `docs/decisions/NNNN-title.md` and link it from the index.
- **Add a deferred idea:** append a row with a clear trigger to [roadmap/backlog.md](../roadmap/backlog.md).
- **Add a scoring component or adjust weights (`D12`):** implement a `ScoreComponent` returning `(1..5, reason)` and register it on `ScoreRegistry`, or pass `--scoring-config <file.yaml|json>` to adjust weights/enable flags with no code change.
- **Add a deepening policy (`D21`):** implement `DeepeningPolicy` inside `src/percuss/policy/` and wire its name in `create_policy(...)`.
- **Configure or toggle built-in rules (`D7` / `ADR 0012`):** pass `--config <file.yaml>` (or put a `percuss.yaml` in the folder you run from; built-in defaults live in `src/percuss/defaults/`) using `rules.enabled.<rule-id>` and `rules.settings.<rule-id>`. New configurable rules should implement `with_settings(dict)` so tuning stays outside core loops.
- **Rebuild reports after a crash (`M3`):** run `percuss report <run-dir>` to regenerate `ledger.jsonl`, `report.md`, and `details.md` strictly from `run.sqlite` ([ADR 0014](../decisions/0014-runtime-durability-and-recovery.md)).
- **Add a schema rule or pattern:** document it in [reference/formats.md](../reference/formats.md#7-deterministic-rules-rules-package--patternsyaml) in the same change.
- **Change a CLI flag or output schema:** update [reference/cli.md](../reference/cli.md) or [reference/formats.md](../reference/formats.md) first or in the same commit.

## 5. Docs check before every commit

Run `make check-docs` after any doc edit. It fails if:
- `CLAUDE.md` is missing or not a symlink to `AGENTS.md`.
- Any relative Markdown link in `README.md`, `AGENTS.md`, or `docs/**/*.md` points to a missing file or heading anchor.
