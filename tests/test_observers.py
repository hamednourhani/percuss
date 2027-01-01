"""Tests for the optional Observer seam and hypothesis time windows."""

from __future__ import annotations

import time
from typing import Any

from percuss.limits import parse_limits_text
from percuss.models import Endpoint, Hypothesis, Probe, Step
from percuss.runner import Runner
from percuss.signals import build_review_digest
from tests.sample_service import SAMPLE_LIMITS_MD, SampleService


class FakeJfrObserver:
    name = "jfr"

    def __init__(self) -> None:
        self.events: list[tuple[str, str]] = []

    def before_hypothesis(self, hypothesis: Hypothesis) -> None:
        self.events.append(("before", hypothesis.id))

    def after_hypothesis(
        self,
        hypothesis: Hypothesis,
        started_at: str,
        finished_at: str,
    ) -> dict[str, Any]:
        self.events.append(("after", hypothesis.id))
        return {"window": [started_at, finished_at], "gc_pauses": 2, "heap_mb_delta": 18.5}


class BrokenObserver:
    name = "broken"

    def before_hypothesis(self, hypothesis: Hypothesis) -> None:
        raise RuntimeError("collector unavailable")

    def after_hypothesis(
        self,
        hypothesis: Hypothesis,
        started_at: str,
        finished_at: str,
    ) -> dict[str, Any]:
        return {}


def test_runner_attaches_observer_data_and_isolates_failures() -> None:
    jfr = FakeJfrObserver()
    broken = BrokenObserver()
    limits = parse_limits_text(SAMPLE_LIMITS_MD)

    with SampleService() as svc:
        with Runner(
            base_url=svc.base_url,
            limits=limits,
            reset_cmd=svc.reset_cmd,
            deadline=time.monotonic() + 30.0,
            observers=[jfr, broken],
        ) as runner:
            res = runner.run_hypothesis(
                Hypothesis(
                    id="hyp-obs",
                    source="rule",
                    claim="GET /health with observers",
                    endpoint=Endpoint("GET", "/health"),
                    probe=Probe(kind="single", steps=[Step("GET", "/health")]),
                )
            )

    assert res.verdict == "not_found"
    assert res.started_at != ""
    assert res.finished_at != ""
    assert jfr.events == [("before", "hyp-obs"), ("after", "hyp-obs")]
    assert res.observer_data["jfr"]["gc_pauses"] == 2
    assert "collector unavailable" in res.observer_data["broken"]["error"]

    ledger_dict = res.to_ledger_dict()
    assert ledger_dict["started_at"] == res.started_at
    assert ledger_dict["finished_at"] == res.finished_at
    assert ledger_dict["observer_data"]["jfr"]["heap_mb_delta"] == 18.5

    digest = build_review_digest(
        round_num=2,
        max_rounds=3,
        hypotheses_left=5,
        seconds_left=100,
        batch_limit=2,
        schema={"paths": {"/health": {"get": {}}}},
        executed=[res],
        unrun_queue=[],
    )
    assert digest["results"][0]["observer_data"]["jfr"]["gc_pauses"] == 2
