# Quick start

Run Percuss against a real local HTTP server in under five minutes — **no API key, no LLM calls, and no Docker required**.

This guide uses the bundled in-process sample service (`tests/sample_service.py`), which intentionally slows down and returns `HTTP 500` on large valid arrays while staying strictly on `127.0.0.1`.

**Before you start:** [install percuss from a clone](install.md).

## 1. Run a non-AI baseline scan (`--planner rules`)

From the repository root, run this snippet in one terminal. It starts `SampleService` with a deliberate bottleneck (`>= 100` items turns slow, `>= 500` items returns `500`), runs `percuss run --planner rules`, and saves all outputs under `runs/quickstart`:

```bash
uv run python - <<'EOF'
import json, subprocess, sys
from pathlib import Path
from tests.sample_service import SAMPLE_LIMITS_MD, SAMPLE_OPENAPI, SampleService

work = Path("runs/quickstart-inputs")
work.mkdir(parents=True, exist_ok=True)
(work / "openapi.json").write_text(json.dumps(SAMPLE_OPENAPI), encoding="utf-8")
(work / "LIMITS.md").write_text(SAMPLE_LIMITS_MD, encoding="utf-8")

with SampleService(slow_array_threshold=100, error_array_threshold=500, slow_sleep_s=0.16) as svc:
    subprocess.run(
        [
            sys.executable, "-m", "percuss.cli", "run",
            "--schema", str(work / "openapi.json"),
            "--limits", str(work / "LIMITS.md"),
            "--url", svc.base_url,
            "--reset", svc.reset_cmd,
            "--planner", "rules",
            "--max-hypotheses", "6",
            "--out", "runs/quickstart",
        ],
        check=True,
    )
EOF
```

You will see live preflight checks followed by each baseline rule/pattern executing, confirming suspected failures immediately *without* resetting first (`D16`), and writing `runs/quickstart/`.

## 2. Read the generated report

Open `runs/quickstart/report.md`:

```bash
sed -n '1,40p' runs/quickstart/report.md
```

Inside you will see:
- **Run Summary** (`requests_sent`, `endpoint_coverage`, `stopped_reason`, idea verdict counts)
- **Confirmed Failures (`F1`, ...)** grouped strictly by `(operation_template, failure_family, stress_axes)`
- Links to standalone `runs/quickstart/reproducers/*.json` files and full audit details in `runs/quickstart/details.md`

Every generated event is also streamed line-by-line to `runs/quickstart/events.jsonl`, and all state/scores live in `runs/quickstart/run.sqlite` (inspectable via `uv run percuss export runs/quickstart`).

## 3. Replay a confirmed reproducer

Take any confirmed reproducer from `runs/quickstart/reproducers/` and replay it standalone against a fresh service:

```bash
uv run python - <<'EOF'
import subprocess, sys
from pathlib import Path
from tests.sample_service import SampleService

repro = sorted(Path("runs/quickstart/reproducers").glob("*.json"))[0]
print("Replaying:", repro)
with SampleService(slow_array_threshold=100, error_array_threshold=500, slow_sleep_s=0.16) as fresh:
    subprocess.run(
        [
            sys.executable, "-m", "percuss.cli", "replay",
            "--url", fresh.base_url,
            "--limits", "runs/quickstart-inputs/LIMITS.md",
            "--reproducer", str(repro),
        ],
        check=True,
    )
EOF
```

## 4. Clean up (optional)

```bash
rm -rf runs/quickstart runs/quickstart-inputs
```

## Next steps

- Run against your own local API with DeepSeek, Gemini, or OpenRouter: [Run Stage 1](../how-to/run-stage-1.md)
- Learn every CLI flag and output file: [CLI Reference](../reference/cli.md) · [Formats & Schemas](../reference/formats.md)
