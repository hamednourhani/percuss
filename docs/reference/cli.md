# CLI Reference

Exact contract for Percuss commands, flags, environment fallbacks, and output layout. For runnable examples, see [Run Percuss](../how-to/run.md).

## `percuss run`

Plans, runs and judges probes, confirms failures, and writes the ledger and reports. Exits `0` when the run completes, with or without findings, and `2` on a usage or safety error. See [Run Percuss](../how-to/run.md) for a walkthrough.

```text
percuss run \
  --schema <path> \
  --limits <path> \
  --url <http://localhost:port> \
  --reset <shell-command> \
  --planner <rules|rules+ai> \
  --out <output-dir> \
  [options]
```

### Flags

| Flag | Required | Default | Env fallback | Description |
| --- | --- | --- | --- | --- |
| `--schema` | Yes (fresh run) | - | - | Path to OpenAPI JSON schema (`openapi.json`); reloaded from `inputs/` on `--resume` |
| `--limits` | Yes (fresh run) | - | - | Path to failure limits spec (`LIMITS.md`); reloaded from `inputs/` on `--resume` |
| `--url` | Yes (fresh run) | - | - | Base URL of target service (must be `localhost` or `127.0.0.1`); `--resume` refuses a different URL |
| `--reset` | Yes (fresh run) | - | - | Shell command run between tests and **after** immediate confirmation; saved for `--resume` |
| `--reset-timeout` | No | `60` | - | Max seconds to wait for `--reset` |
| `--planner` | No | `rules` | - | `rules` (no AI calls) or `rules+ai` (reloaded from saved run on `--resume`) |
| `--out` | Yes (fresh run) | - | - | Output directory (must not already contain a saved run; see `--resume`) |
| `--name` | No | - | - | Experiment name creating numbered folder `<out>/<name>-<n>` |
| `--resume` | No | - | - | Resume an existing saved run directory (`run.sqlite` + `inputs/`); other required flags are not needed; budget flags apply to the continued part |
| `--patterns` | No | bundled `patterns.yaml` | - | Path to failure-pattern catalog YAML |
| `--config` | No | bundled `percuss.yaml`, then `./percuss.yaml` | - | Path to a YAML config with sections (`planning`, `runner`, `deepening`, `ai`, `fixture_repair`, `scoring`, `rules`) |
| `--scoring-config` | No | - | - | Path to YAML/JSON scoring weights and enable flags (overrides `scoring` section in `--config`) |
| `--deepen-policy` | No | `ai_decides` (`rules+ai`) / `never` (`rules`) | - | Post-failure deepening policy: `never`, `fixed_depth`, or `ai_decides` |
| `--max-hypotheses` | No | `planning.max_hypotheses` (`20`) | - | Max ideas to run, not counting cheap checks |
| `--max-seconds` | No | `600` | - | Time budget for this invocation, including planning (clamped to `<= 1800`) |
| `--max-rounds` | No | `1` (`rules`) / `3` (`rules+ai`) | - | `1` to `3`. Higher values run the deepening policy more often, unless `--round-size` is set |
| `--round-size` | No | `max-hypotheses / max-rounds`, at least `3` | - | Ideas run between deepening policy checkpoints |
| `--max-depth` | No | `3` | - | Max branching depth |
| `--max-children` | No | `3` | - | Max child ideas per parent |
| `--max-ai-calls` | No | `6` | - | Max AI calls per invocation |
| `--max-unclear-retries` | No | `3` | - | Max retries for unclear/no-reply results |
| `--api-base-url` | For `rules+ai` | - | `PERCUSS_API_BASE_URL` | OpenAI-compatible API base URL (e.g., `https://api.deepseek.com/v1`) |
| `--api-key-env` | For `rules+ai` | - | `PERCUSS_API_KEY_ENV` | **Name** of the shell env var holding the API key (e.g., `DEEPSEEK_API_KEY`) |
| `--model` | For `rules+ai` | - | `PERCUSS_MODEL` | Model name passed in the Chat Completions request |

Percuss reads the secret value from `os.environ[api_key_env]` at runtime and never stores API keys in `ledger.jsonl`, `events.jsonl`, or `report.md`.

## `percuss replay`

Replays a standalone reproducer JSON file against a running local service under the same safety limits and judge logic (no AI, no planning).

```text
percuss replay \
  --url <http://localhost:port> \
  --limits <path> \
  --reproducer <path/to/hyp-001.json>
```

```bash
percuss replay --url http://localhost:8000 --limits LIMITS.md \
  --reproducer runs/001/reproducers/pattern-001.json
```

Prints `REPRODUCED (...)` and exits `0`, or `NOT REPRODUCED` and exits `1`. Usage errors exit `2`. Replay does not reset the service.

## `percuss export`

Opens `run.sqlite` read-only and exports ideas, attempts, results, scores, AI traces, policy decisions, and preflight records to JSONL and CSV files.

```bash
percuss export runs/001                 # writes runs/001/exports/
percuss export runs/001 --out exported
```

## `percuss report`

Rebuilds `ledger.jsonl`, `report.md`, and `details.md` strictly from a saved `run.sqlite` (for example after an abrupt crash), without re-running any probe.

```bash
percuss report runs/001
```

## Output directory (`--out` / `<out>/<name>-<n>`)

```text
runs/orders-test-1/
├── run.sqlite              # Single source of truth for state, traces, scores & resume
├── run.lock                # Exclusive single-process lock while active
├── inputs/                 # Snapshot of openapi.json, LIMITS.md, patterns.yaml, percuss.yaml, and optional scoring.yaml
├── events.jsonl            # Live, line-flushed structured telemetry during the run
├── ledger.jsonl            # Readable ledger rendered from run.sqlite
├── report.md               # Concise user report with root-to-leaf bug paths
├── details.md              # Detailed analysis: dispositions, scores, AI traces, time split
├── reproducers/
│   └── hyp-001.json        # One standalone file per confirmed hypothesis
└── exports/                # Written by `percuss export` (JSONL + CSV)
```

Exact file schemas live in [Formats & Schemas](formats.md).

## `report.md` & `details.md` sections

Both reports are rendered strictly from `run.sqlite` (so they can be rebuilt any time without re-running tests):

- **`report.md`:** Run Summary (run ID, duration, requests, endpoint coverage, AI calls/tokens, stop reason, resumable command, disposition counts), Confirmed Failures (conservative exact-match grouped table per [ADR 0006](../decisions/0006-finding-grouping.md), `### Bug Paths (Root to Leaf)` trees, all `### Confirmed Reproducers` JSON blocks preserved, explicit `without reset` disclosure), and Endpoint Summary (preflight, tested, confirmed, not run/blocked).
- **`details.md`:** Run Identity & Time Split, All Idea Dispositions & Scores (every generated idea with parts/weights), Policy Decisions, and AI Traces (prompts, raw responses, finish reasons, rejected items, queues before/after).
