"""Adversarial string & wildcard search sequence rule (BL-19, BL-27 / ADR 0012, ADR 0015)."""

from __future__ import annotations

import copy
from typing import Any

from percuss.models import Budget, Endpoint, Hypothesis, Probe, Step
from percuss.rules.openapi import iter_operations, resolve_schema, synthesize_sample

DEFAULT_WILDCARD_PATTERNS: tuple[str, ...] = (
    "*a*a*a*a*a*a*a*a*b",
    "%a%a%a%a%a%a%a%a%b",
    "(a+)+b",
)
_SEARCH_PARAM_NAMES = frozenset(
    {
        "q",
        "query",
        "search",
        "filter",
        "pattern",
        "keyword",
        "term",
        "contains",
        "like",
        "match",
        "name",
        "text",
        "title",
    }
)
_SEARCH_PARAM_TOKENS = (
    "search",
    "query",
    "filter",
    "pattern",
    "match",
    "like",
    "glob",
    "regex",
    "keyword",
    "contains",
    "substr",
    "text",
    "desc",
    "name",
    "title",
)
_PREFERRED_TEXT_FIELDS = ("body", "content", "description", "text", "notes", "note", "title", "name")
_UNIQUE_SIBLING_KEYS = frozenset({"name", "title", "key", "code", "email"})


def _is_search_param(name: str) -> bool:
    low = name.lower()
    if low in _SEARCH_PARAM_NAMES:
        return True
    return any(tok in low for tok in _SEARCH_PARAM_TOKENS)


def _is_plain_string_prop(prop: dict[str, Any]) -> bool:
    return prop.get("type") == "string" and not prop.get("enum") and not prop.get("format")


def _effective_text_len(prop: dict[str, Any], seed_text_length: int) -> int:
    max_len = prop.get("maxLength")
    min_len = prop.get("minLength")
    eff = max(1, int(seed_text_length))
    if isinstance(max_len, int) and not isinstance(max_len, bool) and max_len > 0:
        eff = min(eff, max_len)
        if isinstance(min_len, int) and not isinstance(min_len, bool) and min_len <= max_len:
            eff = max(eff, min_len)
    elif isinstance(min_len, int) and not isinstance(min_len, bool) and min_len > 0:
        eff = max(eff, min_len)
    return eff


def _field_rank(field_name: str, eff_len: int) -> tuple[int, int, str]:
    low = field_name.lower()
    try:
        pref_idx = _PREFERRED_TEXT_FIELDS.index(low)
    except ValueError:
        pref_idx = len(_PREFERRED_TEXT_FIELDS)
    return (pref_idx, -eff_len, field_name)


def _populate_seed_body(
    post_op: dict[str, Any],
    schema: dict[str, Any],
    seed_text_length: int,
) -> tuple[dict[str, Any], bool]:
    body_schema = post_op.get("body_schema") or {}
    props = body_schema.get("properties") or {}
    if not isinstance(props, dict):
        return copy.deepcopy(post_op["base_body"]), False

    top_candidates: list[tuple[str, int]] = []
    nested_candidates: list[tuple[str, str, str, dict[str, Any], int]] = []
    for name, raw in sorted(props.items()):
        p = resolve_schema(raw, schema)
        if _is_plain_string_prop(p):
            top_candidates.append((str(name), _effective_text_len(p, seed_text_length)))
            continue
        p_type = p.get("type")
        if p_type == "object" or "properties" in p:
            for sub_name, sub_raw in sorted((p.get("properties") or {}).items()):
                sp = resolve_schema(sub_raw, schema)
                if _is_plain_string_prop(sp):
                    nested_candidates.append(
                        ("object", str(name), str(sub_name), p, _effective_text_len(sp, seed_text_length))
                    )
        elif p_type == "array":
            item_schema = resolve_schema(p.get("items"), schema)
            if item_schema.get("type") == "object" or "properties" in item_schema:
                for sub_name, sub_raw in sorted((item_schema.get("properties") or {}).items()):
                    sp = resolve_schema(sub_raw, schema)
                    if _is_plain_string_prop(sp):
                        nested_candidates.append(
                            ("array", str(name), str(sub_name), item_schema, _effective_text_len(sp, seed_text_length))
                        )

    if not top_candidates and not nested_candidates:
        return copy.deepcopy(post_op["base_body"]), False

    seed_body = copy.deepcopy(post_op["base_body"])
    chosen_top = (
        min(top_candidates, key=lambda c: _field_rank(c[0], c[1]))
        if top_candidates
        else None
    )
    chosen_nested = (
        min(nested_candidates, key=lambda c: _field_rank(c[2], c[4]))
        if nested_candidates
        else None
    )

    chosen_top_name = chosen_top[0] if chosen_top else None
    for k, v in list(seed_body.items()):
        if k != chosen_top_name and isinstance(v, str) and k in _UNIQUE_SIBLING_KEYS:
            seed_body[k] = "item-{i}"

    if chosen_top is not None:
        seed_body[chosen_top[0]] = {"$text": {"of": "a", "count": chosen_top[1]}}

    if chosen_nested is not None:
        kind, parent_key, sub_key, container_schema, eff_len = chosen_nested
        if kind == "object":
            if not isinstance(seed_body.get(parent_key), dict):
                sample_obj = synthesize_sample(container_schema, schema)
                seed_body[parent_key] = sample_obj if isinstance(sample_obj, dict) else {}
            seed_body[parent_key][sub_key] = {"$text": {"of": "a", "count": eff_len}}
        else:
            arr = seed_body.get(parent_key)
            if not isinstance(arr, list) or not arr or not isinstance(arr[0], dict):
                sample_item = synthesize_sample(container_schema, schema)
                arr = [sample_item if isinstance(sample_item, dict) else {}]
                seed_body[parent_key] = arr
            seed_body[parent_key][0][sub_key] = {"$text": {"of": "a", "count": eff_len}}

    return seed_body, True


def _companion_post(get_raw_path: str, posts_by_path: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    if get_raw_path in posts_by_path:
        return posts_by_path[get_raw_path]
    parent = get_raw_path.rsplit("/", 1)[0]
    if parent and parent in posts_by_path:
        return posts_by_path[parent]
    return None


class WildcardSearchRule:
    """Seed maxLength-aware top-level/nested text via companion POST, then search with wildcard/regex patterns (BL-19, BL-27)."""

    id = "wildcard-search"
    category = "strings"

    def __init__(
        self,
        *,
        seed_count: int = 20,
        seed_text_length: int = 2000,
        patterns: tuple[str, ...] = DEFAULT_WILDCARD_PATTERNS,
    ) -> None:
        self.seed_count = max(1, int(seed_count))
        self.seed_text_length = max(1, int(seed_text_length))
        self.patterns = tuple(str(p) for p in patterns if str(p))

    def with_settings(self, settings: dict[str, Any]) -> WildcardSearchRule:
        raw_patterns = settings.get("patterns", self.patterns)
        if isinstance(raw_patterns, (list, tuple)):
            patterns = tuple(str(p) for p in raw_patterns if str(p))
        else:
            patterns = self.patterns
        return WildcardSearchRule(
            seed_count=int(settings.get("seed_count", self.seed_count)),
            seed_text_length=int(settings.get("seed_text_length", self.seed_text_length)),
            patterns=patterns,
        )

    def apply(self, findings: list[dict[str, Any]], schema: dict[str, Any]) -> list[Hypothesis]:
        if not self.patterns:
            return []
        ops = iter_operations(schema)
        posts_by_path = {
            o["raw_path"]: o
            for o in ops
            if o["method"] == "POST" and "{" not in o["raw_path"]
        }
        out: list[Hypothesis] = []
        for op in ops:
            if op["method"] != "GET" or "{" in op["raw_path"]:
                continue
            post_op = _companion_post(op["raw_path"], posts_by_path)
            if post_op is None:
                continue
            seed_body, ok = _populate_seed_body(post_op, schema, self.seed_text_length)
            if not ok:
                continue
            search_params: list[str] = []
            for prm in op["params"]:
                if prm.get("in") != "query":
                    continue
                name = str(prm.get("name") or "")
                if not name or not _is_search_param(name):
                    continue
                p = resolve_schema(prm.get("schema"), schema)
                if not _is_plain_string_prop(p):
                    continue
                search_params.append(name)
            if not search_params:
                continue

            seed_step = Step(
                method="POST",
                path=post_op["path"],
                query=dict(post_op["query_defaults"]),
                json=seed_body,
                repeat=self.seed_count,
                parallel=1,
            )
            for param_name in search_params:
                for pattern in self.patterns:
                    query = dict(op["query_defaults"])
                    query[param_name] = pattern
                    out.append(
                        Hypothesis(
                            id="",
                            source="rule",
                            rule_or_pattern_id=self.id,
                            field_or_param=param_name,
                            claim=(
                                f"GET {op['path']} with wildcard '{param_name}={pattern}' "
                                f"after seeding {self.seed_count} long records"
                            ),
                            endpoint=Endpoint("GET", op["path"], template=op["raw_path"]),
                            probe=Probe(
                                kind="sequence",
                                steps=[
                                    seed_step,
                                    Step(method="GET", path=op["path"], query=query),
                                ],
                            ),
                            budget=Budget(max_requests=self.seed_count + 10, max_parallel=1),
                        )
                    )
        return out
