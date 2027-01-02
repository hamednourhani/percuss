# Install

This page gets `percuss` onto your machine and checks that the CLI works.

## Requirements

| Requirement | Why | Check |
| --- | --- | --- |
| Python 3.12+ | Percuss targets Python 3.12+ | `python3 --version` |

## Install from PyPI

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install percuss
```

Percuss is in alpha, so things can still change between versions. On Debian or Ubuntu, `python3 -m venv` needs the `python3-venv` package.

## Install from a clone

Use a clone to change the code or run the tests:

```bash
git clone https://github.com/hamednourhani/percuss.git
cd percuss
python3 -m venv .venv && source .venv/bin/activate
pip install -e . pytest
```

## Verify the CLI

```bash
percuss --help
```

It prints the four top-level subcommands:

- `run` - plan, probe, judge, confirm, record, and report
- `replay` - replay a standalone `reproducers/*.json` file on a fresh service
- `export` - export `run.sqlite` to JSONL and CSV (read-only)
- `report` - rebuild `ledger.jsonl`, `report.md`, and `details.md` from `run.sqlite`

Next: the [5-minute quick start](quickstart.md), no API key needed.
