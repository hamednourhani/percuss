"""Tests for D9 conservative exact-match finding grouping (ADR 0010)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from percuss.grouping import group_confirmed_findings
from percuss.models import (
    BreakLimits,
    Budget,
    Endpoint,
    Hypothesis,
    HypothesisResult,
    Probe,
    Reproducer,
    Step,
    StepObservation,
)
from percuss.reporter import render_reports_from_store
from percuss.storage import RunStore


def _rec(
    rid: str,
    *,
    method: str = "POST",
    path: str = "/orders",
    template: str = "/orders",
    breaks: str = "error",
    kind: str = "ramp",
    steps: list[dict[str, Any]] | None = None,
    rule_id: str = "unbounded-array",
    field_or_param: str = "items",
    ramp_sizes_tested: list[int] | None = None,
    case_id: str = "",
) -> dict[str, Any]:
    return {
        "id": rid,
        "case_id": case_id or f"case-{rid}",
        "endpoint": {"method": method, "path": path, "template": template},
        "breaks": breaks,
        "verdict": "confirmed",
        "claim": f"{rid} claim",
        "verdict_reason": f"{rid} reason",
        "rule_or_pattern_id": rule_id,
        "field_or_param": field_or_param,
        "probe": {"kind": kind, "steps": steps or []},
        "tested_bounds": {"ramp_sizes_tested": ramp_sizes_tested or [], "requests_sent": 5},
    }


def test_same_axis_different_sizes_grouped() -> None:
    parent_10k = _rec(
        "rule-001",
        steps=[{"method": "POST", "path": "/orders", "json": {"items": {"$list": {"of": {"sku": "a"}, "count": "{n}"}}}}],
        ramp_sizes_tested=[10, 100, 1000, 10000],
    )
    child_5k = _rec(
        "ai-002",
        steps=[{"method": "POST", "path": "/orders", "json": {"items": {"$list": {"of": {"sku": "a"}, "count": 5000}}}}],
        rule_id="ai",
        field_or_param="",
        kind="single",
    )
    groups = group_confirmed_findings([parent_10k, child_5k])
    assert len(groups) == 1
    assert groups[0].key.format() == "POST /orders | error | size:items"
    assert groups[0].primary["id"] == "ai-002"
    assert [m["id"] for m in groups[0].members] == ["rule-001", "ai-002"]


def test_different_axes_never_merged() -> None:
    size_only = _rec(
        "g-size",
        steps=[{"method": "POST", "path": "/orders", "json": {"items": {"$list": {"of": 1, "count": "{n}"}}}}],
    )
    concurrency_only = _rec(
        "g-conc",
        kind="burst",
        rule_id="concurrent-write",
        field_or_param="",
        steps=[{"method": "POST", "path": "/orders", "json": {"sku": "a"}, "repeat": 20, "parallel": 20}],
    )
    both_axes = _rec(
        "g-both",
        kind="burst",
        rule_id="ai",
        field_or_param="",
        steps=[
            {
                "method": "POST",
                "path": "/orders",
                "json": {"items": {"$list": {"of": 1, "count": 1000}}},
                "repeat": 20,
                "parallel": 20,
            }
        ],
    )
    boundary = _rec(
        "g-bound",
        kind="single",
        rule_id="boundary-values",
        field_or_param="quantity",
        steps=[{"method": "POST", "path": "/orders", "json": {"quantity": 0}}],
    )
    groups = group_confirmed_findings([size_only, concurrency_only, both_axes, boundary])
    assert len(groups) == 4
    keys = {g.key.stress_axes for g in groups}
    assert keys == {
        ("size:items",),
        ("concurrency",),
        ("concurrency", "size:items"),
        ("value:quantity",),
    }


def test_different_failure_families_never_merged() -> None:
    slow = _rec(
        "r-slow",
        breaks="slow",
        steps=[{"method": "POST", "path": "/orders", "json": {"items": {"$list": {"of": 1, "count": "{n}"}}}}],
    )
    err = _rec(
        "r-err",
        breaks="error",
        steps=[{"method": "POST", "path": "/orders", "json": {"items": {"$list": {"of": 1, "count": "{n}"}}}}],
    )
    crash = _rec(
        "r-crash",
        breaks="crash",
        steps=[{"method": "POST", "path": "/orders", "json": {"items": {"$list": {"of": 1, "count": "{n}"}}}}],
    )
    groups = group_confirmed_findings([slow, err, crash])
    assert len(groups) == 3
    assert {g.key.failure_family for g in groups} == {"latency", "error", "crash"}


def test_ambiguous_custom_probes_never_falsely_merged() -> None:
    p1 = _rec(
        "ai-101",
        kind="single",
        rule_id="ai",
        field_or_param="",
        steps=[{"method": "POST", "path": "/orders", "json": {"mode": "a"}}],
    )
    p2 = _rec(
        "ai-102",
        kind="single",
        rule_id="ai",
        field_or_param="",
        steps=[{"method": "POST", "path": "/orders", "json": {"mode": "b"}}],
    )
    groups = group_confirmed_findings([p1, p2])
    assert len(groups) == 2
    assert groups[0].key.stress_axes == ("case:case-ai-101",)
    assert groups[1].key.stress_axes == ("case:case-ai-102",)


def test_report_md_shows_unique_groups_and_keeps_all_reproducers_and_raw_records(tmp_path: Path) -> None:
    run_dir = tmp_path / "grouped-run"
    run_dir.mkdir()
    with RunStore(run_dir) as store:
        store.init_run(
            run_id="grp-1",
            started_at="2026-12-31T20:00:00Z",
            planner="rules+ai",
            target_url="http://127.0.0.1:8000",
            schema_path="openapi.json",
            limits_path="LIMITS.md",
            resolved_limits=BreakLimits(),
            model="fake",
            fingerprints={"schema_sha256": "a", "limits_sha256": "b", "patterns_sha256": "c", "percuss_version": "0.1.0"},
            settings={},
        )
        items = [
            Hypothesis(
                id="rule-001",
                source="rule",
                rule_or_pattern_id="unbounded-array",
                field_or_param="items",
                claim="POST /orders items 10k",
                endpoint=Endpoint("POST", "/orders", template="/orders"),
                probe=Probe(
                    kind="ramp",
                    steps=[Step("POST", "/orders", json={"items": {"$list": {"of": 1, "count": "{n}"}}})],
                    ramp_sizes=[10, 10000],
                ),
                budget=Budget(max_requests=50, max_parallel=1),
                case_id="c1",
            ),
            Hypothesis(
                id="ai-002",
                source="ai",
                parent_id="rule-001",
                rule_or_pattern_id="ai",
                field_or_param="",
                claim="POST /orders items 5k",
                endpoint=Endpoint("POST", "/orders", template="/orders"),
                probe=Probe(
                    kind="single",
                    steps=[Step("POST", "/orders", json={"items": {"$list": {"of": 1, "count": 5000}}})],
                ),
                budget=Budget(max_requests=10, max_parallel=1),
                case_id="c2",
            ),
            Hypothesis(
                id="rule-003",
                source="rule",
                rule_or_pattern_id="concurrent-write",
                field_or_param="",
                claim="POST /orders concurrent 20",
                endpoint=Endpoint("POST", "/orders", template="/orders"),
                probe=Probe(
                    kind="burst",
                    steps=[Step("POST", "/orders", json={"sku": "x"}, repeat=20, parallel=20)],
                ),
                budget=Budget(max_requests=25, max_parallel=20),
                case_id="c3",
            ),
        ]
        for h in items:
            store.upsert_idea(h, status="confirmed")
            obs = StepObservation(requests_sent=1, status_counts={"500": 1}, latencies_ms=[10.0])
            res = HypothesisResult(
                hypothesis=h,
                budget_used=h.budget,
                reset_duration_s=0.1,
                total_observation=obs,
                final_step=obs,
                step_failures=[],
                verdict="confirmed",
                verdict_reason="HTTP 500",
                breaks="error",
                tested_bounds={"ramp_sizes_tested": [10, 10000] if h.id == "rule-001" else [], "requests_sent": 5},
                confirmation_replay=None,
                reproducer_path=f"reproducers/{h.id}.json",
                reproducer=Reproducer(claim=h.claim, breaks="error", steps=h.probe.steps),
                duration_s=0.2,
                case_id=h.case_id,
                confirmed_without_reset=True,
            )
            store.record_result(res)

        rep_md, det_md = render_reports_from_store(store)
        raw_results = store.get_results()

    assert len(raw_results) == 3
    assert "**Confirmed findings:** 2 unique (3 raw confirmations)" in rep_md
    assert "| `F1` |" in rep_md
    assert "| `F2` |" in rep_md
    assert "`rule-001`, `ai-002`" in rep_md
    assert "(+1 more)" in rep_md
    # Every single reproducer stays visible in report.md
    assert "#### [F1] `rule-001`" in rep_md
    assert "#### [F1] `ai-002`" in rep_md
    assert "#### [F2] `rule-003`" in rep_md
    # details.md retains all 3 raw records
    assert "`rule-001`" in det_md
    assert "`ai-002`" in det_md
    assert "`rule-003`" in det_md


def test_setup_step_break_attributes_to_actual_failing_step() -> None:
    """ADR 0017: sequence breaking at setup step 0 attributes to setup endpoint, not final target step."""
    direct_post = _rec(
        "post-ship",
        method="POST",
        path="/shipments",
        template="/shipments",
        breaks="hang",
        kind="single",
        rule_id="ai",
        field_or_param="",
        steps=[{"method": "POST", "path": "/shipments", "json": {"parcels": {"$list": {"of": {"w": 1}, "count": 50}}}}],
    )
    seq_setup_break = {
        "id": "ai-seq-read",
        "case_id": "case-seq",
        "endpoint": {"method": "GET", "path": "/shipments/1", "template": "/shipments/{id}"},
        "breaks": "hang",
        "verdict": "confirmed",
        "claim": "create big shipment then GET",
        "rule_or_pattern_id": "",
        "field_or_param": "",
        "probe": {
            "kind": "sequence",
            "steps": [
                {"method": "POST", "path": "/shipments", "json": {"parcels": {"$list": {"of": {"w": 1}, "count": 100}}}},
                {"method": "GET", "path": "/shipments/{tid}"},
            ],
        },
        "reproducer": {
            "steps": [
                {"method": "POST", "path": "/shipments", "json": {"parcels": {"$list": {"of": {"w": 1}, "count": 100}}}}
            ]
        },
        "tested_bounds": {"requests_sent": 2},
    }
    groups = group_confirmed_findings([direct_post, seq_setup_break])
    assert len(groups) == 1
    assert groups[0].key.operation_template == "POST /shipments"
    assert groups[0].key.stress_axes == ("size:parcels",)
    assert {m["id"] for m in groups[0].members} == {"post-ship", "ai-seq-read"}


def test_concurrent_write_only_mixed_and_total_parallel_group_cleanly() -> None:
    """ADR 0017: mixed POST+POST has no mixed-rw; 2 concurrent parallel=1 steps count as concurrency."""
    w_rule = _rec(
        "rule-073",
        path="/transfers",
        template="/transfers",
        breaks="hang",
        kind="workload",
        rule_id="transfer-deadlock",
        field_or_param="from_depot_id,to_depot_id",
        steps=[
            {"method": "POST", "path": "/transfers", "json": {"a": 1}, "repeat": 20, "parallel": 10},
            {"method": "POST", "path": "/transfers", "json": {"a": 2}, "repeat": 20, "parallel": 10},
        ],
    )
    ai_mixed_writes = _rec(
        "ai-003",
        path="/transfers",
        template="/transfers",
        breaks="hang",
        kind="mixed",
        rule_id="ai",
        field_or_param="",
        steps=[
            {"method": "POST", "path": "/transfers", "json": {"a": 1}, "repeat": 10, "parallel": 5},
            {"method": "POST", "path": "/transfers", "json": {"a": 2}, "repeat": 10, "parallel": 5},
        ],
    )
    narrow_par1 = _rec(
        "ai-nar-p1",
        path="/transfers",
        template="/transfers",
        breaks="hang",
        kind="workload",
        rule_id="transfer-deadlock",
        field_or_param="from_depot_id,to_depot_id",
        steps=[
            {"method": "POST", "path": "/transfers", "json": {"a": 1}, "repeat": 1, "parallel": 1},
            {"method": "POST", "path": "/transfers", "json": {"a": 2}, "repeat": 1, "parallel": 1},
        ],
    )
    groups = group_confirmed_findings([w_rule, ai_mixed_writes, narrow_par1])
    assert len(groups) == 1
    assert groups[0].key.stress_axes == ("concurrency",)


def test_wildcard_search_ignores_seed_repeat_diff() -> None:
    """ADR 0017: wildcard-search repeat=20 and narrowed repeat=1 share pattern:<param>."""
    root = _rec(
        "rule-070",
        method="GET",
        path="/shipments",
        template="/shipments",
        breaks="hang",
        kind="sequence",
        rule_id="wildcard-search",
        field_or_param="instructions_pattern",
        steps=[
            {"method": "POST", "path": "/shipments", "repeat": 20, "parallel": 1},
            {"method": "GET", "path": "/shipments", "query": {"instructions_pattern": "*a*b"}},
        ],
    )
    child = _rec(
        "ai-nar-1",
        method="GET",
        path="/shipments",
        template="/shipments",
        breaks="hang",
        kind="sequence",
        rule_id="wildcard-search",
        field_or_param="instructions_pattern",
        steps=[
            {"method": "POST", "path": "/shipments", "repeat": 1, "parallel": 1},
            {"method": "GET", "path": "/shipments", "query": {"instructions_pattern": "*a*b"}},
        ],
    )
    groups = group_confirmed_findings([root, child])
    assert len(groups) == 1
    assert groups[0].key.stress_axes == ("pattern:instructions_pattern",)


def test_standalone_single_peer_matches_confirmed_value_axes() -> None:
    """ADR 0017: standalone Round 1 AI single probe without parent_id matches value:* peer on identical query keys."""
    rule_parent = _rec(
        "rule-019",
        method="GET",
        path="/reports/daily",
        template="/reports/daily",
        breaks="crash",
        kind="single",
        rule_id="date-range-cross-field",
        field_or_param="from,interval_minutes,to",
        steps=[{"method": "GET", "path": "/reports/daily", "query": {"from": "1970-01-01", "to": "9999-12-31", "interval_minutes": 1}}],
    )
    standalone_ai = _rec(
        "ai-004",
        method="GET",
        path="/reports/daily",
        template="/reports/daily",
        breaks="crash",
        kind="single",
        rule_id="",
        field_or_param="",
        steps=[{"method": "GET", "path": "/reports/daily", "query": {"from": "2000-01-01", "to": "2099-12-31", "interval_minutes": 1}}],
    )
    unrelated = _rec(
        "ai-other",
        method="GET",
        path="/reports/daily",
        template="/reports/daily",
        breaks="crash",
        kind="single",
        rule_id="",
        field_or_param="",
        steps=[{"method": "GET", "path": "/reports/daily", "query": {"bucket": "hour"}}],
    )
    groups = group_confirmed_findings([rule_parent, standalone_ai, unrelated])
    assert len(groups) == 2
    assert {m["id"] for m in groups[0].members} == {"rule-019", "ai-004"}
    assert [m["id"] for m in groups[1].members] == ["ai-other"]


def test_refinement_and_bisection_lineage_merges_into_outermost_confirmed_parent() -> None:
    """ADR 0020: refinement/bisection children (shape/repeat/error<->latency changes) merge into parent."""
    root = _rec(
        "rule-099",
        path="/manifests",
        template="/manifests",
        breaks="error",
        kind="ramp",
        rule_id="reference-array",
        field_or_param="shipment_ids",
        steps=[{"method": "POST", "path": "/manifests", "json": {"shipment_ids": {"$list": {"of": "{ref_id}", "count": "{n}"}}}}],
    )
    child_single = _rec(
        "ai-p2-rule-099-c1",
        path="/manifests",
        template="/manifests",
        breaks="error",
        kind="single",
        rule_id="",
        field_or_param="",
        steps=[{"method": "POST", "path": "/manifests", "json": {"shipment_ids": {"$list": {"of": "{ref_id}", "count": 40000}}}}],
    )
    child_single["parent_id"] = "rule-099"

    grandchild_slow = _rec(
        "ai-p3-ai-p2-rule-099-c1-c1",
        path="/manifests",
        template="/manifests",
        breaks="slow",
        kind="single",
        rule_id="",
        field_or_param="",
        steps=[{"method": "POST", "path": "/manifests", "json": {"shipment_ids": {"$list": {"of": "{ref_id}", "count": 20000}}}}],
    )
    grandchild_slow["parent_id"] = "ai-p2-rule-099-c1"

    different_endpoint_child = _rec(
        "ai-diff-ep",
        method="GET",
        path="/shipments",
        template="/shipments",
        breaks="error",
        kind="single",
        rule_id="",
        field_or_param="",
        steps=[{"method": "GET", "path": "/shipments"}],
    )
    different_endpoint_child["parent_id"] = "rule-099"

    # Also check query superset matching for standalone AI single probes (e.g. + depot_id filter)
    daily_root = _rec(
        "rule-019",
        method="GET",
        path="/reports/daily",
        template="/reports/daily",
        breaks="crash",
        kind="single",
        rule_id="date-range-cross-field",
        field_or_param="from,interval_minutes,to",
        steps=[{"method": "GET", "path": "/reports/daily", "query": {"from": "1970-01-01", "to": "9999-12-31", "interval_minutes": 1}}],
    )
    daily_filter_peer = _rec(
        "ai-020",
        method="GET",
        path="/reports/daily",
        template="/reports/daily",
        breaks="crash",
        kind="single",
        rule_id="",
        field_or_param="",
        steps=[{"method": "GET", "path": "/reports/daily", "query": {"from": "1970-01-01", "to": "9999-12-31", "interval_minutes": 1, "depot_id": "d1"}}],
    )
    daily_ramp_child = _rec(
        "ai-p3-ai-020-c1",
        method="GET",
        path="/reports/daily",
        template="/reports/daily",
        breaks="crash",
        kind="ramp",
        rule_id="",
        field_or_param="",
        steps=[{"method": "GET", "path": "/reports/daily", "query": {"from": "2000-01-01", "to": "2030-01-01", "interval_minutes": 1, "depot_id": "d1"}}],
    )
    daily_ramp_child["parent_id"] = "ai-020"

    groups = group_confirmed_findings(
        [root, child_single, grandchild_slow, different_endpoint_child, daily_root, daily_filter_peer, daily_ramp_child]
    )
    assert len(groups) == 3
    by_root = {g.members[0]["id"]: {m["id"] for m in g.members} for g in groups}
    assert by_root["rule-099"] == {"rule-099", "ai-p2-rule-099-c1", "ai-p3-ai-p2-rule-099-c1-c1"}
    assert by_root["ai-diff-ep"] == {"ai-diff-ep"}
    assert by_root["rule-019"] == {"rule-019", "ai-020", "ai-p3-ai-020-c1"}
