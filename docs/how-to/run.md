# How to Run

Commands below match the [CLI Reference](../reference/cli.md). `--planner rules+ai` runs up to 3 review rounds by default (`--max-rounds`). [Install](../start/install.md) with `pip install percuss` first.

## 1. Run the non-AI baseline (`--planner rules`)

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

## 2. Run with an OpenAI-compatible AI (`--planner rules+ai`)

Export your provider's API key in your shell, then pass the **env var name** with `--api-key-env`:

### DeepSeek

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

### Gemini (OpenAI-compatible endpoint)

```bash
export GEMINI_API_KEY="your-key"

percuss run \
  --schema openapi.json \
  --limits LIMITS.md \
  --url http://localhost:8000 \
  --reset "curl -fsS -X POST http://localhost:8000/reset" \
  --planner rules+ai \
  --api-base-url https://generativelanguage.googleapis.com/v1beta/openai \
  --api-key-env GEMINI_API_KEY \
  --model gemini-2.5-flash \
  --out runs/003
```

### OpenRouter

```bash
export OPENROUTER_API_KEY="your-key"

percuss run \
  --schema openapi.json \
  --limits LIMITS.md \
  --url http://localhost:8000 \
  --reset "curl -fsS -X POST http://localhost:8000/reset" \
  --planner rules+ai \
  --api-base-url https://openrouter.ai/api/v1 \
  --api-key-env OPENROUTER_API_KEY \
  --model deepseek/deepseek-chat \
  --out runs/004
```

You can also export `PERCUSS_API_BASE_URL`, `PERCUSS_API_KEY_ENV`, and `PERCUSS_MODEL` instead of passing those flags each time.

## 3. Watch progress live

Percuss writes timestamped lines to `stderr` and flushes every event immediately to `events.jsonl`:

```bash
tail -f runs/002/events.jsonl
```

When finished, read `runs/002/report.md` and `runs/002/details.md` (rendered strictly from `runs/002/run.sqlite`, and rebuildable after a crash via `percuss report runs/002`).

## 4. Replay a reproducer on a fresh service

Reset or restart your target service cleanly, then run:

```bash
percuss replay \
  --url http://localhost:8000 \
  --limits LIMITS.md \
  --reproducer runs/002/reproducers/hyp-001.json
```
