# Run Percuss

How to run Percuss against your own service. [Install](../start/install.md) it first, or try the [quick start](../start/quickstart.md). Every flag is in the [CLI Reference](../reference/cli.md).

> Use only a throwaway service on your own machine. Percuss sends heavy load and runs your reset command.

## What you need

| Input | What it is |
| --- | --- |
| `openapi.json` | The API schema |
| `LIMITS.md` | What counts as broken, see [defaults](../reference/formats.md#6-limitsmd-parsed-defaults) |
| `--url` | The running service, on `localhost` or `127.0.0.1` |
| `--reset` | A shell command that puts the service back into a clean state |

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

Any OpenAI-compatible provider works. Export the key, then pass the **name** of the variable, never the key itself:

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

When it finishes, read `runs/001/report.md` for the findings and `runs/001/details.md` for everything that was tried. If a run was killed, rebuild both with `percuss report runs/001`.

## Continue a run

A run stops at its time or test budget, or when you press Ctrl+C. Continue it without repeating settled cases:

```bash
percuss run --resume runs/001
```

## Check a finding

Reset or restart the service, then replay a file from `reproducers/`:

```bash
percuss replay \
  --url http://localhost:8000 \
  --limits LIMITS.md \
  --reproducer runs/001/reproducers/<id>.json
```

## Tune a run

- `--max-seconds` and `--max-hypotheses` set the time and test budget.
- `--config <file.yaml>`, or a `percuss.yaml` in the current folder, switches rules off or tunes them.
- `--patterns <file.yaml>` uses your own failure patterns.
