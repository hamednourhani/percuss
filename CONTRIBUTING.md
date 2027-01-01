# Contributing to `percuss`

Thank you for helping improve `percuss`. Please read [AGENTS.md](AGENTS.md) as well - it defines the repo architecture guardrails and docs-first rules.

## Local Setup

You need Python 3.12+ and [uv](https://docs.astral.sh/uv/):

```bash
git clone https://github.com/hamednourhani/percuss.git
cd percuss
uv sync
```

## Development Rules

- **Follow the architecture and ADRs:** Read [docs/architecture/overview.md](docs/architecture/overview.md) and [docs/decisions/README.md](docs/decisions/README.md) before changing core loops or schemas. Keep safety limits strictly in `src/percuss/safety.py` and keep rules (`rules/`), scoring (`scoring/`), and deepening policies (`policy/`) pluggable and config-driven (`percuss.yaml`).
- **Stay blind in tests and development:** Develop and test solely against mocks, stubs (`tests/fake_ai.py`), `tests/sample_service.py`, and `tests/benchmark_service.py`. Never introduce target-specific logic or Docker dependencies into tests.
- **Cover changes with tests:** Add or update unit, integration, or regression tests alongside code changes, and verify the internal 12-pair benchmark (`make benchmark`) keeps `0` healthy-twin false positives when modifying rules or judging.
- **Keep docs synchronized:** Update the single owning file in `docs/` (and verify with `make check-docs`) whenever CLI flags, config defaults, schemas, or ADRs change.
- **Hygiene:** Never commit API keys, secrets, target source code, or local `runs/` outputs.

## Pull Request Workflow

1. Create a focused branch off `main`.
2. Run the verification gate locally before pushing:
   ```bash
   ./scripts/check.sh
   ```
   This runs `make check-docs` and the full `uv run pytest -q` test suite.
3. Open a pull request against `main`. CI (`check` and `pip-audit`) must pass before merge.
4. Keep PR descriptions concise with what changed and how you verified it.
