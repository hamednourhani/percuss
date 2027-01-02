# CLI Reference

Exact contract for Percuss commands, flags, environment fallbacks, and output layout. For runnable examples, see [Run Stage 1](../how-to/run-stage-1.md).

## `percuss run`

Runs planning, probe execution, judging, confirmation replay, live event streaming, ledger writing, and report rendering.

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
| `--reset` | Yes (fresh run) | - | - | Shell command run between tests and **after** immediate confirmation (`D16`); saved for `--resume` |
| `--reset-timeout` | No | `60` | - | Max seconds to wait for `--reset` |
| `--planner` | No | `rules` | - | `rules` (baseline, 0 AI calls) or `rules+ai` (reloaded from saved run on `--resume`) |
| `--out` | Yes (fresh run) | - | - | Output directory (must not already contain a saved run; see `--resume`) |
| `--name` | No | - | - | Experiment name creating monotonic folder `<out>/<name>-<n>` (`D23`) |
| `--resume` | No | - | - | Resume an existing saved run directory (`run.sqlite` + `inputs/`); only new per-part limits are needed |
| `--patterns` | No | bundled `patterns.yaml` | - | Path to failure-pattern catalog YAML |
| `--config` | No | bundled `percuss.yaml`, then `./percuss.yaml` | - | Path to component-nested YAML config (`planning`, `runner`, `deepening`, `ai`, `fixture_repair`, `scoring`, `rules`; [ADR 0009](../decisions/0009-d7-component-config-yaml.md)) |
| `--scoring-config` | No | - | - | Path to YAML/JSON scoring weights and enable flags (overrides `scoring` section in `--config`, `D12`) |
| `--deepen-policy` | No | `ai_decides` (`rules+ai`) / `never` (`rules`) | - | Post-failure deepening policy: `never`, `fixed_depth`, or `ai_decides` (`D21`) |
| `--max-hypotheses` | No | `planning.max_hypotheses` (`20`) | - | Max non-cheap hypotheses to run in this part (cheap checks are exempt; no longer clamped to `<= 20` by `HARD_LIMITS`) |
| `--max-seconds` | No | `600` | - | Wall-clock budget for this part including planning/reviews (clamped to `<= 600`) |
| `--max-rounds` | No | `1` (`rules`) / `3` (`rules+ai`) | - | Max rounds (clamped `1..3`) |
| `--round-size` | No | auto split | - | Ideas between policy checkpoints |
| `--max-depth` | No | `3` | - | Max branching depth (`D14`) |
| `--max-children` | No | `3` | - | Max child ideas per parent (`D14`) |
| `--max-ai-calls` | No | `6` | - | Max AI calls per run part (`D20`) |
| `--max-unclear-retries` | No | `3` | - | Max retries for unclear/no-reply results (`D16`) |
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

Exits `0` if the reproducer triggers a limit break, non-zero otherwise.

## `percuss export`

Opens `run.sqlite` read-only and exports ideas, attempts, results, scores, AI traces, policy decisions, and preflight records to JSONL and CSV files (`D19`).

```text
percuss export <run-dir> [--out <exports-dir>]
```

## `percuss report`

Rebuilds `ledger.jsonl`, `report.md`, and `details.md` strictly from a saved `run.sqlite` (for example after an abrupt crash), without re-running any probe ([ADR 0014](../decisions/0014-runtime-durability-and-recovery.md)).

```text
percuss report <run-dir>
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

- **`report.md`:** Run Summary (run ID, duration, requests, endpoint coverage, AI calls/tokens, stop reason, resumable command, disposition counts), Confirmed Failures (conservative exact-match grouped table per [ADR 0010](../decisions/0010-d9-finding-grouping.md), `### Bug Paths (Root to Leaf)` trees, all `### Confirmed Reproducers` JSON blocks preserved, explicit `without reset` disclosure), and Endpoint Summary (preflight, tested, confirmed, not run/blocked).
- **`details.md`:** Run Identity & Time Split, All Idea Dispositions & Scores (every generated idea with parts/weights), Policy Decisions, and AI Traces (prompts, raw responses, finish reasons, rejected items, queues before/after).
