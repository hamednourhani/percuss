"""Conservative exact-match grouping for confirmed findings in report.md (ADR 0010 / D9).

Pure module (no disk or network I/O). Groups confirmed results strictly for
presentation without deleting raw records from run.sqlite, ledger.jsonl, or details.md.
No subset merging is performed, and ambiguous probes fall back to ``case:<id>``
so distinct problems are never hidden.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class FindingKey:
    operation_template: str
    failure_family: str
    stress_axes: tuple[str, ...]

    def format(self) -> str:
        axes = ", ".join(self.stress_axes)
        return f"{self.operation_template} | {self.failure_family} | {axes}"


@dataclass(frozen=True)
class FindingGroup:
    index: int
    key: FindingKey
    primary: dict[str, Any]
    members: list[dict[str, Any]]

    @property
    def label(self) -> str:
        return f"F{self.index}"


def failure_family_for(breaks: str | None) -> str:
    """Map concrete break kinds to failure families."""
    val = str(breaks or "").strip().lower()
    if val == "crash":
        return "crash"
    if val == "error":
        return "error"
    if val in {"slow", "hang"}:
        return "latency"
    return val or "unknown"


def _walk_macro_sizes(value: Any, axes: set[str], counts: list[int]) -> None:
    if isinstance(value, dict):
        for k, v in value.items():
            if isinstance(v, dict):
                if "$list" in v and isinstance(v["$list"], dict):
                    axes.add(f"size:{k}")
                    cnt = v["$list"].get("count")
                    if isinstance(cnt, int) and not isinstance(cnt, bool):
                        counts.append(cnt)
                    _walk_macro_sizes(v["$list"].get("of"), axes, counts)
                    continue
                if "$text" in v and isinstance(v["$text"], dict):
                    axes.add(f"size:{k}")
                    cnt = v["$text"].get("count")
                    if isinstance(cnt, int) and not isinstance(cnt, bool):
                        counts.append(cnt)
                    continue
                _walk_macro_sizes(v, axes, counts)
            elif isinstance(v, list):
                for item in v:
                    _walk_macro_sizes(item, axes, counts)
    elif isinstance(value, list):
        for item in value:
            _walk_macro_sizes(item, axes, counts)


_READ_METHODS = frozenset({"GET", "HEAD"})
_WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _effective_failing_probe(
    record: dict[str, Any],
) -> tuple[str | None, str, list[dict[str, Any]], list[dict[str, Any]], str, list[str]]:
    """Detect setup-step breaks via truncated ``reproducer.steps`` (ADR 0017).

    Returns ``(override_op_template, kind, steps, setup_steps, rule_id, fields)``.
    """
    probe = record.get("probe") or {}
    kind = str(probe.get("kind") or "").strip().lower()
    steps = [s for s in (probe.get("steps") or []) if isinstance(s, dict)]
    setup_steps = [s for s in (probe.get("setup") or []) if isinstance(s, dict)]
    rule_id = str(record.get("rule_or_pattern_id") or "").strip().lower()
    field_raw = str(record.get("field_or_param") or "").strip()
    fields = [f.strip() for f in field_raw.split(",") if f.strip()]

    reproducer = record.get("reproducer")
    if isinstance(reproducer, dict):
        rep_steps = [s for s in (reproducer.get("steps") or []) if isinstance(s, dict)]
        rep_setup = [s for s in (reproducer.get("setup") or []) if isinstance(s, dict)]
        setup_step_break = False
        if kind == "sequence" and rep_steps and len(rep_steps) < len(steps):
            setup_step_break = True
        elif (
            setup_steps
            and not rep_setup
            and rep_steps
            and len(rep_steps) <= len(setup_steps)
        ):
            src_step = setup_steps[len(rep_steps) - 1]
            rep_last = rep_steps[-1]
            if (
                str(rep_last.get("method") or "").upper() == str(src_step.get("method") or "").upper()
                and str(rep_last.get("path") or "") == str(src_step.get("path") or "")
            ):
                setup_step_break = True

        if setup_step_break:
            last = rep_steps[-1]
            par = max(int(s.get("parallel") or 1) for s in rep_steps)
            eff_kind = (
                "burst"
                if len(rep_steps) == 1 and par > 1
                else ("single" if len(rep_steps) == 1 else "sequence")
            )
            op_tpl = f"{str(last.get('method') or '?').upper()} {str(last.get('path') or '?')}"
            return op_tpl, eff_kind, rep_steps, [], "", []

    return None, kind, steps, setup_steps, rule_id, fields


def _extract_axes_and_counts(record: dict[str, Any]) -> tuple[tuple[str, ...], list[int]]:
    _, kind, steps, setup_steps, rule_id, fields = _effective_failing_probe(record)

    axes: set[str] = set()
    counts: list[int] = []

    if steps:
        max_parallel = max(int(s.get("parallel") or 1) for s in steps)
        total_parallel = sum(int(s.get("parallel") or 1) for s in steps)
        max_repeat = max(int(s.get("repeat") or 1) for s in steps)
        if (kind == "burst" and max_parallel > 1) or (
            kind in {"mixed", "workload"} and total_parallel > 1
        ):
            axes.add("concurrency")
        if kind in {"mixed", "workload"}:
            step_methods = {str(s.get("method") or "").upper() for s in steps}
            if (step_methods & _READ_METHODS) and (step_methods & _WRITE_METHODS):
                axes.add("mixed-rw")
        if kind == "soak":
            axes.add("soak")
        if kind == "burst" and max_parallel <= 1 and max_repeat > 1:
            axes.add("repeated")
        if not (rule_id == "wildcard-search" and fields):
            if any(int(s.get("repeat") or 1) > 1 for s in setup_steps):
                axes.add("stored-volume")
            if kind == "sequence" and len(steps) > 1:
                inline_setup = steps[:-1]
                if any(int(s.get("repeat") or 1) > 1 for s in inline_setup):
                    axes.add("stored-volume")
                elif "lifecycle" in rule_id or any(
                    str(s.get("method") or "").upper() in {"DELETE", "PATCH", "PUT"}
                    for s in inline_setup
                ):
                    axes.add("workflow")

        last_step = steps[-1]
        _walk_macro_sizes(last_step.get("json"), axes, counts)
        query = last_step.get("query") or {}
        if isinstance(query, dict):
            for qk, qv in query.items():
                if isinstance(qv, str) and "{n}" in qv:
                    axes.add(f"size:{qk}")

    if kind == "ramp" and fields and not any(a.startswith("size:") for a in axes):
        for f in fields:
            axes.add(f"size:{f}")

    if rule_id in {"boundary-values", "date-range-cross-field"} and fields:
        for f in fields:
            axes.add(f"value:{f}")
    if rule_id == "wildcard-search" and fields:
        for f in fields:
            axes.add(f"pattern:{f}")

    if not axes:
        fallback_id = str(record.get("case_id") or record.get("id") or "unknown")
        axes.add(f"case:{fallback_id}")

    return tuple(sorted(axes)), counts


def extract_stress_axes(record: dict[str, Any]) -> tuple[str, ...]:
    """Extract sorted exact stress axes; fall back to ``case:<id>`` if ambiguous."""
    axes, _ = _extract_axes_and_counts(record)
    return axes


def compute_finding_key(record: dict[str, Any]) -> FindingKey:
    """Compute the strict exact-match grouping key for one confirmed record."""
    override_op, _, _, _, _, _ = _effective_failing_probe(record)
    if override_op is not None:
        return FindingKey(
            operation_template=override_op,
            failure_family=failure_family_for(record.get("breaks")),
            stress_axes=extract_stress_axes(record),
        )
    ep = record.get("endpoint") or {}
    method = str(ep.get("method") or "?").upper()
    path = str(ep.get("template") or ep.get("path") or "?")
    return FindingKey(
        operation_template=f"{method} {path}",
        failure_family=failure_family_for(record.get("breaks")),
        stress_axes=extract_stress_axes(record),
    )


def _primary_sort_key(record: dict[str, Any]) -> tuple[int, int, str]:
    bounds = record.get("tested_bounds") or {}
    ramp_sizes = bounds.get("ramp_sizes_tested")
    if isinstance(ramp_sizes, list) and ramp_sizes:
        numeric_sizes = [int(x) for x in ramp_sizes if isinstance(x, (int, float)) and not isinstance(x, bool)]
        if numeric_sizes:
            size_rank = numeric_sizes[-1]
        else:
            size_rank = 999_999_999
    else:
        _, macro_counts = _extract_axes_and_counts(record)
        size_rank = min(macro_counts) if macro_counts else 999_999_999

    obs = record.get("observation") or {}
    reqs = int(bounds.get("requests_sent") or obs.get("requests_sent") or 999_999_999)
    return (size_rank, reqs, str(record.get("id") or ""))


def _single_probe_param_keys(record: dict[str, Any]) -> tuple[frozenset[str], frozenset[str]]:
    """Return ``(query_keys, body_keys)`` for a ``single`` probe's final step."""
    probe = record.get("probe") or {}
    if str(probe.get("kind") or "").strip().lower() != "single":
        return frozenset(), frozenset()
    steps = [s for s in (probe.get("steps") or []) if isinstance(s, dict)]
    if not steps:
        return frozenset(), frozenset()
    last = steps[-1]
    query = last.get("query")
    q_keys = frozenset(str(k) for k in query) if isinstance(query, dict) else frozenset()
    body = last.get("json")
    b_keys = frozenset(str(k) for k in body) if isinstance(body, dict) else frozenset()
    return q_keys, b_keys


def _params_match(child: dict[str, Any], ancestor: dict[str, Any]) -> bool:
    """True when both ``single`` probes stress the exact same query (or body) key set."""
    cq, cb = _single_probe_param_keys(child)
    aq, ab = _single_probe_param_keys(ancestor)
    if cq or aq:
        return cq == aq
    if cb or ab:
        return cb == ab
    return False


def group_confirmed_findings(confirmed: list[dict[str, Any]]) -> list[FindingGroup]:
    """Group confirmed records strictly by exact ``FindingKey`` (no subset merging).

    When a confirmed child fell back to ``case:*`` (for example an AI-narrowed
    ``single`` probe without ``field_or_param``), walk its ``parent_id`` lineage
    within ``confirmed`` and inherit an ancestor's exact ``value:*`` key only when
    ``operation_template``, ``failure_family``, and the ``single`` probe's query/body
    parameter key sets match identically (BL-31 / ADR 0015).
    """
    by_id: dict[str, dict[str, Any]] = {}
    keys_by_idx: list[FindingKey] = []
    for rec in confirmed:
        rid = str(rec.get("id") or "")
        if rid:
            by_id[rid] = rec
        keys_by_idx.append(compute_finding_key(rec))

    key_by_id: dict[str, FindingKey] = {
        str(rec.get("id") or ""): key
        for rec, key in zip(confirmed, keys_by_idx)
        if str(rec.get("id") or "")
    }

    # Pass 1 (ADR 0017 / ADR 0020): match standalone single case:* probes to confirmed value:* peers
    # before propagating ancestor lineage so children of matched peers inherit the resolved key too.
    for idx, (rec, key) in enumerate(zip(confirmed, keys_by_idx)):
        is_fallback = len(key.stress_axes) == 1 and key.stress_axes[0].startswith("case:")
        cq, _ = _single_probe_param_keys(rec)
        if not str(rec.get("parent_id") or "") and is_fallback and cq:
            for peer_rec, peer_key in zip(confirmed, keys_by_idx):
                if (
                    peer_key.operation_template == key.operation_template
                    and peer_key.failure_family == key.failure_family
                    and peer_key.stress_axes
                    and all(a.startswith("value:") for a in peer_key.stress_axes)
                ):
                    aq, _ = _single_probe_param_keys(peer_rec)
                    if aq and (aq == cq or aq.issubset(cq)):
                        keys_by_idx[idx] = peer_key
                        rid = str(rec.get("id") or "")
                        if rid:
                            key_by_id[rid] = peer_key
                        break

    buckets: dict[FindingKey, list[dict[str, Any]]] = {}
    for rec, key in zip(confirmed, keys_by_idx):
        resolved_key = key
        parent_id = str(rec.get("parent_id") or "")
        if parent_id:
            visited: set[str] = {str(rec.get("id") or "")}
            cur_parent = parent_id
            outermost_key: FindingKey | None = None
            while cur_parent and cur_parent not in visited:
                visited.add(cur_parent)
                anc = by_id.get(cur_parent)
                if anc is None:
                    break
                anc_key = key_by_id.get(cur_parent)
                if anc_key is not None and anc_key.operation_template == key.operation_template:
                    families_compatible = (
                        anc_key.failure_family == key.failure_family
                        or {anc_key.failure_family, key.failure_family} <= {"error", "latency"}
                    )
                    anc_is_value = bool(anc_key.stress_axes) and all(
                        a.startswith("value:") for a in anc_key.stress_axes
                    )
                    both_single = (
                        str((rec.get("probe") or {}).get("kind") or "").lower() == "single"
                        and str((anc.get("probe") or {}).get("kind") or "").lower() == "single"
                    )
                    params_ok = True
                    if anc_is_value and both_single:
                        cq, cb = _single_probe_param_keys(rec)
                        aq, ab = _single_probe_param_keys(anc)
                        if aq:
                            params_ok = bool(cq) and (aq == cq or aq.issubset(cq))
                        elif ab:
                            params_ok = bool(cb) and (ab == cb or ab.issubset(cb))
                    if families_compatible and params_ok:
                        outermost_key = anc_key
                cur_parent = str(anc.get("parent_id") or "")
            if outermost_key is not None:
                resolved_key = outermost_key
        resolved_is_fallback = (
            len(resolved_key.stress_axes) == 1
            and resolved_key.stress_axes[0].startswith("case:")
        )
        cq, _ = _single_probe_param_keys(rec)
        if resolved_is_fallback and cq:
            for peer_rec, peer_key in zip(confirmed, keys_by_idx):
                if (
                    peer_key.operation_template == key.operation_template
                    and peer_key.failure_family == key.failure_family
                    and peer_key.stress_axes
                    and all(a.startswith("value:") for a in peer_key.stress_axes)
                ):
                    aq, _ = _single_probe_param_keys(peer_rec)
                    if aq and (aq == cq or aq.issubset(cq)):
                        resolved_key = peer_key
                        break
        buckets.setdefault(resolved_key, []).append(rec)

    groups: list[FindingGroup] = []
    for idx, (key, members) in enumerate(buckets.items(), start=1):
        primary = min(members, key=_primary_sort_key)
        groups.append(
            FindingGroup(
                index=idx,
                key=key,
                primary=primary,
                members=list(members),
            )
        )
    return groups
