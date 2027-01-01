"""Multi-step stateful lifecycle workflow rule (BL-10, BL-26)."""

from __future__ import annotations

import copy
import re
from typing import Any

from percuss.models import Budget, Endpoint, Hypothesis, Probe, Step, compute_case_id
from percuss.rules.openapi import iter_operations, resolve_schema, response_id_pointer

_TRAILING_PARAM = re.compile(r"/\{[^/}]+\}$")
_ITEM_ACTION_PREFIX = re.compile(r"^(.+/\{[^/}]+\})/[^/{}]+$")
_ANY_PARAM = re.compile(r"\{[^/}]+\}")
_TERMINAL_TOKENS = frozenset(
    {"cancel", "close", "archive", "void", "refund", "revoke", "abort", "terminate", "delete"}
)
_STATE_ENUM_FIELDS = ("status", "state", "type", "event_type", "action", "phase", "stage")


def _is_terminal_action(raw_path: str) -> bool:
    leaf = raw_path.rstrip("/").rsplit("/", 1)[-1].lower()
    return any(tok in leaf for tok in _TERMINAL_TOKENS)


def _action_enum_variants(
    action_op: dict[str, Any],
    schema: dict[str, Any],
    *,
    max_variants: int = 3,
) -> list[dict[str, Any]]:
    body_schema = action_op.get("body_schema") or {}
    props = body_schema.get("properties") or {}
    if not isinstance(props, dict) or not props:
        return [copy.deepcopy(action_op["base_body"])]
    chosen_field: str | None = None
    chosen_enums: list[Any] = []
    for fname in _STATE_ENUM_FIELDS:
        if fname in props:
            p = resolve_schema(props[fname], schema)
            if isinstance(p.get("enum"), list) and len(p["enum"]) >= 2:
                chosen_field = fname
                chosen_enums = list(p["enum"])
                break
    if chosen_field is None:
        for fname, raw in sorted(props.items()):
            p = resolve_schema(raw, schema)
            if isinstance(p.get("enum"), list) and len(p["enum"]) >= 2:
                chosen_field = str(fname)
                chosen_enums = list(p["enum"])
                break
    if chosen_field is None:
        return [copy.deepcopy(action_op["base_body"])]
    variants: list[dict[str, Any]] = []
    for val in chosen_enums[:max_variants]:
        body = copy.deepcopy(action_op["base_body"])
        body[chosen_field] = copy.deepcopy(val)
        variants.append(body)
    return variants


class LifecycleRule:
    """create -> update/transition -> delete -> read-after-delete + chained action flows (BL-10, BL-26)."""

    id = "lifecycle"
    category = "workflows"

    def __init__(
        self,
        *,
        max_action_routes: int = 3,
        chain_actions: bool = True,
        max_chained_pairs: int = 6,
    ) -> None:
        self.max_action_routes = max(0, int(max_action_routes))
        self.chain_actions = bool(chain_actions)
        self.max_chained_pairs = max(0, int(max_chained_pairs))

    def with_settings(self, settings: dict[str, Any]) -> LifecycleRule:
        return LifecycleRule(
            max_action_routes=int(settings.get("max_action_routes", self.max_action_routes)),
            chain_actions=bool(settings.get("chain_actions", self.chain_actions)),
            max_chained_pairs=int(settings.get("max_chained_pairs", self.max_chained_pairs)),
        )

    def apply(self, findings: list[dict[str, Any]], schema: dict[str, Any]) -> list[Hypothesis]:
        ops = iter_operations(schema)
        by_key = {(o["raw_path"], o["method"]): o for o in ops}
        out: list[Hypothesis] = []
        seen_cases: set[str] = set()

        def _append(hyp: Hypothesis) -> None:
            cid = compute_case_id(hyp.endpoint, hyp.probe)
            if cid not in seen_cases:
                seen_cases.add(cid)
                out.append(hyp)

        for (path, method), create in sorted(by_key.items()):
            if method != "POST" or "{" in path:
                continue
            item_candidates = [
                p
                for (p, m) in by_key
                if m in {"GET", "PUT", "PATCH", "DELETE"}
                and _TRAILING_PARAM.sub("", p) == path
                and p.count("{") == 1
            ]
            if not item_candidates:
                # Also discover item prefix via POST /{res}/{id}/<action> sub-routes (BL-26)
                for p, m in by_key:
                    if m == "POST" and p.count("{") == 1:
                        m_act = _ITEM_ACTION_PREFIX.match(p)
                        if m_act and _TRAILING_PARAM.sub("", m_act.group(1)) == path:
                            item_candidates.append(m_act.group(1))
            if not item_candidates:
                continue
            item_raw = sorted(item_candidates)[0]
            item_tpl = _ANY_PARAM.sub("{tid}", item_raw)
            pointer = response_id_pointer(create["op"], schema)

            actions = [
                o
                for (p, m), o in sorted(by_key.items())
                if m == "POST" and p.startswith(item_raw + "/") and p.count("{") == 1
            ][: self.max_action_routes]

            steps: list[Step] = [
                Step(
                    method="POST",
                    path=create["path"],
                    query=create["query_defaults"],
                    json=copy.deepcopy(create["base_body"]),
                    save={"tid": pointer},
                )
            ]
            for verb in ("PATCH", "PUT"):
                upd = by_key.get((item_raw, verb))
                if upd is not None:
                    steps.append(Step(method=verb, path=item_tpl, query=upd["query_defaults"], json=copy.deepcopy(upd["base_body"])))
                    break
            if actions:
                action = actions[0]
                steps.append(
                    Step(
                        method="POST",
                        path=_ANY_PARAM.sub("{tid}", action["raw_path"]),
                        query=action["query_defaults"],
                        json=copy.deepcopy(action["base_body"]),
                    )
                )
            if (item_raw, "DELETE") in by_key:
                steps.append(Step(method="DELETE", path=item_tpl, query=by_key[(item_raw, "DELETE")]["query_defaults"]))
            if (item_raw, "GET") in by_key:
                has_delete = any(s.method == "DELETE" for s in steps)
                steps.append(
                    Step(
                        method="GET",
                        path=item_tpl,
                        query=by_key[(item_raw, "GET")]["query_defaults"],
                        expected_statuses=[404, 410] if has_delete else [],
                    )
                )
            steps = steps[:5]
            if len(steps) >= 3:
                last = steps[-1]
                last_raw = item_raw if last.path == item_tpl else path
                _append(
                    Hypothesis(
                        id="",
                        source="rule",
                        rule_or_pattern_id=self.id,
                        field_or_param="",
                        claim=f"lifecycle on {path}: " + " -> ".join(f"{s.method} {s.path}" for s in steps),
                        endpoint=Endpoint(last.method, last.path, template=last_raw),
                        probe=Probe(kind="sequence", steps=steps),
                        budget=Budget(max_requests=20, max_parallel=1),
                    )
                )

            # Dedicated sequence for each discovered action sub-route (BL-10)
            for action in actions:
                action_tpl = _ANY_PARAM.sub("{tid}", action["raw_path"])
                act_steps = [
                    Step(
                        method="POST",
                        path=create["path"],
                        query=create["query_defaults"],
                        json=copy.deepcopy(create["base_body"]),
                        save={"tid": pointer},
                    ),
                    Step(
                        method="POST",
                        path=action_tpl,
                        query=action["query_defaults"],
                        json=copy.deepcopy(action["base_body"]),
                    ),
                ]
                target_raw = action["raw_path"]
                if (item_raw, "GET") in by_key:
                    act_steps.append(
                        Step(
                            method="GET",
                            path=item_tpl,
                            query=by_key[(item_raw, "GET")]["query_defaults"],
                        )
                    )
                    target_raw = item_raw
                last = act_steps[-1]
                _append(
                    Hypothesis(
                        id="",
                        source="rule",
                        rule_or_pattern_id=self.id,
                        field_or_param="action",
                        claim=f"action lifecycle on {action['raw_path']}: " + " -> ".join(f"{s.method} {s.path}" for s in act_steps),
                        endpoint=Endpoint(last.method, last.path, template=target_raw),
                        probe=Probe(kind="sequence", steps=act_steps),
                        budget=Budget(max_requests=15, max_parallel=1),
                    )
                )

            # BL-26: chained state-advancing -> terminal action workflows
            if self.chain_actions and self.max_chained_pairs > 0 and actions:
                terminal_actions = [a for a in actions if _is_terminal_action(a["raw_path"])]
                if terminal_actions:
                    progressing: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
                    for a in actions:
                        if not _is_terminal_action(a["raw_path"]):
                            variants = _action_enum_variants(a, schema, max_variants=3)
                            progressing.append((a, variants))
                    for verb in ("PATCH", "PUT"):
                        upd = by_key.get((item_raw, verb))
                        if upd is not None:
                            progressing.append((upd, _action_enum_variants(upd, schema, max_variants=2)))

                    chained_count = 0
                    create_step = Step(
                        method="POST",
                        path=create["path"],
                        query=create["query_defaults"],
                        json=copy.deepcopy(create["base_body"]),
                        save={"tid": pointer},
                    )
                    for prog_op, variants in progressing:
                        prog_tpl = _ANY_PARAM.sub("{tid}", prog_op["raw_path"])
                        # Order non-initial enum variants first so transitions beyond initial state run promptly
                        ordered_variants = list(variants[1:]) + list(variants[:1]) if len(variants) > 1 else variants
                        for term_op in terminal_actions:
                            term_tpl = _ANY_PARAM.sub("{tid}", term_op["raw_path"])
                            for body_var in ordered_variants:
                                if chained_count >= self.max_chained_pairs:
                                    break
                                chain_steps = [
                                    copy.deepcopy(create_step),
                                    Step(
                                        method=prog_op["method"],
                                        path=prog_tpl,
                                        query=prog_op["query_defaults"],
                                        json=body_var,
                                    ),
                                    Step(
                                        method="POST",
                                        path=term_tpl,
                                        query=term_op["query_defaults"],
                                        json=copy.deepcopy(term_op["base_body"]),
                                    ),
                                ]
                                _append(
                                    Hypothesis(
                                        id="",
                                        source="rule",
                                        rule_or_pattern_id=self.id,
                                        field_or_param="chain",
                                        claim=f"chained lifecycle: {' -> '.join(f'{s.method} {s.path}' for s in chain_steps)}",
                                        endpoint=Endpoint("POST", term_tpl, template=term_op["raw_path"]),
                                        probe=Probe(kind="sequence", steps=chain_steps),
                                        budget=Budget(max_requests=20, max_parallel=1),
                                    )
                                )
                                chained_count += 1

                            # 2-step state progression chain when enum has >= 2 values
                            if len(variants) >= 2 and chained_count < self.max_chained_pairs:
                                two_hop = [
                                    copy.deepcopy(create_step),
                                    Step(
                                        method=prog_op["method"],
                                        path=prog_tpl,
                                        query=prog_op["query_defaults"],
                                        json=variants[0],
                                    ),
                                    Step(
                                        method=prog_op["method"],
                                        path=prog_tpl,
                                        query=prog_op["query_defaults"],
                                        json=variants[1],
                                    ),
                                    Step(
                                        method="POST",
                                        path=term_tpl,
                                        query=term_op["query_defaults"],
                                        json=copy.deepcopy(term_op["base_body"]),
                                    ),
                                ]
                                _append(
                                    Hypothesis(
                                        id="",
                                        source="rule",
                                        rule_or_pattern_id=self.id,
                                        field_or_param="chain2",
                                        claim=f"2-step chained lifecycle before {term_op['raw_path']}",
                                        endpoint=Endpoint("POST", term_tpl, template=term_op["raw_path"]),
                                        probe=Probe(kind="sequence", steps=two_hop),
                                        budget=Budget(max_requests=20, max_parallel=1),
                                    )
                                )
                                chained_count += 1
        return out
