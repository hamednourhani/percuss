"""Tests for judge.py pure deterministic verdict rules."""

from __future__ import annotations

from percuss.judge import check_limit_break, decide_verdict
from percuss.models import BreakLimits, ConfirmationReplay, ProbeExecution, StepObservation


LIMITS = BreakLimits(hang_timeout_s=10.0, slow_threshold_s=1.0, slow_samples=5)


def test_failure_precedence_crash_hang_error_slow() -> None:
    obs = StepObservation(
        requests_sent=5,
        status_counts={"500": 1, "200": 4},
        latencies_ms=[2000.0] * 5,
        connection_failures=1,
        timeouts=1,
    )
    assert check_limit_break(obs, LIMITS)[0] == "crash"

    obs.connection_failures = 0
    assert check_limit_break(obs, LIMITS)[0] == "hang"

    obs.timeouts = 0
    assert check_limit_break(obs, LIMITS)[0] == "error"

    obs.status_counts = {"200": 5}
    assert check_limit_break(obs, LIMITS)[0] == "slow"

    # Fewer than 5 samples does not trigger slow
    obs.latencies_ms = [2000.0] * 4
    assert check_limit_break(obs, LIMITS)[0] is None


def test_verdict_confirmed_vs_flaky_unclear() -> None:
    obs = StepObservation(requests_sent=1, status_counts={"500": 1}, latencies_ms=[10.0])
    ex = ProbeExecution(total_observation=obs, final_step=obs, completed_any_bound=True)

    verdict, breaks, reason = decide_verdict(
        ex,
        ConfirmationReplay(attempted=True, broke_again=True, breaks="error", confirmed_without_reset=True),
        LIMITS,
    )
    assert (verdict, breaks) == ("confirmed", "error")
    assert "confirmed without reset" in reason

    # Compatible slow/hang pair still confirms (D16)
    hang_obs = StepObservation(requests_sent=1, timeouts=1, latencies_ms=[10000.0])
    hang_ex = ProbeExecution(total_observation=hang_obs, final_step=hang_obs, completed_any_bound=True)
    verdict, breaks, _ = decide_verdict(
        hang_ex,
        ConfirmationReplay(attempted=True, broke_again=True, breaks="slow", confirmed_without_reset=True),
        LIMITS,
    )
    assert (verdict, breaks) == ("confirmed", "hang")

    # Incompatible break kind -> not_confirmed (D16)
    verdict, breaks, _ = decide_verdict(
        ex,
        ConfirmationReplay(attempted=True, broke_again=True, breaks="slow", reason="slowed down"),
        LIMITS,
    )
    assert (verdict, breaks) == ("not_confirmed", None)

    # Second try passed -> flaky (D16)
    verdict, breaks, _ = decide_verdict(
        ex,
        ConfirmationReplay(attempted=True, broke_again=False, breaks=None, reason="200 OK", requests_sent=1),
        LIMITS,
    )
    assert (verdict, breaks) == ("flaky", None)

    # Zero requests sent on second try must NEVER be marked flaky (C1)
    verdict, breaks, _ = decide_verdict(
        ex,
        ConfirmationReplay(attempted=True, broke_again=False, breaks=None, reason="time ran out", requests_sent=0),
        LIMITS,
    )
    assert (verdict, breaks) == ("unclear", None)


def test_verdict_setup_failure_and_refuted_and_mixed_burst() -> None:
    # Setup failure -> unclear (never refuted)
    setup_fail = ProbeExecution(
        total_observation=StepObservation(requests_sent=1, status_counts={"422": 1}),
        setup_step_failed=True,
        failed_step_index=0,
        failure_reason="HTTP [422]",
    )
    assert decide_verdict(setup_fail, None, LIMITS)[0] == "unclear"

    # All final-step 4xx -> refuted
    refuted_obs = StepObservation(requests_sent=1, status_counts={"422": 1}, latencies_ms=[5.0])
    refuted_ex = ProbeExecution(total_observation=refuted_obs, final_step=refuted_obs, completed_any_bound=True)
    assert decide_verdict(refuted_ex, None, LIMITS)[0] == "refuted"

    # Mixed 200 + 409 burst with no broken limit -> not_found
    burst_obs = StepObservation(requests_sent=20, status_counts={"200": 10, "409": 10}, latencies_ms=[5.0] * 20)
    burst_ex = ProbeExecution(total_observation=burst_obs, final_step=burst_obs, completed_any_bound=True)
    assert decide_verdict(burst_ex, None, LIMITS)[0] == "not_found"


def test_verdict_ramp_5mb_cap_and_redirect() -> None:
    # Completed smaller sizes then hit 5 MB cap -> not_found with note
    ok_obs = StepObservation(requests_sent=2, status_counts={"200": 2}, latencies_ms=[5.0, 6.0])
    ramp_cap = ProbeExecution(
        total_observation=ok_obs,
        final_step=ok_obs,
        aborted_by_budget=True,
        completed_any_bound=True,
        safety_note="size 10000 skipped: exceeded 5 MB",
    )
    verdict, _, reason = decide_verdict(ramp_cap, None, LIMITS)
    assert verdict == "not_found"
    assert "5 MB" in reason

    # Zero requests sent -> unclear
    zero_ex = ProbeExecution(safety_note="size 1000000 skipped: exceeded 5 MB")
    assert decide_verdict(zero_ex, None, LIMITS)[0] == "unclear"

    # Unexpected 3xx redirect -> unclear
    redir_obs = StepObservation(requests_sent=1, status_counts={"302": 1}, latencies_ms=[3.0])
    redir_ex = ProbeExecution(total_observation=redir_obs, final_step=redir_obs, completed_any_bound=True)
    assert decide_verdict(redir_ex, None, LIMITS)[0] == "unclear"
