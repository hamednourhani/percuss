"""Same-resource contention, setup+mixed, and transfer deadlock rules (BL-20b, BL-12, BL-28)."""

from __future__ import annotations

import copy
import re
from typing import Any

from percuss.models import Budget, Endpoint, Hypothesis, Probe, Step
from percuss.rules.openapi import iter_operations, resolve_schema, response_id_pointer

_TRAILING_PARAM = re.compile(r"/\{[^/}]+\}$")
_ANY_PARAM = re.compile(r"\{[^/}]+\}")
_UNIQUE_KEYS = frozenset({"name", "title", "key", "code", "email"})
_TRANSFER_PAIR_PREFIXES: tuple[tuple[str, str], ...] = (
    ("from", "to"),
    ("origin", "destination"),
    ("source", "destination"),
    ("source", "target"),
    ("src", "dst"),
    ("sender", "receiver"),
    ("debit", "credit"),
)


def _unique_body(body: dict[str, Any], suffix: str = "{i}") -> dict[str, Any]:
    out = copy.deepcopy(body)
    for k, v in list(out.items()):
        if isinstance(v, str) and k in _UNIQUE_KEYS:
            out[k] = f"u-{suffix}@example.com" if k == "email" else f"item-{suffix}"
    return out


def _item_groups(schema: dict[str, Any]) -> list[tuple[dict[str, Any], str, dict[tuple[str, str], dict[str, Any]]]]:
    ops = iter_operations(schema)
    by_key = {(o["raw_path"], o["method"]): o for o in ops}
    groups: list[tuple[dict[str, Any], str, dict[tuple[str, str], dict[str, Any]]]] = []
    for (raw_path, method), create_op in sorted(by_key.items()):
        if method != "POST" or "{" in raw_path:
            continue
        item_paths = sorted(
            {
                p
                for (p, m) in by_key
                if m in {"GET", "PUT", "PATCH", "DELETE"}
                and _TRAILING_PARAM.sub("", p) == raw_path
                and p.count("{") == 1
            }
        )
        if not item_paths:
            continue
        groups.append((create_op, item_paths[0], by_key))
    return groups


def _find_transfer_pair(props: dict[str, Any]) -> tuple[str, str, str] | None:
    """Return ``(field_a, field_b, stem)`` for paired source/destination reference fields."""
    names = sorted(props)
    lowered = {n.lower(): n for n in names}
    for name in names:
        low = name.lower()
        for a_tok, b_tok in _TRANSFER_PAIR_PREFIXES:
            for sep in ("_", ""):
                prefix = a_tok + sep
                if not (low.startswith(prefix) and len(low) > len(prefix)):
                    continue
                rest = low[len(prefix) :]
                partner = lowered.get(b_tok + sep + rest)
                if not partner or partner == name:
                    continue
                stem = re.sub(r"(?:_?ids?)$", "", rest.lstrip("_"), flags=re.IGNORECASE)
                return name, partner, stem
    return None


def _path_matches_stem(raw_path: str, stem: str) -> bool:
    if not stem:
        return False
    stem_l = stem.lower()
    segs = [s.lower() for s in raw_path.strip("/").split("/") if s and not s.startswith("{")]
    return any(stem_l in seg or (seg.endswith("s") and seg[:-1] == stem_l) for seg in segs)


def _list_id_pointers(get_op: dict[str, Any], schema: dict[str, Any]) -> tuple[str, str] | None:
    responses = get_op["op"].get("responses") or {}
    resp = resolve_schema(responses.get("200"), schema)
    media = (resp.get("content") or {}).get("application/json")
    if not isinstance(media, dict):
        return None
    top = resolve_schema(media.get("schema"), schema)
    if top.get("type") == "array":
        item_props = resolve_schema(top.get("items"), schema).get("properties") or {}
        id_key = "id" if "id" in item_props else next((k for k in sorted(item_props) if k.lower().endswith("id")), "id")
        return f"/0/{id_key}", f"/1/{id_key}"
    top_props = top.get("properties") or {}
    for prop_name, raw_sub in sorted(top_props.items()):
        sub = resolve_schema(raw_sub, schema)
        if sub.get("type") == "array":
            item_props = resolve_schema(sub.get("items"), schema).get("properties") or {}
            id_key = "id" if "id" in item_props else next((k for k in sorted(item_props) if k.lower().endswith("id")), "id")
            return f"/{prop_name}/0/{id_key}", f"/{prop_name}/1/{id_key}"
    return None


def _build_two_resource_setup(
    op: dict[str, Any],
    stem: str,
    ops: list[dict[str, Any]],
    schema: dict[str, Any],
) -> list[Step] | None:
    """Resolve 2 distinct real IDs (`res_a`, `res_b`) from matching POST creator or GET list."""
    posts = [
        o for o in ops
        if o["method"] == "POST" and "{" not in o["raw_path"] and o["raw_path"] != op["raw_path"]
    ]
    matched_posts = [o for o in posts if _path_matches_stem(o["raw_path"], stem)] if stem else []
    if matched_posts:
        creator = sorted(matched_posts, key=lambda x: x["raw_path"])[0]
        ptr = response_id_pointer(creator["op"], schema)
        return [
            Step(
                method="POST",
                path=creator["path"],
                query=dict(creator["query_defaults"]),
                json=_unique_body(creator["base_body"], suffix="1"),
                save={"res_a": ptr},
            ),
            Step(
                method="POST",
                path=creator["path"],
                query=dict(creator["query_defaults"]),
                json=_unique_body(creator["base_body"], suffix="2"),
                save={"res_b": ptr},
            ),
        ]

    gets = [o for o in ops if o["method"] == "GET" and "{" not in o["raw_path"]]
    matched_gets = [o for o in gets if _path_matches_stem(o["raw_path"], stem)] if stem else gets
    for g in sorted(matched_gets, key=lambda x: x["raw_path"]):
        ptrs = _list_id_pointers(g, schema)
        if ptrs is not None:
            return [
                Step(
                    method="GET",
                    path=g["path"],
                    query=dict(g["query_defaults"]),
                    save={"res_a": ptrs[0], "res_b": ptrs[1]},
                )
            ]
    return None


class SameResourceContentionRule:
    """Create one real item, then fire parallel PATCH/PUT/DELETE at that same {tid} (BL-20b)."""

    id = "same-resource-contention"
    category = "concurrency"

    def __init__(self, *, repeat: int = 20, parallel: int = 20) -> None:
        self.repeat = max(2, int(repeat))
        self.parallel = max(2, int(parallel))

    def with_settings(self, settings: dict[str, Any]) -> SameResourceContentionRule:
        return SameResourceContentionRule(
            repeat=int(settings.get("repeat", self.repeat)),
            parallel=int(settings.get("parallel", self.parallel)),
        )

    def apply(self, findings: list[dict[str, Any]], schema: dict[str, Any]) -> list[Hypothesis]:
        out: list[Hypothesis] = []
        for create_op, item_raw, by_key in _item_groups(schema):
            mut_op = next(
                (by_key[(item_raw, v)] for v in ("PATCH", "PUT", "DELETE") if (item_raw, v) in by_key),
                None,
            )
            if mut_op is None:
                continue
            item_tpl = _ANY_PARAM.sub("{tid}", item_raw)
            pointer = response_id_pointer(create_op["op"], schema)
            setup = [
                Step(
                    method="POST",
                    path=create_op["path"],
                    query=dict(create_op["query_defaults"]),
                    json=copy.deepcopy(create_op["base_body"]),
                    repeat=1,
                    parallel=1,
                    save={"tid": pointer},
                )
            ]
            mut_body = (
                _unique_body(mut_op["base_body"])
                if mut_op["method"] in {"PATCH", "PUT"}
                else {}
            )
            step = Step(
                method=mut_op["method"],
                path=item_tpl,
                query=dict(mut_op["query_defaults"]),
                json=mut_body,
                repeat=self.repeat,
                parallel=self.parallel,
            )
            out.append(
                Hypothesis(
                    id="",
                    source="rule",
                    rule_or_pattern_id=self.id,
                    field_or_param="",
                    claim=(
                        f"{self.parallel} concurrent {mut_op['method']} {item_raw} "
                        f"on the same created resource"
                    ),
                    endpoint=Endpoint(mut_op["method"], item_tpl, template=item_raw),
                    probe=Probe(kind="workload", setup=setup, steps=[step]),
                    budget=Budget(max_requests=self.repeat + 10, max_parallel=self.parallel),
                )
            )
        return out


class SetupMixedConcurrencyRule:
    """Create one real item, then run parallel mutate + GET on that same {tid} (BL-12)."""

    id = "setup-mixed-concurrency"
    category = "concurrency"

    def __init__(self, *, repeat: int = 20, parallel: int = 10) -> None:
        self.repeat = max(2, int(repeat))
        self.parallel = max(1, int(parallel))

    def with_settings(self, settings: dict[str, Any]) -> SetupMixedConcurrencyRule:
        return SetupMixedConcurrencyRule(
            repeat=int(settings.get("repeat", self.repeat)),
            parallel=int(settings.get("parallel", self.parallel)),
        )

    def apply(self, findings: list[dict[str, Any]], schema: dict[str, Any]) -> list[Hypothesis]:
        out: list[Hypothesis] = []
        for create_op, item_raw, by_key in _item_groups(schema):
            mut_op = next(
                (by_key[(item_raw, v)] for v in ("PATCH", "PUT") if (item_raw, v) in by_key),
                None,
            )
            get_op = by_key.get((item_raw, "GET"))
            if mut_op is None or get_op is None:
                continue
            item_tpl = _ANY_PARAM.sub("{tid}", item_raw)
            pointer = response_id_pointer(create_op["op"], schema)
            setup = [
                Step(
                    method="POST",
                    path=create_op["path"],
                    query=dict(create_op["query_defaults"]),
                    json=copy.deepcopy(create_op["base_body"]),
                    repeat=1,
                    parallel=1,
                    save={"tid": pointer},
                )
            ]
            mut_step = Step(
                method=mut_op["method"],
                path=item_tpl,
                query=dict(mut_op["query_defaults"]),
                json=_unique_body(mut_op["base_body"]),
                repeat=self.repeat,
                parallel=self.parallel,
            )
            read_step = Step(
                method="GET",
                path=item_tpl,
                query=dict(get_op["query_defaults"]),
                repeat=self.repeat,
                parallel=self.parallel,
            )
            out.append(
                Hypothesis(
                    id="",
                    source="rule",
                    rule_or_pattern_id=self.id,
                    field_or_param="",
                    claim=(
                        f"concurrent {mut_op['method']} + GET on the same created {item_raw}"
                    ),
                    endpoint=Endpoint("GET", item_tpl, template=item_raw),
                    probe=Probe(kind="workload", setup=setup, steps=[mut_step, read_step]),
                    budget=Budget(max_requests=self.repeat * 2 + 10, max_parallel=self.parallel * 2),
                )
            )
        return out


class TransferDeadlockRule:
    """Seed two real resources, then fire concurrent opposite-direction (A->B || B->A) calls (BL-28)."""

    id = "transfer-deadlock"
    category = "concurrency"

    def __init__(self, *, repeat: int = 20, parallel: int = 10) -> None:
        self.repeat = max(2, int(repeat))
        self.parallel = max(1, int(parallel))

    def with_settings(self, settings: dict[str, Any]) -> TransferDeadlockRule:
        return TransferDeadlockRule(
            repeat=int(settings.get("repeat", self.repeat)),
            parallel=int(settings.get("parallel", self.parallel)),
        )

    def apply(self, findings: list[dict[str, Any]], schema: dict[str, Any]) -> list[Hypothesis]:
        ops = iter_operations(schema)
        out: list[Hypothesis] = []
        for op in ops:
            if op["method"] not in {"POST", "PUT", "PATCH"} or "{" in op["raw_path"]:
                continue
            props = (op.get("body_schema") or {}).get("properties") or {}
            if not isinstance(props, dict):
                continue
            pair = _find_transfer_pair(props)
            if pair is None:
                continue
            field_a, field_b, stem = pair
            setup = _build_two_resource_setup(op, stem, ops, schema)
            if not setup:
                continue
            body_ab = copy.deepcopy(op["base_body"])
            body_ab[field_a] = "{res_a}"
            body_ab[field_b] = "{res_b}"
            body_ba = copy.deepcopy(op["base_body"])
            body_ba[field_a] = "{res_b}"
            body_ba[field_b] = "{res_a}"
            step_ab = Step(
                method=op["method"],
                path=op["path"],
                query=dict(op["query_defaults"]),
                json=body_ab,
                repeat=self.repeat,
                parallel=self.parallel,
            )
            step_ba = Step(
                method=op["method"],
                path=op["path"],
                query=dict(op["query_defaults"]),
                json=body_ba,
                repeat=self.repeat,
                parallel=self.parallel,
            )
            out.append(
                Hypothesis(
                    id="",
                    source="rule",
                    rule_or_pattern_id=self.id,
                    field_or_param=f"{field_a},{field_b}",
                    claim=f"concurrent opposite-direction {op['method']} {op['path']} ({field_a} <-> {field_b})",
                    endpoint=Endpoint(op["method"], op["path"], template=op["raw_path"]),
                    probe=Probe(kind="workload", setup=setup, steps=[step_ab, step_ba]),
                    budget=Budget(max_requests=self.repeat * 2 + 10, max_parallel=min(50, self.parallel * 2)),
                )
            )
        return out
