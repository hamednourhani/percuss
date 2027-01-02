"""HTTP probe runner with hard safety caps, reset handling, and confirmation replay."""

from __future__ import annotations

import json
import re
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Any, Callable, Sequence

import httpx

from percuss.events import EventStream, utc_now_iso
from percuss.observers import Observer, ObserverManager
from percuss.judge import (
    all_statuses_are_4xx,
    breaks_are_compatible,
    check_limit_break,
    decide_verdict,
)
from percuss.models import (
    AttemptRecord,
    BreakLimits,
    Budget,
    ConfirmationReplay,
    Hypothesis,
    HypothesisResult,
    PreflightRecord,
    ProbeExecution,
    Reproducer,
    Step,
    StepObservation,
    latency_summary,
)
from percuss.safety import (
    HARD_LIMITS,
    PayloadTooLargeError,
    SafetyLimits,
    clamp_budget,
    sanitize_response_snippet,
    validate_base_url,
)
from percuss.template import (
    PointerError,
    TemplateError,
    render_step,
    resolve_json_pointer,
    substitute_ramp_size,
)


RAMP_MAX_EXTENSIONS = 3
RAMP_EXTENSION_FACTOR = 4
RAMP_MAX_JUMP_FACTOR = 16
RAMP_RISING_RATIO = 5.0
RAMP_RISING_MIN_MS = 20.0
RAMP_RISING_MIN_DELTA_MS = 15.0
RAMP_LINEAR_MIN_R2 = 0.7
SOAK_SLICES = 6
BREAK_PRECEDENCE = {"crash": 0, "hang": 1, "error": 2, "slow": 3}


def fit_linear_curve(curve: list[dict[str, Any]]) -> tuple[float, float, float] | None:
    """Fit ``median_ms = overhead + slope * size`` via OLS; return ``(overhead, slope, r2)``."""
    pts = [
        (float(p["size"]), float(p["median_ms"]))
        for p in curve
        if "size" in p and p.get("size") is not None and p.get("median_ms") is not None
    ]
    if len(pts) < 2:
        return None
    xs = [x for x, _ in pts]
    ys = [y for _, y in pts]
    if len(set(xs)) < 2:
        return None
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    sxx = sum((x - mean_x) ** 2 for x in xs)
    if sxx <= 0:
        return None
    sxy = sum((x - mean_x) * (y - mean_y) for x, y in pts)
    slope = sxy / sxx
    overhead = mean_y - slope * mean_x
    ss_tot = sum((y - mean_y) ** 2 for y in ys)
    ss_res = sum((y - (overhead + slope * x)) ** 2 for x, y in pts)
    r2 = 1.0 if ss_tot == 0 else max(0.0, 1.0 - ss_res / ss_tot)
    return overhead, slope, r2


def curve_is_rising(curve: list[dict[str, Any]]) -> bool:
    """True when a ramp curve shows clear linear growth (D4 #7; handles fixed overhead)."""
    pts = [
        (float(p["size"]), float(p["median_ms"]))
        for p in curve
        if "size" in p and p.get("size") is not None and p.get("median_ms") is not None
    ]
    if len(pts) < 2:
        return False
    first_y = pts[0][1]
    last_y = pts[-1][1]
    if last_y <= first_y or last_y < RAMP_RISING_MIN_MS:
        return False
    if (last_y - first_y) < RAMP_RISING_MIN_DELTA_MS:
        return False
    fit = fit_linear_curve(curve)
    if fit is None:
        return False
    _, slope, r2 = fit
    return slope > 0 and r2 >= RAMP_LINEAR_MIN_R2


def predict_next_ramp_size(
    curve: list[dict[str, Any]],
    slow_threshold_s: float,
) -> int | None:
    """Predict the next ramp size from a linear fit, clamped to ``[last*4, last*16]`` (D4 #7)."""
    pts = [
        (int(p["size"]), float(p["median_ms"]))
        for p in curve
        if "size" in p and p.get("size") is not None and p.get("median_ms") is not None
    ]
    if len(pts) < 2:
        return None
    last_size = pts[-1][0]
    min_next = last_size * RAMP_EXTENSION_FACTOR
    max_next = last_size * RAMP_MAX_JUMP_FACTOR
    fit = fit_linear_curve(curve)
    if fit is None:
        return min_next
    overhead, slope, _ = fit
    if slope <= 0:
        return min_next
    target_ms = max(1.0, float(slow_threshold_s) * 1000.0 * 1.25)
    needed = int((target_ms - overhead) / slope)
    return max(min_next, min(max_next, needed))


def _matches_expected_statuses(obs: StepObservation, expected: list[int]) -> bool:
    """True when ``expected`` is non-empty and every recorded response matches it (D4 #1)."""
    if not expected or obs.requests_sent == 0:
        return False
    if obs.connection_failures > 0 or obs.timeouts > 0:
        return False
    allowed = set(int(c) for c in expected)
    return all(int(code) in allowed for code, count in obs.status_counts.items() if count > 0)


def quartile_curve(obs: StepObservation, *, sequential: bool) -> list[dict[str, Any]]:
    """Per-quartile median latency for long sequential repeats (drift signal)."""
    lat = obs.latencies_ms
    if not sequential or len(lat) < 20:
        return []
    out: list[dict[str, Any]] = []
    size = len(lat) // 4
    for q in range(4):
        chunk = lat[q * size : (q + 1) * size if q < 3 else len(lat)]
        out.append({"quartile": q + 1, "median_ms": latency_summary(chunk)["median"]})
    return out


@dataclass
class _SendOutcome:
    status_code: int | None = None
    latency_ms: float = 0.0
    payload_bytes: int = 0
    response_body: bytes = b""
    error_kind: str | None = None  # "timeout" | "crash" | "payload_too_large" | "template"
    error_detail: str = ""


class Runner:
    """Executes hypotheses and standalone reproducers against a local HTTP service."""

    def __init__(
        self,
        base_url: str,
        limits: BreakLimits,
        reset_cmd: str,
        deadline: float,
        safety: SafetyLimits = HARD_LIMITS,
        reset_timeout_s: float = 60.0,
        events: EventStream | None = None,
        observers: Sequence[Observer] | None = None,
        stop_event: threading.Event | None = None,
    ) -> None:
        self.base_url = validate_base_url(base_url, safety)
        self.limits = limits
        self.reset_cmd = reset_cmd
        self.deadline = deadline
        self.safety = safety
        self.reset_timeout_s = float(reset_timeout_s)
        self.events = events
        self._stop_event = stop_event
        self._observers = ObserverManager(observers)
        self._client = httpx.Client(
            base_url=self.base_url,
            follow_redirects=False,
            limits=httpx.Limits(
                max_connections=max(1, safety.max_parallel),
                max_keepalive_connections=max(1, safety.max_parallel),
            ),
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> Runner:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _remaining_time(self) -> float:
        return self.deadline - time.monotonic()

    def _is_stopped(self) -> bool:
        return self._stop_event is not None and self._stop_event.is_set()

    def _emit(self, event: str, message: str | None = None, **fields: Any) -> None:
        if self.events is not None:
            self.events.emit(event, message=message, **fields)

    def _run_reset(self, hypothesis_id: str, phase: str) -> tuple[bool, float, str]:
        remaining = self._remaining_time()
        if remaining <= 0:
            self._emit(
                "reset_done",
                message=f"  reset ({phase}) skipped: run time budget exhausted",
                hypothesis_id=hypothesis_id,
                phase=phase,
                exit_code=-1,
                duration_s=0.0,
                error="run time budget exhausted",
            )
            return False, 0.0, "run time budget exhausted"

        timeout = max(0.1, min(self.reset_timeout_s, remaining))
        t0 = time.monotonic()
        try:
            proc = subprocess.run(
                self.reset_cmd,
                shell=True,
                timeout=timeout,
                capture_output=True,
                text=True,
            )
        except subprocess.TimeoutExpired:
            dur = time.monotonic() - t0
            err = f"reset timed out after {timeout:.1f}s"
            self._emit(
                "reset_done",
                message=f"  reset ({phase}) FAILED ({dur:.2f}s): {err}",
                hypothesis_id=hypothesis_id,
                phase=phase,
                exit_code=-1,
                duration_s=round(dur, 4),
                error=err,
            )
            return False, dur, err
        except OSError as exc:
            dur = time.monotonic() - t0
            err = f"reset execution error: {exc}"
            self._emit(
                "reset_done",
                message=f"  reset ({phase}) FAILED ({dur:.2f}s): {err}",
                hypothesis_id=hypothesis_id,
                phase=phase,
                exit_code=-1,
                duration_s=round(dur, 4),
                error=err,
            )
            return False, dur, err

        dur = time.monotonic() - t0
        if proc.returncode != 0:
            stderr_tail = (proc.stderr or proc.stdout or "").strip()[-300:]
            err = f"exit code {proc.returncode}" + (f": {stderr_tail}" if stderr_tail else "")
            self._emit(
                "reset_done",
                message=f"  reset ({phase}) FAILED ({dur:.2f}s): {err}",
                hypothesis_id=hypothesis_id,
                phase=phase,
                exit_code=proc.returncode,
                duration_s=round(dur, 4),
                error=err,
            )
            return False, dur, err

        self._emit(
            "reset_done",
            message=f"  reset ({phase}) ok ({dur:.2f}s)",
            hypothesis_id=hypothesis_id,
            phase=phase,
            exit_code=0,
            duration_s=round(dur, 4),
            error="",
        )
        return True, dur, ""

    def _send_one(
        self,
        step: Step,
        variables: dict[str, Any],
        send_index: int,
        ramp_size: int | None,
        budget: Budget,
    ) -> _SendOutcome:
        if self._is_stopped():
            return _SendOutcome(error_kind="stopped", error_detail="interrupted by user")
        remaining = self._remaining_time()
        if remaining <= 0:
            return _SendOutcome(error_kind="run_deadline", error_detail="run time budget exhausted")

        try:
            rendered = render_step(
                step,
                variables=variables,
                send_index=send_index,
                ramp_size=ramp_size,
                max_payload_bytes=budget.max_payload_bytes,
            )
        except PayloadTooLargeError as exc:
            return _SendOutcome(error_kind="payload_too_large", error_detail=str(exc))
        except TemplateError as exc:
            return _SendOutcome(error_kind="template", error_detail=str(exc))

        # D4 #4: never enforce a request timeout shorter than limits.hang_timeout_s
        effective_timeout = max(budget.timeout_s, self.limits.hang_timeout_s)
        timeout_s = max(0.01, min(effective_timeout, self.safety.max_run_seconds, remaining))
        headers: dict[str, str] = {}
        if rendered.body_bytes is not None:
            headers["content-type"] = "application/json"
        payload_bytes = len(rendered.body_bytes) if rendered.body_bytes is not None else 0

        t0 = time.monotonic()
        try:
            resp = self._client.request(
                method=rendered.method,
                url=rendered.path,
                params=rendered.query or None,
                content=rendered.body_bytes,
                headers=headers or None,
                timeout=timeout_s,
            )
            latency_ms = (time.monotonic() - t0) * 1000.0
            return _SendOutcome(
                status_code=resp.status_code,
                latency_ms=latency_ms,
                payload_bytes=payload_bytes,
                response_body=resp.content,
            )
        except httpx.TimeoutException as exc:
            latency_ms = (time.monotonic() - t0) * 1000.0
            if self._is_stopped():
                return _SendOutcome(
                    latency_ms=latency_ms,
                    payload_bytes=payload_bytes,
                    error_kind="stopped",
                    error_detail="interrupted by user",
                )
            # C1: distinguish run wall-clock expiry from a genuine service hang
            if remaining < effective_timeout and self._remaining_time() <= 0.05:
                return _SendOutcome(
                    latency_ms=latency_ms,
                    payload_bytes=payload_bytes,
                    error_kind="run_deadline",
                    error_detail="run time budget exhausted",
                )
            return _SendOutcome(
                latency_ms=latency_ms,
                payload_bytes=payload_bytes,
                error_kind="timeout",
                error_detail=str(exc) or "request timed out",
            )
        except httpx.InvalidURL as exc:
            latency_ms = (time.monotonic() - t0) * 1000.0
            return _SendOutcome(
                latency_ms=latency_ms,
                payload_bytes=payload_bytes,
                error_kind="payload_too_large",
                error_detail=f"{type(exc).__name__}: {exc}",
            )
        except httpx.RequestError as exc:
            latency_ms = (time.monotonic() - t0) * 1000.0
            if self._is_stopped():
                return _SendOutcome(
                    latency_ms=latency_ms,
                    payload_bytes=payload_bytes,
                    error_kind="stopped",
                    error_detail="interrupted by user",
                )
            return _SendOutcome(
                latency_ms=latency_ms,
                payload_bytes=payload_bytes,
                error_kind="crash",
                error_detail=f"{type(exc).__name__}: {exc}",
            )

    def _record_outcome(self, obs: StepObservation, outcome: _SendOutcome) -> None:
        if outcome.error_kind == "timeout":
            obs.record_timeout(outcome.error_detail, outcome.latency_ms, outcome.payload_bytes)
        elif outcome.error_kind == "crash":
            obs.record_connection_failure(outcome.error_detail, outcome.latency_ms, outcome.payload_bytes)
        elif outcome.status_code is not None:
            obs.record_status(outcome.status_code, outcome.latency_ms, outcome.payload_bytes)
            if outcome.status_code >= 400 and outcome.response_body and not obs.response_snippet:
                obs.response_snippet = sanitize_response_snippet(
                    outcome.response_body, self.safety.max_response_snippet_chars
                )

    def _extract_saves(self, step: Step, outcome: _SendOutcome) -> tuple[dict[str, Any], str]:
        if not step.save:
            return {}, ""
        try:
            parsed = httpx.Response(
                status_code=outcome.status_code or 200,
                content=outcome.response_body,
            ).json()
        except ValueError as exc:
            return {}, f"save failed: response is not valid JSON ({exc})"

        saved: dict[str, Any] = {}
        for var_name, pointer in step.save.items():
            try:
                saved[var_name] = resolve_json_pointer(parsed, pointer)
            except PointerError as exc:
                return {}, f"save '{var_name}' failed: {exc}"
        return saved, ""

    def _extract_step_vars(
        self,
        step: Step,
        outcomes: list[_SendOutcome],
    ) -> tuple[dict[str, Any], str]:
        """Extract scalar ``save`` (last 2xx) and list ``save_collect`` (all 2xx) vars (D10)."""
        if not step.save and not step.save_collect:
            return {}, ""
        ok_outcomes = [
            o for o in outcomes if o.status_code is not None and 200 <= o.status_code < 300
        ]
        if not ok_outcomes:
            return {}, "save failed: no successful 2xx response"
        saved: dict[str, Any] = {}
        if step.save:
            scalar, err = self._extract_saves(step, ok_outcomes[-1])
            if err:
                return {}, err
            saved.update(scalar)
        if step.save_collect:
            collected: dict[str, list[Any]] = {name: [] for name in step.save_collect}
            for o in ok_outcomes:
                try:
                    parsed = json.loads(o.response_body.decode("utf-8"))
                except (ValueError, UnicodeDecodeError) as exc:
                    return {}, f"save_collect failed: response is not valid JSON ({exc})"
                for var_name, pointer in step.save_collect.items():
                    try:
                        collected[var_name].append(resolve_json_pointer(parsed, pointer))
                    except PointerError as exc:
                        return {}, f"save_collect failed for '{var_name}': {exc}"
            saved.update(collected)
        return saved, ""

    def _execute_step_sends(
        self,
        step: Step,
        *,
        variables: dict[str, Any],
        ramp_size: int | None,
        budget: Budget,
        remaining_requests: int,
        repeat_override: int | None = None,
        parallel_override: int | None = None,
        index_offset: int = 0,
    ) -> tuple[StepObservation, list[_SendOutcome], bool, str]:
        """Run ``repeat`` sends of a single step (respecting parallel & request budgets)."""
        target_repeat = max(1, repeat_override if repeat_override is not None else step.repeat)
        if target_repeat > remaining_requests:
            actual_repeat = max(0, remaining_requests)
            truncated = True
        else:
            actual_repeat = target_repeat
            truncated = False

        obs = StepObservation()
        outcomes: list[_SendOutcome] = []
        if actual_repeat == 0:
            return obs, outcomes, True, "request budget exhausted"

        parallel = max(
            1,
            min(
                parallel_override if parallel_override is not None else step.parallel,
                budget.max_parallel,
                self.safety.max_parallel,
                actual_repeat,
            ),
        )

        if parallel == 1:
            for send_index in range(1, actual_repeat + 1):
                if self._is_stopped():
                    obs.aborted_by_stop = True
                    return obs, outcomes, True, "interrupted by user"
                if self._remaining_time() <= 0:
                    obs.aborted_by_deadline = True
                    return obs, outcomes, True, "run time budget exhausted"
                outcome = self._send_one(step, variables, send_index + index_offset, ramp_size, budget)
                if outcome.error_kind == "stopped":
                    obs.aborted_by_stop = True
                    return obs, outcomes, True, outcome.error_detail
                if outcome.error_kind == "run_deadline":
                    obs.aborted_by_deadline = True
                    return obs, outcomes, True, outcome.error_detail
                if outcome.error_kind == "template":
                    obs.template_error = outcome.error_detail
                    return obs, outcomes, True, outcome.error_detail
                if outcome.error_kind == "payload_too_large":
                    return obs, outcomes, True, outcome.error_detail
                outcomes.append(outcome)
                self._record_outcome(obs, outcome)
            return obs, outcomes, truncated, "request budget exhausted" if truncated else ""

        with ThreadPoolExecutor(max_workers=parallel) as pool:
            futures = [
                pool.submit(self._send_one, step, dict(variables), send_index + index_offset, ramp_size, budget)
                for send_index in range(1, actual_repeat + 1)
            ]
            for fut in as_completed(futures):
                outcome = fut.result()
                if outcome.error_kind == "stopped":
                    obs.aborted_by_stop = True
                    for pending in futures:
                        pending.cancel()
                    return obs, outcomes, True, outcome.error_detail
                if outcome.error_kind == "run_deadline":
                    obs.aborted_by_deadline = True
                    for pending in futures:
                        pending.cancel()
                    return obs, outcomes, True, outcome.error_detail
                if outcome.error_kind == "template":
                    obs.template_error = outcome.error_detail
                    for pending in futures:
                        pending.cancel()
                    return obs, outcomes, True, outcome.error_detail
                if outcome.error_kind == "payload_too_large":
                    return obs, outcomes, True, outcome.error_detail
                outcomes.append(outcome)
                self._record_outcome(obs, outcome)
        return obs, outcomes, truncated, "request budget exhausted" if truncated else ""

    def _emit_tick(
        self,
        hypothesis_id: str,
        step_index: int,
        ramp_size: int | None,
        obs: StepObservation,
    ) -> None:
        summary = obs.summary_dict()
        label = f"size={ramp_size}" if ramp_size is not None else f"step={step_index}"
        self._emit(
            "probe_tick",
            message=(
                f"  {label}: req={summary['requests_sent']} "
                f"status={summary['status_counts']} "
                f"med={summary['latencies_ms']['median']:.1f}ms"
            ),
            hypothesis_id=hypothesis_id,
            step_index=step_index,
            ramp_size=ramp_size,
            requests_sent=summary["requests_sent"],
            status_counts=summary["status_counts"],
            latency_ms=summary["latencies_ms"],
            payload_bytes=obs.max_payload_bytes_sent,
            errors=list(obs.errors),
        )

    def _maybe_confirm_slow(
        self,
        step: Step,
        obs: StepObservation,
        *,
        variables: dict[str, Any],
        ramp_size: int | None,
        budget: Budget,
        remaining_requests: int,
    ) -> tuple[bool, str]:
        """If a single send exceeded ``slow_threshold_s``, send ``slow_samples - 1`` more."""
        if (
            obs.requests_sent != 1
            or obs.connection_failures > 0
            or obs.timeouts > 0
            or not obs.latencies_ms
        ):
            return False, ""
        first_s = obs.latencies_ms[0] / 1000.0
        if first_s <= self.limits.slow_threshold_s:
            return False, ""
        extra_needed = max(0, self.limits.slow_samples - 1)
        if extra_needed == 0:
            return False, ""

        extra_obs, _, aborted, reason = self._execute_step_sends(
            step,
            variables=variables,
            ramp_size=ramp_size,
            budget=budget,
            remaining_requests=remaining_requests,
            repeat_override=extra_needed,
            parallel_override=1,
        )
        obs.merge(extra_obs)
        return aborted, reason

    def _build_reproducer(
        self,
        claim: str,
        breaks: str,
        steps: list[Step],
        *,
        ramp_size: int | None = None,
        setup: list[Step] | None = None,
    ) -> Reproducer:
        concrete_steps = [
            substitute_ramp_size(s, ramp_size) if ramp_size is not None else s for s in steps
        ]
        last = concrete_steps[-1]
        if breaks == "slow" and last.repeat < self.limits.slow_samples:
            concrete_steps[-1] = Step(
                method=last.method,
                path=last.path,
                query=dict(last.query),
                json=last.json,
                repeat=self.limits.slow_samples,
                parallel=1 if last.parallel <= 1 else min(last.parallel, self.limits.slow_samples),
                save=dict(last.save),
                save_collect=dict(last.save_collect),
                expected_statuses=list(last.expected_statuses),
            )
        return Reproducer(claim=claim, breaks=breaks, steps=concrete_steps, setup=list(setup or []))

    def _run_setup_steps(
        self,
        setup_steps: list[Step],
        budget: Budget,
        remaining_req: int,
        execution: ProbeExecution,
        hypothesis: Hypothesis,
    ) -> tuple[dict[str, Any], int, bool]:
        """Execute prerequisite setup steps sequentially, collecting scalar & list vars (D10)."""
        variables: dict[str, Any] = {}
        for idx, s_step in enumerate(setup_steps):
            obs, outcomes, aborted, reason = self._execute_step_sends(
                s_step,
                variables=variables,
                ramp_size=None,
                budget=budget,
                remaining_requests=remaining_req,
            )
            execution.total_observation.merge(obs)
            remaining_req = budget.max_requests - execution.total_observation.requests_sent
            execution.final_step = obs
            if obs.aborted_by_stop:
                execution.aborted_by_stop = True
                execution.aborted_by_budget = True
                execution.safety_note = reason
                return variables, remaining_req, True
            if obs.aborted_by_deadline:
                execution.aborted_by_deadline = True
                execution.aborted_by_budget = True
                execution.safety_note = reason
                return variables, remaining_req, True
            if obs.template_error:
                execution.template_error = obs.template_error
                execution.aborted_by_budget = True
                execution.safety_note = obs.template_error
                return variables, remaining_req, True
            if aborted and obs.requests_sent == 0:
                execution.aborted_by_budget = True
                execution.safety_note = f"setup step {idx} skipped: {reason}"
                return variables, remaining_req, True
            setup_break, _ = check_limit_break(obs, self.limits)
            if setup_break in {"crash", "hang", "error"}:
                execution.completed_any_bound = True
                execution.candidate_reproducer = self._build_reproducer(
                    f"{hypothesis.claim} (setup step {idx})",
                    setup_break,
                    setup_steps[: idx + 1],
                )
                return variables, remaining_req, True
            if s_step.expected_statuses:
                if not _matches_expected_statuses(obs, s_step.expected_statuses):
                    codes = sorted(int(c) for c, n in obs.status_counts.items() if n > 0)
                    msg = f"HTTP {codes} (expected {s_step.expected_statuses})"
                    execution.setup_step_failed = True
                    execution.failed_step_index = idx
                    execution.failure_reason = msg
                    execution.step_failures.append({"step_index": idx, "reason": msg, "status_codes": codes})
                    return variables, remaining_req, True
            else:
                bad_codes = sorted(
                    int(c)
                    for c, n in obs.status_counts.items()
                    if n > 0 and (int(c) >= 400 or int(c) < 200)
                )
                if bad_codes:
                    msg = f"HTTP {bad_codes}"
                    execution.setup_step_failed = True
                    execution.failed_step_index = idx
                    execution.failure_reason = msg
                    execution.step_failures.append({"step_index": idx, "reason": msg, "status_codes": bad_codes})
                    return variables, remaining_req, True
            if s_step.save or s_step.save_collect:
                saved, save_err = self._extract_step_vars(s_step, outcomes)
                if save_err:
                    execution.setup_step_failed = True
                    execution.failed_step_index = idx
                    execution.failure_reason = save_err
                    execution.step_failures.append({"step_index": idx, "reason": save_err})
                    return variables, remaining_req, True
                variables.update(saved)
        return variables, remaining_req, False

    def _run_single_or_burst(
        self,
        hypothesis: Hypothesis,
        budget: Budget,
        execution: ProbeExecution,
    ) -> None:
        explicit_setup = list(hypothesis.probe.setup)
        inline_setup = hypothesis.probe.steps[:-1] if len(hypothesis.probe.steps) > 1 else []
        setup_steps = explicit_setup + inline_setup
        step = hypothesis.probe.steps[-1]
        if len(setup_steps) + 1 > self.safety.max_sequence_steps:
            execution.aborted_by_budget = True
            execution.safety_note = (
                f"probe has {len(setup_steps) + 1} steps, exceeding cap of {self.safety.max_sequence_steps}"
            )
            return
        variables: dict[str, Any] = {}
        remaining_req = budget.max_requests
        if setup_steps:
            variables, remaining_req, stop = self._run_setup_steps(
                setup_steps, budget, remaining_req, execution, hypothesis
            )
            if stop:
                return
        obs, _, aborted, reason = self._execute_step_sends(
            step,
            variables=variables,
            ramp_size=None,
            budget=budget,
            remaining_requests=remaining_req,
        )
        if hypothesis.probe.kind == "single" and step.repeat == 1 and not aborted:
            remaining_req = remaining_req - obs.requests_sent
            slow_aborted, slow_reason = self._maybe_confirm_slow(
                step,
                obs,
                variables=variables,
                ramp_size=None,
                budget=budget,
                remaining_requests=remaining_req,
            )
            if slow_aborted:
                aborted = True
                reason = slow_reason

        execution.total_observation.merge(obs)
        execution.final_step = obs
        execution.tested_bounds = {
            "requests_sent": obs.requests_sent,
            "max_parallel": min(step.parallel, budget.max_parallel, self.safety.max_parallel),
            "max_payload_bytes_sent": obs.max_payload_bytes_sent,
        }
        if obs.requests_sent > 0:
            execution.curve.append(
                {
                    "step": 0,
                    "status": dict(sorted(obs.status_counts.items())),
                    "median_ms": latency_summary(obs.latencies_ms)["median"],
                }
            )
            execution.curve.extend(quartile_curve(obs, sequential=step.parallel <= 1))
            self._emit_tick(hypothesis.id, 0, None, obs)
        if obs.aborted_by_stop:
            execution.aborted_by_stop = True
        if obs.aborted_by_deadline:
            execution.aborted_by_deadline = True
        if obs.template_error:
            execution.template_error = obs.template_error
        if aborted:
            execution.aborted_by_budget = True
            execution.safety_note = reason
        if obs.requests_sent > 0 and not aborted:
            execution.completed_any_bound = True

        breaks, _ = check_limit_break(obs, self.limits)
        if breaks is not None and not obs.aborted_by_deadline and not obs.aborted_by_stop:
            execution.candidate_reproducer = self._build_reproducer(
                hypothesis.claim, breaks, [*inline_setup, step], setup=explicit_setup
            )

    def _run_ramp(
        self,
        hypothesis: Hypothesis,
        budget: Budget,
        execution: ProbeExecution,
    ) -> None:
        explicit_setup = list(hypothesis.probe.setup)
        inline_setup = hypothesis.probe.steps[:-1] if len(hypothesis.probe.steps) > 1 else []
        setup_steps = explicit_setup + inline_setup
        step = hypothesis.probe.steps[-1]
        if len(setup_steps) + 1 > self.safety.max_sequence_steps:
            execution.aborted_by_budget = True
            execution.safety_note = (
                f"probe has {len(setup_steps) + 1} steps, exceeding cap of {self.safety.max_sequence_steps}"
            )
            return
        sizes = list(hypothesis.probe.ramp_sizes)
        tested_sizes: list[int] = []
        variables: dict[str, Any] = {}
        remaining_req = budget.max_requests
        extensions = 0
        pos = 0
        bisected_highest: int | None = None
        if setup_steps:
            variables, remaining_req, stop = self._run_setup_steps(
                setup_steps, budget, remaining_req, execution, hypothesis
            )
            if stop:
                execution.tested_bounds = {
                    "ramp_sizes_tested": tested_sizes,
                    "auto_extended": extensions,
                    "requests_sent": execution.total_observation.requests_sent,
                    "max_parallel": 1,
                    "max_payload_bytes_sent": execution.total_observation.max_payload_bytes_sent,
                }
                return

        while pos < len(sizes):
            size = sizes[pos]
            pos += 1
            if self._is_stopped():
                execution.aborted_by_stop = True
                execution.aborted_by_budget = True
                execution.safety_note = "interrupted by user"
                break
            if self._remaining_time() <= 0:
                execution.aborted_by_deadline = True
                execution.aborted_by_budget = True
                execution.safety_note = "run time budget exhausted"
                break
            if remaining_req <= 0:
                execution.aborted_by_budget = True
                execution.safety_note = "request budget exhausted"
                break

            obs, _, aborted, reason = self._execute_step_sends(
                step,
                variables=variables,
                ramp_size=size,
                budget=budget,
                remaining_requests=remaining_req,
                repeat_override=1,
                parallel_override=1,
            )
            if obs.aborted_by_stop:
                execution.aborted_by_stop = True
                execution.aborted_by_budget = True
                execution.safety_note = reason
                break
            if obs.aborted_by_deadline:
                execution.aborted_by_deadline = True
                execution.aborted_by_budget = True
                execution.safety_note = reason
                break
            if obs.template_error:
                execution.template_error = obs.template_error
                execution.aborted_by_budget = True
                execution.safety_note = obs.template_error
                break
            if aborted and obs.requests_sent == 0:
                execution.aborted_by_budget = True
                execution.safety_note = f"size {size} skipped: {reason}"
                break

            # Immediate stop on crash, hang, or 5xx
            breaks, _ = check_limit_break(obs, self.limits)
            if breaks in {"crash", "hang", "error"}:
                execution.total_observation.merge(obs)
                remaining_req = budget.max_requests - execution.total_observation.requests_sent
                tested_sizes.append(size)
                execution.final_step = obs
                execution.completed_any_bound = True
                execution.curve.append(
                    {
                        "size": size,
                        "status": dict(sorted(obs.status_counts.items())),
                        "median_ms": latency_summary(obs.latencies_ms)["median"],
                    }
                )
                self._emit_tick(hypothesis.id, 0, size, obs)
                execution.candidate_reproducer = self._build_reproducer(
                    f"{hypothesis.claim} (at size {size})",
                    breaks,
                    [*inline_setup, step],
                    ramp_size=size,
                    setup=explicit_setup,
                )
                break

            # Clean 4xx stops ramp; if an earlier size succeeded, bisect up to 3 midpoints (BL-9)
            if all_statuses_are_4xx(obs.status_counts):
                prev_accepted = tested_sizes[-1] if tested_sizes else None
                execution.total_observation.merge(obs)
                remaining_req = budget.max_requests - execution.total_observation.requests_sent
                tested_sizes.append(size)
                execution.final_step = obs
                execution.completed_any_bound = True
                execution.curve.append(
                    {
                        "size": size,
                        "status": dict(sorted(obs.status_counts.items())),
                        "median_ms": latency_summary(obs.latencies_ms)["median"],
                    }
                )
                self._emit_tick(hypothesis.id, 0, size, obs)
                if prev_accepted is not None and size - prev_accepted > 1 and remaining_req > 0:
                    low, high = prev_accepted, size
                    highest_accepted = prev_accepted
                    for _ in range(3):
                        if high - low <= 1 or remaining_req <= 0 or self._remaining_time() <= 0 or self._is_stopped():
                            break
                        mid = (low + high) // 2
                        if mid <= low or mid >= high:
                            break
                        b_obs, _, b_aborted, _ = self._execute_step_sends(
                            step,
                            variables=variables,
                            ramp_size=mid,
                            budget=budget,
                            remaining_requests=remaining_req,
                            repeat_override=1,
                            parallel_override=1,
                        )
                        if b_obs.aborted_by_stop or b_obs.aborted_by_deadline or b_obs.template_error:
                            break
                        b_break, _ = check_limit_break(b_obs, self.limits)
                        if b_break is None and not all_statuses_are_4xx(b_obs.status_counts):
                            self._maybe_confirm_slow(
                                step,
                                b_obs,
                                variables=variables,
                                ramp_size=mid,
                                budget=budget,
                                remaining_requests=max(0, remaining_req - b_obs.requests_sent),
                            )
                            b_break, _ = check_limit_break(b_obs, self.limits)
                        execution.total_observation.merge(b_obs)
                        remaining_req = budget.max_requests - execution.total_observation.requests_sent
                        tested_sizes.append(mid)
                        execution.curve.append(
                            {
                                "size": mid,
                                "status": dict(sorted(b_obs.status_counts.items())),
                                "median_ms": latency_summary(b_obs.latencies_ms)["median"],
                            }
                        )
                        self._emit_tick(hypothesis.id, 0, mid, b_obs)
                        if b_break is not None:
                            execution.final_step = b_obs
                            execution.candidate_reproducer = self._build_reproducer(
                                f"{hypothesis.claim} (bisected at size {mid})",
                                b_break,
                                [*inline_setup, step],
                                ramp_size=mid,
                                setup=explicit_setup,
                            )
                            break
                        if all_statuses_are_4xx(b_obs.status_counts):
                            high = mid
                        else:
                            low = mid
                            highest_accepted = mid
                        if b_aborted:
                            break
                    bisected_highest = highest_accepted
                break

            # Slow check: if single send > slow_threshold_s, send 4 more times
            extra_budget = budget.max_requests - execution.total_observation.requests_sent - obs.requests_sent
            slow_aborted, slow_reason = self._maybe_confirm_slow(
                step,
                obs,
                variables=variables,
                ramp_size=size,
                budget=budget,
                remaining_requests=extra_budget,
            )
            execution.total_observation.merge(obs)
            remaining_req = budget.max_requests - execution.total_observation.requests_sent
            tested_sizes.append(size)
            execution.final_step = obs
            execution.completed_any_bound = True
            execution.curve.append(
                {
                    "size": size,
                    "status": dict(sorted(obs.status_counts.items())),
                    "median_ms": latency_summary(obs.latencies_ms)["median"],
                }
            )
            self._emit_tick(hypothesis.id, 0, size, obs)

            breaks, _ = check_limit_break(obs, self.limits)
            if breaks is not None:
                execution.candidate_reproducer = self._build_reproducer(
                    f"{hypothesis.claim} (at size {size})",
                    breaks,
                    [*inline_setup, step],
                    ramp_size=size,
                    setup=explicit_setup,
                )
                break

            if slow_aborted:
                execution.aborted_by_budget = True
                execution.safety_note = slow_reason
                break

            # Adaptive escalation: linear fit predicts next jump (D4 #7)
            if (
                pos >= len(sizes)
                and extensions < RAMP_MAX_EXTENSIONS
                and curve_is_rising(execution.curve)
            ):
                next_size = predict_next_ramp_size(execution.curve, self.limits.slow_threshold_s)
                if next_size is not None and next_size > size:
                    sizes.append(next_size)
                    extensions += 1

        execution.tested_bounds = {
            "ramp_sizes_tested": tested_sizes,
            "auto_extended": extensions,
            "requests_sent": execution.total_observation.requests_sent,
            "max_parallel": 1,
            "max_payload_bytes_sent": execution.total_observation.max_payload_bytes_sent,
            **({"highest_accepted_size": bisected_highest} if bisected_highest is not None else {}),
        }

    def _run_sequence(
        self,
        hypothesis: Hypothesis,
        budget: Budget,
        execution: ProbeExecution,
    ) -> None:
        explicit_setup = list(hypothesis.probe.setup)
        steps = hypothesis.probe.steps
        if len(explicit_setup) + len(steps) > self.safety.max_sequence_steps:
            execution.aborted_by_budget = True
            execution.safety_note = (
                f"sequence has {len(explicit_setup) + len(steps)} steps, exceeding cap of {self.safety.max_sequence_steps}"
            )
            return

        variables: dict[str, Any] = {}
        remaining_req = budget.max_requests
        if explicit_setup:
            variables, remaining_req, stop = self._run_setup_steps(
                explicit_setup, budget, remaining_req, execution, hypothesis
            )
            if stop:
                return
        max_parallel_used = 1

        for idx, step in enumerate(steps):
            is_last = idx == len(steps) - 1
            if self._is_stopped():
                execution.aborted_by_stop = True
                execution.aborted_by_budget = True
                execution.safety_note = "interrupted by user"
                break
            if self._remaining_time() <= 0:
                execution.aborted_by_deadline = True
                execution.aborted_by_budget = True
                execution.safety_note = "run time budget exhausted"
                break
            if remaining_req <= 0:
                execution.aborted_by_budget = True
                execution.safety_note = "request budget exhausted"
                break

            step_parallel = min(step.parallel, budget.max_parallel, self.safety.max_parallel)
            if step_parallel > max_parallel_used:
                max_parallel_used = step_parallel

            obs, outcomes, aborted, reason = self._execute_step_sends(
                step,
                variables=variables,
                ramp_size=None,
                budget=budget,
                remaining_requests=remaining_req,
            )
            if obs.aborted_by_stop:
                execution.aborted_by_stop = True
                execution.aborted_by_budget = True
                execution.safety_note = reason
                break
            if obs.aborted_by_deadline:
                execution.aborted_by_deadline = True
                execution.aborted_by_budget = True
                execution.safety_note = reason
                break
            if obs.template_error:
                execution.template_error = obs.template_error
                execution.aborted_by_budget = True
                execution.safety_note = obs.template_error
                break
            # D4 #2: judge EVERY step (including setup steps) for crash/hang/5xx/slow
            step_breaks, _ = check_limit_break(obs, self.limits)
            if (
                not is_last
                and step_breaks is not None
                and not obs.aborted_by_stop
                and not obs.aborted_by_deadline
            ):
                execution.total_observation.merge(obs)
                remaining_req = budget.max_requests - execution.total_observation.requests_sent
                execution.final_step = obs
                execution.completed_any_bound = True
                execution.setup_step_failed = False
                execution.curve.append(
                    {
                        "step": idx,
                        "status": dict(sorted(obs.status_counts.items())),
                        "median_ms": latency_summary(obs.latencies_ms)["median"],
                    }
                )
                self._emit_tick(hypothesis.id, idx, None, obs)
                execution.candidate_reproducer = self._build_reproducer(
                    f"{hypothesis.claim} (step {idx})", step_breaks, steps[: idx + 1]
                )
                break

            if not is_last:
                execution.total_observation.merge(obs)
                remaining_req = budget.max_requests - execution.total_observation.requests_sent
                if obs.requests_sent > 0:
                    execution.curve.append(
                        {
                            "step": idx,
                            "status": dict(sorted(obs.status_counts.items())),
                            "median_ms": latency_summary(obs.latencies_ms)["median"],
                        }
                    )
                    self._emit_tick(hypothesis.id, idx, None, obs)
                # Setup step failure (non-break 4xx or save error) yields unclear
                if aborted and obs.requests_sent == 0:
                    execution.setup_step_failed = True
                    execution.failed_step_index = idx
                    execution.failure_reason = reason
                    execution.step_failures.append({"step_index": idx, "reason": reason})
                    break
                if obs.connection_failures > 0 or obs.timeouts > 0:
                    err = obs.errors[0] if obs.errors else "connection or timeout error"
                    execution.setup_step_failed = True
                    execution.failed_step_index = idx
                    execution.failure_reason = err
                    execution.step_failures.append({"step_index": idx, "reason": err})
                    break
                if step.expected_statuses:
                    expected_ok = _matches_expected_statuses(obs, step.expected_statuses)
                    if not expected_ok:
                        codes = sorted(int(c) for c, n in obs.status_counts.items() if n > 0)
                        msg = f"HTTP {codes} (expected {step.expected_statuses})"
                        execution.setup_step_failed = True
                        execution.failed_step_index = idx
                        execution.failure_reason = msg
                        execution.step_failures.append(
                            {"step_index": idx, "reason": msg, "status_codes": codes}
                        )
                        break
                else:
                    bad_codes = sorted(
                        int(c)
                        for c, n in obs.status_counts.items()
                        if n > 0 and (int(c) >= 400 or int(c) < 200)
                    )
                    if bad_codes:
                        msg = f"HTTP {bad_codes}"
                        execution.setup_step_failed = True
                        execution.failed_step_index = idx
                        execution.failure_reason = msg
                        execution.step_failures.append(
                            {"step_index": idx, "reason": msg, "status_codes": bad_codes}
                        )
                        break
                if step.save or step.save_collect:
                    saved, save_err = self._extract_step_vars(step, outcomes)
                    if save_err:
                        execution.setup_step_failed = True
                        execution.failed_step_index = idx
                        execution.failure_reason = save_err
                        execution.step_failures.append({"step_index": idx, "reason": save_err})
                        break
                    variables.update(saved)
                continue

            # Final (target) step
            if step.repeat == 1 and not aborted:
                extra_budget = budget.max_requests - execution.total_observation.requests_sent - obs.requests_sent
                slow_aborted, slow_reason = self._maybe_confirm_slow(
                    step,
                    obs,
                    variables=variables,
                    ramp_size=None,
                    budget=budget,
                    remaining_requests=extra_budget,
                )
                if slow_aborted:
                    aborted = True
                    reason = slow_reason

            execution.total_observation.merge(obs)
            remaining_req = budget.max_requests - execution.total_observation.requests_sent
            if obs.requests_sent > 0:
                execution.curve.append(
                    {
                        "step": idx,
                        "status": dict(sorted(obs.status_counts.items())),
                        "median_ms": latency_summary(obs.latencies_ms)["median"],
                    }
                )
                self._emit_tick(hypothesis.id, idx, None, obs)

            execution.final_step = obs
            if _matches_expected_statuses(obs, step.expected_statuses):
                execution.final_step_expected_ok = True
            if aborted:
                execution.aborted_by_budget = True
                execution.safety_note = reason
            if obs.requests_sent > 0 and not aborted:
                execution.completed_any_bound = True

            breaks, _ = check_limit_break(obs, self.limits)
            if breaks is not None:
                execution.candidate_reproducer = self._build_reproducer(
                    hypothesis.claim, breaks, steps, setup=explicit_setup
                )

        execution.tested_bounds = {
            "steps_count": len(steps),
            "requests_sent": execution.total_observation.requests_sent,
            "max_parallel": max_parallel_used,
            "max_payload_bytes_sent": execution.total_observation.max_payload_bytes_sent,
        }

    # ------------------------------------------------------------------
    # mixed (concurrent steps) and soak (sustained load) probes
    # ------------------------------------------------------------------

    def _concurrent_steps(
        self,
        steps: list[Step],
        budget: Budget,
        *,
        variables: dict[str, Any] | None = None,
        max_requests: int | None = None,
    ) -> list[tuple[StepObservation, bool, str]]:
        """Run every step at the same time, scaling total parallelism to the safety cap."""
        n = len(steps)
        cap = max(1, min(budget.max_parallel, self.safety.max_parallel))
        wanted = [max(1, min(st.parallel, budget.max_parallel)) for st in steps]
        scale = min(1.0, cap / sum(wanted))
        req_pool = max(1, budget.max_requests if max_requests is None else max_requests)
        per_step_requests = max(1, req_pool // n)
        shared_vars = dict(variables or {})

        def work(idx: int) -> tuple[StepObservation, bool, str]:
            par = max(1, int(wanted[idx] * scale))
            obs, _, aborted, reason = self._execute_step_sends(
                steps[idx],
                variables=shared_vars,
                ramp_size=None,
                budget=budget,
                remaining_requests=per_step_requests,
                parallel_override=par,
            )
            return obs, aborted, reason

        with ThreadPoolExecutor(max_workers=min(n, cap)) as pool:
            return list(pool.map(work, range(n)))

    def _pick_worst(self, observations: list[StepObservation]) -> StepObservation:
        """Return the observation with the worst failure by precedence, else a merged one."""
        worst: StepObservation | None = None
        worst_rank = 99
        for obs in observations:
            kind, _ = check_limit_break(obs, self.limits)
            if kind is not None and BREAK_PRECEDENCE.get(kind, 98) < worst_rank:
                worst, worst_rank = obs, BREAK_PRECEDENCE.get(kind, 98)
        if worst is not None:
            return worst
        merged = StepObservation()
        for obs in observations:
            merged.merge(obs)
        return merged

    def _run_mixed(
        self,
        hypothesis: Hypothesis,
        budget: Budget,
        execution: ProbeExecution,
        *,
        allow_single_step: bool = False,
    ) -> None:
        explicit_setup = list(hypothesis.probe.setup)
        steps = hypothesis.probe.steps
        min_steps = 1 if allow_single_step else 2
        if len(steps) < min_steps:
            execution.aborted_by_budget = True
            execution.safety_note = f"{hypothesis.probe.kind} probe requires at least {min_steps} step(s)"
            return
        if len(explicit_setup) + len(steps) > self.safety.max_sequence_steps:
            execution.aborted_by_budget = True
            execution.safety_note = (
                f"{hypothesis.probe.kind} probe has {len(explicit_setup) + len(steps)} steps, "
                f"exceeding cap of {self.safety.max_sequence_steps}"
            )
            return
        variables: dict[str, Any] = {}
        remaining_req = budget.max_requests
        if explicit_setup:
            variables, remaining_req, stop = self._run_setup_steps(
                explicit_setup, budget, remaining_req, execution, hypothesis
            )
            if stop:
                return
        results = self._concurrent_steps(
            steps, budget, variables=variables, max_requests=remaining_req
        )
        all_obs = [r[0] for r in results]
        merged = StepObservation()
        for obs in all_obs:
            merged.merge(obs)
        execution.total_observation.merge(merged)
        for idx, obs in enumerate(all_obs):
            if obs.aborted_by_stop:
                execution.aborted_by_stop = True
            if obs.aborted_by_deadline:
                execution.aborted_by_deadline = True
            if obs.template_error and not execution.template_error:
                execution.template_error = obs.template_error
            if obs.requests_sent > 0:
                execution.curve.append(
                    {
                        "step": idx,
                        "status": dict(sorted(obs.status_counts.items())),
                        "median_ms": latency_summary(obs.latencies_ms)["median"],
                    }
                )
        worst = self._pick_worst(all_obs)
        execution.final_step = worst
        total_par = min(
            sum(max(1, min(st.parallel, budget.max_parallel)) for st in steps),
            budget.max_parallel,
            self.safety.max_parallel,
        )
        execution.tested_bounds = {
            "steps_count": len(steps),
            "requests_sent": execution.total_observation.requests_sent,
            "max_parallel": total_par,
            "max_payload_bytes_sent": execution.total_observation.max_payload_bytes_sent,
        }
        self._emit_tick(hypothesis.id, 0, None, merged)
        aborted = next(((a, r) for _, a, r in results if a), None)
        if aborted is not None:
            execution.aborted_by_budget = True
            execution.safety_note = aborted[1]
        if merged.requests_sent > 0 and aborted is None:
            execution.completed_any_bound = True
        breaks, _ = check_limit_break(worst, self.limits)
        if breaks is not None:
            execution.candidate_reproducer = Reproducer(
                claim=hypothesis.claim,
                breaks=breaks,
                steps=list(steps),
                mode="concurrent",
                setup=explicit_setup,
            )

    def _pick_soak_worst(
        self,
        per_step: list[StepObservation],
        last_slice_per_step: list[StepObservation],
    ) -> StepObservation:
        """Prefer overall per-step break, falling back to final-slice degradation."""
        worst = self._pick_worst(per_step)
        if check_limit_break(worst, self.limits)[0] is not None:
            return worst
        tail = [obs for obs in last_slice_per_step if obs.requests_sent > 0]
        if tail:
            tail_worst = self._pick_worst(tail)
            if check_limit_break(tail_worst, self.limits)[0] is not None:
                return tail_worst
        return worst

    def _soak_loop(
        self,
        steps: list[Step],
        duration_s: float,
        budget: Budget,
        *,
        variables: dict[str, Any] | None = None,
    ) -> tuple[StepObservation, list[StepObservation], list[StepObservation], list[dict[str, Any]], str]:
        """Rotate through ``steps`` for ``duration_s`` seconds, tracking per-step & tail-slice obs."""
        duration = max(0.0, min(duration_s, self.safety.max_soak_seconds, self._remaining_time()))
        overall = StepObservation()
        per_step: list[StepObservation] = [StepObservation() for _ in steps]
        last_slice_per_step: list[StepObservation] = [StepObservation() for _ in steps]
        slices: list[dict[str, Any]] = []
        note = ""
        shared_vars = dict(variables or {})
        if duration <= 0:
            return overall, per_step, last_slice_per_step, slices, "no time left for soak"
        slice_len = duration / SOAK_SLICES
        t_start = time.monotonic()
        counter = 0
        stop = False
        for k in range(SOAK_SLICES):
            slice_end = t_start + slice_len * (k + 1)
            sl = StepObservation()
            slice_steps = [StepObservation() for _ in steps]
            while not stop and time.monotonic() < slice_end and self._remaining_time() > 0 and not self._is_stopped():
                left = budget.max_requests - overall.requests_sent - sl.requests_sent
                if left <= 0:
                    note = "request budget exhausted"
                    stop = True
                    break
                for s_idx, step in enumerate(steps):
                    obs, _, aborted, reason = self._execute_step_sends(
                        step,
                        variables=shared_vars,
                        ramp_size=None,
                        budget=budget,
                        remaining_requests=budget.max_requests - overall.requests_sent - sl.requests_sent,
                        index_offset=counter,
                    )
                    counter += max(1, obs.requests_sent)
                    sl.merge(obs)
                    slice_steps[s_idx].merge(obs)
                    per_step[s_idx].merge(obs)
                    if aborted and obs.requests_sent == 0:
                        note = reason
                        stop = True
                        break
                if sl.connection_failures > 0 or sl.timeouts > 0:
                    stop = True
            overall.merge(sl)
            if sl.requests_sent > 0:
                last_slice_per_step = slice_steps
                slices.append(
                    {
                        "slice": k + 1,
                        "status": dict(sorted(sl.status_counts.items())),
                        "median_ms": latency_summary(sl.latencies_ms)["median"],
                    }
                )
            if stop:
                break
        return overall, per_step, last_slice_per_step, slices, note

    def _run_soak(
        self,
        hypothesis: Hypothesis,
        budget: Budget,
        execution: ProbeExecution,
    ) -> None:
        explicit_setup = list(hypothesis.probe.setup)
        steps = hypothesis.probe.steps
        if len(explicit_setup) + len(steps) > self.safety.max_sequence_steps:
            execution.aborted_by_budget = True
            execution.safety_note = (
                f"soak probe has {len(explicit_setup) + len(steps)} steps, "
                f"exceeding cap of {self.safety.max_sequence_steps}"
            )
            return
        duration = min(float(hypothesis.probe.duration_s), self.safety.max_soak_seconds)
        if duration <= 0:
            execution.aborted_by_budget = True
            execution.safety_note = "soak probe requires positive duration_s"
            return
        variables: dict[str, Any] = {}
        remaining_req = budget.max_requests
        if explicit_setup:
            variables, remaining_req, stop = self._run_setup_steps(
                explicit_setup, budget, remaining_req, execution, hypothesis
            )
            if stop:
                return
        soak_budget = Budget(
            max_requests=max(1, remaining_req),
            max_parallel=budget.max_parallel,
            max_payload_bytes=budget.max_payload_bytes,
            timeout_s=budget.timeout_s,
        )
        overall, per_step, last_slice_per_step, slices, note = self._soak_loop(
            steps, duration, soak_budget, variables=variables
        )
        worst = self._pick_soak_worst(per_step, last_slice_per_step)
        execution.total_observation.merge(overall)
        execution.final_step = worst
        execution.curve.extend(slices)
        execution.tested_bounds = {
            "duration_s": round(duration, 2),
            "slices": len(slices),
            "requests_sent": execution.total_observation.requests_sent,
            "max_parallel": max(
                1,
                min(max(st.parallel for st in steps), budget.max_parallel, self.safety.max_parallel),
            ),
            "max_payload_bytes_sent": execution.total_observation.max_payload_bytes_sent,
        }
        if overall.requests_sent > 0:
            self._emit_tick(hypothesis.id, 0, None, overall)
        if note:
            execution.aborted_by_budget = True
            execution.safety_note = note
        if overall.requests_sent > 0 and (not note or note == "request budget exhausted"):
            execution.completed_any_bound = True
        breaks, _ = check_limit_break(worst, self.limits)
        if overall.aborted_by_stop:
            execution.aborted_by_stop = True
        if overall.aborted_by_deadline:
            execution.aborted_by_deadline = True
        if overall.template_error and not execution.template_error:
            execution.template_error = overall.template_error
        if breaks is not None and not overall.aborted_by_stop and not overall.aborted_by_deadline:
            execution.candidate_reproducer = Reproducer(
                claim=hypothesis.claim,
                breaks=breaks,
                steps=list(steps),
                mode="soak",
                duration_s=duration,
                setup=explicit_setup,
            )

    def replay(self, reproducer: Reproducer) -> StepObservation:
        """Replay a standalone Reproducer against ``self.base_url`` and return final step obs."""
        if not reproducer.steps:
            return StepObservation(errors=["reproducer has no steps"])
        total_steps = len(reproducer.setup) + len(reproducer.steps)
        if total_steps > self.safety.max_sequence_steps:
            return StepObservation(
                errors=[
                    f"reproducer has {total_steps} steps, exceeding cap of {self.safety.max_sequence_steps}"
                ]
            )

        budget = clamp_budget(
            Budget(
                max_requests=self.safety.max_requests_per_hypothesis,
                max_parallel=self.safety.max_parallel,
                max_payload_bytes=self.safety.max_payload_bytes,
                timeout_s=self.limits.hang_timeout_s,
            ),
            self.safety,
            self.limits,
        )
        variables: dict[str, Any] = {}
        remaining_req = budget.max_requests
        for idx, s_step in enumerate(reproducer.setup):
            obs, outcomes, aborted, reason = self._execute_step_sends(
                s_step,
                variables=variables,
                ramp_size=None,
                budget=budget,
                remaining_requests=remaining_req,
            )
            remaining_req -= obs.requests_sent
            if obs.aborted_by_stop or obs.aborted_by_deadline:
                return obs
            if aborted and obs.requests_sent == 0:
                return StepObservation(errors=[f"setup step {idx} aborted: {reason}"])
            if obs.connection_failures > 0 or obs.timeouts > 0:
                return obs
            if s_step.save or s_step.save_collect:
                saved, save_err = self._extract_step_vars(s_step, outcomes)
                if save_err:
                    return StepObservation(errors=[f"setup step {idx}: {save_err}"])
                variables.update(saved)

        if reproducer.mode == "concurrent":
            results = self._concurrent_steps(
                reproducer.steps, budget, variables=variables, max_requests=max(1, remaining_req)
            )
            return self._pick_worst([r[0] for r in results])
        if reproducer.mode == "soak":
            soak_budget = Budget(
                max_requests=max(1, remaining_req),
                max_parallel=budget.max_parallel,
                max_payload_bytes=budget.max_payload_bytes,
                timeout_s=budget.timeout_s,
            )
            soak_obs, per_step, last_slice_per_step, _, soak_note = self._soak_loop(
                reproducer.steps, reproducer.duration_s, soak_budget, variables=variables
            )
            worst = self._pick_soak_worst(per_step, last_slice_per_step)
            if soak_note and soak_obs.requests_sent == 0:
                worst.errors.append(soak_note)
            return worst

        final_obs = StepObservation()

        for idx, step in enumerate(reproducer.steps):
            is_last = idx == len(reproducer.steps) - 1
            obs, outcomes, aborted, reason = self._execute_step_sends(
                step,
                variables=variables,
                ramp_size=None,
                budget=budget,
                remaining_requests=remaining_req,
            )
            remaining_req -= obs.requests_sent
            if is_last:
                final_obs = obs
                if aborted and reason and reason not in final_obs.errors:
                    final_obs.errors.append(reason)
                break
            if obs.aborted_by_stop or obs.aborted_by_deadline:
                return obs
            if aborted and obs.requests_sent == 0:
                return StepObservation(errors=[f"setup step {idx} aborted: {reason}"])
            if obs.connection_failures > 0 or obs.timeouts > 0:
                return obs
            if step.save or step.save_collect:
                saved, save_err = self._extract_step_vars(step, outcomes)
                if save_err:
                    return StepObservation(errors=[f"setup step {idx}: {save_err}"])
                variables.update(saved)

        return final_obs

    def run_preflight(self, schema: dict[str, Any]) -> list[PreflightRecord]:
        """Send one unmodified normal request per endpoint before stress probes (D6 core)."""
        from percuss.rules.openapi import resolve_schema, synthesize_sample

        paths = schema.get("paths") or {}
        if not isinstance(paths, dict):
            return []

        ops: list[tuple[int, str, str, dict[str, Any], list[dict[str, Any]]]] = []
        for raw_path, path_item in paths.items():
            if not isinstance(path_item, dict):
                continue
            path_params = path_item.get("parameters") or []
            for method_key, op in path_item.items():
                method = str(method_key).upper()
                if method not in {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}:
                    continue
                if not isinstance(op, dict):
                    continue
                has_path_param = "{" in raw_path
                # H4 order: create/list first, parameterized reads/updates next, DELETE strictly last
                if method == "DELETE":
                    order = 5
                elif not has_path_param and method == "POST":
                    order = 0
                elif not has_path_param and method == "GET":
                    order = 1
                elif not has_path_param:
                    order = 2
                elif method == "GET":
                    order = 3
                else:
                    order = 4
                merged_params = list(path_params) + list(op.get("parameters") or [])
                ops.append((order, raw_path, method, op, merged_params))

        def _resource_key(path_str: str) -> str:
            for seg in path_str.strip("/").split("/"):
                if seg and not (seg.startswith("{") and seg.endswith("}")):
                    return seg
            return ""

        ops.sort(key=lambda t: (t[0], t[1], t[2]))
        saved_by_resource: dict[str, dict[str, Any]] = {}
        records: list[PreflightRecord] = []

        for _, raw_path, method, op, params in ops:
            if self._remaining_time() <= 0 or self._is_stopped():
                break
            ep_label = f"{method} {raw_path}"
            res_key = _resource_key(raw_path)
            res_ids = saved_by_resource.get(res_key, {})
            req_path = raw_path
            for match in re.findall(r"\{([^}]+)\}", raw_path):
                if match in res_ids:
                    req_path = req_path.replace("{" + match + "}", str(res_ids[match]))
                elif "id" in res_ids:
                    req_path = req_path.replace("{" + match + "}", str(res_ids["id"]))
                else:
                    matched_param = next(
                        (p for p in params if p.get("in") == "path" and p.get("name") == match),
                        None,
                    )
                    sample = (
                        synthesize_sample(matched_param.get("schema"), schema)
                        if matched_param
                        else "1"
                    )
                    req_path = req_path.replace("{" + match + "}", str(sample if sample is not None else "1"))

            query: dict[str, Any] = {}
            for param in params:
                if param.get("in") == "query" and param.get("required"):
                    name = str(param.get("name", ""))
                    if name:
                        query[name] = synthesize_sample(param.get("schema"), schema)

            body: Any = None
            req_body = op.get("requestBody")
            if isinstance(req_body, dict) and method in {"POST", "PUT", "PATCH"}:
                content = req_body.get("content") or {}
                json_ct = content.get("application/json")
                if isinstance(json_ct, dict) and isinstance(json_ct.get("schema"), dict):
                    body = synthesize_sample(resolve_schema(json_ct["schema"], schema), schema)

            req_info = {"method": method, "path": req_path, "query": query, "json": body}
            timeout_s = max(0.05, min(self.limits.hang_timeout_s, self._remaining_time()))
            t0 = time.monotonic()
            status_code: int | None = None
            snippet = ""
            saved_here: dict[str, Any] = {}
            error = ""
            try:
                kwargs: dict[str, Any] = {"params": query or None, "timeout": timeout_s}
                if body is not None:
                    kwargs["json"] = body
                resp = self._client.request(method, req_path, **kwargs)
                latency_ms = (time.monotonic() - t0) * 1000.0
                status_code = resp.status_code
                snippet = sanitize_response_snippet(resp.content, self.safety.max_response_snippet_chars)
                if 200 <= status_code < 300:
                    try:
                        parsed = json.loads(resp.content.decode("utf-8"))
                    except (ValueError, UnicodeDecodeError):
                        parsed = None
                    found_id = None
                    if isinstance(parsed, dict) and "id" in parsed and parsed["id"] is not None:
                        found_id = parsed["id"]
                    elif isinstance(parsed, list) and parsed and isinstance(parsed[0], dict) and "id" in parsed[0]:
                        found_id = parsed[0]["id"]
                    if found_id is not None:
                        saved_here["id"] = found_id
                        saved_by_resource.setdefault(res_key, {})["id"] = found_id
            except httpx.HTTPError as exc:
                latency_ms = (time.monotonic() - t0) * 1000.0
                error = str(exc)

            ok = status_code is not None and 200 <= status_code < 300
            rec = PreflightRecord(
                endpoint=ep_label,
                status_code=status_code,
                ok=ok,
                latency_ms=latency_ms,
                request=req_info,
                response_snippet=snippet,
                saved_vars=saved_here,
                error=error,
            )
            records.append(rec)
            self._emit(
                "preflight_step",
                message=f"  preflight {ep_label} -> {status_code or error} ({latency_ms:.1f}ms)",
                endpoint=ep_label,
                status_code=status_code,
                ok=ok,
                latency_ms=round(latency_ms, 2),
                error=error,
            )

        if records and self.reset_cmd:
            self._run_reset("preflight", phase="post_preflight")
        return records

    def run_preflight_repair(self, proposal: Any) -> PreflightRecord:
        """Retry one failed preflight endpoint with a validated AI fixture repair (ADR 0008 / D6)."""
        variables: dict[str, Any] = {}
        repair_budget = Budget(
            max_requests=len(proposal.setup_steps) + 1,
            max_parallel=1,
            timeout_s=self.limits.hang_timeout_s,
        )
        req_meta: dict[str, Any] = {
            "method": proposal.method,
            "path": proposal.path,
            "query": proposal.query,
            "json": proposal.json,
            "setup_steps": [s.to_dict() for s in proposal.setup_steps],
            "repaired": True,
            "repair_reason": proposal.reason,
        }

        for idx, s_step in enumerate(proposal.setup_steps):
            if self._remaining_time() <= 0 or self._is_stopped():
                return PreflightRecord(
                    endpoint=proposal.endpoint,
                    status_code=None,
                    ok=False,
                    request=req_meta,
                    error="interrupted before repair setup completed",
                )
            obs, outcomes, aborted, reason = self._execute_step_sends(
                s_step,
                variables=variables,
                ramp_size=None,
                budget=repair_budget,
                remaining_requests=1,
                repeat_override=1,
                parallel_override=1,
            )
            if aborted and obs.requests_sent == 0:
                return PreflightRecord(
                    endpoint=proposal.endpoint,
                    status_code=None,
                    ok=False,
                    request=req_meta,
                    error=f"repair setup step {idx} aborted: {reason}",
                )
            last_ok = next(
                (
                    o
                    for o in reversed(outcomes)
                    if o.status_code is not None and 200 <= o.status_code < 300
                ),
                None,
            )
            if last_ok is None:
                err_code = outcomes[-1].status_code if outcomes else None
                return PreflightRecord(
                    endpoint=proposal.endpoint,
                    status_code=err_code,
                    ok=False,
                    request=req_meta,
                    error=f"repair setup step {idx} failed ({err_code or obs.errors})",
                )
            if s_step.save:
                saved, save_err = self._extract_saves(s_step, last_ok)
                if save_err:
                    return PreflightRecord(
                        endpoint=proposal.endpoint,
                        status_code=None,
                        ok=False,
                        request=req_meta,
                        error=f"repair setup step {idx}: {save_err}",
                    )
                variables.update(saved)

        target_step = Step(
            method=proposal.method,
            path=proposal.path,
            query=proposal.query,
            json=proposal.json,
        )
        try:
            rendered = render_step(
                target_step,
                variables,
                1,
                ramp_size=None,
                max_payload_bytes=repair_budget.max_payload_bytes,
            )
        except (TemplateError, SafetyError) as exc:
            return PreflightRecord(
                endpoint=proposal.endpoint,
                status_code=None,
                ok=False,
                request=req_meta,
                error=f"repair template error: {exc}",
            )

        timeout_s = max(0.05, min(self.limits.hang_timeout_s, self._remaining_time()))
        t0 = time.monotonic()
        status_code: int | None = None
        snippet = ""
        error = ""
        try:
            kwargs: dict[str, Any] = {"params": rendered.query or None, "timeout": timeout_s}
            if rendered.body_bytes is not None:
                kwargs["content"] = rendered.body_bytes
                kwargs["headers"] = {"Content-Type": "application/json"}
            resp = self._client.request(rendered.method, rendered.path, **kwargs)
            latency_ms = (time.monotonic() - t0) * 1000.0
            status_code = resp.status_code
            snippet = sanitize_response_snippet(resp.content, self.safety.max_response_snippet_chars)
        except httpx.HTTPError as exc:
            latency_ms = (time.monotonic() - t0) * 1000.0
            error = str(exc)

        ok = status_code is not None and 200 <= status_code < 300
        rec = PreflightRecord(
            endpoint=proposal.endpoint,
            status_code=status_code,
            ok=ok,
            latency_ms=latency_ms,
            request=req_meta,
            response_snippet=snippet,
            saved_vars=variables,
            error=error,
        )
        self._emit(
            "preflight_repair_step",
            message=f"  preflight repair {proposal.endpoint} -> {status_code or error} ({latency_ms:.1f}ms)",
            endpoint=proposal.endpoint,
            status_code=status_code,
            ok=ok,
            latency_ms=round(latency_ms, 2),
            error=error,
        )
        if self.reset_cmd:
            self._run_reset("preflight_repair", phase="post_preflight_repair")
        return rec

    def run_hypothesis(
        self,
        hypothesis: Hypothesis,
        *,
        index: int | None = None,
        total: int | None = None,
        case_id: str = "",
        start_attempt: int = 1,
        max_unclear_retries: int = 3,
        skip_initial_reset: bool = False,
        attempt_callback: Callable[[AttemptRecord, str], None] | None = None,
        baseline_ok: bool | None = None,
    ) -> HypothesisResult:
        """Execute one hypothesis: (reset) -> probe -> immediate confirm (D16) -> post-confirm reset."""
        t0 = time.monotonic()
        started_at = utc_now_iso()
        resolved_case = case_id or hypothesis.resolved_case_id()
        attempt_num = max(1, int(start_attempt))
        attempts: list[AttemptRecord] = []
        budget = clamp_budget(hypothesis.budget, self.safety, self.limits)
        prefix = f"[{index}/{total}] " if index is not None and total is not None else ""
        self._emit(
            "hypothesis_started",
            message=(
                f"{prefix}{hypothesis.id} ({hypothesis.source}/{hypothesis.probe.kind}) "
                f"{hypothesis.endpoint.method} {hypothesis.endpoint.path}"
            ),
            index=index,
            total=total,
            hypothesis_id=hypothesis.id,
            case_id=resolved_case,
            source=hypothesis.source,
            endpoint=hypothesis.endpoint.to_dict(),
            probe_kind=hypothesis.probe.kind,
        )

        def _record_attempt(
            *,
            phase: str,
            t_start_a: float,
            started_a: str,
            breaks_a: str | None,
            verdict_hint: str,
            reason_a: str,
            obs_summary: dict[str, Any],
            without_reset: bool = False,
            idea_status: str = "",
        ) -> AttemptRecord:
            nonlocal attempt_num
            rec = AttemptRecord(
                attempt_id=f"{resolved_case}-{attempt_num}",
                case_id=resolved_case,
                attempt_num=attempt_num,
                phase=phase,
                started_at=started_a,
                finished_at=utc_now_iso(),
                duration_s=time.monotonic() - t_start_a,
                breaks=breaks_a,
                verdict_hint=verdict_hint,
                reason=reason_a,
                confirmed_without_reset=without_reset,
                observation_summary=obs_summary,
            )
            attempt_num += 1
            attempts.append(rec)
            if attempt_callback is not None:
                attempt_callback(rec, idea_status)
            return rec

        execution = ProbeExecution(baseline_ok=baseline_ok)
        if self._remaining_time() <= 0:
            execution.aborted_by_budget = True
            execution.safety_note = "run time budget exhausted"
            verdict, breaks, reason = decide_verdict(execution, None, self.limits)
            dur = time.monotonic() - t0
            self._emit(
                "hypothesis_done",
                message=f"  -> {verdict.upper()} ({dur:.2f}s): {reason}",
                hypothesis_id=hypothesis.id,
                verdict=verdict,
                breaks=breaks,
                duration_s=round(dur, 4),
                reason=reason,
            )
            return HypothesisResult(
                hypothesis=hypothesis,
                budget_used=budget,
                reset_duration_s=0.0,
                total_observation=execution.total_observation,
                final_step=execution.final_step,
                step_failures=execution.step_failures,
                verdict=verdict,
                verdict_reason=reason,
                breaks=breaks,
                tested_bounds=execution.tested_bounds,
                confirmation_replay=None,
                reproducer_path=None,
                reproducer=None,
                duration_s=dur,
                round=hypothesis.round,
                started_at=started_at,
                finished_at=utc_now_iso(),
                case_id=resolved_case,
                attempts=attempts,
            )

        reset_dur = 0.0
        if not skip_initial_reset and self.reset_cmd:
            ok, reset_dur, reset_err = self._run_reset(hypothesis.id, phase="initial")
            execution.reset_duration_s = reset_dur
            if not ok:
                execution.reset_failed = True
                execution.reset_error = reset_err
                verdict, breaks, reason = decide_verdict(execution, None, self.limits)
                dur = time.monotonic() - t0
                self._emit(
                    "hypothesis_done",
                    message=f"  -> {verdict.upper()} ({dur:.2f}s): {reason}",
                    hypothesis_id=hypothesis.id,
                    verdict=verdict,
                    breaks=breaks,
                    duration_s=round(dur, 4),
                    reason=reason,
                )
                return HypothesisResult(
                    hypothesis=hypothesis,
                    budget_used=budget,
                    reset_duration_s=reset_dur,
                    total_observation=execution.total_observation,
                    final_step=execution.final_step,
                    step_failures=execution.step_failures,
                    verdict=verdict,
                    verdict_reason=reason,
                    breaks=breaks,
                    tested_bounds=execution.tested_bounds,
                    confirmation_replay=None,
                    reproducer_path=None,
                    reproducer=None,
                    duration_s=dur,
                    round=hypothesis.round,
                    started_at=started_at,
                    finished_at=utc_now_iso(),
                    case_id=resolved_case,
                    attempts=attempts,
                )

        def _execute_probe_once(target_exec: ProbeExecution) -> None:
            kind = hypothesis.probe.kind
            if kind in {"single", "burst"}:
                self._run_single_or_burst(hypothesis, budget, target_exec)
            elif kind == "ramp":
                self._run_ramp(hypothesis, budget, target_exec)
            elif kind == "sequence":
                self._run_sequence(hypothesis, budget, target_exec)
            elif kind == "mixed":
                self._run_mixed(hypothesis, budget, target_exec)
            elif kind == "workload":
                self._run_mixed(hypothesis, budget, target_exec, allow_single_step=True)
            elif kind == "soak":
                self._run_soak(hypothesis, budget, target_exec)
            else:
                target_exec.aborted_by_budget = True
                target_exec.safety_note = f"unknown probe kind {kind!r}"

        observer_errors = self._observers.before(hypothesis)
        attempt_t0 = time.monotonic()
        def _interrupted_result(interrupted_reason: str) -> HypothesisResult:
            dur = time.monotonic() - t0
            self._emit(
                "hypothesis_interrupted",
                message=f"  -> INTERRUPTED ({interrupted_reason}, {dur:.2f}s); left running for resume",
                hypothesis_id=hypothesis.id,
                reason=interrupted_reason,
                duration_s=round(dur, 4),
            )
            return HypothesisResult(
                hypothesis=hypothesis,
                budget_used=budget,
                reset_duration_s=reset_dur,
                total_observation=execution.total_observation,
                final_step=execution.final_step,
                step_failures=execution.step_failures,
                verdict="running",
                verdict_reason=f"interrupted by {interrupted_reason}",
                breaks=None,
                tested_bounds=execution.tested_bounds,
                confirmation_replay=None,
                reproducer_path=None,
                reproducer=None,
                duration_s=dur,
                round=hypothesis.round,
                started_at=started_at,
                finished_at=utc_now_iso(),
                case_id=resolved_case,
                attempts=attempts,
                interrupted_reason=interrupted_reason,
            )

        def _is_no_reply(obs: StepObservation) -> bool:
            return obs.connection_failures > 0 and sum(obs.status_counts.values()) == 0

        def _confirm_without_reset(
            reproducer: Reproducer, expected_breaks: str | None
        ) -> tuple[ConfirmationReplay, bool, float, str]:
            """Run immediate D16 confirmation without resetting; return (replay, confirmed, post_reset_dur, cut_off)."""
            conf_t0 = time.monotonic()
            conf_started = utc_now_iso()
            replay_obs = self.replay(reproducer)
            if replay_obs.aborted_by_stop or self._is_stopped():
                rep = ConfirmationReplay(
                    attempted=True,
                    reset_duration_s=0.0,
                    broke_again=False,
                    breaks=None,
                    reason="interrupted by user",
                    confirmed_without_reset=True,
                    requests_sent=replay_obs.requests_sent,
                    aborted_by_stop=True,
                )
                return rep, False, 0.0, "user_interrupt"
            if replay_obs.aborted_by_deadline or (
                replay_obs.requests_sent == 0 and self._remaining_time() <= 0
            ):
                rep = ConfirmationReplay(
                    attempted=True,
                    reset_duration_s=0.0,
                    broke_again=False,
                    breaks=None,
                    reason="run time budget exhausted",
                    confirmed_without_reset=True,
                    requests_sent=replay_obs.requests_sent,
                    aborted_by_deadline=True,
                )
                return rep, False, 0.0, "time_limit"

            rep_breaks, rep_reason = check_limit_break(replay_obs, self.limits)
            compatible = breaks_are_compatible(expected_breaks, rep_breaks)
            is_conf = bool(rep_breaks is not None and compatible)
            rep = ConfirmationReplay(
                attempted=True,
                reset_duration_s=0.0,
                broke_again=rep_breaks is not None,
                breaks=rep_breaks,
                reason=rep_reason or f"status={replay_obs.status_counts}, lat={latency_summary(replay_obs.latencies_ms)}",
                confirmed_without_reset=True,
                requests_sent=replay_obs.requests_sent,
            )
            _record_attempt(
                phase="confirm",
                t_start_a=conf_t0,
                started_a=conf_started,
                breaks_a=rep_breaks,
                verdict_hint="confirmed" if is_conf else ("not_confirmed" if rep_breaks else "flaky"),
                reason_a=rep.reason,
                obs_summary=replay_obs.summary_dict(),
                without_reset=True,
            )
            self._emit(
                "confirmation_replay",
                message=(
                    f"  confirmation (without reset): broke_again={rep.broke_again} "
                    f"({rep.breaks or rep.reason})"
                ),
                hypothesis_id=hypothesis.id,
                broke_again=rep.broke_again,
                breaks=rep.breaks,
                confirmed_without_reset=True,
                reason=rep.reason,
            )
            post_dur = 0.0
            if self.reset_cmd and self._remaining_time() > 0 and not self._is_stopped():
                _, post_dur, _ = self._run_reset(hypothesis.id, phase="post_confirm")
            return rep, is_conf, post_dur, ""

        attempt_started = utc_now_iso()
        _execute_probe_once(execution)

        # H1/C1: stop or deadline cutoff during initial probe -> never settle!
        if execution.aborted_by_stop:
            return _interrupted_result("user_interrupt")
        if execution.aborted_by_deadline:
            return _interrupted_result("time_limit")

        # C4: template errors are invalid immediately - zero retries
        if execution.template_error:
            dur = time.monotonic() - t0
            verdict, breaks, reason = decide_verdict(execution, None, self.limits)
            self._emit(
                "hypothesis_done",
                message=f"  -> {verdict.upper()} ({dur:.2f}s): {reason}",
                hypothesis_id=hypothesis.id,
                verdict=verdict,
                breaks=breaks,
                duration_s=round(dur, 4),
                reason=reason,
            )
            return HypothesisResult(
                hypothesis=hypothesis,
                budget_used=budget,
                reset_duration_s=reset_dur,
                total_observation=execution.total_observation,
                final_step=execution.final_step,
                step_failures=execution.step_failures,
                verdict=verdict,
                verdict_reason=reason,
                breaks=breaks,
                tested_bounds=execution.tested_bounds,
                confirmation_replay=None,
                reproducer_path=None,
                reproducer=None,
                duration_s=dur,
                round=hypothesis.round,
                started_at=started_at,
                finished_at=utc_now_iso(),
                case_id=resolved_case,
                attempts=attempts,
            )

        init_breaks, init_reason = check_limit_break(execution.final_step, self.limits)
        _record_attempt(
            phase="initial",
            t_start_a=attempt_t0,
            started_a=attempt_started,
            breaks_a=init_breaks,
            verdict_hint=(
                "no_reply"
                if _is_no_reply(execution.final_step)
                else ("suspected" if init_breaks is not None else "completed")
            ),
            reason_a=init_reason or execution.failure_reason or execution.safety_note,
            obs_summary=execution.final_step.summary_dict(),
            idea_status="suspected" if init_breaks is not None else "",
        )

        # D16 / C4: handle no-reply (connection failure with zero HTTP responses) via retries first
        confirmation: ConfirmationReplay | None = None
        confirmed_without_reset = False
        post_confirm_reset_dur = 0.0
        no_reply_exhausted = False
        no_reply_retries_done = 0

        if not execution.setup_step_failed and _is_no_reply(execution.final_step):
            if max_unclear_retries > 0:
                while no_reply_retries_done < max_unclear_retries:
                    if self._is_stopped():
                        return _interrupted_result("user_interrupt")
                    if self._remaining_time() <= 0:
                        return _interrupted_result("time_limit")
                    no_reply_retries_done += 1
                    rt0 = time.monotonic()
                    rstarted = utc_now_iso()
                    retry_exec = ProbeExecution()
                    _execute_probe_once(retry_exec)
                    if retry_exec.aborted_by_stop:
                        return _interrupted_result("user_interrupt")
                    if retry_exec.aborted_by_deadline:
                        return _interrupted_result("time_limit")
                    r_breaks, r_reason = check_limit_break(retry_exec.final_step, self.limits)
                    still_no_reply = _is_no_reply(retry_exec.final_step)
                    _record_attempt(
                        phase="unclear_retry",
                        t_start_a=rt0,
                        started_a=rstarted,
                        breaks_a=r_breaks,
                        verdict_hint="no_reply" if still_no_reply else ("suspected" if r_breaks else "completed"),
                        reason_a=r_reason or retry_exec.safety_note or "the service did not reply",
                        obs_summary=retry_exec.final_step.summary_dict(),
                    )
                    execution = retry_exec
                    init_breaks = r_breaks
                    if not still_no_reply:
                        break
                else:
                    no_reply_exhausted = True
            else:
                no_reply_exhausted = True

            if no_reply_exhausted:
                detail = execution.final_step.errors[0] if execution.final_step.errors else "no response"
                finished_at = utc_now_iso()
                observer_data = self._observers.after(
                    hypothesis, started_at, finished_at, prior_errors=observer_errors
                )
                reason = (
                    f"crash: the service did not reply after {no_reply_retries_done} retries ({detail})"
                )
                dur = time.monotonic() - t0
                if self.reset_cmd and self._remaining_time() > 0 and not self._is_stopped():
                    _, post_confirm_reset_dur, _ = self._run_reset(hypothesis.id, phase="post_confirm")
                self._emit(
                    "hypothesis_done",
                    message=f"  -> CONFIRMED ({dur:.2f}s): {reason}",
                    hypothesis_id=hypothesis.id,
                    verdict="confirmed",
                    breaks="crash",
                    duration_s=round(dur, 4),
                    reason=reason,
                )
                return HypothesisResult(
                    hypothesis=hypothesis,
                    budget_used=budget,
                    reset_duration_s=reset_dur + post_confirm_reset_dur,
                    total_observation=execution.total_observation,
                    final_step=execution.final_step,
                    step_failures=execution.step_failures,
                    verdict="confirmed",
                    verdict_reason=reason,
                    breaks="crash",
                    tested_bounds=execution.tested_bounds,
                    confirmation_replay=ConfirmationReplay(
                        attempted=False,
                        broke_again=True,
                        breaks="crash",
                        reason=reason,
                        confirmed_without_reset=True,
                    ),
                    reproducer_path=None,
                    reproducer=execution.candidate_reproducer,
                    duration_s=dur,
                    round=hypothesis.round,
                    curve=list(execution.curve),
                    untrusted_response_snippet=execution.final_step.response_snippet,
                    started_at=started_at,
                    finished_at=finished_at,
                    observer_data=observer_data,
                    case_id=resolved_case,
                    confirmed_without_reset=True,
                    attempts=attempts,
                )

        # D16: confirm immediately BEFORE resetting the service
        if execution.candidate_reproducer is not None and not execution.setup_step_failed:
            confirmation, confirmed_without_reset, post_confirm_reset_dur, cut_off = (
                _confirm_without_reset(execution.candidate_reproducer, init_breaks)
            )
            if cut_off:
                return _interrupted_result(cut_off)

        finished_at = utc_now_iso()
        observer_data = self._observers.after(
            hypothesis, started_at, finished_at, prior_errors=observer_errors
        )
        verdict, breaks, reason = decide_verdict(execution, confirmation, self.limits)
        confirmed_reproducer = (
            execution.candidate_reproducer if verdict == "confirmed" else None
        )
        dur = time.monotonic() - t0
        self._emit(
            "hypothesis_done",
            message=f"  -> {verdict.upper()} ({dur:.2f}s): {reason}",
            hypothesis_id=hypothesis.id,
            verdict=verdict,
            breaks=breaks,
            duration_s=round(dur, 4),
            reason=reason,
        )
        snippet = execution.final_step.response_snippet or execution.total_observation.response_snippet
        return HypothesisResult(
            hypothesis=hypothesis,
            budget_used=budget,
            reset_duration_s=reset_dur + post_confirm_reset_dur,
            total_observation=execution.total_observation,
            final_step=execution.final_step,
            step_failures=execution.step_failures,
            verdict=verdict,
            verdict_reason=reason,
            breaks=breaks,
            tested_bounds=execution.tested_bounds,
            confirmation_replay=confirmation,
            reproducer_path=None,
            reproducer=confirmed_reproducer,
            duration_s=dur,
            round=hypothesis.round,
            curve=list(execution.curve),
            untrusted_response_snippet=snippet,
            started_at=started_at,
            finished_at=finished_at,
            observer_data=observer_data,
            case_id=resolved_case,
            confirmed_without_reset=confirmed_without_reset,
            attempts=attempts,
        )
