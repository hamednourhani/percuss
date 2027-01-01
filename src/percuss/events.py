"""Live observability: line-flushed events.jsonl + timestamped stderr progress."""

from __future__ import annotations

import json
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TextIO


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class EventStream:
    """Append-only, line-flushed structured event writer with live stderr output."""

    def __init__(
        self,
        events_path: str | Path,
        run_id: str,
        stderr_stream: TextIO | None = None,
    ) -> None:
        self.path = Path(events_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.run_id = run_id
        self._stderr = stderr_stream if stderr_stream is not None else sys.stderr
        self._lock = threading.Lock()
        self._fh = self.path.open("a", encoding="utf-8")

    def emit(self, event: str, message: str | None = None, **fields: Any) -> None:
        ts = utc_now_iso()
        record: dict[str, Any] = {"ts": ts, "run_id": self.run_id, "event": event}
        record.update(fields)
        line = json.dumps(record, separators=(",", ":"))
        with self._lock:
            self._fh.write(line + "\n")
            self._fh.flush()
            if message:
                self._stderr.write(f"[{ts}] {message}\n")
                self._stderr.flush()

    def close(self) -> None:
        with self._lock:
            if not self._fh.closed:
                self._fh.close()

    def __enter__(self) -> EventStream:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
