# Install

This page gets `percuss` onto your machine and checks that the CLI works.

## Requirements

| Requirement | Why | Check |
| --- | --- | --- |
| Python 3.12+ | Percuss targets Python 3.12+ | `python3 --version` |
| [uv](https://docs.astral.sh/uv/) (recommended for cloning) | Manages the locked environment cleanly | `uv --version` |

## Install options

**From a clone (recommended for running the local quick start, tests, and benchmarks):**

```bash
git clone https://github.com/hamednourhani/percuss.git
cd percuss
uv sync
```

Either activate `.venv` once per terminal (`source .venv/bin/activate`) or prefix commands with `uv run percuss ...`.

**With pip or uv tool (once released on PyPI):**

```bash
pip install percuss
# or
uv tool install percuss
```

## Verify the CLI

```bash
uv run percuss --help
```

It prints the four top-level subcommands:

- `run` — plan, probe, judge, confirm, record, and report
- `replay` — replay a standalone `reproducers/*.json` file on a fresh service
- `export` — export `run.sqlite` to JSONL and CSV (read-only)
- `report` — rebuild `ledger.jsonl`, `report.md`, and `details.md` from `run.sqlite`

Next: try the [5-minute free quick start](quickstart.md) with zero API keys.
