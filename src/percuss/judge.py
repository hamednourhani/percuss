"""Pure deterministic judge matching docs/reference/judge-and-safety.md."""

from __future__ import annotations

from statistics import median

from percuss.models import BreakLimits, ConfirmationReplay, ProbeExecution, StepObservation


def all_statuses_are_4xx(status_counts: dict[str, int]) -> bool:
    """Return True if at least one response exists and every status is 400..499."""
    total = sum(status_counts.values())
    if total == 0:
        return False
    return all(400 <= int(code) <= 499 for code, count in status_counts.items() if count > 0)


def check_limit_break(obs: StepObservation, limits: BreakLimits) -> tuple[str | None, str]:
    """Evaluate failure precedence on a final step: crash > hang > error > slow."""
    if limits.crash_on_conn_error and obs.connection_failures > 0:
        detail = obs.errors[0] if obs.errors else "connection refused or dropped"
        return "crash", f"crash: {detail} ({obs.connection_failures} failure(s))"

    if obs.timeouts > 0:
        return "hang", f"hang: {obs.timeouts} request(s) timed out (>= {limits.hang_timeout_s}s)"

    if limits.error_on_5xx:
        five_xx = sorted(
            int(code) for code, count in obs.status_counts.items() if count > 0 and 500 <= int(code) <= 599
        )
        if five_xx:
            return "error", f"error: server returned HTTP {five_xx}"

    if len(obs.latencies_ms) >= limits.slow_samples:
        med_s = median(obs.latencies_ms) / 1000.0
        if med_s > limits.slow_threshold_s:
            return (
                "slow",
                f"slow: median of {len(obs.latencies_ms)} sends was {med_s:.3f}s (> {limits.slow_threshold_s:.3f}s)",
            )

    return None, ""


def breaks_are_compatible(first: str | None, second: str | None) -> bool:
    """Return True when two break kinds match under D16 (slow/hang are compatible)."""
    if first is None or second is None:
        return False
    if first == second:
        return True
    return {first, second} <= {"slow", "hang"}


def decide_verdict(
    execution: ProbeExecution,
    replay: ConfirmationReplay | None,
    limits: BreakLimits,
) -> tuple[str, str | None, str]:
    """Turn a probe execution + optional confirmation replay into (verdict, breaks, reason)."""
    # 1. Reset failed or timed out
    if execution.reset_failed:
        return "unclear", None, f"reset command failed: {execution.reset_error}"

    # 1b. Invalid template (never retry, never report as no-reply; C4)
    if execution.template_error:
        return "invalid", None, f"invalid template: {execution.template_error}"

    # 2. Earlier setup step in a sequence failed
    if execution.setup_step_failed:
        return (
            "unclear",
            None,
            f"setup step {execution.failed_step_index} failed: {execution.failure_reason}",
        )

    # 3. Zero requests sent
    if execution.requests_sent == 0:
        reason = execution.safety_note or "stopped before sending any request (budget/safety limit)"
        return "unclear", None, reason

    # 4 & 5. Limit break checked against confirmation replay (D16, C1)
    breaks, break_reason = check_limit_break(execution.final_step, limits)
    if breaks is not None:
        if replay is not None and replay.attempted:
            if replay.aborted_by_deadline or replay.aborted_by_stop or (replay.requests_sent == 0 and not replay.broke_again):
                return (
                    "unclear",
                    None,
                    f"{break_reason}; confirmation cut off before completing ({replay.reason})",
                )
            if replay.broke_again and breaks_are_compatible(breaks, replay.breaks):
                suffix = (
                    "confirmed without reset"
                    if replay.confirmed_without_reset
                    else "reproduced after reset"
                )
                return "confirmed", breaks, f"{break_reason}; {suffix}"
            if replay.broke_again:
                return (
                    "not_confirmed",
                    None,
                    f"{break_reason}; second try failed differently ({replay.breaks}: {replay.reason})",
                )
            return "flaky", None, f"{break_reason}; second try passed ({replay.reason})"
        return "unclear", None, f"{break_reason}; confirmation replay was not executed"

    # 6. Budget/deadline aborted before completing any bound
    if execution.aborted_by_budget and not execution.completed_any_bound:
        reason = execution.safety_note or "run time or request budget exhausted"
        return "unclear", None, reason

    # 7. Unexpected 3xx redirect (redirects are disabled)
    redirects = sorted(
        int(code)
        for code, count in execution.final_step.status_counts.items()
        if count > 0 and 300 <= int(code) <= 399
    )
    if redirects:
        return "unclear", None, f"unexpected 3xx redirect {redirects} (redirects are disabled)"

    # 8a. Final step returned declared expected_statuses (e.g. 404/410 on read-after-delete; D4 #1)
    if execution.final_step_expected_ok:
        codes = sorted(int(c) for c, n in execution.final_step.status_counts.items() if n > 0)
        return "not_found", None, f"final step returned expected status {codes}"

    # 8b & 8c. Separate 'blocked' (missing fixture / no working baseline) from 'refuted' (D4 #3)
    if all_statuses_are_4xx(execution.final_step.status_counts):
        codes = sorted(int(c) for c, n in execution.final_step.status_counts.items() if n > 0)
        first_size_404 = (
            codes == [404]
            and len((execution.tested_bounds or {}).get("ramp_sizes_tested") or []) == 1
        )
        if execution.baseline_ok is False or (first_size_404 and execution.baseline_ok is not True):
            return (
                "blocked",
                None,
                f"precondition not met (HTTP {codes}; no working baseline)",
            )
        return "refuted", None, f"service cleanly rejected final step with HTTP {codes}"

    # 9. Everything else (including mixed 200 + 409/429 bursts, or ramp hitting 5 MB after prior sizes)
    if execution.safety_note:
        return "not_found", None, f"no limit broken within tested bounds ({execution.safety_note})"
    return "not_found", None, "no limit broken within tested bounds"
