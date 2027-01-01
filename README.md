# Percuss

[![CI](https://github.com/hamednourhani/percuss/actions/workflows/ci.yml/badge.svg)](https://github.com/hamednourhani/percuss/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/percuss?include_prereleases&cacheSeconds=3600)](https://pypi.org/project/percuss/)
[![Python](https://img.shields.io/badge/python-3.12%2B-blue)](https://github.com/hamednourhani/percuss/blob/main/pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://github.com/hamednourhani/percuss/blob/main/LICENSE)

**Tap the surface. Learn what's inside.**

Percuss sends valid requests to a running HTTP API and finds the ones that make it **crash, hang, return `5xx` or get slow**. Every confirmed finding comes with a file you can replay.

> **Alpha.** Run it only against a local service you can throw away. It sends heavy load and runs your reset command.

## Why

A request can follow your API schema exactly and still break the service: an array of 10,000 items, a wide date range with a small step, two writes at the same moment, the same action repeated 200 times. Percuss looks for those.

It needs no source code, only:

| You give it | What it is |
| --- | --- |
| `openapi.json` | Your API schema |
| `LIMITS.md` | What counts as broken, for example "slower than 1 second" |
| `--url` | The running service, on `localhost` or `127.0.0.1` |
| `--reset` | A shell command that puts the service back into a clean state |

## Install

Requires Python 3.12 or newer.

```bash
pip install percuss
```

## Run

```bash
percuss run \
  --schema openapi.json \
  --limits LIMITS.md \
  --url http://127.0.0.1:8000 \
  --reset "curl -fsS -X POST http://127.0.0.1:8000/reset" \
  --planner rules \
  --out runs/first
```

`--planner rules` needs no AI and no API key. To let an AI model propose more tests, use `--planner rules+ai` with any OpenAI-compatible provider: see [how to run with AI](https://github.com/hamednourhani/percuss/blob/main/docs/how-to/run-stage-1.md).

No service at hand? The [5-minute quick start](https://github.com/hamednourhani/percuss/blob/main/docs/start/quickstart.md) runs against a small sample service from a clone of this repository.

## What you get

`runs/first/report.md` lists the confirmed failures. From the quick start:

| Finding | Endpoint | Family | Stress axis |
| --- | --- | --- | --- |
| F1 | `POST /items` | latency | size of `items` |

Replaying its reproducer against a fresh service:

```text
REPRODUCED (slow): slow: median of 5 sends was 0.164s (> 0.120s)
```

The run folder also holds the full record of what was tried, including what did **not** break and within which bounds. An interrupted run can be resumed.

## How it works

1. **Check** each endpoint with one normal request.
2. **Plan** tests from rules over your schema and a catalog of known failure patterns, plus AI ideas if enabled.
3. **Run** them: single requests, growing sizes, parallel bursts, ordered sequences, mixed reads and writes, and sustained load.
4. **Confirm** a failure again before resetting, so leaks and state bugs do not disappear.
5. **Report**, with one replayable reproducer per confirmed failure.

Plain code sends every request and decides every verdict. The AI only suggests what to try, and its suggestions are validated first.

## What it does not do

- It is not a load tester for production, and not a security scanner.
- It does not contact remote hosts or follow redirects.
- It does not explain *why* something is slow: it sees the service from outside only.
- It does not check whether responses are correct, only whether the service breaks a limit.
- A run with no findings does not prove there are no bugs.

## How well does it work?

Percuss was developed against [parcel-shipping](https://github.com/hamednourhani/percuss-targets), a service with 13 planted faults. With an AI planner it went from 7 to 13 of them found, over several rounds of changes driven by what it had missed. The last run reported 18 findings for those 13 faults, none of them false.

That shows what it can reach on a service it has been tuned for, **not what to expect on yours**. Testing on services it has never seen is the next step, and reports of misses are very welcome.

## Documentation

- [Install](https://github.com/hamednourhani/percuss/blob/main/docs/start/install.md) and [quick start](https://github.com/hamednourhani/percuss/blob/main/docs/start/quickstart.md)
- [Command line and output files](https://github.com/hamednourhani/percuss/blob/main/docs/reference/cli.md)
- [Safety limits and verdicts](https://github.com/hamednourhani/percuss/blob/main/docs/reference/judge-and-safety.md)
- [Architecture](https://github.com/hamednourhani/percuss/blob/main/docs/architecture/overview.md)
- [All documentation](https://github.com/hamednourhani/percuss/blob/main/docs/README.md)

## Contributing and license

See [CONTRIBUTING.md](https://github.com/hamednourhani/percuss/blob/main/CONTRIBUTING.md). Report security problems as described in [SECURITY.md](https://github.com/hamednourhani/percuss/blob/main/SECURITY.md). Released under the [MIT license](https://github.com/hamednourhani/percuss/blob/main/LICENSE).
