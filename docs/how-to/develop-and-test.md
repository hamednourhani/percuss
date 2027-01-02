# How to Develop & Test

## 1. Test commands

```bash
make setup          # uv sync
make test           # uv run pytest
./scripts/check.sh  # docs, tests and install smoke check (what CI runs)
make benchmark      # planted-bug recall benchmark
make check-docs     # docs links, anchors and CLAUDE.md symlink
```

Tests use only the services inside this repository (`tests/sample_service.py`, `tests/benchmark_service.py`) and a fake AI (`tests/fake_ai.py`). No Docker and no external target.

`make benchmark` starts fresh in-process services with 12 planted bugs, each paired with a healthy twin, reports recall and exits non-zero if a healthy twin records a finding ([ADR 0008](../decisions/0008-planted-bug-benchmark.md)).

`make check-docs` needs only Python 3.

## 2. Keeping modules isolated

Follow the boundaries in [Architecture Overview](../architecture/overview.md#modules):

- Keep `judge.py`, `safety.py`, `template.py`, `config.py`, `fixture_repair.py`, `grouping.py`, `rules/` and `scoring/` free of network I/O.
- Pass data between modules with the dataclasses in `models.py`.
- Keep provider-specific HTTP code inside `ai_planner.py`.

## 3. Extending Percuss

- **Decision:** copy the template in [decisions/README.md](../decisions/README.md) and link the new record from the index.
- **Scoring component or weights:** implement a `ScoreComponent` returning `(1..5, reason)` and register it on `ScoreRegistry`, or pass `--scoring-config <file.yaml|json>`.
- **Deepening policy:** implement `DeepeningPolicy` in `src/percuss/policy/` and wire its name in `create_policy(...)`.
- **Rules:** pass `--config <file.yaml>`, or put a `percuss.yaml` in the folder you run from, using `rules.enabled.<rule-id>` and `rules.settings.<rule-id>`. A new configurable rule implements `with_settings(dict)`.
- **New rule or pattern:** document it in [Formats & Schemas](../reference/formats.md#7-deterministic-rules-rules-package--patternsyaml) in the same change.
- **CLI flag or output schema:** update [CLI Reference](../reference/cli.md) or [Formats & Schemas](../reference/formats.md) in the same change.
