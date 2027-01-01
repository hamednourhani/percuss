"""Per-run SQLite storage, immutable run folders, locking, and read-only export (ADR 0005)."""

from __future__ import annotations

import csv
import fcntl
import hashlib
import json
import os
import re
import sqlite3
import subprocess
from importlib.metadata import PackageNotFoundError, version as pkg_version
from pathlib import Path
from typing import Any

from percuss.models import (
    AITraceRecord,
    AttemptRecord,
    BreakLimits,
    DispositionRecord,
    DroppedAIItem,
    Hypothesis,
    HypothesisResult,
    PolicyDecisionRecord,
    PreflightRecord,
    ScoreBreakdown,
    SETTLED_STATUSES,
    compute_case_id,
)

_SAFE_NAME_RE = re.compile(r"[^a-zA-Z0-9._-]+")


class RunExistsError(ValueError):
    """Raised when starting a fresh run against a folder that already holds a run."""


class RunLockedError(ValueError):
    """Raised when another Percuss process holds the lock on a run folder."""


class ResumeMismatchError(ValueError):
    """Raised when attempting to resume a run with modified inputs or version."""


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _get_percuss_version() -> str:
    try:
        return pkg_version("percuss")
    except PackageNotFoundError:
        return "0.1.0a2-dev"


def _get_git_commit() -> str:
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if proc.returncode == 0:
            val = proc.stdout.strip()
            if val:
                return val
    except (OSError, subprocess.SubprocessError):
        pass
    return "unknown"


def _compute_code_sha256() -> str:
    """Hash Percuss's own Python source tree for ``--resume`` verification (M6)."""
    pkg_root = Path(__file__).resolve().parent
    h = hashlib.sha256()
    for py_file in sorted(pkg_root.rglob("*.py")):
        rel = py_file.relative_to(pkg_root).as_posix()
        h.update(rel.encode("utf-8"))
        h.update(b"\0")
        h.update(py_file.read_bytes())
        h.update(b"\0")
    return h.hexdigest()[:16]


def compute_fingerprints(
    schema_text: str,
    limits_text: str,
    patterns_text: str,
    *,
    config_text: str | None = None,
) -> dict[str, str]:
    """Compute input, config & code fingerprints used to guard ``--resume`` (M6)."""
    fps = {
        "schema_sha256": _sha256_text(schema_text),
        "limits_sha256": _sha256_text(limits_text),
        "patterns_sha256": _sha256_text(patterns_text),
        "percuss_version": _get_percuss_version(),
        "code_sha256": _compute_code_sha256(),
        "git_commit": _get_git_commit(),
    }
    if config_text is not None:
        fps["config_sha256"] = _sha256_text(config_text)
    return fps


def _has_existing_run(folder: Path) -> bool:
    return (folder / "run.sqlite").exists() or (folder / "ledger.jsonl").exists()


def _next_numbered_sibling(parent: Path, prefix: str) -> int:
    """Return the next monotonic integer suffix after any ``<prefix>-<n>`` directories."""
    pat = re.compile(rf"^{re.escape(prefix)}-(\d+)$")
    highest = 0
    if parent.is_dir():
        for entry in parent.iterdir():
            if not entry.is_dir():
                continue
            m = pat.match(entry.name)
            if m:
                highest = max(highest, int(m.group(1)))
    return highest + 1


def allocate_run_dir(
    out_dir: str | Path,
    experiment_name: str | None = None,
) -> tuple[Path, str]:
    """Allocate a fresh, non-overwriting run directory and monotonic run ID (D23).

    - When ``experiment_name`` is given: atomically creates ``<out_dir>/<name>-<n>``.
    - When ``experiment_name`` is omitted: rejects ``out_dir`` if it already contains
      a run (``run.sqlite`` or ``ledger.jsonl``); otherwise creates it and returns a
      monotonic run ID derived from its basename.
    """
    base = Path(out_dir)
    if experiment_name:
        safe_name = _SAFE_NAME_RE.sub("-", experiment_name.strip()).strip("-") or "run"
        base.mkdir(parents=True, exist_ok=True)
        n = _next_numbered_sibling(base, safe_name)
        while True:
            run_id = f"{safe_name}-{n}"
            candidate = base / run_id
            try:
                os.mkdir(candidate)
                return candidate, run_id
            except FileExistsError:
                n += 1

    if base.exists() and _has_existing_run(base):
        raise RunExistsError(
            f"Run folder already contains a saved run: {base}. "
            "Use --resume to continue it, or choose a new --out directory."
        )
    base.mkdir(parents=True, exist_ok=True)
    parent = base.parent
    stem = _SAFE_NAME_RE.sub("-", base.name.strip()).strip("-") or "run"
    if re.search(r"-\d+$", stem):
        run_id = stem
    else:
        n = _next_numbered_sibling(parent, stem)
        run_id = f"{stem}-{n}"
    return base, run_id


_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS run_meta (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ideas (
    id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL,
    parent_id TEXT NOT NULL DEFAULT '',
    depth INTEGER NOT NULL DEFAULT 0,
    round INTEGER NOT NULL DEFAULT 1,
    source TEXT NOT NULL,
    family TEXT NOT NULL DEFAULT '',
    endpoint_method TEXT NOT NULL,
    endpoint_path TEXT NOT NULL,
    is_cheap INTEGER NOT NULL DEFAULT 0,
    is_narrowing INTEGER NOT NULL DEFAULT 0,
    signal_trigger TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'waiting',
    reason TEXT NOT NULL DEFAULT '',
    duplicate_of TEXT NOT NULL DEFAULT '',
    latest_score REAL,
    hypothesis_json TEXT NOT NULL,
    created_seq INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ideas_case_id ON ideas(case_id);
CREATE INDEX IF NOT EXISTS idx_ideas_status ON ideas(status);

CREATE TABLE IF NOT EXISTS attempts (
    attempt_id TEXT PRIMARY KEY,
    idea_id TEXT NOT NULL,
    case_id TEXT NOT NULL,
    attempt_num INTEGER NOT NULL,
    phase TEXT NOT NULL,
    started_at TEXT NOT NULL DEFAULT '',
    finished_at TEXT NOT NULL DEFAULT '',
    duration_s REAL NOT NULL DEFAULT 0.0,
    breaks TEXT,
    verdict_hint TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    confirmed_without_reset INTEGER NOT NULL DEFAULT 0,
    observation_json TEXT NOT NULL,
    UNIQUE(case_id, attempt_num)
);
CREATE INDEX IF NOT EXISTS idx_attempts_idea_id ON attempts(idea_id);

CREATE TABLE IF NOT EXISTS results (
    idea_id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL,
    verdict TEXT NOT NULL,
    breaks TEXT,
    confirmed_without_reset INTEGER NOT NULL DEFAULT 0,
    reproducer_path TEXT,
    result_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scores (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    idea_id TEXT NOT NULL,
    total REAL NOT NULL,
    parts_json TEXT NOT NULL,
    computed_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_scores_idea_id ON scores(idea_id);

CREATE TABLE IF NOT EXISTS ai_traces (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    round INTEGER NOT NULL,
    phase TEXT NOT NULL,
    model TEXT,
    prompt TEXT NOT NULL,
    raw_response TEXT NOT NULL,
    finish_reason TEXT NOT NULL DEFAULT '',
    duration_s REAL NOT NULL DEFAULT 0.0,
    tokens_json TEXT NOT NULL,
    cost_usd REAL,
    parsed_decision_json TEXT NOT NULL,
    rejected_items_json TEXT NOT NULL,
    queue_before_json TEXT NOT NULL,
    queue_after_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS policy_decisions (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    round INTEGER NOT NULL,
    parent_id TEXT NOT NULL,
    action TEXT NOT NULL,
    policy_name TEXT NOT NULL,
    reason TEXT NOT NULL,
    children_proposed INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS preflight_results (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    endpoint TEXT NOT NULL,
    status_code INTEGER,
    ok INTEGER NOT NULL,
    latency_ms REAL NOT NULL DEFAULT 0.0,
    request_json TEXT NOT NULL,
    response_snippet TEXT NOT NULL DEFAULT '',
    saved_vars_json TEXT NOT NULL,
    error TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS dropped_ai_items (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    round INTEGER NOT NULL,
    item_index INTEGER NOT NULL,
    reason TEXT NOT NULL
);
"""


class RunStore:
    """Single-process locked SQLite store owning all state for one Percuss run."""

    def __init__(self, run_dir: str | Path, *, resume: bool = False) -> None:
        self.run_dir = Path(run_dir)
        self.db_path = self.run_dir / "run.sqlite"
        self.lock_path = self.run_dir / "run.lock"
        self.inputs_dir = self.run_dir / "inputs"
        self.reproducers_dir = self.run_dir / "reproducers"

        if resume and not self.db_path.is_file():
            raise FileNotFoundError(f"Cannot resume: no run.sqlite found in {self.run_dir}")
        if not resume and self.db_path.exists():
            raise RunExistsError(
                f"Run folder already contains run.sqlite: {self.run_dir}. Use --resume instead."
            )

        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.reproducers_dir.mkdir(parents=True, exist_ok=True)

        self._lock_fh = self.lock_path.open("a+", encoding="utf-8")
        try:
            fcntl.flock(self._lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            self._lock_fh.close()
            raise RunLockedError(
                f"Run folder {self.run_dir} is currently locked by another Percuss process."
            ) from exc

        self._lock_fh.seek(0)
        self._lock_fh.truncate()
        self._lock_fh.write(f"{os.getpid()}\n")
        self._lock_fh.flush()

        self._conn = sqlite3.connect(str(self.db_path))
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=FULL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.executescript(_SCHEMA_SQL)
        self._conn.commit()

        row = self._conn.execute("SELECT COALESCE(MAX(created_seq), 0) AS m FROM ideas").fetchone()
        self._next_seq = int(row["m"]) + 1 if row else 1

    def close(self) -> None:
        try:
            if getattr(self, "_conn", None) is not None:
                self._conn.close()
        finally:
            if getattr(self, "_lock_fh", None) is not None and not self._lock_fh.closed:
                try:
                    fcntl.flock(self._lock_fh.fileno(), fcntl.LOCK_UN)
                finally:
                    self._lock_fh.close()

    def __enter__(self) -> RunStore:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def save_inputs(
        self,
        *,
        schema_text: str,
        limits_text: str,
        patterns_text: str,
        config_text: str | None = None,
        scoring_config_text: str | None = None,
    ) -> None:
        """Copy raw inputs & config snapshots into ``inputs/`` (never writes API keys; M6)."""
        self.inputs_dir.mkdir(parents=True, exist_ok=True)
        (self.inputs_dir / "openapi.json").write_text(schema_text, encoding="utf-8")
        (self.inputs_dir / "LIMITS.md").write_text(limits_text, encoding="utf-8")
        if patterns_text:
            (self.inputs_dir / "patterns.yaml").write_text(patterns_text, encoding="utf-8")
        if config_text is not None:
            (self.inputs_dir / "percuss.yaml").write_text(config_text, encoding="utf-8")
        if scoring_config_text is not None:
            (self.inputs_dir / "scoring.yaml").write_text(scoring_config_text, encoding="utf-8")

    def init_run(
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
        fingerprints: dict[str, str],
        settings: dict[str, Any] | None = None,
    ) -> None:
        meta = {
            "run_id": run_id,
            "started_at": started_at,
            "finished_at": "",
            "planner": planner,
            "target_url": target_url,
            "schema_path": schema_path,
            "limits_path": limits_path,
            "resolved_limits": resolved_limits.to_dict(),
            "model": model,
            "fingerprints": dict(fingerprints),
            "settings": dict(settings or {}),
            "stopped_reason": "in_progress",
            "resumable": True,
            "duration_s": 0.0,
            "requests_sent": 0,
            "ai_calls": 0,
            "tokens": {"input": 0, "output": 0, "total": 0},
            "cost_usd": None,
            "rounds_completed": 0,
            "max_rounds": 1,
            "time_split": {},
            "endpoint_coverage": {},
            "verdict_counts": {},
            "parts_completed": 0,
            "phases": {
                "preflight_done": False,
                "baseline_done": False,
                "ai_plan_done": False,
            },
        }
        self.update_run_meta(meta)

    def update_run_meta(self, updates: dict[str, Any]) -> None:
        with self._conn:
            for key, value in updates.items():
                self._conn.execute(
                    "INSERT INTO run_meta(key, value_json) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json",
                    (key, json.dumps(value)),
                )

    def get_run_meta(self) -> dict[str, Any]:
        rows = self._conn.execute("SELECT key, value_json FROM run_meta").fetchall()
        return {row["key"]: json.loads(row["value_json"]) for row in rows}

    def get_phases(self) -> dict[str, bool]:
        raw = self.get_run_meta().get("phases") or {}
        return {
            "preflight_done": bool(raw.get("preflight_done", False)),
            "baseline_done": bool(raw.get("baseline_done", False)),
            "ai_plan_done": bool(raw.get("ai_plan_done", False)),
        }

    def mark_phase(self, name: str, done: bool = True) -> None:
        phases = self.get_phases()
        phases[name] = bool(done)
        self.update_run_meta({"phases": phases})

    def save_baseline_ideas_atomic(self, hyps: list[Hypothesis]) -> None:
        """Insert all baseline ideas and mark ``baseline_done=True`` in one SQLite transaction (C2)."""
        phases = self.get_phases()
        phases["baseline_done"] = True
        with self._conn:
            for hyp in hyps:
                existing = self._conn.execute("SELECT id FROM ideas WHERE id = ?", (hyp.id,)).fetchone()
                if existing:
                    continue
                case_id = hyp.case_id or compute_case_id(hyp.endpoint, hyp.probe)
                hyp_dict = hyp.to_dict()
                hyp_dict["case_id"] = case_id
                seq = self._next_seq
                self._next_seq += 1
                self._conn.execute(
                    """
                    INSERT INTO ideas (
                        id, case_id, parent_id, depth, round, source, family,
                        endpoint_method, endpoint_path, is_cheap, is_narrowing,
                        signal_trigger, status, reason, duplicate_of, latest_score,
                        hypothesis_json, created_seq
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'waiting', '', '', NULL, ?, ?)
                    """,
                    (
                        hyp.id,
                        case_id,
                        hyp.parent_id,
                        int(hyp.depth),
                        int(hyp.round),
                        hyp.source,
                        hyp.rule_or_pattern_id or hyp.probe.kind,
                        hyp.endpoint.method.upper(),
                        hyp.endpoint.path,
                        1 if hyp.is_cheap else 0,
                        1 if hyp.is_narrowing else 0,
                        hyp.signal_trigger,
                        json.dumps(hyp_dict),
                        seq,
                    ),
                )
            self._conn.execute(
                "INSERT INTO run_meta(key, value_json) VALUES ('phases', ?) "
                "ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json",
                (json.dumps(phases),),
            )

    def compute_totals_from_results(self, schema_endpoints_total: int) -> dict[str, Any]:
        """Compute run-wide verdict counts, requests, and endpoint coverage strictly from SQLite (H2)."""
        results = self.get_results()
        verdict_counts: dict[str, int] = {}
        tested: set[str] = set()
        total_requests = 0
        for rec in results:
            v = str(rec.get("verdict") or "")
            if v:
                verdict_counts[v] = verdict_counts.get(v, 0) + 1
            ep = rec.get("endpoint") or {}
            if ep.get("method") and (ep.get("template") or ep.get("path")):
                tested.add(f"{str(ep['method']).upper()} {ep.get('template') or ep['path']}")
            obs = rec.get("observation") or {}
            total_requests += int(obs.get("requests_sent", 0))
        return {
            "verdict_counts": verdict_counts,
            "endpoint_coverage": {"total": int(schema_endpoints_total), "tested": len(tested)},
            "hypotheses_run": len(results),
            "requests_sent": total_requests,
        }

    def verify_resume_fingerprints(self, expected: dict[str, str]) -> None:
        """Raise ``ResumeMismatchError`` if any input, config, code, or version fingerprint changed (M6)."""
        saved = self.get_run_meta().get("fingerprints") or {}
        diffs: list[str] = []
        for key in ("schema_sha256", "limits_sha256", "patterns_sha256", "percuss_version"):
            old_val = saved.get(key)
            new_val = expected.get(key)
            if old_val != new_val:
                diffs.append(f"{key}: saved={old_val!r} != current={new_val!r}")
        for opt_key in ("code_sha256", "config_sha256"):
            if opt_key in saved:
                old_val = saved.get(opt_key)
                new_val = expected.get(opt_key)
                if old_val != new_val:
                    diffs.append(f"{opt_key}: saved={old_val!r} != current={new_val!r}")
        if diffs:
            raise ResumeMismatchError(
                "Cannot resume run because inputs, config, or Percuss code changed: " + "; ".join(diffs)
            )

    def upsert_idea(
        self,
        hyp: Hypothesis,
        *,
        status: str = "waiting",
        reason: str = "",
        duplicate_of: str = "",
        score: float | None = None,
    ) -> None:
        case_id = hyp.case_id or compute_case_id(hyp.endpoint, hyp.probe)
        hyp_dict = hyp.to_dict()
        hyp_dict["case_id"] = case_id
        with self._conn:
            existing = self._conn.execute("SELECT id FROM ideas WHERE id = ?", (hyp.id,)).fetchone()
            if existing:
                self._conn.execute(
                    "UPDATE ideas SET status=?, reason=?, duplicate_of=?, latest_score=COALESCE(?, latest_score) "
                    "WHERE id=?",
                    (status, reason, duplicate_of, score, hyp.id),
                )
            else:
                seq = self._next_seq
                self._next_seq += 1
                self._conn.execute(
                    """
                    INSERT INTO ideas (
                        id, case_id, parent_id, depth, round, source, family,
                        endpoint_method, endpoint_path, is_cheap, is_narrowing,
                        signal_trigger, status, reason, duplicate_of, latest_score,
                        hypothesis_json, created_seq
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        hyp.id,
                        case_id,
                        hyp.parent_id,
                        int(hyp.depth),
                        int(hyp.round),
                        hyp.source,
                        hyp.rule_or_pattern_id or hyp.probe.kind,
                        hyp.endpoint.method.upper(),
                        hyp.endpoint.path,
                        1 if hyp.is_cheap else 0,
                        1 if hyp.is_narrowing else 0,
                        hyp.signal_trigger,
                        status,
                        reason,
                        duplicate_of,
                        score,
                        json.dumps(hyp_dict),
                        seq,
                    ),
                )

    def update_idea_status(
        self,
        idea_id: str,
        status: str,
        *,
        reason: str = "",
        duplicate_of: str = "",
        score: float | None = None,
    ) -> None:
        with self._conn:
            self._conn.execute(
                "UPDATE ideas SET status=?, reason=?, duplicate_of=?, "
                "latest_score=COALESCE(?, latest_score) WHERE id=?",
                (status, reason, duplicate_of, score, idea_id),
            )

    def record_rejected_idea(
        self,
        *,
        idea_id: str,
        source: str,
        status: str,
        reason: str,
        parent_id: str = "",
        depth: int = 0,
        round_num: int = 1,
        endpoint_method: str = "?",
        endpoint_path: str = "?",
        family: str = "",
        case_id: str = "",
    ) -> None:
        """Persist an invalid, dropped, or over-limit idea so every generated idea has a disposition."""
        with self._conn:
            existing = self._conn.execute("SELECT id FROM ideas WHERE id = ?", (idea_id,)).fetchone()
            if existing:
                return
            seq = self._next_seq
            self._next_seq += 1
            placeholder = {
                "id": idea_id,
                "case_id": case_id,
                "parent_id": parent_id,
                "depth": int(depth),
                "round": int(round_num),
                "source": source,
                "rule_or_pattern_id": family,
                "claim": reason,
                "endpoint": {"method": endpoint_method, "path": endpoint_path},
                "probe": {"kind": "single", "steps": []},
                "budget": {},
            }
            self._conn.execute(
                """
                INSERT INTO ideas (
                    id, case_id, parent_id, depth, round, source, family,
                    endpoint_method, endpoint_path, is_cheap, is_narrowing,
                    signal_trigger, status, reason, duplicate_of, latest_score,
                    hypothesis_json, created_seq
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, '', ?, ?, '', NULL, ?, ?)
                """,
                (
                    idea_id,
                    case_id,
                    parent_id,
                    int(depth),
                    int(round_num),
                    source,
                    family,
                    endpoint_method,
                    endpoint_path,
                    status,
                    reason,
                    json.dumps(placeholder),
                    seq,
                ),
            )

    def get_ideas(self, status: str | None = None) -> list[dict[str, Any]]:
        if status is None:
            rows = self._conn.execute("SELECT * FROM ideas ORDER BY created_seq ASC").fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM ideas WHERE status = ? ORDER BY created_seq ASC",
                (status,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["hypothesis"] = json.loads(item.pop("hypothesis_json"))
            item["is_cheap"] = bool(item["is_cheap"])
            item["is_narrowing"] = bool(item["is_narrowing"])
            out.append(item)
        return out

    def find_settled_case(self, case_id: str) -> dict[str, Any] | None:
        """Return an existing settled idea for ``case_id`` (if any)."""
        if not case_id:
            return None
        placeholders = ",".join("?" for _ in SETTLED_STATUSES)
        row = self._conn.execute(
            f"SELECT id, case_id, status, reason FROM ideas "
            f"WHERE case_id = ? AND status IN ({placeholders}) ORDER BY created_seq ASC LIMIT 1",
            (case_id, *sorted(SETTLED_STATUSES)),
        ).fetchone()
        return dict(row) if row else None

    def next_attempt_num(self, case_id: str) -> int:
        row = self._conn.execute(
            "SELECT COALESCE(MAX(attempt_num), 0) AS m FROM attempts WHERE case_id = ?",
            (case_id,),
        ).fetchone()
        return int(row["m"]) + 1 if row else 1

    def record_attempt(self, idea_id: str, attempt: AttemptRecord) -> None:
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO attempts (
                    attempt_id, idea_id, case_id, attempt_num, phase,
                    started_at, finished_at, duration_s, breaks, verdict_hint,
                    reason, confirmed_without_reset, observation_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    attempt.attempt_id,
                    idea_id,
                    attempt.case_id,
                    int(attempt.attempt_num),
                    attempt.phase,
                    attempt.started_at,
                    attempt.finished_at,
                    float(attempt.duration_s),
                    attempt.breaks,
                    attempt.verdict_hint,
                    attempt.reason,
                    1 if attempt.confirmed_without_reset else 0,
                    json.dumps(attempt.observation_summary),
                ),
            )

    def get_attempts(self, idea_id: str | None = None) -> list[dict[str, Any]]:
        if idea_id is None:
            rows = self._conn.execute(
                "SELECT * FROM attempts ORDER BY case_id, attempt_num"
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM attempts WHERE idea_id = ? ORDER BY attempt_num",
                (idea_id,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["confirmed_without_reset"] = bool(item["confirmed_without_reset"])
            item["observation_summary"] = json.loads(item.pop("observation_json"))
            out.append(item)
        return out

    def record_result(self, result: HypothesisResult) -> None:
        rec = result.to_ledger_dict()
        case_id = result.case_id or result.hypothesis.resolved_case_id()
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO results (
                    idea_id, case_id, verdict, breaks, confirmed_without_reset,
                    reproducer_path, result_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(idea_id) DO UPDATE SET
                    verdict=excluded.verdict,
                    breaks=excluded.breaks,
                    confirmed_without_reset=excluded.confirmed_without_reset,
                    reproducer_path=excluded.reproducer_path,
                    result_json=excluded.result_json
                """,
                (
                    result.hypothesis.id,
                    case_id,
                    result.verdict,
                    result.breaks,
                    1 if result.confirmed_without_reset else 0,
                    result.reproducer_path,
                    json.dumps(rec),
                ),
            )

    def get_results(self) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT r.result_json FROM results r "
            "LEFT JOIN ideas i ON i.id = r.idea_id "
            "ORDER BY COALESCE(i.created_seq, 999999), r.idea_id"
        ).fetchall()
        return [json.loads(row["result_json"]) for row in rows]

    def record_score(self, idea_id: str, breakdown: ScoreBreakdown) -> None:
        with self._conn:
            self._conn.execute(
                "INSERT INTO scores (idea_id, total, parts_json, computed_at) VALUES (?, ?, ?, ?)",
                (
                    idea_id,
                    float(breakdown.total),
                    json.dumps([p.to_dict() for p in breakdown.parts]),
                    breakdown.computed_at,
                ),
            )
            self._conn.execute(
                "UPDATE ideas SET latest_score = ? WHERE id = ?",
                (float(breakdown.total), idea_id),
            )

    def get_scores(self, idea_id: str | None = None) -> list[dict[str, Any]]:
        if idea_id is None:
            rows = self._conn.execute("SELECT * FROM scores ORDER BY seq ASC").fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM scores WHERE idea_id = ? ORDER BY seq ASC",
                (idea_id,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["parts"] = json.loads(item.pop("parts_json"))
            out.append(item)
        return out

    def record_ai_trace(self, trace: AITraceRecord) -> None:
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO ai_traces (
                    round, phase, model, prompt, raw_response, finish_reason,
                    duration_s, tokens_json, cost_usd, parsed_decision_json,
                    rejected_items_json, queue_before_json, queue_after_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(trace.round),
                    trace.phase,
                    trace.model,
                    trace.prompt,
                    trace.raw_response,
                    trace.finish_reason,
                    float(trace.duration_s),
                    json.dumps(trace.tokens),
                    trace.cost_usd,
                    json.dumps(trace.parsed_decision),
                    json.dumps(trace.rejected_items),
                    json.dumps(trace.queue_before),
                    json.dumps(trace.queue_after),
                    trace.created_at,
                ),
            )

    def get_ai_traces(self) -> list[dict[str, Any]]:
        rows = self._conn.execute("SELECT * FROM ai_traces ORDER BY seq ASC").fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["tokens"] = json.loads(item.pop("tokens_json"))
            item["parsed_decision"] = json.loads(item.pop("parsed_decision_json"))
            item["rejected_items"] = json.loads(item.pop("rejected_items_json"))
            item["queue_before"] = json.loads(item.pop("queue_before_json"))
            item["queue_after"] = json.loads(item.pop("queue_after_json"))
            out.append(item)
        return out

    def record_policy_decision(self, decision: PolicyDecisionRecord) -> None:
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO policy_decisions (
                    round, parent_id, action, policy_name, reason, children_proposed, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(decision.round),
                    decision.parent_id,
                    decision.action,
                    decision.policy_name,
                    decision.reason,
                    int(decision.children_proposed),
                    decision.created_at,
                ),
            )

    def get_policy_decisions(self) -> list[dict[str, Any]]:
        rows = self._conn.execute("SELECT * FROM policy_decisions ORDER BY seq ASC").fetchall()
        return [dict(row) for row in rows]

    def record_preflight(self, rec: PreflightRecord) -> None:
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO preflight_results (
                    endpoint, status_code, ok, latency_ms, request_json,
                    response_snippet, saved_vars_json, error
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rec.endpoint,
                    rec.status_code,
                    1 if rec.ok else 0,
                    float(rec.latency_ms),
                    json.dumps(rec.request),
                    rec.response_snippet,
                    json.dumps(rec.saved_vars),
                    rec.error,
                ),
            )

    def get_preflight_results(self) -> list[dict[str, Any]]:
        rows = self._conn.execute("SELECT * FROM preflight_results ORDER BY seq ASC").fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["ok"] = bool(item["ok"])
            item["request"] = json.loads(item.pop("request_json"))
            item["saved_vars"] = json.loads(item.pop("saved_vars_json"))
            out.append(item)
        return out

    def record_dropped_ai_item(self, round_num: int, item: DroppedAIItem) -> None:
        with self._conn:
            self._conn.execute(
                "INSERT INTO dropped_ai_items (round, item_index, reason) VALUES (?, ?, ?)",
                (int(round_num), int(item.index), item.reason),
            )

    def get_dropped_ai_items(self) -> list[dict[str, Any]]:
        rows = self._conn.execute("SELECT * FROM dropped_ai_items ORDER BY seq ASC").fetchall()
        return [dict(row) for row in rows]

    def get_dispositions(self) -> list[DispositionRecord]:
        ideas = self.get_ideas()
        out: list[DispositionRecord] = []
        for item in ideas:
            status = item["status"]
            reason = item["reason"]
            if status == "waiting":
                status = "not_run"
                reason = reason or "run stopped before scheduling"
            out.append(
                DispositionRecord(
                    id=item["id"],
                    case_id=item["case_id"],
                    parent_id=item["parent_id"],
                    depth=int(item["depth"]),
                    source=item["source"],
                    family=item["family"],
                    endpoint=f"{item['endpoint_method']} {item['endpoint_path']}",
                    status=status,
                    reason=reason,
                    duplicate_of=item["duplicate_of"],
                    score=item["latest_score"],
                )
            )
        return out

    def write_ledger_jsonl(self, dest_path: str | Path) -> Path:
        """Render ``ledger.jsonl`` cleanly from the SQLite snapshot."""
        dest = Path(dest_path)
        meta = self.get_run_meta()
        results = self.get_results()
        dispositions = self.get_dispositions()
        dropped_ai = self.get_dropped_ai_items()
        traces = self.get_ai_traces()

        lines: list[str] = []
        run_started = {
            "type": "run_started",
            "run_id": meta.get("run_id", ""),
            "started_at": meta.get("started_at", ""),
            "planner": meta.get("planner", ""),
            "target_url": meta.get("target_url", ""),
            "schema_path": meta.get("schema_path", ""),
            "limits_path": meta.get("limits_path", ""),
            "resolved_limits": meta.get("resolved_limits", {}),
            "model": meta.get("model"),
            "fingerprints": meta.get("fingerprints", {}),
        }
        lines.append(json.dumps(run_started, separators=(",", ":")))

        for rec in results:
            lines.append(json.dumps(rec, separators=(",", ":")))

        for disp in dispositions:
            lines.append(json.dumps(disp.to_dict(), separators=(",", ":")))

        first_prompt = traces[0]["prompt"] if traces else ""
        dropped_branches = [
            {"id": d.id, "round": 0, "reason": d.reason}
            for d in dispositions
            if d.status == "dropped_by_ai"
        ]
        summary = {
            "type": "run",
            "run_id": meta.get("run_id", ""),
            "started_at": meta.get("started_at", ""),
            "finished_at": meta.get("finished_at", ""),
            "duration_s": round(float(meta.get("duration_s", 0.0)), 4),
            "planner": meta.get("planner", ""),
            "target_url": meta.get("target_url", ""),
            "schema_path": meta.get("schema_path", ""),
            "limits_path": meta.get("limits_path", ""),
            "model": meta.get("model"),
            "prompt": first_prompt,
            "tokens": meta.get("tokens", {"input": 0, "output": 0, "total": 0}),
            "cost_usd": meta.get("cost_usd"),
            "requests_sent": int(meta.get("requests_sent", 0)),
            "hypotheses_planned": len(dispositions),
            "hypotheses_run": len(results),
            "verdict_counts": meta.get("verdict_counts", {}),
            "dropped_ai_items": [
                {"index": d["item_index"], "reason": d["reason"]} for d in dropped_ai
            ],
            "stopped_reason": meta.get("stopped_reason", "unknown"),
            "resumable": bool(meta.get("resumable", False)),
            "max_rounds": int(meta.get("max_rounds", 1)),
            "rounds_completed": int(meta.get("rounds_completed", 0)),
            "dropped_branches": dropped_branches,
            "ai_rounds": [
                {
                    "round": t["round"],
                    "phase": t["phase"],
                    "model": t["model"],
                    "tokens": t["tokens"],
                    "cost_usd": t["cost_usd"],
                    "stop": bool(t["parsed_decision"].get("stop", False)),
                    "stop_reason": str(t["parsed_decision"].get("stop_reason", "")),
                }
                for t in traces
            ],
            "endpoint_coverage": meta.get("endpoint_coverage", {}),
            "time_split": meta.get("time_split", {}),
        }
        lines.append(json.dumps(summary, separators=(",", ":")))

        tmp_path = dest.with_suffix(".jsonl.tmp")
        tmp_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        tmp_path.replace(dest)
        return dest


def _write_jsonl_and_csv(
    rows: list[dict[str, Any]],
    jsonl_path: Path,
    csv_path: Path | None,
) -> list[Path]:
    written: list[Path] = []
    with jsonl_path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, separators=(",", ":")) + "\n")
    written.append(jsonl_path)

    if csv_path is not None:
        if rows:
            fieldnames = list(rows[0].keys())
            with csv_path.open("w", encoding="utf-8", newline="") as fh:
                writer = csv.DictWriter(fh, fieldnames=fieldnames)
                writer.writeheader()
                for row in rows:
                    flat = {
                        k: (json.dumps(v) if isinstance(v, (dict, list)) else v)
                        for k, v in row.items()
                    }
                    writer.writerow(flat)
        else:
            csv_path.write_text("", encoding="utf-8")
        written.append(csv_path)
    return written


def export_run(run_dir: str | Path, out_dir: str | Path | None = None) -> list[Path]:
    """Open ``run.sqlite`` read-only and export tables to JSONL and CSV files (D19)."""
    rdir = Path(run_dir)
    db_path = rdir / "run.sqlite"
    if not db_path.is_file():
        raise FileNotFoundError(f"No run.sqlite found in {rdir}")

    dest = Path(out_dir) if out_dir is not None else rdir / "exports"
    dest.mkdir(parents=True, exist_ok=True)

    uri = f"file:{db_path.resolve()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    written: list[Path] = []
    try:
        table_specs: list[tuple[str, bool]] = [
            ("ideas", True),
            ("attempts", True),
            ("results", True),
            ("scores", True),
            ("ai_traces", False),
            ("policy_decisions", True),
            ("preflight_results", True),
        ]
        for table, with_csv in table_specs:
            rows = [dict(r) for r in conn.execute(f"SELECT * FROM {table}").fetchall()]
            written.extend(
                _write_jsonl_and_csv(
                    rows,
                    dest / f"{table}.jsonl",
                    dest / f"{table}.csv" if with_csv else None,
                )
            )
    finally:
        conn.close()
    return written
