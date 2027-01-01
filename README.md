# Percuss

Percuss tests a live local HTTP service to find **valid inputs and conditions** that break it (`crash`, `hang`, `5xx`, or `slow`). Load generators and fuzzers already exist; Percuss focuses on deciding where to look, enforcing hard safety limits in code, and keeping an honest, replayable record of what was tried.

**Current status:** ADRs [0001](docs/decisions/0001-stage-1-foundation.md)–[0018](docs/decisions/0018-eval3-iteration-3-remaining-faults.md) are implemented and tested locally against mocks, stubs, `tests/sample_service.py`, and the 12-pair `tests/benchmark_service.py` harness (`12/12` planted bugs detected, `0` healthy-twin false positives), with component-nested `percuss.yaml` configuration, 17 YAML-configurable built-in rules, and `percuss report` crash recovery. Deferred items live in the [Backlog](docs/roadmap/backlog.md).

## How it works

1. **Preflight & plan:** sends one unmodified baseline request per endpoint (`D6`), optionally runs a single-batch AI fixture repair (`fixture-repair-v1`, [ADR 0008](docs/decisions/0008-d6-ai-fixture-repair.md)) for `4xx` preflight failures, generates protected cheap checks from 17 YAML-configurable rules in `rules/` and `patterns.yaml`, and optionally adds Round 1 AI ideas (saving full prompt/response traces immediately, `D3`).
2. **Score & run:** runs cheap checks first in breadth-first order (`D14`), then picks waiting ideas one at a time via plain-code `ScoreRegistry` (`chance + cost + newness`, `D8`/`D12`/`D13`), skipping settled content-hashed `case_id`s (`D17`). Executes 7 probe kinds (`single`, `ramp`, `burst`, `sequence`, `mixed`, `soak`, `workload` with `setup`, `save_collect`, and `{j}` element indexing — [ADR 0011](docs/decisions/0011-d10-unified-probe-language.md)) under hard safety caps.
3. **Judge & confirm:** plain code evaluates limits. Any failure is re-tested immediately **without reset first** (`D16`); compatible breaks become `confirmed` (disclosed as `without reset`), then the service resets before the next test. Pluggable deepening policies (`never`, `fixed_depth`, `ai_decides`, `D21`) explore or narrow down confirmed bugs.
4. **Persist, resume & report:** commits every transition to per-run `run.sqlite` (`PRAGMA synchronous=FULL`, `D19`, [ADR 0014](docs/decisions/0014-runtime-durability-and-recovery.md)) inside an immutable, locked folder (`D23`), streams `events.jsonl` and `stderr`, resumes cleanly via `--resume` (guarded by input, config, and code SHA-256 fingerprints), exports JSONL/CSV via `percuss export`, rebuilds reports after crashes via `percuss report <run-dir>`, and renders `report.md` (with exact-match grouped findings per [ADR 0010](docs/decisions/0010-d9-finding-grouping.md) and root-to-leaf bug paths), `details.md`, and `ledger.jsonl` strictly from `run.sqlite`.

See [Architecture Overview](docs/architecture/overview.md) for the full diagram and module isolation map.

## How to use

> **Note:** Run `make setup` once to install dependencies with `uv`, then invoke `uv run percuss ...` (or the `make` wrappers below). Full flag list lives in [CLI Reference](docs/reference/cli.md).

### 1. Setup & verify

```bash
make setup        # install dependencies with uv
make test         # run tests against mocks/stubs and tests/sample_service.py
make benchmark    # run 5-run 12-pair planted-bug recall benchmark (tests/benchmark_service.py)
make check-docs   # verify Markdown links, heading anchors, and CLAUDE.md symlink
make help         # list all Makefile helper targets
```

### 2. Run the non-AI baseline (`--planner rules`)

```bash
percuss run \
  --schema openapi.json \
  --limits LIMITS.md \
  --url http://localhost:8000 \
  --reset "curl -fsS -X POST http://localhost:8000/reset" \
  --reset-timeout 60 \
  --planner rules \
  --out runs/001
```

### 3. Run with an OpenAI-compatible AI (`--planner rules+ai`)

Export your API key in your shell and pass the **environment variable name** with `--api-key-env` (keys are never written to outputs):

```bash
export DEEPSEEK_API_KEY="your-key"

percuss run \
  --schema openapi.json \
  --limits LIMITS.md \
  --url http://localhost:8000 \
  --reset "curl -fsS -X POST http://localhost:8000/reset" \
  --reset-timeout 60 \
  --planner rules+ai \
  --api-base-url https://api.deepseek.com/v1 \
  --api-key-env DEEPSEEK_API_KEY \
  --model deepseek-flash \
  --out runs/002
```

For **Gemini**, **OpenRouter**, env var fallbacks (`PERCUSS_API_BASE_URL`, `PERCUSS_API_KEY_ENV`, `PERCUSS_MODEL`), and `make run-rules` / `make run-ai` wrappers, see [Run Stage 1](docs/how-to/run-stage-1.md).

### 4. Watch live & inspect outputs

Stream structured events during a run:

```bash
tail -f runs/002/events.jsonl
```

Output directory layout (`--out`, or `<out>/<name>-<n>` when `--name` is set; never overwrites existing runs):

- `run.sqlite` / `run.lock` — single source of truth for state, scores, traces & resume (plus single-process lock)
- `inputs/` — snapshot of `openapi.json`, `LIMITS.md`, `patterns.yaml`, `percuss.yaml`, and optional `scoring.yaml` (never API keys)
- `events.jsonl` — live, line-flushed telemetry for every preflight, reset, probe step, confirmation, and verdict
- `ledger.jsonl` — readable ledger rendered from `run.sqlite` (includes `disposition` records)
- `report.md` — concise summary with exact-match grouped confirmed findings, root-to-leaf bug path trees, and confirmed reproducers (rebuildable via `percuss report <run-dir>`)
- `details.md` — full analysis report (time split, all idea dispositions/scores, policy decisions, AI traces)
- `reproducers/hyp-*.json` — one standalone reproducer file per `confirmed` failure
- `exports/` — JSONL + CSV exports written by `percuss export <run-dir>`

### 5. Replay a reproducer on a fresh service

```bash
percuss replay \
  --url http://localhost:8000 \
  --limits LIMITS.md \
  --reproducer runs/002/reproducers/hyp-001.json
```

## Safety

Percuss enforces all safety limits in code (never only in prompts): `localhost` / `127.0.0.1` only, `follow_redirects=False`, and hard caps on payload size, request count, concurrency, sequence length, and total run time. Planning volume (`max_hypotheses`) is configurable in `percuss.yaml` under `planning.max_hypotheses` ([ADR 0009](docs/decisions/0009-d7-component-config-yaml.md)). Exact limits and verdict rules live in [Judge & Safety](docs/reference/judge-and-safety.md).

## Documentation

Start at [`docs/README.md`](docs/README.md):

| Section | Links |
| --- | --- |
| **Architecture** | [Overview](docs/architecture/overview.md) · [Stage 1 Blueprint](docs/architecture/stage-1.md) · [Stage 2 Blueprint](docs/architecture/stage-2.md) |
| **Decisions** | [ADRs (0001–0018)](docs/decisions/README.md) · [0001](docs/decisions/0001-stage-1-foundation.md) · [0005](docs/decisions/0005-resumable-scored-engine.md) · [0009](docs/decisions/0009-d7-component-config-yaml.md) · [0011](docs/decisions/0011-d10-unified-probe-language.md) · [0013](docs/decisions/0013-coverage-probe-upgrades-and-m1.md) · [0017](docs/decisions/0017-setup-attribution-and-grouping-fixes.md) · [0018](docs/decisions/0018-eval3-iteration-3-remaining-faults.md) |
| **Roadmap** | [Staged Plan](docs/roadmap/staged-plan.md) · [Backlog](docs/roadmap/backlog.md) |
| **Reference** | [CLI](docs/reference/cli.md) · [Formats & Schemas](docs/reference/formats.md) · [Judge & Safety](docs/reference/judge-and-safety.md) |
| **How-to** | [Run Stage 1](docs/how-to/run-stage-1.md) · [Develop & Test](docs/how-to/develop-and-test.md) |
| **History** | [`docs/history/`](docs/history/) |

Agent instructions live in [`AGENTS.md`](AGENTS.md) ([`CLAUDE.md`](CLAUDE.md) is a symlink to it).
