# Install

This page gets `percuss` onto your machine and checks that the CLI works.

## Requirements

| Requirement | Why | Check |
| --- | --- | --- |
| Python 3.12+ | Percuss targets Python 3.12+ | `python3 --version` |

## Install from PyPI

```bash
pip install percuss
# or, with uv
uv tool install percuss
```

Percuss is in alpha, so things can still change between versions.

## Install from a clone

Use a clone for the quick start, the tests and the benchmarks. It needs [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/hamednourhani/percuss.git
cd percuss
uv sync
```

Then activate `.venv` (`source .venv/bin/activate`) or prefix commands with `uv run`.

## Verify the CLI

```bash
percuss --help        # installed from PyPI
uv run percuss --help # from a clone
```

It prints the four top-level subcommands:

- `run` - plan, probe, judge, confirm, record, and report
- `replay` - replay a standalone `reproducers/*.json` file on a fresh service
- `export` - export `run.sqlite` to JSONL and CSV (read-only)
- `report` - rebuild `ledger.jsonl`, `report.md`, and `details.md` from `run.sqlite`

Next: the [5-minute quick start](quickstart.md) needs a clone and no API key.
