"""Append-only JSONL ledger writer/reader and standalone reproducer writer."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from percuss.models import BreakLimits, HypothesisResult, Reproducer, RunSummary


class Ledger:
    """Append-only ``ledger.jsonl`` and ``reproducers/*.json`` storage."""

    def __init__(self, out_dir: str | Path) -> None:
        self.out_dir = Path(out_dir)
        self.reproducers_dir = self.out_dir / "reproducers"
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.reproducers_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.out_dir / "ledger.jsonl"
        self._fh = self.path.open("a", encoding="utf-8")

    def _append(self, record: dict[str, Any]) -> None:
        self._fh.write(json.dumps(record, separators=(",", ":")) + "\n")
        self._fh.flush()

    def write_run_started(
        self,
        *,
        run_id: str,
        started_at: str,
        planner: str,
        target_url: str,
        schema_path: str,
        limits_path: str,
        resolved_limits: BreakLimits,
        model: str | None,
    ) -> None:
        self._append(
            {
                "type": "run_started",
                "run_id": run_id,
                "started_at": started_at,
                "planner": planner,
                "target_url": target_url,
                "schema_path": schema_path,
                "limits_path": limits_path,
                "resolved_limits": resolved_limits.to_dict(),
                "model": model,
            }
        )

    def write_reproducer(self, hypothesis_id: str, reproducer: Reproducer) -> str:
        rel_path = f"reproducers/{hypothesis_id}.json"
        dest = self.out_dir / rel_path
        dest.write_text(json.dumps(reproducer.to_dict(), indent=2) + "\n", encoding="utf-8")
        return rel_path

    def write_hypothesis(self, result: HypothesisResult) -> None:
        self._append(result.to_ledger_dict())

    def write_run_summary(self, summary: RunSummary) -> None:
        self._append(summary.to_ledger_dict())

    def close(self) -> None:
        if not self._fh.closed:
            self._fh.close()

    def __enter__(self) -> Ledger:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def read_ledger(
    ledger_path: str | Path,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]], dict[str, Any] | None]:
    """Read ``ledger.jsonl`` into ``(run_started, hypotheses, run_summary)``."""
    run_started: dict[str, Any] | None = None
    hypotheses: list[dict[str, Any]] = []
    run_summary: dict[str, Any] | None = None
    for raw_line in Path(ledger_path).read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        record = json.loads(line)
        rec_type = record.get("type")
        if rec_type == "run_started":
            run_started = record
        elif rec_type == "hypothesis":
            hypotheses.append(record)
        elif rec_type == "run":
            run_summary = record
    return run_started, hypotheses, run_summary
