# Run Percuss

How to run Percuss against your own service. [Install](../start/install.md) it first, or try the [quick start](../start/quickstart.md). Every flag is in the [CLI Reference](../reference/cli.md).

> Use only a throwaway service on your own machine. Percuss sends heavy load and runs your reset command.

## What you need

| Input | What it is |
| --- | --- |
| `openapi.json` | The API schema |
| `LIMITS.md` | What counts as broken, see [defaults](../reference/formats.md#6-limitsmd) |
| `--url` | The running service, on `localhost` or `127.0.0.1` |
| `--reset` | A shell command that puts the service back into a clean state |

### `LIMITS.md`

```markdown
# Limits

- crash: connection refused or reset
- hang: request timeout 10 s
- error: any HTTP 5xx
- slow: median of 5 sends over 500 ms
```

The accepted phrasings and defaults are in [Formats](../reference/formats.md#6-limitsmd).

### The reset command

Any shell command that returns the service to the same clean state and exits `0`, for example an endpoint you expose for testing or a container restart:

```bash
--reset "curl -fsS -X POST http://localhost:8000/reset"
--reset "docker compose restart api && sleep 5"
```

Percuss runs it many times, so keep it fast. The service must be ready again when the command returns.

## Run with rules only

No AI and no API key:

```bash
percuss run \
  --schema openapi.json \
  --limits LIMITS.md \
  --url http://localhost:8000 \
  --reset "curl -fsS -X POST http://localhost:8000/reset" \
  --planner rules \
  --out runs/001
```

Add `--reset-timeout` if your reset takes longer than 60 seconds.

## Run with an AI model

Any OpenAI-compatible provider works.

> AI mode sends data to that provider: a summary of your schema, `LIMITS.md`, probe results and short excerpts (up to 200 characters) of error responses. Do not use it if those are confidential.

 Export the key, then pass the **name** of the variable, never the key itself:

```bash
export DEEPSEEK_API_KEY="your-key"

percuss run \
  --schema openapi.json \
  --limits LIMITS.md \
  --url http://localhost:8000 \
  --reset "curl -fsS -X POST http://localhost:8000/reset" \
  --planner rules+ai \
  --api-base-url https://api.deepseek.com/v1 \
  --api-key-env DEEPSEEK_API_KEY \
  --model deepseek-flash \
  --out runs/002
```

For another provider, change these three values:

| Provider | `--api-base-url` | `--api-key-env` | `--model` (example) |
| --- | --- | --- | --- |
| DeepSeek | `https://api.deepseek.com/v1` | `DEEPSEEK_API_KEY` | `deepseek-flash` |
| Gemini | `https://generativelanguage.googleapis.com/v1beta/openai` | `GEMINI_API_KEY` | `gemini-2.5-flash` |
| OpenRouter | `https://openrouter.ai/api/v1` | `OPENROUTER_API_KEY` | `deepseek/deepseek-chat` |

You can set `PERCUSS_API_BASE_URL`, `PERCUSS_API_KEY_ENV` and `PERCUSS_MODEL` instead of passing the flags.

## Watch and read a run

Progress is printed as it happens. The events are also written to the run folder:

```bash
tail -f runs/001/events.jsonl
```

When it finishes, read `runs/001/report.md`. Each row of "Confirmed Failures" is one finding:

| Column | Meaning |
| --- | --- |
| Finding, Endpoint | `F1`, `F2` and the operation that broke |
| Family | `crash`, `error` or `latency` |
| Stress axes | What was being pushed, such as `size:items` or `concurrency` |
| Confirmation | `without reset`: it failed again when retested at once |
| Reproducer | The file to replay |

`details.md` lists everything that was tried, including ideas that found nothing or never ran. If a run was killed, rebuild both with `percuss report runs/001`.

`percuss run` exits `0` when the run completes, whether or not it found anything, and `2` on a usage error. Read the report to decide pass or fail.

## Continue a run

A run stops at its time or test budget, or when you press Ctrl+C. Continue it without repeating settled cases:

```bash
percuss run --resume runs/001
```

## Check a finding

A finding was confirmed without a reset, so check it on a clean service. Reset or restart the service, then replay a file from `reproducers/`:

```bash
percuss replay \
  --url http://localhost:8000 \
  --limits LIMITS.md \
  --reproducer runs/001/reproducers/pattern-001.json
```

Use a file name from your own `reproducers/` folder. It exits `0` if the failure reproduces, `1` if it does not, and `2` on a usage error.

## Tune a run

- `--max-seconds` and `--max-hypotheses` set the time and test budget.
- `--config <file.yaml>`, or a `percuss.yaml` in the current folder, switches rules off or tunes them.
- `--patterns <file.yaml>` uses your own failure patterns.

## Troubleshooting

| What you see | What to do |
| --- | --- |
| `Refusing non-local target host` | Use `localhost` or `127.0.0.1` |
| `Environment variable ... is not set or empty` | `export` the key, and pass the variable name to `--api-key-env` |
| `Fresh run requires: ...` | Add the listed flags, or use `--resume` |
| Endpoints marked `blocked` | Their normal request fails, often for lack of data or authentication. Make the reset command load the data they need |
| Many `unclear` results | Check that the reset command works and the service is ready when it returns |
| The run stops with ideas waiting | Continue with `--resume`, or raise `--max-seconds` and `--max-hypotheses` |

Percuss has no option for authentication headers yet, so test a local instance that does not require them.
