# Percuss

[![CI](https://github.com/hamednourhani/percuss/actions/workflows/ci.yml/badge.svg)](https://github.com/hamednourhani/percuss/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/percuss?include_prereleases&cacheSeconds=3600)](https://pypi.org/project/percuss/)
[![Python](https://img.shields.io/badge/python-3.12%2B-blue)](https://github.com/hamednourhani/percuss/blob/main/pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://github.com/hamednourhani/percuss/blob/main/LICENSE)
[![Status: alpha](https://img.shields.io/badge/status-alpha-orange)](https://github.com/hamednourhani/percuss/blob/main/CHANGELOG.md)
[![Last commit](https://img.shields.io/github/last-commit/hamednourhani/percuss)](https://github.com/hamednourhani/percuss/commits/main)
[![Docs](https://img.shields.io/badge/docs-read-blue)](https://github.com/hamednourhani/percuss/blob/main/docs/README.md)

**Explore how your service actually behaves under valid stress - latency, scaling limits, bottlenecks, and hidden faults.**

`percuss` is a hypothesis-driven service stress & behavior explorer. Through valid interactions and targeted stress probes (`single`, `ramp`, `burst`, `sequence`, `mixed`, `soak`, `workload`), it maps latency curves, error rates, scaling behavior, bottlenecks, and hidden internal faults against a plain-text contract (`LIMITS.md`), confirms suspected breaks *before* resetting state, and writes an honest SQLite-backed report with standalone JSON reproducers.

Load generators blindly bombard one endpoint and fuzzers look for invalid input `500`s. Percuss focuses on **valid contract-conforming interactions and realistic workflows** - resource leaks, quadratic array scaling, concurrency races, deadlocks, wildcard backtracking, and state-machine bugs - while enforcing hard blast-radius safety caps in code. **The current version ships with the HTTP/OpenAPI adapter and local-first safety defaults (`localhost` / `127.0.0.1`), built on modular seams for broader service types, targets, and telemetry signals.**

The name is the method: tap the surface and learn what is inside.

**[Install](https://github.com/hamednourhani/percuss/blob/main/docs/start/install.md)** | **[Quick start: 5 minutes, no AI key](https://github.com/hamednourhani/percuss/blob/main/docs/start/quickstart.md)** | **[All docs](https://github.com/hamednourhani/percuss/blob/main/docs/README.md)**

> **Alpha.** Use it only on a throwaway service on your own machine. It sends heavy load and runs your reset command.

## Today and where it is going

| Stage | What it means | Status |
| --- | --- | --- |
| **Find the behavior** | Probe a service and confirm what is slow, failing or hanging | **Works today** |
| **Reach more services** | gRPC, GraphQL, message queues, APIs that are only partly known | Planned |
| **Match signals with telemetry** | Connect each finding with metrics, logs and traces | Planned |
| **Explain and advise** | Likely causes and what to improve first | Planned |

**What the alpha needs:** an HTTP API with an OpenAPI schema, running on `localhost` or `127.0.0.1`. That is the first connector, not the limit of the idea.

| You give it | What it is |
| --- | --- |
| `openapi.json` | The API schema |
| `LIMITS.md` | What counts as broken, for example "slower than 1 second" |
| `--url` | The running service |
| `--reset` | A shell command that puts it back into a clean state |

No source code is needed.

## Install

Requires Python 3.12 or newer.

```bash
pip install percuss
```

## Run

Say what counts as broken in `LIMITS.md`:

```markdown
- error: any HTTP 5xx
- hang: request timeout 10 s
- slow: median of 5 sends over 500 ms
```

Then point Percuss at your service:

```bash
percuss run \
  --schema openapi.json \
  --limits LIMITS.md \
  --url http://127.0.0.1:8000 \
  --reset "curl -fsS -X POST http://127.0.0.1:8000/reset" \
  --planner rules \
  --out runs/first
```

`--planner rules` needs no AI and no API key. To let an AI model propose more tests, use `--planner rules+ai` with any OpenAI-compatible provider: see [how to run with AI](https://github.com/hamednourhani/percuss/blob/main/docs/how-to/run.md).

No service at hand? The [5-minute quick start](https://github.com/hamednourhani/percuss/blob/main/docs/start/quickstart.md) includes a small service to try it on.

## What you get

`runs/first/report.md` summarizes the run and lists what was confirmed. From the quick start:

| Finding | Endpoint | Family | Stress axis |
| --- | --- | --- | --- |
| F1 | `POST /items` | latency | size of `items` |

Replaying its reproducer against a fresh service:

```text
REPRODUCED (slow): slow: median of 5 sends was 0.164s (> 0.120s)
```

With `rules+ai`, a summary of your schema, `LIMITS.md`, results and short error excerpts are sent to the AI provider.

The run folder also records everything that was tried: status counts, response times, and what did **not** break, with the bounds tested. An interrupted run can be resumed.

## How a run works

1. **Baseline:** one normal call per route.
2. **Cheap checks first:** light probes from rules over your schema and a list of known failure patterns.
3. **Then heavier ideas,** one at a time, including AI ideas if enabled.
4. **Confirm, then reset:** a suspected problem is retested before state is wiped, so leaks and state bugs survive their own check.

Probes come in seven shapes: single request, growing size, burst, ordered sequence, mixed reads and writes, sustained load, and several clients with their own scripts. Plain code sends every request and gives every verdict; AI suggestions are validated before they run.

## What it does not do yet

- It does not explain *why* something is slow, or say what to change.
- It reads no logs, metrics or traces.
- It speaks HTTP only, and needs the schema.
- It sends no authentication or other custom headers, so the service under test must not require them.
- It does not contact remote hosts or follow redirects.
- It is not for production or shared systems, and it is not a security scanner.
- A quiet run means no limit broke within what was tried, not that there is no problem.

## What has been measured

On [parcel-shipping](https://github.com/hamednourhani/percuss-targets), a sample target with 13 planted faults, a run with an AI model found all 13. It reported 18 findings, 5 of them duplicates, none false.

Percuss was tuned while testing against this target, so this is **not** proof that it does as well on your service.

## Documentation

- [Install](https://github.com/hamednourhani/percuss/blob/main/docs/start/install.md) and [quick start](https://github.com/hamednourhani/percuss/blob/main/docs/start/quickstart.md)
- [Command line and output files](https://github.com/hamednourhani/percuss/blob/main/docs/reference/cli.md)
- [Safety limits and verdicts](https://github.com/hamednourhani/percuss/blob/main/docs/reference/judge-and-safety.md)
- [Architecture](https://github.com/hamednourhani/percuss/blob/main/docs/architecture/overview.md)
- [All documentation](https://github.com/hamednourhani/percuss/blob/main/docs/README.md)

## Contributing and license

See [CONTRIBUTING.md](https://github.com/hamednourhani/percuss/blob/main/CONTRIBUTING.md). Report security problems as described in [SECURITY.md](https://github.com/hamednourhani/percuss/blob/main/SECURITY.md). Released under the [MIT license](https://github.com/hamednourhani/percuss/blob/main/LICENSE).
