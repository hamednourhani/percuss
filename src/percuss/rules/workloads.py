"""Repeated-operation, mixed-concurrency, and sustained-load rules (BL-11..BL-13, BL-29)."""

from __future__ import annotations

import copy
import re
from typing import Any

from percuss.models import Budget, Endpoint, Hypothesis, Probe, Step
from percuss.rules.openapi import iter_operations, resolve_schema, response_id_pointer

_UNIQUE_KEYS = frozenset({"name", "title", "key", "code", "email"})
_FREE_TEXT_KEYS = frozenset({"notes", "note", "description", "instructions", "comment", "memo", "summary", "message"})
_DISTINCT_SUFFIXES = ("_code", "_key", "_name", "_title", "_ref", "_reference", "_label", "_tag", "Code", "Key", "Name", "Title", "Ref", "Label", "Tag")
_SUBRESOURCE_WRITE_RE = re.compile(r"^(.+)/\{[^/}]+\}/([^/{}]+)$")
_TERMINAL_LEAF_TOKENS = frozenset(
    {"cancel", "close", "archive", "void", "refund", "revoke", "abort", "terminate", "delete"}
)
_SUBRESOURCE_ENUM_PREFS = (
    "status",
    "state",
    "type",
    "event_type",
    "action",
    "phase",
    "stage",
    "category",
    "kind",
    "mode",
)


def _is_foreign_key_field(name: str) -> bool:
    low = name.lower()
    return low == "id" or low.endswith(("_id", "_ids")) or name.endswith(("Id", "Ids"))


def _is_distinct_text_field(name: str) -> bool:
    return name in _UNIQUE_KEYS or name in _FREE_TEXT_KEYS or name.endswith(_DISTINCT_SUFFIXES)


def _unique(
    body: dict[str, Any],
    props: dict[str, Any] | None = None,
    schema: dict[str, Any] | None = None,
) -> dict[str, Any]:
    out = copy.deepcopy(body)
    for k, v in list(out.items()):
        if not isinstance(v, str) or _is_foreign_key_field(k):
            continue
        p = resolve_schema(props[k], schema) if isinstance(props, dict) and k in props and schema is not None else {}
        if p.get("enum"):
            continue
        fmt = p.get("format")
        if k == "email" or fmt == "email":
            out[k] = "u-{i}@example.com"
            continue
        if fmt:
            continue
        if _is_distinct_text_field(k):
            max_len = p.get("maxLength")
            token = "item-{i}"
            if isinstance(max_len, int) and not isinstance(max_len, bool) and max_len < len(token) + 4:
                token = "u{i}" if max_len >= 5 else v
            out[k] = token
    return out


def _effective_text_len(prop: dict[str, Any], target_len: int) -> int:
    max_len = prop.get("maxLength")
    min_len = prop.get("minLength")
    eff = max(1, int(target_len))
    if isinstance(max_len, int) and not isinstance(max_len, bool) and max_len > 0:
        eff = min(eff, max_len)
        if isinstance(min_len, int) and not isinstance(min_len, bool) and min_len <= max_len:
            eff = max(eff, min_len)
    elif isinstance(min_len, int) and not isinstance(min_len, bool) and min_len > 0:
        eff = max(eff, min_len)
    return eff


def _pad_body(post_op: dict[str, Any], schema: dict[str, Any], target_len: int) -> dict[str, Any]:
    props = (post_op.get("body_schema") or {}).get("properties") or {}
    out = _unique(post_op["base_body"], props if isinstance(props, dict) else None, schema)
    if target_len <= 1 or not isinstance(props, dict):
        return out
    candidates: list[tuple[int, str, dict[str, Any]]] = []
    for name, raw in sorted(props.items()):
        if name in _UNIQUE_KEYS or _is_foreign_key_field(name):
            continue
        p = resolve_schema(raw, schema)
        if p.get("type") == "string" and not p.get("enum") and not p.get("format"):
            tier = 0 if (name in _FREE_TEXT_KEYS or name.endswith(_DISTINCT_SUFFIXES)) else 1
            candidates.append((tier, name, p))
    if not candidates:
        return out
    candidates.sort(key=lambda item: (item[0], item[1]))
    _, chosen_name, chosen_prop = candidates[0]
    eff_len = _effective_text_len(chosen_prop, target_len)
    if eff_len >= 12:
        out[chosen_name] = {"$text": {"of": "a", "count": eff_len, "prefix": "u-{i}-"}}
    elif eff_len >= 6:
        out[chosen_name] = "u-{i}"
    return out


def _has_iteration_token(value: Any) -> bool:
    if isinstance(value, str):
        return "{i}" in value
    if isinstance(value, list):
        return any(_has_iteration_token(v) for v in value)
    if isinstance(value, dict):
        if "$seq" in value:
            return True
        return any(_has_iteration_token(v) for v in value.values())
    return False


def _seq_for_prop(prop: dict[str, Any], base_val: Any) -> dict[str, Any] | None:
    ptype = prop.get("type")
    if ptype not in {"integer", "number"}:
        return None
    is_int = ptype == "integer"
    step: int | float = 1 if is_int else 0.001

    low_bound: float | None = None
    excl_min = prop.get("exclusiveMinimum")
    raw_min = prop.get("minimum")
    if isinstance(excl_min, (int, float)) and not isinstance(excl_min, bool):
        low_bound = int(excl_min) + 1 if is_int else float(excl_min) + 0.001
    elif isinstance(raw_min, (int, float)) and not isinstance(raw_min, bool):
        low_bound = int(raw_min) + (1 if excl_min is True and is_int else 0) if is_int else (
            float(raw_min) + (0.001 if excl_min is True else 0.0)
        )

    high_bound: float | None = None
    excl_max = prop.get("exclusiveMaximum")
    raw_max = prop.get("maximum")
    if isinstance(excl_max, (int, float)) and not isinstance(excl_max, bool):
        high_bound = int(excl_max) - 1 if is_int else float(excl_max) - 0.001
    elif isinstance(raw_max, (int, float)) and not isinstance(raw_max, bool):
        high_bound = int(raw_max) - (1 if excl_max is True and is_int else 0) if is_int else (
            float(raw_max) - (0.001 if excl_max is True else 0.0)
        )

    start: int | float = (
        int(base_val) if is_int else float(base_val)
    ) if isinstance(base_val, (int, float)) and not isinstance(base_val, bool) else (
        int(low_bound) if (is_int and low_bound is not None) else (
            float(low_bound) if low_bound is not None else (1 if is_int else 1.0)
        )
    )
    if low_bound is not None and start < low_bound:
        start = int(low_bound) if is_int else float(low_bound)
    if high_bound is not None and start + step > high_bound:
        if low_bound is not None and low_bound + step <= high_bound:
            start = int(low_bound) if is_int else float(low_bound)
        else:
            return None

    mod = 2000
    if high_bound is not None:
        max_steps = int((high_bound - float(start)) / float(step)) + 1
        mod = min(2000, max_steps)
    if mod < 2:
        return None
    if not is_int:
        start = round(float(start), 6)
    return {"$seq": {"start": start, "step": step, "mod": mod}}


def _ensure_distinct_input(body: dict[str, Any], post_op: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]:
    if _has_iteration_token(body):
        return body
    props = (post_op.get("body_schema") or {}).get("properties") or {}
    if not isinstance(props, dict) or not props:
        return body
    out = copy.deepcopy(body)

    # Prefer float ("number") first (fine-grained step=0.001 avoids tiny integer caps), then integer.
    for prefer_type in ("number", "integer"):
        for name, raw in sorted(props.items()):
            if _is_foreign_key_field(name):
                continue
            p = resolve_schema(raw, schema)
            if p.get("type") == prefer_type and name in out:
                seq = _seq_for_prop(p, out.get(name))
                if seq is not None:
                    out[name] = seq
                    return out

        for name, raw in sorted(props.items()):
            if _is_foreign_key_field(name):
                continue
            p = resolve_schema(raw, schema)
            ptype = p.get("type")
            if ptype == "object" and isinstance(out.get(name), dict):
                sub_props = p.get("properties") or {}
                for sub_name, sub_raw in sorted(sub_props.items()):
                    if _is_foreign_key_field(sub_name):
                        continue
                    sp = resolve_schema(sub_raw, schema)
                    if sp.get("type") == prefer_type and sub_name in out[name]:
                        seq = _seq_for_prop(sp, out[name].get(sub_name))
                        if seq is not None:
                            out[name][sub_name] = seq
                            return out
            elif ptype == "array":
                item_schema = resolve_schema(p.get("items"), schema)
                sub_props = item_schema.get("properties") or {}
                if not isinstance(sub_props, dict):
                    continue
                target_dict: dict[str, Any] | None = None
                cur = out.get(name)
                if isinstance(cur, list) and cur and isinstance(cur[0], dict):
                    target_dict = cur[0]
                elif isinstance(cur, dict) and "$list" in cur and isinstance(cur["$list"], dict):
                    if isinstance(cur["$list"].get("of"), dict):
                        target_dict = cur["$list"]["of"]
                if target_dict is not None:
                    for sub_name, sub_raw in sorted(sub_props.items()):
                        if _is_foreign_key_field(sub_name):
                            continue
                        sp = resolve_schema(sub_raw, schema)
                        if sp.get("type") == prefer_type and sub_name in target_dict:
                            seq = _seq_for_prop(sp, target_dict.get(sub_name))
                            if seq is not None:
                                target_dict[sub_name] = seq
                                return out
    return out


def _collections(schema: dict[str, Any]) -> list[tuple[dict[str, Any] | None, dict[str, Any] | None]]:
    """Return (get_op, post_op) per path with neither requiring path params."""
    ops = [o for o in iter_operations(schema) if "{" not in o["raw_path"]]
    by_path: dict[str, dict[str, dict[str, Any]]] = {}
    for o in ops:
        by_path.setdefault(o["raw_path"], {})[o["method"]] = o
    return [(m.get("GET"), m.get("POST")) for _, m in sorted(by_path.items())]


def _subresource_write_ops(schema: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any], str]]:
    """Return ``(parent_post_op, sub_write_op, leaf_segment)`` for ``/{collection}/{param}/{sub}``."""
    ops = iter_operations(schema)
    creators = {o["raw_path"]: o for o in ops if "{" not in o["raw_path"] and o["method"] == "POST"}
    out: list[tuple[dict[str, Any], dict[str, Any], str]] = []
    for o in sorted(ops, key=lambda item: (item["raw_path"], item["method"])):
        if o["method"] not in {"POST", "PUT", "PATCH"}:
            continue
        match = _SUBRESOURCE_WRITE_RE.match(o["raw_path"])
        if not match:
            continue
        parent_path, leaf = match.group(1), match.group(2)
        parent_op = creators.get(parent_path)
        if parent_op is not None:
            out.append((parent_op, o, leaf))
    return out


def _choose_enum_field(op: dict[str, Any], schema: dict[str, Any]) -> tuple[str | None, list[Any]]:
    body_schema = op.get("body_schema") or {}
    props = body_schema.get("properties") or {}
    if not isinstance(props, dict) or not props:
        return None, []
    for fname in _SUBRESOURCE_ENUM_PREFS:
        if fname in props:
            p = resolve_schema(props[fname], schema)
            if isinstance(p.get("enum"), list) and len(p["enum"]) >= 2:
                return fname, list(p["enum"])
    for fname, raw in sorted(props.items()):
        p = resolve_schema(raw, schema)
        if isinstance(p.get("enum"), list) and len(p["enum"]) >= 2:
            return str(fname), list(p["enum"])
    return None, []


class RepeatedOperationsRule:
    id = "repeated-operations"
    category = "repeated"

    def __init__(
        self,
        *,
        max_hypotheses: int = 8,
        post_repeat: int = 200,
        get_repeat: int = 200,
        canary_after: bool = True,
        heavier_body: bool = True,
        payload_string_length: int = 4000,
        include_subresource_enum_repeat: bool = True,
        subresource_repeat: int = 40,
        max_subresource_enum_variants: int = 8,
    ) -> None:
        self.max_hypotheses = max(1, int(max_hypotheses))
        self.post_repeat = max(1, int(post_repeat))
        self.get_repeat = max(1, int(get_repeat))
        self.canary_after = bool(canary_after)
        self.heavier_body = bool(heavier_body)
        self.payload_string_length = max(1, int(payload_string_length))
        self.include_subresource_enum_repeat = bool(include_subresource_enum_repeat)
        self.subresource_repeat = max(1, int(subresource_repeat))
        self.max_subresource_enum_variants = max(1, int(max_subresource_enum_variants))

    def with_settings(self, settings: dict[str, Any]) -> RepeatedOperationsRule:
        return RepeatedOperationsRule(
            max_hypotheses=int(settings.get("max_hypotheses", self.max_hypotheses)),
            post_repeat=int(settings.get("post_repeat", self.post_repeat)),
            get_repeat=int(settings.get("get_repeat", self.get_repeat)),
            canary_after=bool(settings.get("canary_after", self.canary_after)),
            heavier_body=bool(settings.get("heavier_body", self.heavier_body)),
            payload_string_length=int(settings.get("payload_string_length", self.payload_string_length)),
            include_subresource_enum_repeat=bool(
                settings.get("include_subresource_enum_repeat", self.include_subresource_enum_repeat)
            ),
            subresource_repeat=int(settings.get("subresource_repeat", self.subresource_repeat)),
            max_subresource_enum_variants=int(
                settings.get("max_subresource_enum_variants", self.max_subresource_enum_variants)
            ),
        )

    def apply(self, findings: list[dict[str, Any]], schema: dict[str, Any]) -> list[Hypothesis]:
        out: list[Hypothesis] = []
        # Prioritize write-capable resources (read+write first, then POST-only, then GET-only).
        collections = sorted(
            _collections(schema),
            key=lambda c: (0 if (c[0] is not None and c[1] is not None) else (1 if c[1] is not None else 2)),
        )
        for get_op, post_op in collections:
            if len(out) >= self.max_hypotheses:
                break
            if post_op is not None:
                props = (post_op.get("body_schema") or {}).get("properties") or {}
                raw_json = (
                    _pad_body(post_op, schema, self.payload_string_length)
                    if self.heavier_body
                    else _unique(post_op["base_body"], props if isinstance(props, dict) else None, schema)
                )
                post_json = _ensure_distinct_input(raw_json, post_op, schema)
            else:
                post_json = {}
            if post_op is not None and get_op is not None and self.canary_after:
                post_step = Step(
                    method="POST",
                    path=post_op["path"],
                    query=post_op["query_defaults"],
                    json=post_json,
                    repeat=self.post_repeat,
                    parallel=1,
                )
                canary_step = Step(
                    method="GET",
                    path=get_op["path"],
                    query=get_op["query_defaults"],
                    repeat=1,
                    parallel=1,
                )
                out.append(
                    Hypothesis(
                        id="",
                        source="rule",
                        rule_or_pattern_id=self.id,
                        field_or_param="canary",
                        claim=(
                            f"GET {get_op['path']} canary after {self.post_repeat} sequential "
                            f"POST {post_op['path']} calls without reset"
                        ),
                        endpoint=Endpoint("GET", get_op["path"], template=get_op["raw_path"]),
                        probe=Probe(kind="sequence", steps=[post_step, canary_step]),
                        budget=Budget(max_requests=self.post_repeat + 15, max_parallel=1),
                    )
                )
                continue
            if post_op is not None:
                method, path = "POST", post_op["path"]
                step = Step(method="POST", path=path, query=post_op["query_defaults"], json=post_json, repeat=self.post_repeat, parallel=1)
                requests = self.post_repeat + 10
            elif get_op is not None:
                method, path = "GET", get_op["path"]
                step = Step(method="GET", path=path, query=get_op["query_defaults"], repeat=self.get_repeat, parallel=1)
                requests = self.get_repeat + 10
            else:
                continue
            out.append(
                Hypothesis(
                    id="",
                    source="rule",
                    rule_or_pattern_id=self.id,
                    field_or_param="",
                    claim=f"{step.repeat} sequential {method} {path} calls without reset show latency drift or errors",
                    endpoint=Endpoint(method, path, template=(post_op["raw_path"] if post_op is not None else get_op["raw_path"])),
                    probe=Probe(kind="burst", steps=[step]),
                    budget=Budget(max_requests=requests, max_parallel=1),
                )
            )

        if self.include_subresource_enum_repeat:
            for parent_op, sub_op, leaf in _subresource_write_ops(schema):
                pointer = response_id_pointer(parent_op["op"], schema)
                step_path = re.sub(r"\{[^/}]+\}", "{tid}", sub_op["raw_path"])
                parent_props = (parent_op.get("body_schema") or {}).get("properties") or {}
                setup_body = _unique(
                    parent_op["base_body"],
                    parent_props if isinstance(parent_props, dict) else None,
                    schema,
                )
                setup_step = Step(
                    method="POST",
                    path=parent_op["path"],
                    query=dict(parent_op["query_defaults"]),
                    json=setup_body,
                    repeat=1,
                    parallel=1,
                    save={"tid": pointer},
                )
                enum_field, enum_vals = _choose_enum_field(sub_op, schema)
                if enum_field is not None:
                    variants: list[tuple[str, dict[str, Any], str]] = []
                    for ev in enum_vals[: self.max_subresource_enum_variants]:
                        body = copy.deepcopy(sub_op["base_body"])
                        body[enum_field] = copy.deepcopy(ev)
                        variants.append(
                            (
                                f"{enum_field}={ev!r}",
                                body,
                                (
                                    f"{self.subresource_repeat} sequential {sub_op['method']} {step_path} calls "
                                    f"with exact {enum_field}={ev!r} against one {parent_op['raw_path']} without reset"
                                ),
                            )
                        )
                elif not any(tok in leaf.lower() for tok in _TERMINAL_LEAF_TOKENS):
                    variants = [
                        (
                            "",
                            copy.deepcopy(sub_op["base_body"]),
                            (
                                f"{self.subresource_repeat} sequential {sub_op['method']} {step_path} calls "
                                f"against one {parent_op['raw_path']} without reset"
                            ),
                        )
                    ]
                else:
                    variants = []

                for f_param, body, claim in variants:
                    repeat_step = Step(
                        method=sub_op["method"],
                        path=step_path,
                        query=dict(sub_op["query_defaults"]),
                        json=body,
                        repeat=self.subresource_repeat,
                        parallel=1,
                    )
                    out.append(
                        Hypothesis(
                            id="",
                            source="rule",
                            rule_or_pattern_id=self.id,
                            field_or_param=f_param,
                            claim=claim,
                            endpoint=Endpoint(sub_op["method"], step_path, template=sub_op["raw_path"]),
                            probe=Probe(kind="sequence", steps=[setup_step, repeat_step]),
                            budget=Budget(max_requests=self.subresource_repeat + 10, max_parallel=1),
                        )
                    )
        return out


class MixedConcurrencyRule:
    id = "mixed-concurrency"
    category = "concurrency"

    def apply(self, findings: list[dict[str, Any]], schema: dict[str, Any]) -> list[Hypothesis]:
        out: list[Hypothesis] = []
        for get_op, post_op in _collections(schema):
            if get_op is None or post_op is None:
                continue
            write = Step(method="POST", path=post_op["path"], query=post_op["query_defaults"], json=_unique(post_op["base_body"]), repeat=20, parallel=10)
            read = Step(method="GET", path=get_op["path"], query=get_op["query_defaults"], repeat=20, parallel=10)
            out.append(
                Hypothesis(
                    id="",
                    source="rule",
                    rule_or_pattern_id=self.id,
                    field_or_param="",
                    claim=f"concurrent reads and writes on {get_op['path']}",
                    endpoint=Endpoint("GET", get_op["path"], template=get_op["raw_path"]),
                    probe=Probe(kind="mixed", steps=[write, read]),
                    budget=Budget(max_requests=60, max_parallel=20),
                )
            )
        return out


class SustainedLoadRule:
    id = "sustained-load"
    category = "load"

    def __init__(
        self,
        *,
        max_hypotheses: int = 6,
        duration_s: float = 25.0,
        allow_write_only: bool = True,
        heavier_body: bool = True,
        payload_string_length: int = 16000,
        payload_array_items: int = 20,
    ) -> None:
        self.max_hypotheses = max(1, int(max_hypotheses))
        self.duration_s = max(1.0, float(duration_s))
        self.allow_write_only = bool(allow_write_only)
        self.heavier_body = bool(heavier_body)
        self.payload_string_length = max(1, int(payload_string_length))
        self.payload_array_items = max(1, int(payload_array_items))

    def with_settings(self, settings: dict[str, Any]) -> SustainedLoadRule:
        return SustainedLoadRule(
            max_hypotheses=int(settings.get("max_hypotheses", self.max_hypotheses)),
            duration_s=float(settings.get("duration_s", self.duration_s)),
            allow_write_only=bool(settings.get("allow_write_only", self.allow_write_only)),
            heavier_body=bool(settings.get("heavier_body", self.heavier_body)),
            payload_string_length=int(settings.get("payload_string_length", self.payload_string_length)),
            payload_array_items=int(settings.get("payload_array_items", self.payload_array_items)),
        )

    def _soak_body(self, post_op: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]:
        props = (post_op.get("body_schema") or {}).get("properties") or {}
        if not self.heavier_body:
            out = _unique(post_op["base_body"], props if isinstance(props, dict) else None, schema)
            return _ensure_distinct_input(out, post_op, schema)
        out = _pad_body(post_op, schema, self.payload_string_length)
        if not isinstance(props, dict):
            return _ensure_distinct_input(out, post_op, schema)
        for name, raw in sorted(props.items()):
            if _is_foreign_key_field(name):
                continue
            p = resolve_schema(raw, schema)
            if p.get("type") != "array":
                continue
            cur = out.get(name)
            sample = cur[0] if isinstance(cur, list) and cur else "x"
            cnt = self.payload_array_items
            max_it = p.get("maxItems")
            if isinstance(max_it, int) and not isinstance(max_it, bool) and max_it > 0:
                cnt = min(cnt, max_it)
            if cnt >= 2:
                out[name] = {"$list": {"of": copy.deepcopy(sample), "count": cnt}}
                break
        return _ensure_distinct_input(out, post_op, schema)

    def apply(self, findings: list[dict[str, Any]], schema: dict[str, Any]) -> list[Hypothesis]:
        out: list[Hypothesis] = []
        collections = sorted(_collections(schema), key=lambda c: (0 if (c[0] and c[1]) else 1))
        for get_op, post_op in collections:
            if post_op is None:
                continue
            post_json = self._soak_body(post_op, schema)
            if get_op is not None:
                write = Step(method="POST", path=post_op["path"], query=post_op["query_defaults"], json=post_json, repeat=5, parallel=5)
                read = Step(method="GET", path=get_op["path"], query=get_op["query_defaults"], repeat=5, parallel=5)
                out.append(
                    Hypothesis(
                        id="",
                        source="rule",
                        rule_or_pattern_id=self.id,
                        field_or_param="",
                        claim=f"sustained mixed load on {get_op['path']} for {int(self.duration_s)}s",
                        endpoint=Endpoint("GET", get_op["path"], template=get_op["raw_path"]),
                        probe=Probe(kind="soak", steps=[write, read], duration_s=self.duration_s),
                        budget=Budget(max_requests=2000, max_parallel=10),
                    )
                )
            elif self.allow_write_only:
                write = Step(method="POST", path=post_op["path"], query=post_op["query_defaults"], json=post_json, repeat=5, parallel=5)
                out.append(
                    Hypothesis(
                        id="",
                        source="rule",
                        rule_or_pattern_id=self.id,
                        field_or_param="",
                        claim=f"sustained write load on {post_op['path']} for {int(self.duration_s)}s",
                        endpoint=Endpoint("POST", post_op["path"], template=post_op["raw_path"]),
                        probe=Probe(kind="soak", steps=[write], duration_s=self.duration_s),
                        budget=Budget(max_requests=2000, max_parallel=5),
                    )
                )
            if len(out) >= self.max_hypotheses:
                break
        return out
