"""Pure signal extractor converting executed results into a compact stage2-v1 digest."""

from __future__ import annotations

from typing import Any, Callable

from percuss.models import Hypothesis, HypothesisResult
from percuss.safety import HARD_LIMITS, sanitize_response_snippet

_HTTP_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"})
CONTRACT_VERSION = "stage2-v1"

ExtraSignalExtractor = Callable[[list[HypothesisResult]], dict[str, Any]]


def extract_endpoint_universe(schema: dict[str, Any]) -> list[str]:
    """Return sorted ``'METHOD /path'`` strings present in an OpenAPI schema."""
    endpoints: set[str] = set()
    paths = schema.get("paths") or {}
    if not isinstance(paths, dict):
        return []
    for raw_path, path_item in paths.items():
        if not isinstance(path_item, dict):
            continue
        for method_key, op in path_item.items():
            method = str(method_key).upper()
            if method in _HTTP_METHODS and isinstance(op, dict):
                endpoints.add(f"{method} {raw_path}")
    return sorted(endpoints)


def compute_curve_growth(curve: list[dict[str, Any]]) -> float | None:
    """Return ``last_median / first_median`` for curves with >= 2 positive ramp points."""
    ramp_points = [
        float(pt["median_ms"])
        for pt in curve
        if isinstance(pt, dict)
        and any(key in pt for key in ("size", "quartile", "slice"))
        and isinstance(pt.get("median_ms"), (int, float))
    ]
    if len(ramp_points) < 2 or ramp_points[0] <= 0:
        return None
    return round(ramp_points[-1] / ramp_points[0], 2)


def _format_endpoint(method: str, path: str) -> str:
    return f"{method.upper()} {path}"


def _safe_snippet(text: str, max_chars: int) -> str:
    if not text:
        return ""
    return sanitize_response_snippet(text.encode("utf-8", errors="replace"), max_chars=max_chars)


def build_review_digest(
    *,
    round_num: int,
    max_rounds: int,
    hypotheses_left: int,
    seconds_left: float,
    batch_limit: int,
    schema: dict[str, Any],
    executed: list[HypothesisResult],
    unrun_queue: list[Hypothesis],
    max_snippet_chars: int = HARD_LIMITS.max_response_snippet_chars,
    extra_extractors: dict[str, ExtraSignalExtractor] | None = None,
) -> dict[str, Any]:
    """Build the compact ``stage2-v1`` JSON digest sent to the AI reviewer."""
    universe = extract_endpoint_universe(schema)
    tested_set: set[str] = set()
    confirmed_endpoints: list[dict[str, Any]] = []
    results_summary: list[dict[str, Any]] = []

    for res in executed:
        ep_label = res.hypothesis.endpoint.op_key()
        tested_set.add(ep_label)
        if res.verdict == "confirmed":
            confirmed_endpoints.append(
                {
                    "method": res.hypothesis.endpoint.method.upper(),
                    "path": res.hypothesis.endpoint.path,
                    "breaks": res.breaks,
                    "id": res.hypothesis.id,
                }
            )
        setup_failure = res.step_failures[0] if res.step_failures else None
        entry: dict[str, Any] = {
            "id": res.hypothesis.id,
            "parent_id": res.hypothesis.parent_id,
            "round": int(res.round),
            "endpoint": res.hypothesis.endpoint.to_dict(),
            "probe_kind": res.hypothesis.probe.kind,
            "probe": res.hypothesis.probe.to_dict(),
            "tested_bounds": dict(res.tested_bounds),
            "verdict": res.verdict,
            "verdict_reason": res.verdict_reason,
            "curve": list(res.curve),
            "setup_failure": setup_failure,
            "untrusted_response_snippet": _safe_snippet(
                res.untrusted_response_snippet, max_snippet_chars
            ),
        }
        growth = compute_curve_growth(res.curve)
        if growth is not None:
            entry["curve_growth_ratio"] = growth
        if res.observer_data:
            entry["observer_data"] = dict(res.observer_data)
        results_summary.append(entry)

    tested_endpoints = sorted(tested_set)
    untested_endpoints = sorted(ep for ep in universe if ep not in tested_set)

    digest: dict[str, Any] = {
        "contract_version": CONTRACT_VERSION,
        "round": int(round_num),
        "max_rounds": int(max_rounds),
        "remaining_budget": {
            "hypotheses_left": int(max(0, hypotheses_left)),
            "seconds_left": int(max(0, seconds_left)),
            "batch_limit": int(max(0, batch_limit)),
        },
        "coverage": {
            "tested_endpoints": tested_endpoints,
            "untested_endpoints": untested_endpoints,
            "confirmed_endpoints": confirmed_endpoints,
        },
        "results": results_summary,
        "unrun_queue": [
            {
                "id": h.id,
                "source": h.source,
                "endpoint": h.endpoint.to_dict(),
                "probe_kind": h.probe.kind,
                "claim": h.claim,
            }
            for h in unrun_queue
        ],
    }

    if extra_extractors:
        digest["extra_signals"] = {
            name: extractor(executed) for name, extractor in extra_extractors.items()
        }

    return digest
