# Contributing to `percuss`

Thank you for helping improve `percuss`. Please read [AGENTS.md](AGENTS.md) as well - it defines the architecture guardrails and documentation rules.

## Local Setup

You need Python 3.12+:

```bash
git clone https://github.com/hamednourhani/percuss.git
cd percuss
python3 -m venv .venv && source .venv/bin/activate
pip install -e . pytest
```

## Development Rules

- **Follow the architecture and decisions:** Read [docs/architecture/overview.md](docs/architecture/overview.md) and [docs/decisions/README.md](docs/decisions/README.md) before changing core loops or schemas. Keep safety limits strictly in `src/percuss/safety.py` and keep rules (`rules/`), scoring (`scoring/`), and deepening policies (`policy/`) pluggable and config-driven (`percuss.yaml`).
- **Test only inside the repository:** use `tests/fake_ai.py`, `tests/sample_service.py` and `tests/benchmark_service.py`. No target-specific logic and no Docker.
- **Cover changes with tests:** Add or update unit, integration, or regression tests alongside code changes, and verify the internal 12-pair benchmark (`python scripts/run_benchmark.py`) keeps `0` healthy-twin false positives when modifying rules or judging.
- **Keep docs synchronized:** Update the single owning file in `docs/` (and verify with `python scripts/check_docs.py`) whenever CLI flags, config defaults, schemas, or ADRs change.
- **Hygiene:** Never commit API keys, secrets, target source code, or local `runs/` outputs.

## Pull Request Workflow

1. Create a focused branch off `main`.
2. Run the verification gate locally before pushing:
   ```bash
   python scripts/check_docs.py
   pytest
   ```
3. Open a pull request against `main`. The CI `check` job (docs, tests, install check and dependency audit) must pass before merge.
4. Keep PR descriptions concise with what changed and how you verified it.
