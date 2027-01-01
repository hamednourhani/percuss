"""Tests for extendable plain-code scoring (D8, D12, D13, D21 exception)."""

from __future__ import annotations

from pathlib import Path

from percuss.models import (
    Budget,
    Endpoint,
    Hypothesis,
    HypothesisResult,
    Probe,
    Step,
    StepObservation,
)
from percuss.scoring import (
    ScoreRegistry,
    ScoringConfig,
    ScoringState,
    build_default_score_registry,
)


def _hyp(hid: str, method: str, path: str, *, kind: str = "single", narrowing: bool = False) -> Hypothesis:
    return Hypothesis(
        id=hid,
        source="rule",
        claim=f"{method} {path}",
        endpoint=Endpoint(method, path),
        probe=Probe(kind=kind, steps=[Step(method=method, path=path)]),
        rule_or_pattern_id="unbounded-array",
        is_narrowing=narrowing,
    )


def _result(hyp: Hypothesis, verdict: str, breaks: str | None = None) -> HypothesisResult:
    obs = StepObservation(requests_sent=1, status_counts={"200": 1}, latencies_ms=[10.0])
    return HypothesisResult(
        hypothesis=hyp,
        budget_used=Budget(),
        reset_duration_s=0.0,
        total_observation=obs,
        final_step=obs,
        step_failures=[],
        verdict=verdict,
        verdict_reason="ok",
        breaks=breaks,
        tested_bounds={},
        confirmation_replay=None,
        reproducer_path=None,
        reproducer=None,
        duration_s=0.01,
    )


def test_confirmed_bug_penalizes_similar_but_exempts_narrowing() -> None:
    reg = build_default_score_registry()
    state = ScoringState()
    parent = _hyp("h1", "POST", "/orders")
    state.record_result(_result(parent, "confirmed", breaks="error"))

    repeat = _hyp("h2", "POST", "/orders")
    narrow = _hyp("h3", "POST", "/orders", narrowing=True)
    fresh = _hyp("h4", "GET", "/reports")

    s_repeat = reg.score_idea(repeat, state)
    s_narrow = reg.score_idea(narrow, state)
    s_fresh = reg.score_idea(fresh, state)

    assert s_repeat.total < s_fresh.total
    assert s_narrow.total > s_repeat.total
    chosen, _, _ = reg.pick_next([repeat, narrow, fresh], state)
    assert chosen.id == "h3"


def test_custom_metric_and_score_plugin_without_orchestrator_change() -> None:
    class CpuSpikeScore:
        name = "cpu_spike"

        def score(self, idea: Hypothesis, state: ScoringState) -> tuple[int, str]:
            val = state.extra_signals.get("hot_path")
            if val == idea.endpoint.path:
                return 5, "observer flagged cpu spike"
            return 1, "cool"

    reg = build_default_score_registry(ScoringConfig(weights={"cpu_spike": 10.0}))
    reg.register(CpuSpikeScore())

    state = ScoringState(extra_signals={"hot_path": "/b"})
    a = _hyp("a", "GET", "/a")
    b = _hyp("b", "GET", "/b")
    chosen, bd, _ = reg.pick_next([a, b], state)
    assert chosen.id == "b"
    assert any(p.name == "cpu_spike" and p.value == 5 for p in bd.parts)


def test_scoring_config_file_changes_order(tmp_path: Path) -> None:
    cfg_path = tmp_path / "scoring.yaml"
    cfg_path.write_text(
        "scores:\n  cost:\n    weight: 5.0\n  chance:\n    enabled: false\n  newness:\n    weight: 0.5\n",
        encoding="utf-8",
    )
    cfg = ScoringConfig.from_file(cfg_path)
    reg = build_default_score_registry(cfg)
    heavy = _hyp("heavy", "GET", "/a", kind="soak")
    cheap = _hyp("cheap", "GET", "/b", kind="single")
    chosen, bd, _ = reg.pick_next([heavy, cheap], ScoringState())
    assert chosen.id == "cheap"
    assert all(p.name != "chance" for p in bd.parts)
    assert isinstance(reg, ScoreRegistry)
