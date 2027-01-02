# Quick start

Run Percuss against a small local service in under five minutes. No API key, no AI and no Docker. You need Python 3.12+ and `curl`.

## 1. Install

```bash
mkdir percuss-demo && cd percuss-demo
python3 -m venv .venv && source .venv/bin/activate
pip install percuss
```

## 2. Create a service to test

This service has a deliberate weak point: `POST /items` gets slow from 100 items and returns `500` from 500 items.

Save it as `demo_service.py`:

```python
import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    def reply(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.path == "/reset":
            return self.reply(200, {"ok": True})
        if self.path != "/items":
            return self.reply(404, {"error": "not found"})
        try:
            items = json.loads(raw)["items"]
        except (ValueError, KeyError, TypeError):
            return self.reply(422, {"error": "items is required"})
        if len(items) >= 500:
            return self.reply(500, {"error": "boom"})
        if len(items) >= 100:
            time.sleep(0.16)
        return self.reply(200, {"count": len(items)})

    def log_message(self, *args):
        pass


class Server(ThreadingHTTPServer):
    request_queue_size = 128  # the default of 5 drops parallel requests


print("Listening on http://127.0.0.1:8000")
Server(("127.0.0.1", 8000), Handler).serve_forever()
```

Save the schema as `openapi.json`:

```json
{
  "openapi": "3.0.3",
  "info": { "title": "Demo", "version": "1.0.0" },
  "paths": {
    "/items": {
      "post": {
        "requestBody": {
          "required": true,
          "content": {
            "application/json": {
              "schema": {
                "type": "object",
                "required": ["items"],
                "properties": { "items": { "type": "array", "items": { "type": "string" } } }
              }
            }
          }
        },
        "responses": { "200": { "description": "OK" } }
      }
    }
  }
}
```

Save what counts as broken as `LIMITS.md`. The limits are tight so that the demo is quick:

```markdown
# Limits

- crash: connection refused or reset
- hang: request timeout 1.5 s
- error: any HTTP 5xx
- slow: median of 5 sends over 0.12 s
```

Start the service in a second terminal and leave it running:

```bash
cd percuss-demo
python3 demo_service.py
```

## 3. Run Percuss

Back in the first terminal:

```bash
percuss run \
  --schema openapi.json \
  --limits LIMITS.md \
  --url http://127.0.0.1:8000 \
  --reset "curl -fsS -X POST http://127.0.0.1:8000/reset" \
  --planner rules \
  --out runs/quickstart
```

Progress is printed as it happens. A suspected failure is confirmed at once, before the service is reset.

## 4. Read the report

```bash
cat runs/quickstart/report.md
```

It shows a run summary, the confirmed findings grouped as `F1`, `F2` and so on, and the JSON that reproduces each one. `details.md` has the full audit, `events.jsonl` the live events, and `run.sqlite` the complete state, which `percuss export runs/quickstart` writes to JSONL and CSV.

## 5. Replay a finding

```bash
percuss replay \
  --url http://127.0.0.1:8000 \
  --limits LIMITS.md \
  --reproducer "$(ls runs/quickstart/reproducers/*.json | head -1)"
```

## Next steps

- [Run Percuss](../how-to/run.md) against your own API, with or without an AI model.
- [CLI reference](../reference/cli.md) and [formats](../reference/formats.md).
