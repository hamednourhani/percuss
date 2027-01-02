# <img src="https://raw.githubusercontent.com/hamednourhani/percuss/main/assets/logo.png" width="32" height="32" align="absmiddle" alt=""> Percuss

[![CI](https://github.com/hamednourhani/percuss/actions/workflows/ci.yml/badge.svg)](https://github.com/hamednourhani/percuss/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/percuss?include_prereleases&cacheSeconds=3600)](https://pypi.org/project/percuss/)
[![Python](https://img.shields.io/badge/python-3.12%2B-blue)](https://github.com/hamednourhani/percuss/blob/main/pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://github.com/hamednourhani/percuss/blob/main/LICENSE)
[![Status: alpha](https://img.shields.io/badge/status-alpha-orange)](https://github.com/hamednourhani/percuss/blob/main/CHANGELOG.md)
[![Last commit](https://img.shields.io/github/last-commit/hamednourhani/percuss)](https://github.com/hamednourhani/percuss/commits/main)
[![Docs](https://img.shields.io/badge/docs-read-blue)](https://github.com/hamednourhani/percuss/blob/main/docs/README.md)

**Explore how your service actually behaves under valid stress - latency, scaling limits, bottlenecks, and hidden faults.**

You give `percuss` an API schema and say what counts as broken. Rules find where to look, an AI model can take it further, and plain code confirms what breaks and hands you a file that reproduces it.

> **Alpha.** Use it only on a throwaway service on your own machine. It sends heavy load and runs your reset command.

**[Install](https://github.com/hamednourhani/percuss/blob/main/docs/start/install.md)** | **[Quick start: 5 minutes, no AI key](https://github.com/hamednourhani/percuss/blob/main/docs/start/quickstart.md)** | **[All docs](https://github.com/hamednourhani/percuss/blob/main/docs/README.md)**

## What a run looks like

A [small demo service](https://github.com/hamednourhani/percuss/blob/main/docs/start/quickstart.md) with a weak point in `POST /items` (output trimmed):

```text
pattern-001 (pattern/ramp) POST /items
  size=10:  req=1 status={'200': 1} med=5.2ms
  size=100: req=5 status={'200': 5} med=164.8ms
  confirmation (without reset): broke_again=True (slow)
  -> CONFIRMED (1.72s): slow: median of 5 sends was 0.165s (> 0.120s)
pattern-002 (pattern/burst) POST /items
  -> NOT_FOUND (0.09s): no limit broken within tested bounds
rule-003 (rule/burst) POST /items
  -> NOT_FOUND (0.57s): no limit broken within tested bounds
...
Done in 8.94s: req=2227 verdicts={'confirmed': 1, 'not_found': 4}
```

The report lists each finding:

| Finding | Endpoint | Family | Stress axis | Reproducer |
| --- | --- | --- | --- | --- |
| `F1` | `POST /items` | latency | size of `items` | `reproducers/pattern-001.json` |

And you can check it again on a fresh service:

```text
$ percuss replay --url http://127.0.0.1:8000 --limits LIMITS.md \
    --reproducer runs/quickstart/reproducers/pattern-001.json
REPRODUCED (slow): slow: median of 5 sends was 0.164s (> 0.120s)
```

## Run it on your service

```bash
pip install percuss     # Python 3.12+
```

`LIMITS.md` says what counts as broken:

```markdown
- error: any HTTP 5xx
- hang: request timeout 10 s
- slow: median of 5 sends over 500 ms
```

```bash
percuss run \
  --schema openapi.json \
  --limits LIMITS.md \
  --url http://127.0.0.1:8000 \
  --reset "curl -fsS -X POST http://127.0.0.1:8000/reset" \
  --planner rules \
  --out runs/first
```

`--reset` is any command that puts the service back into a clean state. `--planner rules` needs no AI; [`rules+ai`](https://github.com/hamednourhani/percuss/blob/main/docs/how-to/run.md) lets a model propose more tests, and sends schema details and error excerpts to that provider.

## Good to know

- HTTP with an OpenAPI schema, on `localhost` or `127.0.0.1`. No source code needed.
- No authentication or custom headers yet.
- It finds *what* breaks, not *why*. It reads no logs or metrics.
- "Not found" means nothing broke within what was tried.

On [a sample target](https://github.com/hamednourhani/percuss-targets) with 13 planted faults, a run with AI found all 13 (18 findings, 5 duplicates, none false). Percuss was tuned on that target, so this is not proof for yours.

**Planned:** more protocols, telemetry signals, and advice on likely causes.

[Contributing](https://github.com/hamednourhani/percuss/blob/main/CONTRIBUTING.md) - [Security](https://github.com/hamednourhani/percuss/blob/main/SECURITY.md) - [MIT license](https://github.com/hamednourhani/percuss/blob/main/LICENSE)
