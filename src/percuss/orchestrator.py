"""ADR 0005 single-pick orchestrator: preflight, cheap-first D7 sweep, scored loop, policy & resume."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field, replace
from typing import Any

import httpx

from percuss.ai_contract import build_planner_prompt, validate_and_merge_ai_plan
from percuss.ai_planner import AIPlanContext
from percuss.events import EventStream, utc_now_iso
from percuss.fixture_repair import (
    apply_repaired_fixtures,
    build_fixture_repair_prompt,
    select_repairable_preflights,
    validate_fixture_repairs,
)
from percuss.ledger import Ledger
from percuss.models import (
    AIRoundRecord,
    AITraceRecord,
    AttemptRecord,
    BreakLimits,
    Budget,
    DroppedAIItem,
    DroppedBranch,
    Endpoint,
    Hypothesis,
    HypothesisResult,
    PolicyDecisionRecord,
    PreflightRecord,
    Probe,
    Reproducer,
    ScoreBreakdown,
    Step,
    StepObservation,
    compute_case_id,
)
from percuss.patterns import generate_pattern_hypotheses
from percuss.planner import deduplicate_and_order_baseline
from percuss.policy import DeepenContext, DeepeningPolicy, create_policy
from percuss.rules import generate_rule_hypotheses
from percuss.runner import Runner
from percuss.safety import HARD_LIMITS, SafetyLimits
from percuss.scoring import DEFAULT_SCORE_REGISTRY, ScoreRegistry, ScoringState
from percuss.signals import ExtraSignalExtractor, extract_endpoint_universe
from percuss.storage import RunStore


def compute_round_batches(
    max_hypotheses: int,
    max_rounds: int,
    round_size: int | None = None,
) -> list[int]:
    """Compute per-round batch caps (retained for backwards compatibility)."""
    cap = max(1, int(max_hypotheses))
    rounds = max(1, int(max_rounds))
    if round_size is not None and int(round_size) > 0:
        size = int(round_size)
        batches: list[int] = []
        remaining = cap
        for _ in range(rounds):
            if remaining <= 0:
                break
            take = min(size, remaining)
            batches.append(take)
            remaining -= take
        return batches
    if cap <= rounds:
        return [1] * cap
    base, rem = divmod(cap, rounds)
    return [base + rem] + [base] * (rounds - 1)


@dataclass
class OrchestrationResult:
    executed: list[HypothesisResult] = field(default_factory=list)
    verdict_counts: dict[str, int] = field(default_factory=dict)
    total_requests: int = 0
    rounds_completed: int = 0
    max_rounds: int = 1
    model: str | None = None
    prompt: str = ""
    tokens: dict[str, int] = field(default_factory=lambda: {"input": 0, "output": 0, "total": 0})
    cost_usd: float | None = None
    dropped_ai_items: list[DroppedAIItem] = field(default_factory=list)
    dropped_branches: list[DroppedBranch] = field(default_factory=list)
    ai_rounds: list[AIRoundRecord] = field(default_factory=list)
    stopped_reason: str = "queue_empty"
    resumable: bool = False
    hypotheses_planned: int = 0
    endpoint_coverage: dict[str, int] = field(default_factory=dict)
    ai_calls: int = 0
    time_split: dict[str, float] = field(default_factory=dict)


def _merge_tokens(total: dict[str, int], added: dict[str, int]) -> None:
    total["input"] = total.get("input", 0) + int(added.get("input", 0))
    total["output"] = total.get("output", 0) + int(added.get("output", 0))
    total["total"] = total.get("total", 0) + int(added.get("total", 0))


def _merge_cost(current: float | None, added: float | None) -> float | None:
    if added is None:
        return current
    if current is None:
        return float(added)
    return round(current + float(added), 6)


def _is_cheap_baseline(hyp: Hypothesis, *, max_planned_requests: int = 250) -> bool:
    """Cheap baseline checks are protected and exempt from the planning cap (D7/D14)."""
    if hyp.probe.kind == "soak":
        return False
    total_planned = sum(max(1, s.repeat) for s in (*hyp.probe.setup, *hyp.probe.steps))
    return total_planned <= int(max_planned_requests)


def _verdict_to_disposition(verdict: str) -> str:
    if verdict == "not_found":
        return "no_bug_found"
    if verdict in {"confirmed", "flaky", "not_confirmed", "refuted", "blocked", "unclear", "invalid"}:
        return verdict
    return "no_bug_found"


def _is_policy_candidate(res: HypothesisResult, slow_threshold_s: float) -> bool:
    if res.verdict in {"confirmed", "flaky", "not_confirmed"}:
        return True
    if res.step_failures:
        return True
    if res.final_step.latencies_ms and slow_threshold_s > 0:
        if max(res.final_step.latencies_ms) >= slow_threshold_s * 1000.0 * 0.70:
            return True
    pts = [
        float(p["median_ms"])
        for p in res.curve
        if isinstance(p, dict) and isinstance(p.get("median_ms"), (int, float))
    ]
    if len(pts) >= 2 and pts[0] > 0 and pts[-1] / pts[0] >= 2.0 and pts[-1] >= 10.0:
        return True
    return False


def _reconstruct_result(rec: dict[str, Any], hyp_dict: dict[str, Any] | None = None) -> HypothesisResult:
    """Rebuild a ``HypothesisResult`` from a saved SQLite ledger record (H2)."""
    if hyp_dict:
        hyp = Hypothesis.from_dict(hyp_dict)
    else:
        ep = rec.get("endpoint") or {"method": "GET", "path": "/"}
        probe_data = rec.get("probe") or {"kind": "single", "steps": []}
        hyp = Hypothesis(
            id=str(rec["id"]),
            source=str(rec.get("source", "rule")),
            claim=str(rec.get("claim", "")),
            endpoint=Endpoint.from_dict(ep),
            probe=Probe.from_dict(probe_data),
            budget=Budget.from_dict(rec.get("budget") or {}),
            parent_id=str(rec.get("parent_id", "") or ""),
            rule_or_pattern_id=str(rec.get("rule_or_pattern_id", "") or ""),
            round=int(rec.get("round", 1)),
            rationale=str(rec.get("rationale", "") or ""),
            case_id=str(rec.get("case_id", "") or ""),
            depth=int(rec.get("depth", 0)),
            signal_trigger=str(rec.get("signal_trigger", "") or ""),
        )
    obs_data = rec.get("observation") or {}
    final_sum = obs_data.get("final_step_summary") or obs_data
    lat_max = float((final_sum.get("latencies_ms") or {}).get("max", 0.0) or 0.0)
    final_obs = StepObservation(
        requests_sent=int(final_sum.get("requests_sent", 0)),
        status_counts=dict(final_sum.get("status_counts") or {}),
        latencies_ms=[lat_max] if lat_max > 0 else [],
        connection_failures=int(final_sum.get("connection_failures", 0)),
        timeouts=int(final_sum.get("timeouts", 0)),
    )
    total_obs = StepObservation(
        requests_sent=int(obs_data.get("requests_sent", 0)),
        status_counts=dict(obs_data.get("status_counts") or {}),
        connection_failures=int(obs_data.get("connection_failures", 0)),
        timeouts=int(obs_data.get("timeouts", 0)),
    )
    repro = Reproducer.from_dict(rec["reproducer"]) if rec.get("reproducer") else None
    return HypothesisResult(
        hypothesis=hyp,
        budget_used=Budget.from_dict(rec.get("budget") or {}),
        reset_duration_s=float(rec.get("reset_duration_s", 0.0)),
        total_observation=total_obs,
        final_step=final_obs,
        step_failures=list(obs_data.get("step_failures") or []),
        verdict=str(rec.get("verdict", "unclear")),
        verdict_reason=str(rec.get("verdict_reason", "")),
        breaks=rec.get("breaks"),
        tested_bounds=dict(rec.get("tested_bounds") or {}),
        confirmation_replay=None,
        reproducer_path=rec.get("reproducer_path"),
        reproducer=repro,
        duration_s=float(rec.get("duration_s", 0.0)),
        round=int(rec.get("round", 1)),
        curve=list(rec.get("curve") or []),
        untrusted_response_snippet=str(rec.get("untrusted_response_snippet", "")),
        started_at=str(rec.get("started_at", "")),
        finished_at=str(rec.get("finished_at", "")),
        observer_data=dict(rec.get("observer_data") or {}),
        case_id=str(rec.get("case_id", "")),
        confirmed_without_reset=bool(rec.get("confirmed_without_reset", False)),
    )


def _preflight_failure_hyp(rec: PreflightRecord) -> Hypothesis | None:
    """Turn a 5xx or no-reply preflight failure into a waiting idea so D16 confirms it (H4)."""
    is_5xx = rec.status_code is not None and 500 <= rec.status_code <= 599
    is_no_reply = rec.status_code is None and bool(rec.error)
    if not (is_5xx or is_no_reply):
        return None
    req = rec.request or {}
    method = str(req.get("method") or rec.endpoint.split(" ", 1)[0]).upper()
    path = str(req.get("path") or rec.endpoint.split(" ", 1)[-1])
    ep_path = rec.endpoint.split(" ", 1)[-1]
    step = Step(method=method, path=path, query=dict(req.get("query") or {}), json=req.get("json") or {})
    probe = Probe(kind="single", steps=[step])
    ep = Endpoint(method, ep_path)
    return Hypothesis(
        id=f"pf-{compute_case_id(ep, probe)[:8]}",
        source="rule",
        rule_or_pattern_id="preflight-failure",
        claim=f"Preflight {rec.endpoint} failed ({rec.status_code or rec.error})",
        endpoint=ep,
        probe=probe,
        case_id=compute_case_id(ep, probe),
        is_cheap=True,
        depth=0,
    )


class Orchestrator:
    """Runs Preflight -> Protected Cheap Sweep (D7) -> AI Plan (H7) -> Scored Loop -> Policy (D21)."""

    def __init__(
        self,
        *,
        safety: SafetyLimits = HARD_LIMITS,
        extra_signal_extractors: dict[str, ExtraSignalExtractor] | None = None,
        score_registry: ScoreRegistry | None = None,
        deepening_policy: DeepeningPolicy | None = None,
    ) -> None:
        self.safety = safety
        self.extra_signal_extractors = extra_signal_extractors
        self.score_registry = score_registry if score_registry is not None else DEFAULT_SCORE_REGISTRY
        self.deepening_policy = deepening_policy

    def run(
        self,
        *,
        schema: dict[str, Any],
        patterns: list[dict[str, Any]],
        limits_text: str,
        patterns_text: str,
        break_limits: BreakLimits,
        max_hypotheses: int,
        max_rounds: int,
        round_size: int | None,
        deadline: float,
        runner: Runner,
        ledger: Ledger,
        events: EventStream,
        ai_client: Any = None,
        store: RunStore | None = None,
        resume: bool = False,
        max_depth: int = 3,
        max_children_per_idea: int = 3,
        child_time_fraction: float = 1.0 / 3.0,
        max_ai_calls: int = 6,
        max_unclear_retries: int = 3,
        stop_event: threading.Event | None = None,
        run_budget_seconds: float | None = None,
        cheap_max_planned_requests: int = 250,
        fixture_repair_enabled: bool = True,
        fixture_repair_max_setup_steps: int = 2,
        rules_enabled: dict[str, bool] | None = None,
        rules_settings: dict[str, dict[str, Any]] | None = None,
        heavy_time_reserve_fraction: float = 0.0,
    ) -> OrchestrationResult:
        cap = max(1, int(max_hypotheses))
        rounds_cap = max(1, min(int(max_rounds), self.safety.max_rounds))
        max_depth = max(1, int(max_depth))
        max_children = max(1, int(max_children_per_idea))
        max_ai_part = max(0, int(max_ai_calls))
        part_time_budget = float(run_budget_seconds or max(1.0, deadline - time.monotonic()))
        child_time_budget_part = max(0.0, part_time_budget * float(child_time_fraction))

        active_policy = (
            self.deepening_policy
            if self.deepening_policy is not None
            else create_policy(
                "ai_decides" if ai_client is not None else "never",
                ai_client=ai_client,
                safety=self.safety,
                break_limits=break_limits,
            )
        )

        result = OrchestrationResult(max_rounds=rounds_cap)
        time_split: dict[str, float] = {
            "preflight_s": 0.0,
            "probes_s": 0.0,
            "resets_s": 0.0,
            "ai_s": 0.0,
            "child_s": 0.0,
        }
        scoring_state = ScoringState(
            slow_threshold_s=break_limits.slow_threshold_s,
            strange_slow_fraction=self.score_registry.config.strange_slow_fraction,
        )
        preflight_map: dict[tuple[str, str], PreflightRecord] = {}
        waiting: list[Hypothesis] = []
        tie_order: dict[str, int] = {}
        next_tie = 0
        children_spawned: dict[str, int] = {}
        policy_evaluated: set[str] = set()
        ai_stopped = False

        # Separate per-part counters from whole-run totals (H2)
        non_cheap_in_part = 0
        ai_calls_in_part = 0
        child_s_in_part = 0.0
        current_round = 1
        non_cheap_since_policy = 0
        review_interval = max(1, int(round_size)) if round_size and round_size > 0 else max(3, cap // max(1, rounds_cap))
        universe = extract_endpoint_universe(schema)
        t_part_start = time.monotonic()
        prior_duration = 0.0

        def _add_waiting(hyp: Hypothesis) -> None:
            nonlocal next_tie
            case_id = hyp.case_id or compute_case_id(hyp.endpoint, hyp.probe)
            if hyp.case_id != case_id:
                hyp = replace(hyp, case_id=case_id)
            waiting.append(hyp)
            tie_order[hyp.id] = next_tie
            next_tie += 1
            if store is not None:
                store.upsert_idea(hyp, status="waiting")

        def _persist_progress(stopped: str | None = None, resumable: bool | None = None) -> None:
            """Persist run-wide totals & usage immediately after every test or AI call (H2)."""
            if store is not None:
                totals = store.compute_totals_from_results(len(universe))
                result.verdict_counts = totals["verdict_counts"]
                result.endpoint_coverage = totals["endpoint_coverage"]
                result.total_requests = totals["requests_sent"]
                updates: dict[str, Any] = {
                    "requests_sent": result.total_requests,
                    "ai_calls": result.ai_calls,
                    "tokens": result.tokens,
                    "cost_usd": result.cost_usd,
                    "model": result.model,
                    "rounds_completed": max(1, current_round) if result.executed else 0,
                    "max_rounds": rounds_cap,
                    "verdict_counts": result.verdict_counts,
                    "endpoint_coverage": result.endpoint_coverage,
                    "time_split": {k: round(v, 4) for k, v in time_split.items()},
                    "duration_s": round(prior_duration + (time.monotonic() - t_part_start), 4),
                }
                if stopped is not None:
                    updates["stopped_reason"] = stopped
                if resumable is not None:
                    updates["resumable"] = bool(resumable)
                store.update_run_meta(updates)
            else:
                tested = {
                    r.hypothesis.endpoint.op_key()
                    for r in result.executed
                }
                result.endpoint_coverage = {"total": len(universe), "tested": len(tested)}

        def _stopped_now() -> bool:
            return stop_event is not None and stop_event.is_set()

        # ------------------------------------------------------------------
        # Step 1: Recover saved state (H2) & run any unfinished setup phases (C2)
        # ------------------------------------------------------------------
        phases = (
            store.get_phases()
            if store is not None
            else {"preflight_done": False, "baseline_done": False, "ai_plan_done": False}
        )

        if resume and store is not None:
            saved_meta = store.get_run_meta()
            result.model = saved_meta.get("model")
            result.tokens = dict(saved_meta.get("tokens") or result.tokens)
            result.cost_usd = saved_meta.get("cost_usd")
            result.ai_calls = int(saved_meta.get("ai_calls", 0))
            prior_duration = float(saved_meta.get("duration_s", 0.0))
            saved_split = saved_meta.get("time_split") or {}
            for k in time_split:
                time_split[k] = float(saved_split.get(k, 0.0))

            for pf_row in store.get_preflight_results():
                rec = PreflightRecord(
                    endpoint=pf_row["endpoint"],
                    status_code=pf_row["status_code"],
                    ok=pf_row["ok"],
                    latency_ms=pf_row["latency_ms"],
                    request=pf_row["request"],
                    response_snippet=pf_row["response_snippet"],
                    saved_vars=pf_row["saved_vars"],
                    error=pf_row["error"],
                )
                parts = rec.endpoint.split(" ", 1)
                if len(parts) == 2:
                    preflight_map[(parts[0].upper(), parts[1])] = rec
            scoring_state.preflight = preflight_map

            ideas_by_id: dict[str, dict[str, Any]] = {}
            requeued_unclear_ids: set[str] = set()
            for idea_row in store.get_ideas():
                ideas_by_id[idea_row["id"]] = idea_row
                st = idea_row["status"]
                if st in {"waiting", "running", "suspected"}:
                    hyp = Hypothesis.from_dict(idea_row["hypothesis"])
                    waiting.append(hyp)
                    tie_order[hyp.id] = next_tie
                    next_tie += 1
                    if st != "waiting":
                        store.update_idea_status(hyp.id, "waiting", reason="resumed")
                elif st == "unclear" and max_unclear_retries > 0:
                    # M4: retry unclear ideas on --resume only while attempts < max_unclear_retries
                    prior_attempts = store.next_attempt_num(idea_row["case_id"]) - 1
                    if prior_attempts < max_unclear_retries:
                        hyp = Hypothesis.from_dict(idea_row["hypothesis"])
                        waiting.append(hyp)
                        tie_order[hyp.id] = next_tie
                        next_tie += 1
                        requeued_unclear_ids.add(hyp.id)
                        store.update_idea_status(
                            hyp.id,
                            "waiting",
                            reason=f"resumed unclear retry ({prior_attempts}/{max_unclear_retries})",
                        )
                if idea_row["parent_id"]:
                    children_spawned[idea_row["parent_id"]] = (
                        children_spawned.get(idea_row["parent_id"], 0) + 1
                    )

            # H2: rebuild executed & scoring_state from all prior saved results (excluding re-queued unclear)
            for res_rec in store.get_results():
                rid = str(res_rec["id"])
                if rid in requeued_unclear_ids:
                    continue
                idea_row = ideas_by_id.get(rid)
                rebuilt = _reconstruct_result(res_rec, idea_row["hypothesis"] if idea_row else None)
                result.executed.append(rebuilt)
                scoring_state.record_result(rebuilt)

            for pd_row in store.get_policy_decisions():
                policy_evaluated.add(pd_row["parent_id"])

            totals = store.compute_totals_from_results(len(universe))
            result.verdict_counts = totals["verdict_counts"]
            result.endpoint_coverage = totals["endpoint_coverage"]
            result.total_requests = totals["requests_sent"]
            events.emit(
                "resume_loaded",
                message=(
                    f"Resumed run: {len(waiting)} pending, {len(result.executed)} prior results, "
                    f"phases={phases}"
                ),
                pending_count=len(waiting),
                prior_results=len(result.executed),
                phases=phases,
            )

        # C2: run preflight if not completed yet
        if not phases["preflight_done"] and time.monotonic() < deadline and not _stopped_now():
            pf_t0 = time.monotonic()
            pf_records = runner.run_preflight(schema)
            time_split["preflight_s"] += time.monotonic() - pf_t0
            for rec in pf_records:
                parts = rec.endpoint.split(" ", 1)
                if len(parts) == 2 and parts[0].upper() + " " + parts[1] not in {
                    f"{k[0]} {k[1]}" for k in preflight_map
                }:
                    preflight_map[(parts[0].upper(), parts[1])] = rec
                    if store is not None:
                        store.record_preflight(rec)
                pf_hyp = _preflight_failure_hyp(rec)
                if pf_hyp is not None and pf_hyp.id not in {h.id for h in waiting}:
                    _add_waiting(pf_hyp)
            scoring_state.preflight = preflight_map
            # D6 / ADR 0008: one batch AI fixture repair call for 4xx-failed preflights
            failed_pf = select_repairable_preflights(preflight_map)
            if (
                fixture_repair_enabled
                and failed_pf
                and ai_client is not None
                and ai_calls_in_part < max_ai_part
                and time.monotonic() < deadline
                and not _stopped_now()
            ):
                repair_prompt = build_fixture_repair_prompt(
                    failed_pf,
                    schema,
                    preflight_map,
                    max_setup_steps=fixture_repair_max_setup_steps,
                )
                rep_t0 = time.monotonic()
                attempted_repairs = 0
                succeeded_repairs = 0
                still_blocked_repairs = 0
                drop_reasons: list[str] = []
                try:
                    remaining_rep = max(0.1, deadline - time.monotonic())
                    raw_rep = ai_client.propose(
                        AIPlanContext(
                            prompt=repair_prompt,
                            schema=schema,
                            limits_text=limits_text,
                            patterns_text=patterns_text,
                            existing_hypotheses=[],
                            max_hypotheses=0,
                            phase="fixture_repair",
                            timeout_s=remaining_rep,
                        )
                    )
                    rep_dur = time.monotonic() - rep_t0
                    time_split["ai_s"] += rep_dur
                    result.ai_calls += 1
                    ai_calls_in_part += 1
                    rep_tokens = dict(raw_rep.tokens)
                    _merge_tokens(result.tokens, rep_tokens)
                    result.cost_usd = _merge_cost(result.cost_usd, raw_rep.cost_usd)
                    result.model = raw_rep.model

                    proposals, drop_reasons = validate_fixture_repairs(
                        raw_rep.content,
                        failed_records=failed_pf,
                        schema=schema,
                        safety=self.safety,
                        max_setup_steps=fixture_repair_max_setup_steps,
                    )
                    for proposal in proposals:
                        if time.monotonic() >= deadline or _stopped_now():
                            break
                        attempted_repairs += 1
                        pf_rep_t0 = time.monotonic()
                        repaired_rec = runner.run_preflight_repair(proposal)
                        time_split["preflight_s"] += time.monotonic() - pf_rep_t0
                        if store is not None:
                            store.record_preflight(repaired_rec)
                        if repaired_rec.ok:
                            succeeded_repairs += 1
                            preflight_map[(proposal.method, proposal.template)] = repaired_rec
                        else:
                            still_blocked_repairs += 1
                            pf_hyp = _preflight_failure_hyp(repaired_rec)
                            if pf_hyp is not None and pf_hyp.id not in {h.id for h in waiting}:
                                preflight_map[(proposal.method, proposal.template)] = repaired_rec
                                _add_waiting(pf_hyp)
                    if store is not None:
                        store.record_ai_trace(
                            AITraceRecord(
                                round=0,
                                phase="fixture_repair",
                                model=raw_rep.model,
                                prompt=repair_prompt,
                                raw_response=raw_rep.content,
                                finish_reason=getattr(raw_rep, "finish_reason", "") or "stop",
                                duration_s=rep_dur,
                                tokens=rep_tokens,
                                cost_usd=raw_rep.cost_usd,
                                parsed_decision={
                                    "proposed": [p.endpoint for p in proposals],
                                    "repaired": succeeded_repairs,
                                    "still_blocked": still_blocked_repairs,
                                },
                                rejected_items=[
                                    {"index": i, "reason": r} for i, r in enumerate(drop_reasons)
                                ],
                                queue_before=[h.id for h in waiting],
                                queue_after=[h.id for h in waiting],
                                created_at=utc_now_iso(),
                            )
                        )
                except Exception as exc:  # noqa: BLE001
                    rep_dur = time.monotonic() - rep_t0
                    time_split["ai_s"] += rep_dur
                    drop_reasons.append(f"fixture repair AI error: {exc}")
                scoring_state.preflight = preflight_map
                events.emit(
                    "ai_fixture_repair",
                    message=(
                        f"AI fixture repair: attempted={attempted_repairs} "
                        f"repaired={succeeded_repairs} still_blocked={still_blocked_repairs} "
                        f"dropped={len(drop_reasons)}"
                    ),
                    attempted=attempted_repairs,
                    repaired=succeeded_repairs,
                    still_blocked=still_blocked_repairs,
                    dropped=len(drop_reasons),
                    drop_reasons=drop_reasons,
                )
            if store is not None:
                store.mark_phase("preflight_done", True)
            phases["preflight_done"] = True
            _persist_progress()

        # C2: generate & atomically persist baseline ideas if not completed yet
        tagged_baseline: list[Hypothesis] = []
        if not phases["baseline_done"]:
            rule_hyps = generate_rule_hypotheses(
                schema,
                enabled=rules_enabled,
                rule_settings=rules_settings,
            )
            pattern_hyps = generate_pattern_hypotheses(schema, patterns)
            baseline = deduplicate_and_order_baseline(rule_hyps, pattern_hyps)
            baseline = apply_repaired_fixtures(baseline, preflight_map)
            tagged_baseline = [
                replace(
                    h,
                    case_id=compute_case_id(h.endpoint, h.probe),
                    is_cheap=_is_cheap_baseline(h, max_planned_requests=cheap_max_planned_requests),
                    depth=0,
                )
                for h in baseline
            ]
            if store is not None:
                store.save_baseline_ideas_atomic(tagged_baseline)
            for h in tagged_baseline:
                if h.id not in tie_order:
                    waiting.append(h)
                    tie_order[h.id] = next_tie
                    next_tie += 1
            phases["baseline_done"] = True
            _persist_progress()
        elif store is not None:
            tagged_baseline = [
                Hypothesis.from_dict(r["hypothesis"])
                for r in store.get_ideas()
                if r["source"] in {"rule", "pattern"}
            ]

        by_source: dict[str, int] = {}
        for h in waiting:
            by_source[h.source] = by_source.get(h.source, 0) + 1
        events.emit(
            "plan_ready",
            message=(
                f"Plan ready: {len(waiting)} queued (non_cheap_cap={cap}, "
                f"by_source={by_source}, phases={phases})"
            ),
            total=len(waiting),
            cap=cap,
            max_rounds=rounds_cap,
            by_source=by_source,
            dropped_ai_count=len(result.dropped_ai_items),
        )

        # ------------------------------------------------------------------
        # Helpers: deferred Round 1 AI Plan (H7) & Policy Checkpoint (C3/D21)
        # ------------------------------------------------------------------
        def _maybe_run_ai_plan() -> None:
            nonlocal ai_calls_in_part
            if phases["ai_plan_done"] or ai_client is None:
                return
            if ai_calls_in_part >= max_ai_part:
                return
            remaining = deadline - time.monotonic()
            if remaining <= 0 or _stopped_now():
                return
            plan_prompt = build_planner_prompt(
                schema=schema,
                limits_text=limits_text,
                patterns_text=patterns_text,
                existing_hypotheses=tagged_baseline,
                max_hypotheses=cap,
                preflight_map=preflight_map,
            )
            result.prompt = plan_prompt
            queue_before = [h.id for h in waiting]
            ai_t0 = time.monotonic()
            raw_content = ""
            raw_model: str | None = getattr(ai_client, "model", None)
            raw_tokens: dict[str, int] = {"input": 0, "output": 0, "total": 0}
            raw_cost: float | None = None
            raw_finish = ""
            try:
                raw_plan = ai_client.propose(
                    AIPlanContext(
                        prompt=plan_prompt,
                        schema=schema,
                        limits_text=limits_text,
                        patterns_text=patterns_text,
                        existing_hypotheses=tagged_baseline,
                        max_hypotheses=cap,
                        phase="plan",
                        timeout_s=max(0.1, remaining),
                    )
                )
                raw_content = raw_plan.content
                raw_model = raw_plan.model
                raw_tokens = dict(raw_plan.tokens)
                raw_cost = raw_plan.cost_usd
                raw_finish = getattr(raw_plan, "finish_reason", "") or "stop"
                ai_dur = time.monotonic() - ai_t0
                time_split["ai_s"] += ai_dur
                result.ai_calls += 1
                ai_calls_in_part += 1
                result.model = raw_model
                _merge_tokens(result.tokens, raw_tokens)
                result.cost_usd = _merge_cost(result.cost_usd, raw_cost)

                merged, dropped = validate_and_merge_ai_plan(
                    raw_content,
                    tagged_baseline,
                    safety=self.safety,
                    break_limits=break_limits,
                )
                result.dropped_ai_items.extend(dropped)
                base_ids = {h.id for h in tagged_baseline}
                new_ai_hyps = [h for h in merged if h.id not in base_ids]
                for h in new_ai_hyps:
                    _add_waiting(replace(h, is_cheap=False, depth=0))

                result.ai_rounds.append(
                    AIRoundRecord(
                        round=1,
                        phase="plan",
                        model=raw_model,
                        tokens=raw_tokens,
                        cost_usd=raw_cost,
                    )
                )
                if store is not None:
                    for d_item in dropped:
                        store.record_dropped_ai_item(1, d_item)
                        store.record_rejected_idea(
                            idea_id=f"invalid-r1-{d_item.index}",
                            source="ai",
                            status="invalid",
                            reason=d_item.reason,
                            round_num=1,
                        )
                    store.record_ai_trace(
                        AITraceRecord(
                            round=1,
                            phase="plan",
                            model=raw_model,
                            prompt=plan_prompt,
                            raw_response=raw_content,
                            finish_reason=raw_finish,
                            duration_s=ai_dur,
                            tokens=raw_tokens,
                            cost_usd=raw_cost,
                            parsed_decision={"added_ids": [h.id for h in new_ai_hyps]},
                            rejected_items=[d.to_dict() for d in dropped],
                            queue_before=queue_before,
                            queue_after=[h.id for h in waiting],
                            created_at=utc_now_iso(),
                        )
                    )
                    store.mark_phase("ai_plan_done", True)
                phases["ai_plan_done"] = True
                _persist_progress()
            except (httpx.HTTPError, ValueError) as exc:
                ai_dur = time.monotonic() - ai_t0
                time_split["ai_s"] += ai_dur
                result.ai_calls += 1
                ai_calls_in_part += 1
                err_item = DroppedAIItem(index=-1, reason=f"round 1 AI plan failed: {exc}")
                result.dropped_ai_items.append(err_item)
                if store is not None:
                    store.record_dropped_ai_item(1, err_item)
                    store.record_ai_trace(
                        AITraceRecord(
                            round=1,
                            phase="plan",
                            model=raw_model,
                            prompt=plan_prompt,
                            raw_response=raw_content,
                            finish_reason=raw_finish or "error",
                            duration_s=ai_dur,
                            tokens=raw_tokens,
                            cost_usd=raw_cost,
                            parsed_decision={"error": str(exc)},
                            rejected_items=[err_item.to_dict()],
                            queue_before=queue_before,
                            queue_after=[h.id for h in waiting],
                            created_at=utc_now_iso(),
                        )
                    )
                    store.mark_phase("ai_plan_done", True)
                phases["ai_plan_done"] = True
                _persist_progress()

        def _run_policy_checkpoint() -> None:
            nonlocal current_round, non_cheap_since_policy, ai_calls_in_part
            if ai_stopped:
                return
            if child_time_budget_part > 0 and child_s_in_part >= child_time_budget_part:
                return
            candidates = [
                r
                for r in result.executed
                if r.hypothesis.id not in policy_evaluated
                and _is_policy_candidate(r, break_limits.slow_threshold_s)
            ]
            if not candidates:
                return
            if active_policy.name == "ai_decides" and ai_calls_in_part >= max_ai_part:
                return
            if active_policy.name == "never":
                for c in candidates:
                    policy_evaluated.add(c.hypothesis.id)
                return

            # C3: decoupled from max_rounds - increment round counter purely for trace readability
            next_round = current_round + 1
            queue_before = [h.id for h in waiting]
            ctx = DeepenContext(
                round_num=next_round,
                max_depth=max_depth,
                max_children_per_idea=max_children,
                remaining_child_time_s=max(0.0, child_time_budget_part - child_s_in_part),
                remaining_hypotheses=max(0, cap - non_cheap_in_part),
                remaining_seconds=max(0.0, deadline - time.monotonic()),
                candidates=candidates,
                executed=list(result.executed),
                preflight=preflight_map,
                schema=schema,
                limits_text=limits_text,
                protocol="http",
                branch_history=[
                    {
                        "id": r.hypothesis.id,
                        "parent_id": r.hypothesis.parent_id,
                        "verdict": r.verdict,
                        "breaks": r.breaks,
                    }
                    for r in result.executed
                ],
            )
            p_t0 = time.monotonic()
            decisions, trace, dropped = active_policy.decide(ctx)
            p_dur = time.monotonic() - p_t0
            if trace is not None:
                time_split["ai_s"] += p_dur
                result.ai_calls += 1
                ai_calls_in_part += 1
                _merge_tokens(result.tokens, trace.tokens)
                result.cost_usd = _merge_cost(result.cost_usd, trace.cost_usd)
                if trace.model and result.model is None:
                    result.model = trace.model
                result.ai_rounds.append(
                    AIRoundRecord(
                        round=next_round,
                        phase="policy",
                        model=trace.model,
                        tokens=dict(trace.tokens),
                        cost_usd=trace.cost_usd,
                    )
                )
            result.dropped_ai_items.extend(dropped)

            decided_parent_ids = {d.parent_id for d in decisions}
            for c in candidates:
                if c.hypothesis.id in decided_parent_ids:
                    policy_evaluated.add(c.hypothesis.id)

            added_count = 0
            for dec in decisions:
                if store is not None:
                    store.record_policy_decision(
                        PolicyDecisionRecord(
                            round=next_round,
                            parent_id=dec.parent_id,
                            action=dec.action,
                            policy_name=dec.policy_name,
                            reason=dec.reason,
                            children_proposed=len(dec.children),
                            created_at=utc_now_iso(),
                        )
                    )
                if dec.action == "stop":
                    continue
                for child in dec.children:
                    already_spawned = children_spawned.get(dec.parent_id, 0)
                    if child.depth >= max_depth:
                        if store is not None:
                            store.record_rejected_idea(
                                idea_id=child.id,
                                source=child.source,
                                status="not_run",
                                reason=f"max_depth ({max_depth}) reached",
                                parent_id=dec.parent_id,
                                depth=child.depth,
                                round_num=next_round,
                                endpoint_method=child.endpoint.method,
                                endpoint_path=child.endpoint.path,
                                family=child.rule_or_pattern_id,
                                case_id=compute_case_id(child.endpoint, child.probe),
                            )
                        continue
                    if already_spawned >= max_children:
                        if store is not None:
                            store.record_rejected_idea(
                                idea_id=child.id,
                                source=child.source,
                                status="not_run",
                                reason=f"max_children_per_idea ({max_children}) reached",
                                parent_id=dec.parent_id,
                                depth=child.depth,
                                round_num=next_round,
                                endpoint_method=child.endpoint.method,
                                endpoint_path=child.endpoint.path,
                                family=child.rule_or_pattern_id,
                                case_id=compute_case_id(child.endpoint, child.probe),
                            )
                        continue
                    children_spawned[dec.parent_id] = already_spawned + 1
                    _add_waiting(child)
                    added_count += 1

            if trace is not None and store is not None:
                store.record_ai_trace(
                    replace(
                        trace,
                        queue_before=queue_before,
                        queue_after=[h.id for h in waiting],
                    )
                )
            for d_item in dropped:
                if store is not None:
                    store.record_dropped_ai_item(next_round, d_item)

            current_round = next_round
            non_cheap_since_policy = 0
            _persist_progress()
            events.emit(
                "policy_done",
                message=f"Policy checkpoint (round {next_round}): added={added_count} decisions={len(decisions)}",
                round=next_round,
                added_count=added_count,
                decisions_count=len(decisions),
            )

        # ------------------------------------------------------------------
        # Step 2: Single-pick loop (Phase A cheap -> AI plan -> Phase B scored)
        # ------------------------------------------------------------------
        stopped_reason = "queue_empty"
        resumable = False
        ran_post_sweep_checkpoints = False

        while True:
            if _stopped_now():
                stopped_reason = "user_interrupt"
                resumable = bool(waiting)
                break
            if time.monotonic() >= deadline:
                stopped_reason = "time_limit"
                resumable = bool(waiting)
                break

            cheap_waiting = [h for h in waiting if h.is_cheap]
            if cheap_waiting:
                # D7 / D14 / H7: cheap checks run FIRST and do NOT count toward max_hypotheses!
                chosen = cheap_waiting[0]
                chosen_breakdown: ScoreBreakdown | None = None
            else:
                # H7: run Round 1 AI plan + batched policy checkpoint once cheap sweep completes
                if not ran_post_sweep_checkpoints:
                    ran_post_sweep_checkpoints = True
                    _maybe_run_ai_plan()
                    if _stopped_now():
                        stopped_reason = "user_interrupt"
                        resumable = bool(waiting)
                        break
                    if time.monotonic() >= deadline:
                        stopped_reason = "time_limit"
                        resumable = bool(waiting)
                        break
                    _run_policy_checkpoint()

                if non_cheap_in_part >= cap:
                    stopped_reason = "test_budget"
                    resumable = bool(waiting)
                    break

                if not waiting or non_cheap_since_policy >= review_interval:
                    _run_policy_checkpoint()
                if not waiting:
                    stopped_reason = "queue_empty"
                    resumable = False
                    break

                if self.extra_signal_extractors and result.executed:
                    scoring_state.extra_signals = {
                        name: ext(result.executed)
                        for name, ext in self.extra_signal_extractors.items()
                    }
                # M8: enforce child_time_budget right before running a picked child (keep remainder waiting)
                pick_pool = waiting
                if child_time_budget_part > 0 and child_s_in_part >= child_time_budget_part:
                    non_children = [h for h in pick_pool if h.depth == 0]
                    if not non_children:
                        stopped_reason = "child_time_budget"
                        resumable = True
                        break
                    pick_pool = non_children
                # BL-13: when remaining time enters the configured heavy reserve, prioritize soak probes
                heavy_waiting = [h for h in pick_pool if h.probe.kind == "soak"]
                reserve_s = part_time_budget * max(0.0, float(heavy_time_reserve_fraction))
                if reserve_s > 0 and heavy_waiting and (deadline - time.monotonic()) <= reserve_s:
                    pick_pool = heavy_waiting
                chosen, chosen_breakdown, _ = self.score_registry.pick_next(
                    pick_pool, scoring_state, tie_order
                )
                if store is not None:
                    store.record_score(chosen.id, chosen_breakdown)

            waiting = [h for h in waiting if h.id != chosen.id]
            case_id = chosen.case_id or compute_case_id(chosen.endpoint, chosen.probe)

            # D17: settled-case duplicate guard
            if store is not None:
                settled = store.find_settled_case(case_id)
                if settled is not None:
                    store.update_idea_status(
                        chosen.id,
                        "duplicate",
                        reason=f"same case_id as settled '{settled['id']}' ({settled['status']})",
                        duplicate_of=settled["id"],
                        score=chosen_breakdown.total if chosen_breakdown else None,
                    )
                    events.emit(
                        "idea_skipped_duplicate",
                        message=f"  skipped duplicate {chosen.id} (case_id={case_id}, settled={settled['id']})",
                        hypothesis_id=chosen.id,
                        case_id=case_id,
                        duplicate_of=settled["id"],
                    )
                    continue

            if store is not None:
                store.update_idea_status(
                    chosen.id,
                    "running",
                    score=chosen_breakdown.total if chosen_breakdown else None,
                )

            start_attempt = store.next_attempt_num(case_id) if store is not None else 1
            effective_unclear_retries = (
                max_unclear_retries
                if start_attempt <= 1
                else max(0, max_unclear_retries - start_attempt)
            )

            def _on_attempt(rec: AttemptRecord, idea_status: str, _id: str = chosen.id) -> None:
                if store is not None:
                    store.record_attempt(_id, rec)
                    if idea_status:
                        store.update_idea_status(_id, idea_status, reason=rec.reason)

            pf_key = (chosen.endpoint.method.upper(), chosen.endpoint.template or chosen.endpoint.path)
            pf_rec = preflight_map.get(pf_key)
            res = runner.run_hypothesis(
                chosen,
                index=len(result.executed) + 1,
                total=cap if not chosen.is_cheap else None,
                case_id=case_id,
                start_attempt=start_attempt,
                max_unclear_retries=effective_unclear_retries,
                attempt_callback=_on_attempt,
                baseline_ok=(pf_rec.ok if pf_rec is not None else None),
            )

            # C1 / H1: if cut off before completing, keep 'running' with NO verdict
            if res.interrupted_reason:
                if store is not None:
                    store.update_idea_status(
                        chosen.id, "running", reason=f"interrupted: {res.interrupted_reason}"
                    )
                waiting.insert(0, chosen)
                stopped_reason = res.interrupted_reason
                resumable = True
                break

            # H1: test finished cleanly -> ALWAYS save result & disposition FIRST
            if res.verdict == "confirmed" and res.reproducer is not None:
                repro_path = ledger.write_reproducer(chosen.id, res.reproducer)
                res = replace(res, reproducer_path=repro_path)
            ledger.write_hypothesis(res)

            disp_status = _verdict_to_disposition(res.verdict)
            if store is not None:
                store.record_result(res)
                store.update_idea_status(
                    chosen.id,
                    disp_status,
                    reason=res.verdict_reason,
                    score=chosen_breakdown.total if chosen_breakdown else None,
                )

            result.executed.append(res)
            time_split["resets_s"] += res.reset_duration_s
            time_split["probes_s"] += max(0.0, res.duration_s - res.reset_duration_s)
            if chosen.parent_id:
                time_split["child_s"] += res.duration_s
                child_s_in_part += res.duration_s
            scoring_state.record_result(res)

            if not chosen.is_cheap:
                non_cheap_in_part += 1
                non_cheap_since_policy += 1

            # H2: persist totals after every finished test
            _persist_progress()

            # H1: now honor any stop signal that arrived during the just-saved test
            if _stopped_now():
                stopped_reason = "user_interrupt"
                resumable = bool(waiting)
                break

        result.stopped_reason = stopped_reason
        result.resumable = resumable
        result.rounds_completed = max(1, current_round) if result.executed else 0
        result.time_split = {k: round(v, 4) for k, v in time_split.items()}
        total_ideas = len(store.get_ideas()) if store is not None else len(result.executed) + len(waiting)
        result.hypotheses_planned = total_ideas
        _persist_progress(stopped=stopped_reason, resumable=resumable)
        return result
