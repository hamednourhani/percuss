"""Built-in scoring components: chance, cost, and newness (D8, D13)."""

from __future__ import annotations

from percuss.models import Hypothesis
from percuss.scoring.base import ScoringState


class ChanceScore:
    """1..5 estimate of likelihood to uncover a bug, derived from plain-code signals."""

    name = "chance"

    def score(self, idea: Hypothesis, state: ScoringState) -> tuple[int, str]:
        ep_key = (idea.endpoint.method.upper(), idea.endpoint.path)
        if idea.is_narrowing:
            return 5, "narrowing child for a confirmed failure"

        base = 3
        reasons: list[str] = []

        if ep_key in state.strange_endpoints:
            base = 5
            reasons.append("endpoint showed strange signal")
        elif ep_key in state.preflight and not state.preflight[ep_key].ok:
            base = 2
            reasons.append("preflight baseline did not return 2xx")
        else:
            reasons.append("default prior")

        # Optional bounded AI hint (D13: only one input, clamped 1..5, never overrides narrowing)
        if idea.ai_chance_hint is not None and 1 <= int(idea.ai_chance_hint) <= 5:
            hint = int(idea.ai_chance_hint)
            base = max(1, min(5, round((base + hint) / 2)))
            reasons.append(f"ai_hint={hint}")

        return base, "; ".join(reasons)


class CostScore:
    """1..5 score from probe facts: 5 = very cheap/fast, 1 = heavy/long."""

    name = "cost"

    def score(self, idea: Hypothesis, state: ScoringState) -> tuple[int, str]:
        probe = idea.probe
        if probe.kind == "soak":
            return 1, f"soak duration={probe.duration_s:.0f}s"

        total_planned = sum(max(1, s.repeat) for s in probe.steps)
        if probe.kind == "ramp":
            sizes = max(1, len(probe.ramp_sizes))
            est = total_planned * sizes
            if est <= 20:
                return 5, f"small ramp (~{est} req)"
            return 4, f"ramp (~{est} req)"

        if probe.kind == "single" and total_planned <= 5:
            return 5, f"single probe ({total_planned} req)"

        if probe.kind in {"burst", "mixed"}:
            if total_planned <= 25:
                return 4, f"{probe.kind} ({total_planned} req)"
            if total_planned <= 100:
                return 3, f"{probe.kind} ({total_planned} req)"
            return 2, f"heavy {probe.kind} ({total_planned} req)"

        if probe.kind == "sequence":
            if total_planned <= 20:
                return 4, f"short sequence ({total_planned} req)"
            if total_planned <= 100:
                return 3, f"sequence ({total_planned} req)"
            return 2, f"heavy sequence ({total_planned} req)"

        return 3, f"{probe.kind} (~{total_planned} req)"


class NewnessScore:
    """1..5 score favoring untested endpoints/families and lowering confirmed-bug repeats (D8/D21)."""

    name = "newness"

    def score(self, idea: Hypothesis, state: ScoringState) -> tuple[int, str]:
        ep_key = (idea.endpoint.method.upper(), idea.endpoint.path)
        fam = idea.rule_or_pattern_id or idea.probe.kind
        fam_key = (ep_key[0], ep_key[1], fam)

        # D21 exception: narrowing children isolate a confirmed bug's smallest trigger
        if idea.is_narrowing:
            return 4, "narrowing child exempt from confirmed-bug penalty"

        if fam_key in state.confirmed_families:
            return 1, "confirmed bug already exists for endpoint+family"

        if ep_key not in state.tested_endpoints:
            return 5, "endpoint not yet tested"

        if fam_key not in state.tested_families:
            return 4, "new test family on tested endpoint"

        return 2, "similar endpoint+family already tested"
