# percuss

[![CI](https://github.com/hamednourhani/percuss/actions/workflows/ci.yml/badge.svg)](https://github.com/hamednourhani/percuss/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/percuss?cacheSeconds=3600)](https://pypi.org/project/percuss/)
[![Python](https://img.shields.io/pypi/pyversions/percuss)](https://pypi.org/project/percuss/)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Storage: SQLite](https://img.shields.io/badge/storage-SQLite-003B57?logo=sqlite&logoColor=white)](docs/reference/cli.md)
[![Last commit](https://img.shields.io/github/last-commit/hamednourhani/percuss)](https://github.com/hamednourhani/percuss/commits/main)
[![Docs](https://img.shields.io/badge/docs-read-blue)](docs/README.md)

**Find the valid HTTP requests and conditions that break your API.**

`percuss` is a hypothesis-driven failure finder for local HTTP services. It reads your OpenAPI contract and a plain-text latency/error contract (`LIMITS.md`), plans targeted stress probes (`single`, `ramp`, `burst`, `sequence`, `mixed`, `soak`, `workload`), confirms suspected breaks *before* resetting state, and writes an honest SQLite-backed report with standalone JSON reproducers.

Load generators blindly bombard one endpoint and fuzzers look for invalid input `500`s. Percuss focuses on **valid schema-conforming requests and realistic workflows** — resource leaks, quadratic array scaling, concurrency races, deadlocks, wildcard backtracking, and state-machine bugs — while enforcing hard blast-radius safety caps in code.

**[Install](docs/start/install.md)** | **[Quick start: a free run in 5 minutes](docs/start/quickstart.md)** | **[All docs](docs/README.md)**

> [!WARNING]
> **Disposable local targets only.** Percuss sends heavy load, oversized valid arrays, concurrent bursts, and calls your `--reset` shell command after confirmed failures and between hypotheses. Run it strictly against local throwaway instances (`localhost` / `127.0.0.1`), never production or shared staging environments.

## The question it answers

*Does a normal client following my OpenAPI spec trigger a crash, hang, `5xx`, or latency SLA violation under scale, concurrency, workflow order, or repeated use?*

```mermaid
flowchart LR
    IN["openapi.json + LIMITS.md<br/>+ local --url + --reset"] --> PF["Preflight (D6)<br/>1 normal request per route"]
    PF --> RULES["17 YAML Rules + patterns.yaml<br/>protected cheap sweep first"]
    PF -.-> AI["Optional LLM Planner<br/>broad plan & bisection"]
    RULES --> RUN["Score, run &amp; confirm<br/>before reset (D16)"]
    AI -.-> RUN
    RUN --> OUT["report.md + reproducers/*.json<br/>+ resumable run.sqlite"]
```

## How it works

```mermaid
flowchart TB
    subgraph inputs["You provide"]
        SC["openapi.json: endpoints &amp; schemas"]
        LM["LIMITS.md: crash / hang / error / slow thresholds"]
        RS["--url + --reset: local service &amp; clean-state hook"]
    end
    SC --> ST["percuss run<br/>preflight + protected cheap checks + scored queue"]
    LM --> ST
    RS --> ST
    ST --> EX["Execute probe -> confirm WITHOUT reset -> reset"]
    EX --> RP["report.md + details.md + ledger.jsonl + reproducers/"]
    RP --> RF["percuss replay<br/>re-verify any saved reproducer on a fresh server"]
```

1. **Preflight & plan:** sends one unmodified normal request per endpoint (`D6`), optionally runs a single-batch AI fixture repair for `4xx` preflight items, generates protected cheap checks from 17 YAML-configurable rules in `rules/` and `patterns.yaml`, and optionally adds Round 1 AI hypotheses.
2. **Score & run:** runs cheap checks first in breadth-first order (`D14`), then picks heavier ideas one at a time via `ScoreRegistry` (`chance + cost + newness`), skipping settled content-hashed `case_id`s (`D17`).
3. **Confirm before resetting:** plain code evaluates `LIMITS.md` (`crash > hang > error > slow`). Any suspected break is re-tested immediately **without resetting** (`D16`) so cumulative leaks and stateful bugs confirm accurately before `--reset` runs.
4. **Persist, resume & replay:** commits every attempt, score, and AI trace immediately to `run.sqlite` (`PRAGMA synchronous=FULL`), supports safe `--resume` across interrupted runs, groups refinement children cleanly in `report.md`, and emits replayable `reproducers/*.json` files.

## What happens to each hypothesis

```mermaid
flowchart LR
    Q["Queued Hypothesis"] --> DED{"case_id<br/>already settled?"}
    DED -- "Yes" --> SK["Skipped (duplicate)"]
    DED -- "No" --> EX["Run Probe<br/>(single/ramp/burst/seq/mixed/soak/workload)"]
    EX --> LIM{"LIMITS.md<br/>broken?"}
    LIM -- "No" --> OK["no_bug_found / refuted<br/>(unclear retried up to 3x)"]
    LIM -- "Yes" --> CONF["Confirm WITHOUT reset<br/>(D16)"]
    CONF --> RES{"Same or compatible<br/>failure?"}
    RES -- "Yes" --> YES["CONFIRMED + reproducer.json<br/>then reset target"]
    RES -- "No" --> NO["flaky / not_confirmed<br/>then reset target"]
    YES --> POL["DeepeningPolicy<br/>(never | fixed_depth | ai_decides)"]
```

## What you get

- **Valid-input failure discovery.** Probes unbounded arrays/strings, nested lower boundaries & enum combos, `from == to` equal pairs, chained lifecycle transitions, AB/BA lock ordering deadlocks, wildcard regex backtracking, and bounded sub-resource exhaustion.
- **Confirm-before-reset (`D16`).** Never clears server state until a suspected failure is verified, preventing stateful leaks and cumulative exhaustion from disappearing mid-verification.
- **Strict safety & blind code separation.** AI outputs and server response snippets are treated as untrusted data; `localhost`/`127.0.0.1` allowlist, `follow_redirects=False`, 5 MB payload cap, request count, parallelism, soak duration, and wall-clock ceilings stay in Python (`src/percuss/safety.py`).
- **Two planners, one core.** Run non-AI baseline checks free via `--planner rules`, or add any OpenAI-compatible model (`DeepSeek`, `Gemini`, `OpenRouter`, local endpoints) via `--planner rules+ai` with keys kept strictly in your shell.
- **Resumable SQLite ledger & dual reports.** Crash-safe `run.sqlite`, live streaming `events.jsonl`, deduplicated `report.md` bug paths, full `details.md` audit trail, CSV/JSONL `percuss export`, and standalone `percuss replay`.

## What Percuss does not do

- **Not a production load tester or security vulnerability scanner.** It enforces strict local safety caps (`127.0.0.1`/`localhost`, max 2,000 requests/probe, 50 max parallel sends) and does not perform auth brute-forcing, injection exploitation, or distributed load generation.
- **Does not target remote hosts.** URLs outside `localhost` / `127.0.0.1` and HTTP redirects are refused in `safety.py`.
- **Does not prove absence of bugs.** Passing all generated probes shows no limit broke within tested bounds — not formal verification of your service.

## The parts

| Part | What it is | Where it lives |
| --- | --- | --- |
| **Inputs** | OpenAPI spec, `LIMITS.md`, local URL & `--reset` command | Passed to `percuss run` |
| **Config & rules** | Component-nested defaults & 17 toggleable built-in rules | [`percuss.yaml`](src/percuss/defaults/percuss.yaml), [`patterns.yaml`](src/percuss/defaults/patterns.yaml), [`src/percuss/rules/`](src/percuss/rules) |
| **Core engine** | Safety gate, deterministic judge, 7-kind probe runner, SQLite store | [`src/percuss/`](src/percuss) |
| **AI layer** | Optional fixture repair, Round 1 broad plan & deepening reviewer | [`ai_contract.py`](src/percuss/ai_contract.py), [`policy/`](src/percuss/policy) |
| **Artifacts** | Resumable DB, events stream, dual markdown reports, JSON reproducers | `--out` directory (default `runs/<id>`) |

For module isolation and where AI sits inside the architecture, see [Architecture Overview](docs/architecture/overview.md).

## Start here

| | |
| --- | --- |
| **Get started** | [Install](docs/start/install.md) · [Quick start (5 min, free)](docs/start/quickstart.md) |
| **How-to guides** | [Run with AI or replay](docs/how-to/run-stage-1.md) · [Develop & test](docs/how-to/develop-and-test.md) |
| **Reference** | [CLI & outputs](docs/reference/cli.md) · [Formats, DSL & rules](docs/reference/formats.md) · [Judge & safety](docs/reference/judge-and-safety.md) · [Glossary](docs/GLOSSARY.md) |
| **Design & evaluation** | [Architecture overview](docs/architecture/overview.md) · [ADRs (0001–0020)](docs/decisions/README.md) · [Staged plan](docs/roadmap/staged-plan.md) · [Backlog](docs/roadmap/backlog.md) · [v1 journey journal](docs/history/v1-journey-journal.md) |

## Contributing

Start with [CONTRIBUTING.md](CONTRIBUTING.md) and [AGENTS.md](AGENTS.md): setup, architecture guardrails, `./scripts/check.sh`, and docs verification (`make check-docs`). Notable changes live in [CHANGELOG.md](CHANGELOG.md).

## License

MIT. See [LICENSE](LICENSE).
