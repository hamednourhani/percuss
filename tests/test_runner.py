"""Integration tests for runner.py, events.py, ledger.py, and limits.py."""

from __future__ import annotations

import io
import json
import time
from pathlib import Path

from percuss.events import EventStream
from percuss.judge import check_limit_break
from percuss.ledger import Ledger, read_ledger
from percuss.limits import parse_limits_text
from percuss.models import Budget, Endpoint, Hypothesis, Probe, Reproducer, Step
from percuss.runner import Runner
from percuss.safety import SafetyLimits
from tests.sample_service import SAMPLE_LIMITS_MD, SampleService


def test_parse_limits_text() -> None:
    limits = parse_limits_text(SAMPLE_LIMITS_MD)
    assert limits.hang_timeout_s == 1.5
    assert limits.slow_threshold_s == 0.12
    assert limits.slow_samples == 5
    assert limits.error_on_5xx is True
    assert limits.crash_on_conn_error is True


def test_runner_confirms_weak_point_and_reproducer_breaks_fresh_service(tmp_path: Path) -> None:
    limits = parse_limits_text(SAMPLE_LIMITS_MD)
    events_path = tmp_path / "events.jsonl"
    stderr_buf = io.StringIO()

    with SampleService(slow_array_threshold=100, error_array_threshold=500, slow_sleep_s=0.16) as svc:
        hyp = Hypothesis(
            id="hyp-001",
            source="rule",
            claim="POST /items items[] breaks at large size",
            endpoint=Endpoint("POST", "/items"),
            probe=Probe(
                kind="ramp",
                steps=[
                    Step(
                        method="POST",
                        path="/items",
                        json={"items": {"$list": {"of": {"sku": "x"}, "count": "{n}"}}},
                    )
                ],
                ramp_sizes=[10, 120, 600],
            ),
            budget=Budget(max_requests=50, max_parallel=1, timeout_s=1.5),
        )

        with EventStream(events_path, "run-1", stderr_stream=stderr_buf) as events, Ledger(tmp_path) as ledger:
            with Runner(
                base_url=svc.base_url,
                limits=limits,
                reset_cmd=svc.reset_cmd,
                deadline=time.monotonic() + 30.0,
                events=events,
            ) as runner:
                result = runner.run_hypothesis(hyp, index=1, total=1)
                assert result.verdict == "confirmed"
                assert result.breaks == "slow"
                assert result.reproducer is not None
                assert result.reproducer.steps[-1].repeat == 5
                assert result.total_observation.requests_sent == 6
                assert result.tested_bounds["requests_sent"] == 6
                assert result.reset_duration_s >= 0.0
                rel = ledger.write_reproducer(result.hypothesis.id, result.reproducer)
                ledger.write_hypothesis(result)

    # Replay the standalone reproducer against a brand-new service instance
    repro = Reproducer.from_dict(json.loads((tmp_path / rel).read_text(encoding="utf-8")))
    with SampleService(slow_array_threshold=100, error_array_threshold=500, slow_sleep_s=0.16) as fresh_svc:
        with Runner(
            base_url=fresh_svc.base_url,
            limits=limits,
            reset_cmd=fresh_svc.reset_cmd,
            deadline=time.monotonic() + 30.0,
        ) as fresh_runner:
            obs = fresh_runner.replay(repro)
            breaks, _ = check_limit_break(obs, limits)
            assert breaks == "slow"

    # Verify live events and ledger flushed cleanly
    event_lines = [json.loads(line) for line in events_path.read_text(encoding="utf-8").splitlines()]
    event_names = [e["event"] for e in event_lines]
    assert "hypothesis_started" in event_names
    assert "reset_done" in event_names
    assert "probe_tick" in event_names
    assert "confirmation_replay" in event_names
    assert "hypothesis_done" in event_names
    assert "CONFIRMED" in stderr_buf.getvalue()

    _, hyps, _ = read_ledger(tmp_path / "ledger.jsonl")
    assert len(hyps) == 1
    assert hyps[0]["verdict"] == "confirmed"
    assert "reset_duration_s" in hyps[0]


def test_runner_refuted_healthy_redirect_and_sequence() -> None:
    limits = parse_limits_text(SAMPLE_LIMITS_MD)
    with SampleService(slow_after_records=3, slow_sleep_s=0.16, flaky_once=True) as svc:
        with Runner(
            base_url=svc.base_url,
            limits=limits,
            reset_cmd=svc.reset_cmd,
            deadline=time.monotonic() + 30.0,
        ) as runner:
            # 1. Refuted field (final step returns 422)
            refuted = runner.run_hypothesis(
                Hypothesis(
                    id="hyp-ref",
                    source="rule",
                    claim="POST /strict text rejected above 50 chars",
                    endpoint=Endpoint("POST", "/strict"),
                    probe=Probe(
                        kind="ramp",
                        steps=[Step(method="POST", path="/strict", json={"text": {"$text": {"of": "a", "count": "{n}"}}})],
                        ramp_sizes=[10, 100],
                    ),
                )
            )
            assert refuted.verdict == "refuted"

            # 2. Healthy endpoint -> not_found with tested_bounds
            healthy = runner.run_hypothesis(
                Hypothesis(
                    id="hyp-ok",
                    source="rule",
                    claim="GET /health stays fast",
                    endpoint=Endpoint("GET", "/health"),
                    probe=Probe(kind="single", steps=[Step(method="GET", path="/health")]),
                )
            )
            assert healthy.verdict == "not_found"
            assert healthy.tested_bounds["requests_sent"] == 1

            # 3. Redirect trap -> unclear (redirects disabled)
            redir = runner.run_hypothesis(
                Hypothesis(
                    id="hyp-redir",
                    source="ai",
                    claim="GET /redirect",
                    endpoint=Endpoint("GET", "/redirect"),
                    probe=Probe(kind="single", steps=[Step(method="GET", path="/redirect")]),
                )
            )
            assert redir.verdict == "unclear"
            assert "redirect" in redir.verdict_reason.lower()

            # 4. Mixed 200/409 burst -> not_found
            burst = runner.run_hypothesis(
                Hypothesis(
                    id="hyp-burst",
                    source="rule",
                    claim="POST /burst-ok handles concurrent requests",
                    endpoint=Endpoint("POST", "/burst-ok"),
                    probe=Probe(kind="burst", steps=[Step(method="POST", path="/burst-ok", repeat=10, parallel=5)]),
                )
            )
            assert burst.verdict == "not_found"
            assert burst.final_step.status_counts.get("200", 0) > 0
            assert burst.final_step.status_counts.get("409", 0) > 0

            # 5. Flaky once -> flaky (D16: second try passed immediately without reset)
            flaky = runner.run_hypothesis(
                Hypothesis(
                    id="hyp-flaky",
                    source="ai",
                    claim="POST /flaky fails once",
                    endpoint=Endpoint("POST", "/flaky"),
                    probe=Probe(kind="single", steps=[Step(method="POST", path="/flaky")]),
                )
            )
            assert flaky.verdict == "flaky"
            assert "second try passed" in flaky.verdict_reason.lower()

            # 6. Sequence setup 4xx -> unclear (never refuted)
            bad_setup = runner.run_hypothesis(
                Hypothesis(
                    id="hyp-setup-4xx",
                    source="ai",
                    claim="bad setup step",
                    endpoint=Endpoint("GET", "/records"),
                    probe=Probe(
                        kind="sequence",
                        steps=[
                            Step(method="POST", path="/records", json={}),  # missing required 'name' -> 422
                            Step(method="GET", path="/records"),
                        ],
                    ),
                )
            )
            assert bad_setup.verdict == "unclear"
            assert "setup step 0" in bad_setup.verdict_reason

            # 7. Sequence failed save pointer -> unclear
            bad_save = runner.run_hypothesis(
                Hypothesis(
                    id="hyp-bad-save",
                    source="ai",
                    claim="missing save pointer",
                    endpoint=Endpoint("GET", "/records/{tid}"),
                    probe=Probe(
                        kind="sequence",
                        steps=[
                            Step(method="POST", path="/records", json={"name": "a"}, save={"tid": "/nope"}),
                            Step(method="GET", path="/records/{tid}"),
                        ],
                    ),
                )
            )
            assert bad_save.verdict == "unclear"
            assert "save 'tid'" in bad_save.verdict_reason

            # 8. Working sequence with save -> confirmed slow on GET /records
            seq_slow = runner.run_hypothesis(
                Hypothesis(
                    id="hyp-seq-slow",
                    source="ai",
                    claim="creating 4 records slows down GET /records",
                    endpoint=Endpoint("GET", "/records"),
                    probe=Probe(
                        kind="sequence",
                        steps=[
                            Step(method="POST", path="/records", json={"name": "item-{i}"}, repeat=4, save={"tid": "/id"}),
                            Step(method="GET", path="/records"),
                        ],
                    ),
                )
            )
            assert seq_slow.verdict == "confirmed"
            assert seq_slow.breaks == "slow"
            assert seq_slow.total_observation.requests_sent == 9
            assert seq_slow.tested_bounds["requests_sent"] == 9
            assert seq_slow.reproducer is not None
            assert len(seq_slow.reproducer.steps) == 2


def test_runner_safety_caps_stop_probe() -> None:
    limits = parse_limits_text(SAMPLE_LIMITS_MD)
    tight_safety = SafetyLimits(
        max_payload_bytes=120,
        max_requests_per_hypothesis=2,
        max_parallel=2,
        max_sequence_steps=2,
        max_run_seconds=30.0,
    )
    with SampleService() as svc:
        with Runner(
            base_url=svc.base_url,
            limits=limits,
            reset_cmd=svc.reset_cmd,
            deadline=time.monotonic() + 30.0,
            safety=tight_safety,
        ) as runner:
            # Payload cap stops size 500 cleanly after size 2 succeeds
            ramp = runner.run_hypothesis(
                Hypothesis(
                    id="hyp-cap",
                    source="rule",
                    claim="items ramp hits payload cap",
                    endpoint=Endpoint("POST", "/items"),
                    probe=Probe(
                        kind="ramp",
                        steps=[
                            Step(
                                method="POST",
                                path="/items",
                                json={"items": {"$list": {"of": {"sku": "x"}, "count": "{n}"}}},
                            )
                        ],
                        ramp_sizes=[2, 500],
                    ),
                )
            )
            assert ramp.verdict == "not_found"
            assert ramp.tested_bounds["ramp_sizes_tested"] == [2]

            # Request cap clamps burst to 2 sends
            burst = runner.run_hypothesis(
                Hypothesis(
                    id="hyp-reqcap",
                    source="rule",
                    claim="burst clamped by request cap",
                    endpoint=Endpoint("POST", "/burst-ok"),
                    probe=Probe(kind="burst", steps=[Step(method="POST", path="/burst-ok", repeat=20, parallel=10)]),
                )
            )
            assert burst.total_observation.requests_sent == 2

            # Hang timeout detected
            hang = runner.run_hypothesis(
                Hypothesis(
                    id="hyp-hang",
                    source="ai",
                    claim="GET /hang times out",
                    endpoint=Endpoint("GET", "/hang"),
                    probe=Probe(kind="single", steps=[Step(method="GET", path="/hang")]),
                )
            )
            assert hang.verdict == "confirmed"
            assert hang.breaks == "hang"


def test_runner_d16_confirm_before_reset_and_attempt_callback(tmp_path: Path) -> None:
    limits = parse_limits_text(SAMPLE_LIMITS_MD)
    events_path = tmp_path / "events.jsonl"
    seen_attempts: list[tuple[str, str, str]] = []

    with SampleService(slow_array_threshold=100, error_array_threshold=500, slow_sleep_s=0.16) as svc:
        with EventStream(events_path, "run-d16") as events:
            with Runner(
                base_url=svc.base_url,
                limits=limits,
                reset_cmd=svc.reset_cmd,
                deadline=time.monotonic() + 30.0,
                events=events,
            ) as runner:
                res = runner.run_hypothesis(
                    Hypothesis(
                        id="hyp-d16",
                        source="rule",
                        claim="POST /items 500 error confirmed without reset",
                        endpoint=Endpoint("POST", "/items"),
                        probe=Probe(
                            kind="single",
                            steps=[Step(method="POST", path="/items", json={"items": [{"sku": "x"}] * 500})],
                        ),
                    ),
                    attempt_callback=lambda rec, st: seen_attempts.append((rec.phase, rec.attempt_id, st)),
                )
    assert res.verdict == "confirmed"
    assert res.confirmed_without_reset is True
    assert "confirmed without reset" in res.verdict_reason
    assert len(seen_attempts) == 2
    assert seen_attempts[0][0] == "initial" and seen_attempts[0][2] == "suspected"
    assert seen_attempts[1][0] == "confirm"
    assert seen_attempts[0][1].endswith("-1")
    assert seen_attempts[1][1].endswith("-2")

    # Confirm event must occur BEFORE post_confirm reset event
    ev_lines = [json.loads(line) for line in events_path.read_text(encoding="utf-8").splitlines()]
    names = [(e["event"], e.get("phase", "")) for e in ev_lines]
    conf_idx = next(i for i, (ev, _) in enumerate(names) if ev == "confirmation_replay")
    post_reset_idx = next(i for i, (ev, ph) in enumerate(names) if ev == "reset_done" and ph == "post_confirm")
    assert conf_idx < post_reset_idx


def test_runner_d6_preflight_discovers_baseline_requests() -> None:
    from tests.sample_service import SAMPLE_OPENAPI

    limits = parse_limits_text(SAMPLE_LIMITS_MD)
    with SampleService() as svc:
        with Runner(
            base_url=svc.base_url,
            limits=limits,
            reset_cmd=svc.reset_cmd,
            deadline=time.monotonic() + 30.0,
        ) as runner:
            records = runner.run_preflight(SAMPLE_OPENAPI)
    assert records
    by_ep = {r.endpoint: r for r in records}
    assert "GET /health" in by_ep and by_ep["GET /health"].ok is True
    assert "POST /records" in by_ep and by_ep["POST /records"].ok is True
