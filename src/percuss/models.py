"""Plain dataclasses shared across all Percuss modules.

Keeping all cross-module contracts in this module lets any piece (for example
``runner.py``) be swapped or rewritten independently.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any


MAX_PAYLOAD_BYTES_DEFAULT = 5 * 1024 * 1024

SETTLED_STATUSES = frozenset(
    {"confirmed", "no_bug_found", "refuted", "flaky", "not_confirmed"}
)

ALL_DISPOSITION_STATUSES = frozenset(
    {
        "waiting",
        "running",
        "suspected",
        "confirmed",
        "flaky",
        "not_confirmed",
        "no_bug_found",
        "refuted",
        "blocked",
        "not_run",
        "dropped_by_ai",
        "invalid",
        "duplicate",
    }
)


def compute_case_id(endpoint: Endpoint, probe: Probe) -> str:
    """Return a deterministic 12-hex SHA-256 ID derived from method, path, and probe."""
    canonical = json.dumps(
        {
            "method": endpoint.method.upper(),
            "path": endpoint.path,
            "probe": probe.to_dict(),
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]


def _percentile(sorted_values: list[float], pct: float) -> float:
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    rank = (len(sorted_values) - 1) * pct
    lower = int(rank)
    upper = min(lower + 1, len(sorted_values) - 1)
    frac = rank - lower
    return sorted_values[lower] + (sorted_values[upper] - sorted_values[lower]) * frac


def latency_summary(latencies_ms: list[float]) -> dict[str, float]:
    """Compute min, median, p95, and max latency statistics in milliseconds."""
    if not latencies_ms:
        return {"min": 0.0, "median": 0.0, "p95": 0.0, "max": 0.0}
    ordered = sorted(latencies_ms)
    return {
        "min": round(ordered[0], 2),
        "median": round(_percentile(ordered, 0.50), 2),
        "p95": round(_percentile(ordered, 0.95), 2),
        "max": round(ordered[-1], 2),
    }


@dataclass(frozen=True)
class Endpoint:
    method: str
    path: str
    template: str = ""

    def op_key(self) -> str:
        return f"{self.method.upper()} {self.template or self.path}"

    def to_dict(self) -> dict[str, str]:
        data = {"method": self.method.upper(), "path": self.path}
        if self.template:
            data["template"] = self.template
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Endpoint:
        return cls(
            method=str(data["method"]).upper(),
            path=str(data["path"]),
            template=str(data.get("template", "") or ""),
        )


@dataclass(frozen=True)
class Step:
    method: str
    path: str
    query: dict[str, Any] = field(default_factory=dict)
    json: Any = field(default_factory=dict)
    repeat: int = 1
    parallel: int = 1
    save: dict[str, str] = field(default_factory=dict)
    save_collect: dict[str, str] = field(default_factory=dict)
    expected_statuses: list[int] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "method": self.method.upper(),
            "path": self.path,
            "query": dict(self.query),
            "json": self.json if self.json is not None else {},
            "repeat": int(self.repeat),
            "parallel": int(self.parallel),
            "save": dict(self.save),
        }
        if self.save_collect:
            data["save_collect"] = dict(self.save_collect)
        if self.expected_statuses:
            data["expected_statuses"] = [int(c) for c in self.expected_statuses]
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Step:
        return cls(
            method=str(data["method"]).upper(),
            path=str(data["path"]),
            query=dict(data.get("query") or {}),
            json=data.get("json", {}),
            repeat=int(data.get("repeat", 1)),
            parallel=int(data.get("parallel", 1)),
            save=dict(data.get("save") or {}),
            save_collect=dict(data.get("save_collect") or {}),
            expected_statuses=[int(c) for c in (data.get("expected_statuses") or [])],
        )


@dataclass(frozen=True)
class Probe:
    kind: str  # single | ramp | burst | sequence | mixed | soak | workload
    steps: list[Step]
    ramp_sizes: list[int] = field(default_factory=list)
    duration_s: float = 0.0
    setup: list[Step] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "kind": self.kind,
            "steps": [step.to_dict() for step in self.steps],
            "ramp_sizes": [int(s) for s in self.ramp_sizes],
        }
        if self.setup:
            data["setup"] = [step.to_dict() for step in self.setup]
        if self.duration_s > 0:
            data["duration_s"] = float(self.duration_s)
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Probe:
        return cls(
            kind=str(data["kind"]),
            steps=[Step.from_dict(s) for s in data.get("steps", [])],
            ramp_sizes=[int(s) for s in data.get("ramp_sizes", [])],
            duration_s=float(data.get("duration_s", 0.0) or 0.0),
            setup=[Step.from_dict(s) for s in data.get("setup", [])],
        )


@dataclass(frozen=True)
class Budget:
    max_requests: int = 2000
    max_parallel: int = 50
    max_payload_bytes: int = MAX_PAYLOAD_BYTES_DEFAULT
    timeout_s: float = 10.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "max_requests": int(self.max_requests),
            "max_parallel": int(self.max_parallel),
            "max_payload_bytes": int(self.max_payload_bytes),
            "timeout_s": float(self.timeout_s),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Budget:
        return cls(
            max_requests=int(data.get("max_requests", 2000)),
            max_parallel=int(data.get("max_parallel", 50)),
            max_payload_bytes=int(data.get("max_payload_bytes", MAX_PAYLOAD_BYTES_DEFAULT)),
            timeout_s=float(data.get("timeout_s", 10.0)),
        )


@dataclass(frozen=True)
class Hypothesis:
    id: str
    source: str  # rule | pattern | ai
    claim: str
    endpoint: Endpoint
    probe: Probe
    budget: Budget = field(default_factory=Budget)
    parent_id: str = ""
    rule_or_pattern_id: str = ""
    field_or_param: str = ""
    round: int = 1
    rationale: str = ""
    case_id: str = ""
    depth: int = 0
    signal_trigger: str = ""
    is_cheap: bool = False
    is_narrowing: bool = False
    ai_chance_hint: int | None = None

    def resolved_case_id(self) -> str:
        return self.case_id or compute_case_id(self.endpoint, self.probe)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "case_id": self.resolved_case_id(),
            "parent_id": self.parent_id,
            "round": int(self.round),
            "depth": int(self.depth),
            "rationale": self.rationale,
            "signal_trigger": self.signal_trigger,
            "source": self.source,
            "rule_or_pattern_id": self.rule_or_pattern_id,
            "field_or_param": self.field_or_param,
            "claim": self.claim,
            "is_cheap": bool(self.is_cheap),
            "is_narrowing": bool(self.is_narrowing),
            "ai_chance_hint": self.ai_chance_hint,
            "endpoint": self.endpoint.to_dict(),
            "probe": self.probe.to_dict(),
            "budget": self.budget.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Hypothesis:
        endpoint = Endpoint.from_dict(data["endpoint"])
        probe = Probe.from_dict(data["probe"])
        raw_hint = data.get("ai_chance_hint")
        hint = int(raw_hint) if isinstance(raw_hint, int) and not isinstance(raw_hint, bool) else None
        return cls(
            id=str(data.get("id", "")),
            source=str(data.get("source", "rule")),
            claim=str(data.get("claim", "")),
            endpoint=endpoint,
            probe=probe,
            budget=Budget.from_dict(data.get("budget") or {}),
            parent_id=str(data.get("parent_id", "") or ""),
            rule_or_pattern_id=str(data.get("rule_or_pattern_id", "") or ""),
            field_or_param=str(data.get("field_or_param", "") or ""),
            round=int(data.get("round", 1)),
            rationale=str(data.get("rationale", "") or ""),
            case_id=str(data.get("case_id", "") or compute_case_id(endpoint, probe)),
            depth=int(data.get("depth", 0)),
            signal_trigger=str(data.get("signal_trigger", "") or ""),
            is_cheap=bool(data.get("is_cheap", False)),
            is_narrowing=bool(data.get("is_narrowing", False)),
            ai_chance_hint=hint,
        )


@dataclass(frozen=True)
class BreakLimits:
    hang_timeout_s: float = 10.0
    slow_threshold_s: float = 1.0
    slow_samples: int = 5
    error_on_5xx: bool = True
    crash_on_conn_error: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "hang_timeout_s": float(self.hang_timeout_s),
            "slow_threshold_s": float(self.slow_threshold_s),
            "slow_samples": int(self.slow_samples),
            "error_on_5xx": bool(self.error_on_5xx),
            "crash_on_conn_error": bool(self.crash_on_conn_error),
        }


@dataclass
class StepObservation:
    requests_sent: int = 0
    status_counts: dict[str, int] = field(default_factory=dict)
    latencies_ms: list[float] = field(default_factory=list)
    connection_failures: int = 0
    timeouts: int = 0
    max_payload_bytes_sent: int = 0
    errors: list[str] = field(default_factory=list)
    response_snippet: str = ""
    aborted_by_deadline: bool = False
    aborted_by_stop: bool = False
    template_error: str = ""

    def record_status(self, status_code: int, latency_ms: float, payload_bytes: int = 0) -> None:
        self.requests_sent += 1
        key = str(status_code)
        self.status_counts[key] = self.status_counts.get(key, 0) + 1
        self.latencies_ms.append(latency_ms)
        if payload_bytes > self.max_payload_bytes_sent:
            self.max_payload_bytes_sent = payload_bytes

    def record_connection_failure(self, detail: str, latency_ms: float = 0.0, payload_bytes: int = 0) -> None:
        self.requests_sent += 1
        self.connection_failures += 1
        if latency_ms > 0:
            self.latencies_ms.append(latency_ms)
        if payload_bytes > self.max_payload_bytes_sent:
            self.max_payload_bytes_sent = payload_bytes
        if detail and len(self.errors) < 10:
            self.errors.append(detail)

    def record_timeout(self, detail: str, latency_ms: float = 0.0, payload_bytes: int = 0) -> None:
        self.requests_sent += 1
        self.timeouts += 1
        if latency_ms > 0:
            self.latencies_ms.append(latency_ms)
        if payload_bytes > self.max_payload_bytes_sent:
            self.max_payload_bytes_sent = payload_bytes
        if detail and len(self.errors) < 10:
            self.errors.append(detail)

    def merge(self, other: StepObservation) -> None:
        self.requests_sent += other.requests_sent
        for code, count in other.status_counts.items():
            self.status_counts[code] = self.status_counts.get(code, 0) + count
        self.latencies_ms.extend(other.latencies_ms)
        self.connection_failures += other.connection_failures
        self.timeouts += other.timeouts
        if other.max_payload_bytes_sent > self.max_payload_bytes_sent:
            self.max_payload_bytes_sent = other.max_payload_bytes_sent
        for err in other.errors:
            if len(self.errors) < 10:
                self.errors.append(err)
        if not self.response_snippet and other.response_snippet:
            self.response_snippet = other.response_snippet

    def summary_dict(self) -> dict[str, Any]:
        return {
            "requests_sent": self.requests_sent,
            "status_counts": dict(sorted(self.status_counts.items())),
            "latencies_ms": latency_summary(self.latencies_ms),
            "connection_failures": self.connection_failures,
            "timeouts": self.timeouts,
        }


@dataclass(frozen=True)
class Reproducer:
    claim: str
    breaks: str
    steps: list[Step]
    mode: str = "sequential"  # sequential | concurrent | soak
    duration_s: float = 0.0
    setup: list[Step] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "claim": self.claim,
            "breaks": self.breaks,
            "steps": [step.to_dict() for step in self.steps],
        }
        if self.setup:
            data["setup"] = [step.to_dict() for step in self.setup]
        if self.mode != "sequential":
            data["mode"] = self.mode
        if self.duration_s > 0:
            data["duration_s"] = float(self.duration_s)
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Reproducer:
        mode = str(data.get("mode", "sequential"))
        if mode not in {"sequential", "concurrent", "soak"}:
            mode = "sequential"
        return cls(
            claim=str(data["claim"]),
            breaks=str(data["breaks"]),
            steps=[Step.from_dict(s) for s in data["steps"]],
            mode=mode,
            duration_s=float(data.get("duration_s", 0.0) or 0.0),
            setup=[Step.from_dict(s) for s in data.get("setup", [])],
        )


@dataclass
class ProbeExecution:
    total_observation: StepObservation = field(default_factory=StepObservation)
    final_step: StepObservation = field(default_factory=StepObservation)
    tested_bounds: dict[str, Any] = field(default_factory=dict)
    step_failures: list[dict[str, Any]] = field(default_factory=list)
    reset_failed: bool = False
    reset_error: str = ""
    reset_duration_s: float = 0.0
    setup_step_failed: bool = False
    failed_step_index: int | None = None
    failure_reason: str = ""
    aborted_by_budget: bool = False
    aborted_by_deadline: bool = False
    aborted_by_stop: bool = False
    template_error: str = ""
    completed_any_bound: bool = False
    baseline_ok: bool | None = None
    final_step_expected_ok: bool = False
    safety_note: str = ""
    candidate_reproducer: Reproducer | None = None
    curve: list[dict[str, Any]] = field(default_factory=list)

    @property
    def requests_sent(self) -> int:
        return self.total_observation.requests_sent


@dataclass(frozen=True)
class ConfirmationReplay:
    attempted: bool
    reset_duration_s: float = 0.0
    broke_again: bool = False
    breaks: str | None = None
    reason: str = ""
    confirmed_without_reset: bool = False
    requests_sent: int = 0
    aborted_by_deadline: bool = False
    aborted_by_stop: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "attempted": self.attempted,
            "reset_duration_s": round(self.reset_duration_s, 4),
            "broke_again": self.broke_again,
            "breaks": self.breaks,
            "reason": self.reason,
            "confirmed_without_reset": bool(self.confirmed_without_reset),
            "requests_sent": int(self.requests_sent),
        }


@dataclass(frozen=True)
class AttemptRecord:
    attempt_id: str
    case_id: str
    attempt_num: int
    phase: str  # initial | confirm | unclear_retry
    started_at: str = ""
    finished_at: str = ""
    duration_s: float = 0.0
    breaks: str | None = None
    verdict_hint: str = ""
    reason: str = ""
    confirmed_without_reset: bool = False
    observation_summary: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "attempt_id": self.attempt_id,
            "case_id": self.case_id,
            "attempt_num": int(self.attempt_num),
            "phase": self.phase,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "duration_s": round(float(self.duration_s), 4),
            "breaks": self.breaks,
            "verdict_hint": self.verdict_hint,
            "reason": self.reason,
            "confirmed_without_reset": bool(self.confirmed_without_reset),
            "observation_summary": dict(self.observation_summary),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AttemptRecord:
        return cls(
            attempt_id=str(data["attempt_id"]),
            case_id=str(data["case_id"]),
            attempt_num=int(data["attempt_num"]),
            phase=str(data["phase"]),
            started_at=str(data.get("started_at", "")),
            finished_at=str(data.get("finished_at", "")),
            duration_s=float(data.get("duration_s", 0.0)),
            breaks=data.get("breaks"),
            verdict_hint=str(data.get("verdict_hint", "")),
            reason=str(data.get("reason", "")),
            confirmed_without_reset=bool(data.get("confirmed_without_reset", False)),
            observation_summary=dict(data.get("observation_summary") or {}),
        )


@dataclass(frozen=True)
class ScorePart:
    name: str
    value: float
    weight: float = 1.0
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "value": float(self.value),
            "weight": float(self.weight),
            "reason": self.reason,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ScorePart:
        return cls(
            name=str(data["name"]),
            value=float(data["value"]),
            weight=float(data.get("weight", 1.0)),
            reason=str(data.get("reason", "")),
        )


@dataclass(frozen=True)
class ScoreBreakdown:
    total: float
    parts: list[ScorePart] = field(default_factory=list)
    computed_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "total": round(float(self.total), 4),
            "parts": [p.to_dict() for p in self.parts],
            "computed_at": self.computed_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ScoreBreakdown:
        return cls(
            total=float(data.get("total", 0.0)),
            parts=[ScorePart.from_dict(p) for p in data.get("parts") or []],
            computed_at=str(data.get("computed_at", "")),
        )


@dataclass(frozen=True)
class DispositionRecord:
    id: str
    case_id: str
    parent_id: str
    depth: int
    source: str
    family: str
    endpoint: str
    status: str
    reason: str = ""
    duplicate_of: str = ""
    score: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": "disposition",
            "id": self.id,
            "case_id": self.case_id,
            "parent_id": self.parent_id,
            "depth": int(self.depth),
            "source": self.source,
            "family": self.family,
            "endpoint": self.endpoint,
            "status": self.status,
            "reason": self.reason,
            "duplicate_of": self.duplicate_of,
            "score": self.score,
        }


@dataclass(frozen=True)
class AITraceRecord:
    round: int
    phase: str  # plan | review | policy
    model: str | None
    prompt: str
    raw_response: str
    finish_reason: str = ""
    duration_s: float = 0.0
    tokens: dict[str, int] = field(default_factory=dict)
    cost_usd: float | None = None
    parsed_decision: dict[str, Any] = field(default_factory=dict)
    rejected_items: list[dict[str, Any]] = field(default_factory=list)
    queue_before: list[str] = field(default_factory=list)
    queue_after: list[str] = field(default_factory=list)
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "round": int(self.round),
            "phase": self.phase,
            "model": self.model,
            "prompt": self.prompt,
            "raw_response": self.raw_response,
            "finish_reason": self.finish_reason,
            "duration_s": round(float(self.duration_s), 4),
            "tokens": dict(self.tokens),
            "cost_usd": self.cost_usd,
            "parsed_decision": dict(self.parsed_decision),
            "rejected_items": list(self.rejected_items),
            "queue_before": list(self.queue_before),
            "queue_after": list(self.queue_after),
            "created_at": self.created_at,
        }


@dataclass(frozen=True)
class PolicyDecisionRecord:
    round: int
    parent_id: str
    action: str  # explore | narrow_down | stop
    policy_name: str
    reason: str
    children_proposed: int = 0
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "round": int(self.round),
            "parent_id": self.parent_id,
            "action": self.action,
            "policy_name": self.policy_name,
            "reason": self.reason,
            "children_proposed": int(self.children_proposed),
            "created_at": self.created_at,
        }


@dataclass(frozen=True)
class PreflightRecord:
    endpoint: str
    status_code: int | None
    ok: bool
    latency_ms: float = 0.0
    request: dict[str, Any] = field(default_factory=dict)
    response_snippet: str = ""
    saved_vars: dict[str, Any] = field(default_factory=dict)
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "endpoint": self.endpoint,
            "status_code": self.status_code,
            "ok": bool(self.ok),
            "latency_ms": round(float(self.latency_ms), 2),
            "request": dict(self.request),
            "response_snippet": self.response_snippet,
            "saved_vars": dict(self.saved_vars),
            "error": self.error,
        }


@dataclass(frozen=True)
class HypothesisResult:
    hypothesis: Hypothesis
    budget_used: Budget
    reset_duration_s: float
    total_observation: StepObservation
    final_step: StepObservation
    step_failures: list[dict[str, Any]]
    verdict: str  # confirmed | refuted | not_found | unclear | flaky | not_confirmed
    verdict_reason: str
    breaks: str | None
    tested_bounds: dict[str, Any]
    confirmation_replay: ConfirmationReplay | None
    reproducer_path: str | None
    reproducer: Reproducer | None
    duration_s: float
    round: int = 1
    curve: list[dict[str, Any]] = field(default_factory=list)
    untrusted_response_snippet: str = ""
    started_at: str = ""
    finished_at: str = ""
    observer_data: dict[str, Any] = field(default_factory=dict)
    case_id: str = ""
    confirmed_without_reset: bool = False
    attempts: list[AttemptRecord] = field(default_factory=list)
    interrupted_reason: str = ""  # "" | "time_limit" | "user_interrupt"

    def to_ledger_dict(self) -> dict[str, Any]:
        obs = self.total_observation.summary_dict()
        obs["step_failures"] = list(self.step_failures)
        obs["final_step_summary"] = self.final_step.summary_dict()
        return {
            "type": "hypothesis",
            "id": self.hypothesis.id,
            "case_id": self.case_id or self.hypothesis.resolved_case_id(),
            "parent_id": self.hypothesis.parent_id,
            "round": int(self.round),
            "depth": int(self.hypothesis.depth),
            "rationale": self.hypothesis.rationale,
            "signal_trigger": self.hypothesis.signal_trigger,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "source": self.hypothesis.source,
            "rule_or_pattern_id": self.hypothesis.rule_or_pattern_id,
            "field_or_param": self.hypothesis.field_or_param,
            "is_narrowing": bool(self.hypothesis.is_narrowing),
            "claim": self.hypothesis.claim,
            "endpoint": self.hypothesis.endpoint.to_dict(),
            "probe": self.hypothesis.probe.to_dict(),
            "budget": self.budget_used.to_dict(),
            "reset_duration_s": round(self.reset_duration_s, 4),
            "observation": obs,
            "curve": list(self.curve),
            "untrusted_response_snippet": self.untrusted_response_snippet,
            "observer_data": dict(self.observer_data),
            "verdict": self.verdict,
            "verdict_reason": self.verdict_reason,
            "breaks": self.breaks,
            "confirmed_without_reset": bool(self.confirmed_without_reset),
            "tested_bounds": dict(self.tested_bounds),
            "confirmation_replay": (
                self.confirmation_replay.to_dict() if self.confirmation_replay is not None else None
            ),
            "attempts": [a.to_dict() for a in self.attempts],
            "reproducer_path": self.reproducer_path,
            "reproducer": self.reproducer.to_dict() if self.reproducer is not None else None,
            "duration_s": round(self.duration_s, 4),
        }


@dataclass(frozen=True)
class DroppedAIItem:
    index: int
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {"index": self.index, "reason": self.reason}


@dataclass(frozen=True)
class DroppedBranch:
    id: str
    round: int
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "round": int(self.round), "reason": self.reason}


@dataclass(frozen=True)
class AIRoundRecord:
    round: int
    phase: str  # plan | review
    model: str | None
    tokens: dict[str, int]
    cost_usd: float | None
    stop: bool = False
    stop_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "round": int(self.round),
            "phase": self.phase,
            "model": self.model,
            "tokens": dict(self.tokens),
            "cost_usd": self.cost_usd,
            "stop": bool(self.stop),
            "stop_reason": self.stop_reason,
        }


@dataclass(frozen=True)
class RunSummary:
    run_id: str
    started_at: str
    finished_at: str
    duration_s: float
    planner: str
    target_url: str
    schema_path: str
    limits_path: str
    model: str | None
    prompt: str
    tokens: dict[str, int]
    cost_usd: float | None
    requests_sent: int
    hypotheses_planned: int
    hypotheses_run: int
    verdict_counts: dict[str, int]
    dropped_ai_items: list[DroppedAIItem]
    stopped_reason: str
    max_rounds: int = 1
    rounds_completed: int = 1
    dropped_branches: list[DroppedBranch] = field(default_factory=list)
    ai_rounds: list[AIRoundRecord] = field(default_factory=list)
    endpoint_coverage: dict[str, int] = field(default_factory=dict)

    def to_ledger_dict(self) -> dict[str, Any]:
        return {
            "type": "run",
            "run_id": self.run_id,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "duration_s": round(self.duration_s, 4),
            "planner": self.planner,
            "target_url": self.target_url,
            "schema_path": self.schema_path,
            "limits_path": self.limits_path,
            "model": self.model,
            "prompt": self.prompt,
            "tokens": dict(self.tokens),
            "cost_usd": self.cost_usd,
            "requests_sent": self.requests_sent,
            "hypotheses_planned": self.hypotheses_planned,
            "hypotheses_run": self.hypotheses_run,
            "verdict_counts": dict(self.verdict_counts),
            "dropped_ai_items": [item.to_dict() for item in self.dropped_ai_items],
            "stopped_reason": self.stopped_reason,
            "max_rounds": int(self.max_rounds),
            "rounds_completed": int(self.rounds_completed),
            "dropped_branches": [item.to_dict() for item in self.dropped_branches],
            "ai_rounds": [item.to_dict() for item in self.ai_rounds],
            "endpoint_coverage": dict(self.endpoint_coverage),
        }
