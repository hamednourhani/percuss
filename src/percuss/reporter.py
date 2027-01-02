"""Render report.md strictly from ledger.jsonl (including Stage 2 lineage & drops)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from percuss.grouping import group_confirmed_findings
from percuss.ledger import read_ledger


def _fmt_endpoint(record: dict[str, Any]) -> str:
    ep = record.get("endpoint") or {}
    return f"`{ep.get('method', '?')} {ep.get('path', '?')}`"


def _fmt_bounds(bounds: dict[str, Any]) -> str:
    if not bounds:
        return "none recorded"
    parts: list[str] = []
    if "ramp_sizes_tested" in bounds:
        parts.append(f"sizes={bounds['ramp_sizes_tested']}")
    if "steps_count" in bounds:
        parts.append(f"steps={bounds['steps_count']}")
    if "requests_sent" in bounds:
        parts.append(f"requests={bounds['requests_sent']}")
    if "max_parallel" in bounds:
        parts.append(f"parallel={bounds['max_parallel']}")
    if "max_payload_bytes_sent" in bounds:
        parts.append(f"max_bytes={bounds['max_payload_bytes_sent']}")
    return ", ".join(parts) if parts else str(bounds)


def _table_escape(text: str) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def render_report(ledger_path: str | Path) -> str:
    """Build Markdown report strictly from ``ledger.jsonl``."""
    run_started, hypotheses, run_summary = read_ledger(ledger_path)
    summary = run_summary or {}
    started = run_started or {}

    planner = summary.get("planner") or started.get("planner") or "unknown"
    model = summary.get("model") or started.get("model") or "none"
    target_url = summary.get("target_url") or started.get("target_url") or "unknown"
    duration_s = summary.get("duration_s", 0.0)
    requests_sent = summary.get("requests_sent", 0)
    tokens = summary.get("tokens") or {}
    cost_usd = summary.get("cost_usd")
    stopped_reason = summary.get("stopped_reason", "unknown")
    verdict_counts = summary.get("verdict_counts") or {}
    dropped_ai = summary.get("dropped_ai_items") or []
    dropped_branches = summary.get("dropped_branches") or []
    rounds_completed = summary.get("rounds_completed", 1)
    max_rounds = summary.get("max_rounds", 1)
    endpoint_coverage = summary.get("endpoint_coverage") or {}

    confirmed = [h for h in hypotheses if h.get("verdict") == "confirmed"]
    confirmed_groups = group_confirmed_findings(confirmed)
    refuted = [h for h in hypotheses if h.get("verdict") == "refuted"]
    not_found = [h for h in hypotheses if h.get("verdict") == "not_found"]
    unclear = [h for h in hypotheses if h.get("verdict") == "unclear"]
    children = [h for h in hypotheses if h.get("parent_id")]

    lines: list[str] = [
        "# Percuss Run Report",
        "",
        "## 1. Run Summary",
        "",
        f"- **Target:** `{target_url}`",
        f"- **Planner:** `{planner}`",
        f"- **Model:** `{model}`",
        f"- **Rounds:** {rounds_completed} / {max_rounds}",
        f"- **Duration:** {duration_s:.2f} s",
        f"- **Requests sent:** {requests_sent}",
        *(
            [f"- **Endpoint coverage:** {endpoint_coverage.get('tested', 0)} / {endpoint_coverage.get('total', 0)}"]
            if endpoint_coverage.get("total", 0) > 0
            else []
        ),
        f"- **AI tokens:** input={tokens.get('input', 0)}, output={tokens.get('output', 0)}, total={tokens.get('total', 0)}",
        f"- **AI cost (USD):** {cost_usd if cost_usd is not None else 'n/a'}",
        f"- **Stopped reason:** `{stopped_reason}`",
        *(
            [f"- **Unique findings:** {len(confirmed_groups)} ({len(confirmed)} raw confirmations)"]
            if confirmed
            else []
        ),
        f"- **Verdicts:** confirmed={verdict_counts.get('confirmed', len(confirmed))}, "
        f"refuted={verdict_counts.get('refuted', len(refuted))}, "
        f"not_found={verdict_counts.get('not_found', len(not_found))}, "
        f"unclear={verdict_counts.get('unclear', len(unclear))}",
        "",
        "## 2. Confirmed Failures",
        "",
    ]

    if not confirmed:
        lines.append("No confirmed failures.")
    else:
        lines.append("| ID | Round | Source | Endpoint | Breaks | Claim | Reason | Reproducer |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
        for h in confirmed:
            repro = h.get("reproducer_path") or ""
            repro_link = f"[`{repro}`]({repro})" if repro else "-"
            lines.append(
                f"| `{h['id']}` | {h.get('round', 1)} | `{h['source']}` | {_fmt_endpoint(h)} | `{h.get('breaks')}` | "
                f"{_table_escape(h['claim'])} | {_table_escape(h['verdict_reason'])} | {repro_link} |"
            )
        repro_entries = [h for h in confirmed if h.get("reproducer")]
        if repro_entries:
            lines.extend(["", "### Confirmed Reproducers", ""])
            for h in repro_entries:
                parent_note = f", parent `{h['parent_id']}`" if h.get("parent_id") else ""
                lines.append(
                    f"#### `{h['id']}` - {_fmt_endpoint(h)} (`{h.get('breaks')}`, round {h.get('round', 1)}{parent_note})"
                )
                lines.append("")
                lines.append(f"- **Claim:** {h['claim']}")
                lines.append(f"- **Observed:** {h['verdict_reason']}")
                lines.append("")
                lines.append("```json")
                lines.append(json.dumps(h["reproducer"], indent=2))
                lines.append("```")
                lines.append("")

    lines.extend(["", "## 3. Refuted", ""])
    if not refuted:
        lines.append("None.")
    else:
        lines.append("| ID | Round | Source | Endpoint | Claim | Reason |")
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for h in refuted:
            lines.append(
                f"| `{h['id']}` | {h.get('round', 1)} | `{h['source']}` | {_fmt_endpoint(h)} | "
                f"{_table_escape(h['claim'])} | {_table_escape(h['verdict_reason'])} |"
            )

    lines.extend(["", "## 4. Not Found (with Tested Bounds)", ""])
    if not not_found:
        lines.append("None.")
    else:
        lines.append("| ID | Round | Source | Endpoint | Claim | Tested Bounds |")
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for h in not_found:
            lines.append(
                f"| `{h['id']}` | {h.get('round', 1)} | `{h['source']}` | {_fmt_endpoint(h)} | "
                f"{_table_escape(h['claim'])} | {_table_escape(_fmt_bounds(h.get('tested_bounds') or {}))} |"
            )

    lines.extend(["", "## 5. Unclear / Incomplete", ""])
    if not unclear:
        lines.append("None.")
    else:
        lines.append("| ID | Round | Source | Endpoint | Claim | Reason |")
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for h in unclear:
            lines.append(
                f"| `{h['id']}` | {h.get('round', 1)} | `{h['source']}` | {_fmt_endpoint(h)} | "
                f"{_table_escape(h['claim'])} | {_table_escape(h['verdict_reason'])} |"
            )

    lines.extend(["", "## 6. Dropped AI Proposals & Branches", ""])
    if not dropped_ai and not dropped_branches:
        lines.append("None.")
    else:
        if dropped_ai:
            lines.append("### Invalid AI Proposals")
            lines.append("")
            lines.append("| Index | Reason |")
            lines.append("| --- | --- |")
            for item in dropped_ai:
                lines.append(f"| {item.get('index')} | {_table_escape(item.get('reason', ''))} |")
        if dropped_branches:
            if dropped_ai:
                lines.append("")
            lines.append("### Dropped Branches (Review)")
            lines.append("")
            lines.append("| ID | Round | Reason |")
            lines.append("| --- | --- | --- |")
            for item in dropped_branches:
                lines.append(
                    f"| `{item.get('id')}` | {item.get('round')} | {_table_escape(item.get('reason', ''))} |"
                )

    if children:
        lines.extend(["", "## 7. Drill-Down Lineage", ""])
        lines.append("| ID | Round | Parent | Verdict | Rationale | Claim |")
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for h in children:
            lines.append(
                f"| `{h['id']}` | {h.get('round', 1)} | `{h.get('parent_id')}` | `{h.get('verdict')}` | "
                f"{_table_escape(h.get('rationale', ''))} | {_table_escape(h.get('claim', ''))} |"
            )

    lines.append("")
    return "\n".join(lines)


def write_report(ledger_path: str | Path, report_path: str | Path) -> Path:
    dest = Path(report_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(render_report(ledger_path), encoding="utf-8")
    return dest


def _build_bug_path_tree(
    leaf_id: str,
    ideas_by_id: dict[str, dict[str, Any]],
    results_by_id: dict[str, dict[str, Any]],
) -> list[str]:
    """Trace a confirmed bug from its root idea down through all descendants (D22)."""
    # Walk up to root
    cur = leaf_id
    seen: set[str] = set()
    while cur in ideas_by_id and cur not in seen:
        seen.add(cur)
        parent = ideas_by_id[cur].get("parent_id") or ""
        if not parent or parent not in ideas_by_id:
            break
        cur = parent
    root_id = cur

    children_map: dict[str, list[str]] = {}
    for iid, row in ideas_by_id.items():
        pid = row.get("parent_id") or ""
        if pid:
            children_map.setdefault(pid, []).append(iid)

    lines: list[str] = []

    def _walk(node_id: str, prefix: str, is_last: bool, is_root: bool) -> None:
        idea = ideas_by_id.get(node_id) or {}
        res = results_by_id.get(node_id) or {}
        verdict = res.get("verdict") or idea.get("status") or "unknown"
        breaks = f" ({res['breaks']})" if res.get("breaks") else ""
        src = idea.get("source", "?")
        claim = (idea.get("hypothesis") or {}).get("claim") or idea.get("reason") or ""
        ep = f"{idea.get('endpoint_method', '?')} {idea.get('endpoint_path', '?')}"
        connector = "" if is_root else ("`-- " if is_last else "|-- ")
        lines.append(f"{prefix}{connector}{node_id} [{src}] {ep} -> {verdict}{breaks}: {claim}")
        kids = children_map.get(node_id, [])
        next_prefix = prefix + ("" if is_root else ("    " if is_last else "|   "))
        for idx, kid in enumerate(kids):
            _walk(kid, next_prefix, idx == len(kids) - 1, False)

    _walk(root_id, "", True, True)
    return lines


def render_reports_from_store(store: Any) -> tuple[str, str]:
    """Build concise ``report.md`` and detailed ``details.md`` strictly from ``RunStore`` (D22)."""
    meta = store.get_run_meta()
    ideas = store.get_ideas()
    results = store.get_results()
    dispositions = store.get_dispositions()
    scores = store.get_scores()
    traces = store.get_ai_traces()
    policy_decisions = store.get_policy_decisions()
    preflight = store.get_preflight_results()

    ideas_by_id = {row["id"]: row for row in ideas}
    results_by_id = {row["id"]: row for row in results}
    latest_score_parts: dict[str, list[dict[str, Any]]] = {}
    for s in scores:
        latest_score_parts[s["idea_id"]] = s["parts"]

    disp_counts: dict[str, int] = {}
    for d in dispositions:
        disp_counts[d.status] = disp_counts.get(d.status, 0) + 1

    confirmed = [r for r in results if r.get("verdict") == "confirmed"]
    confirmed_groups = group_confirmed_findings(confirmed)
    group_label_by_id: dict[str, str] = {}
    for grp in confirmed_groups:
        for member in grp.members:
            group_label_by_id[str(member.get("id", ""))] = grp.label
    stopped_reason = meta.get("stopped_reason", "unknown")
    resumable = bool(meta.get("resumable", False))
    tokens = meta.get("tokens") or {}
    time_split = meta.get("time_split") or {}
    endpoint_coverage = meta.get("endpoint_coverage") or {}
    run_dir_str = str(store.run_dir)

    # ------------------------------------------------------------------
    # Concise user report (report.md)
    # ------------------------------------------------------------------
    rep: list[str] = [
        "# Percuss Run Report",
        "",
        "## 1. Run Summary",
        "",
        f"- **Run ID:** `{meta.get('run_id', 'unknown')}`",
        f"- **Target:** `{meta.get('target_url', 'unknown')}`",
        f"- **Planner:** `{meta.get('planner', 'unknown')}`",
        f"- **Model:** `{meta.get('model') or 'none'}`",
        f"- **Duration:** {float(meta.get('duration_s', 0.0)):.2f} s",
        f"- **Requests sent:** {int(meta.get('requests_sent', 0))}",
        *(
            [f"- **Endpoint coverage:** {endpoint_coverage.get('tested', 0)} / {endpoint_coverage.get('total', 0)}"]
            if endpoint_coverage.get("total", 0) > 0
            else []
        ),
        f"- **AI calls:** {int(meta.get('ai_calls', 0))} (tokens: input={tokens.get('input', 0)}, output={tokens.get('output', 0)}, total={tokens.get('total', 0)})",
        f"- **Stopped reason:** `{stopped_reason}`",
        f"- **Resumable:** {'yes - `percuss run --resume ' + run_dir_str + '`' if resumable else 'no'}",
        f"- **Ideas generated:** {len(dispositions)} ({', '.join(f'{k}={v}' for k, v in sorted(disp_counts.items())) or 'none'})",
        f"- **Confirmed findings:** {len(confirmed_groups)} unique ({len(confirmed)} raw confirmations)" if confirmed else "- **Confirmed findings:** 0",
        "",
        "## 2. Confirmed Failures",
        "",
    ]
    if not confirmed:
        rep.append("No confirmed failures.")
    else:
        rep.append("| Finding | Endpoint | Family | Stress Axes | Primary ID | Confirmations | Confirmation | Claim | Reproducer |")
        rep.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
        for grp in confirmed_groups:
            h = grp.primary
            repro = h.get("reproducer_path") or ""
            extra_repros = sum(1 for m in grp.members if m is not h and m.get("reproducer_path"))
            if repro:
                repro_link = f"[`{repro}`]({repro})" + (f" (+{extra_repros} more)" if extra_repros else "")
            else:
                repro_link = "-"
            conf_note = "without reset" if h.get("confirmed_without_reset") else "after reset"
            member_ids = ", ".join(f"`{m['id']}`" for m in grp.members)
            axes_str = ", ".join(grp.key.stress_axes)
            rep.append(
                f"| `{grp.label}` | `{grp.key.operation_template}` | `{grp.key.failure_family}` | "
                f"{_table_escape(axes_str)} | `{h['id']}` | {member_ids} | "
                f"{conf_note} | {_table_escape(h['claim'])} | {repro_link} |"
            )

        rep.extend(["", "### Bug Paths (Root to Leaf)", ""])
        seen_trees: set[str] = set()
        for h in confirmed:
            tree = _build_bug_path_tree(h["id"], ideas_by_id, results_by_id)
            key = "\n".join(tree)
            if key in seen_trees:
                continue
            seen_trees.add(key)
            rep.append("```text")
            rep.extend(tree)
            rep.append("```")
            rep.append("")

        repro_entries = [h for h in confirmed if h.get("reproducer")]
        if repro_entries:
            rep.extend(["### Confirmed Reproducers", ""])
            for h in repro_entries:
                conf_note = "confirmed without reset (D16)" if h.get("confirmed_without_reset") else "reproduced after reset"
                g_tag = group_label_by_id.get(str(h.get("id", "")), "")
                g_prefix = f"[{g_tag}] " if g_tag else ""
                rep.append(f"#### {g_prefix}`{h['id']}` - {_fmt_endpoint(h)} (`{h.get('breaks')}`, {conf_note})")
                rep.append("")
                rep.append(f"- **Claim:** {h['claim']}")
                rep.append(f"- **Observed:** {h['verdict_reason']}")
                rep.append("")
                rep.append("```json")
                rep.append(json.dumps(h["reproducer"], indent=2))
                rep.append("```")
                rep.append("")

    # Endpoint summary
    ep_stats: dict[str, dict[str, Any]] = {}
    for pf in preflight:
        ep_stats.setdefault(pf["endpoint"], {"preflight": "ok" if pf["ok"] else f"HTTP {pf['status_code'] or pf['error']}", "tested": 0, "confirmed": 0, "not_run": 0})
    for d in dispositions:
        st = ep_stats.setdefault(d.endpoint, {"preflight": "-", "tested": 0, "confirmed": 0, "not_run": 0})
        if d.status in {"confirmed", "flaky", "not_confirmed", "no_bug_found", "refuted", "unclear"}:
            st["tested"] += 1
        if d.status == "confirmed":
            st["confirmed"] += 1
        if d.status in {"not_run", "blocked"}:
            st["not_run"] += 1

    rep.extend(["## 3. Endpoint Summary", ""])
    if not ep_stats:
        rep.append("No endpoints recorded.")
    else:
        rep.append("| Endpoint | Preflight | Tested | Confirmed | Not Run / Blocked |")
        rep.append("| --- | --- | --- | --- | --- |")
        for ep in sorted(ep_stats):
            st = ep_stats[ep]
            rep.append(
                f"| `{ep}` | {_table_escape(st['preflight'])} | {st['tested']} | {st['confirmed']} | {st['not_run']} |"
            )
    rep.extend(["", "Full dispositions, scores, AI traces, and time breakdown live in [`details.md`](details.md).", ""])

    # ------------------------------------------------------------------
    # Detailed developer report (details.md)
    # ------------------------------------------------------------------
    det: list[str] = [
        "# Percuss Detailed Analysis Report",
        "",
        "## 1. Run Identity & Time Split",
        "",
        f"- **Run ID:** `{meta.get('run_id', 'unknown')}`",
        f"- **Fingerprints:** `{json.dumps(meta.get('fingerprints') or {})}`",
        "",
        "| Bucket | Seconds |",
        "| --- | --- |",
    ]
    for k, v in sorted(time_split.items()):
        det.append(f"| `{k}` | {float(v):.3f} |")

    det.extend(["", "## 2. All Idea Dispositions & Scores", ""])
    det.append(f"Total ideas: {len(dispositions)}")
    det.append("")
    det.append("| ID | Case ID | Parent | Depth | Source | Endpoint | Status | Score | Parts | Reason |")
    det.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for d in dispositions:
        parts = latest_score_parts.get(d.id) or []
        parts_str = ", ".join(f"{p['name']}={p['value']}x{p['weight']}" for p in parts) if parts else "-"
        score_str = f"{d.score:.2f}" if d.score is not None else "-"
        det.append(
            f"| `{d.id}` | `{d.case_id}` | `{d.parent_id or '-'}` | {d.depth} | `{d.source}` | "
            f"`{d.endpoint}` | `{d.status}` | {score_str} | {_table_escape(parts_str)} | {_table_escape(d.reason)} |"
        )

    det.extend(["", "## 3. Policy Decisions", ""])
    if not policy_decisions:
        det.append("None.")
    else:
        det.append("| Round | Parent | Policy | Action | Children | Reason |")
        det.append("| --- | --- | --- | --- | --- | --- |")
        for pd in policy_decisions:
            det.append(
                f"| {pd['round']} | `{pd['parent_id']}` | `{pd['policy_name']}` | `{pd['action']}` | "
                f"{pd['children_proposed']} | {_table_escape(pd['reason'])} |"
            )

    det.extend(["", "## 4. AI Traces", ""])
    if not traces:
        det.append("No AI calls recorded.")
    else:
        for t in traces:
            det.append(f"### Round {t['round']} - `{t['phase']}` (`{t.get('model') or 'none'}`)")
            det.append("")
            det.append(f"- **Finish reason:** `{t.get('finish_reason', '')}`")
            det.append(f"- **Duration:** {float(t.get('duration_s', 0.0)):.2f} s")
            det.append(f"- **Tokens:** `{json.dumps(t.get('tokens') or {})}`")
            det.append(f"- **Rejected items:** `{json.dumps(t.get('rejected_items') or [])}`")
            det.append(f"- **Queue before ({len(t.get('queue_before') or [])}):** `{t.get('queue_before') or []}`")
            det.append(f"- **Queue after ({len(t.get('queue_after') or [])}):** `{t.get('queue_after') or []}`")
            det.append("")
            det.append("<details><summary>Prompt</summary>")
            det.append("")
            det.append("```text")
            det.append(t.get("prompt", ""))
            det.append("```")
            det.append("</details>")
            det.append("")
            det.append("<details><summary>Raw Response</summary>")
            det.append("")
            det.append("```json")
            det.append(t.get("raw_response", ""))
            det.append("```")
            det.append("</details>")
            det.append("")

    return "\n".join(rep), "\n".join(det)


def write_reports_from_store(run_dir: str | Path, store: Any | None = None) -> tuple[Path, Path]:
    """Write ``report.md`` and ``details.md`` strictly from ``run.sqlite`` (D22)."""
    from percuss.storage import RunStore

    rdir = Path(run_dir)
    if store is not None:
        rep_md, det_md = render_reports_from_store(store)
    else:
        with RunStore(rdir, resume=True) as opened:
            rep_md, det_md = render_reports_from_store(opened)
    rep_path = rdir / "report.md"
    det_path = rdir / "details.md"
    rep_path.write_text(rep_md, encoding="utf-8")
    det_path.write_text(det_md, encoding="utf-8")
    return rep_path, det_path
