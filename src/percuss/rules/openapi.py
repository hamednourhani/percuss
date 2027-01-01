"""OpenAPI 3.0/3.1 schema resolution, sample synthesis, and finding extraction."""

from __future__ import annotations

import copy
from typing import Any

_LIMIT_PARAM_NAMES = frozenset(
    {"limit", "page_size", "per_page", "count", "size", "top", "max", "offset"}
)
_PAGING_PARAM_NAMES = frozenset(
    {"limit", "page", "offset", "cursor", "per_page", "page_size", "token"}
)
_WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_SKIP_STRING_FORMATS = frozenset({"uuid", "date", "date-time", "email", "uri", "url"})
_HTTP_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"})


_SCALAR_CONSTRAINT_KEYS = (
    "type",
    "items",
    "minimum",
    "maximum",
    "minLength",
    "maxLength",
    "minItems",
    "maxItems",
    "format",
    "enum",
    "example",
    "default",
    "nullable",
)


def _is_null_branch(branch: dict[str, Any]) -> bool:
    b_type = branch.get("type")
    if b_type == "null":
        return True
    if isinstance(b_type, list) and b_type == ["null"]:
        return True
    return False


def normalize_schema(
    schema: dict[str, Any] | None,
    root: dict[str, Any],
    _seen: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """Normalize OpenAPI 3.0/3.1 schemas ($ref, type arrays, anyOf/oneOf nullable, allOf)."""
    if not isinstance(schema, dict):
        return {}

    # 1. Resolve local $ref first (with cycle protection)
    ref = schema.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/"):
        if ref in _seen:
            return {}
        node: Any = root
        for token in ref[2:].split("/"):
            token = token.replace("~1", "/").replace("~0", "~")
            if isinstance(node, dict) and token in node:
                node = node[token]
            else:
                return {}
        if not isinstance(node, dict):
            return {}
        resolved = normalize_schema(node, root, _seen | {ref})
        merged = dict(resolved)
        for k, v in schema.items():
            if k != "$ref":
                merged[k] = v
        schema = merged

    result = dict(schema)

    # 2. Merge allOf branches (properties dict, required union, scalar keys)
    all_of = result.pop("allOf", None)
    if isinstance(all_of, list) and all_of:
        merged_props: dict[str, Any] = dict(result.get("properties") or {})
        merged_req: list[str] = list(result.get("required") or [])
        for raw_branch in all_of:
            branch = normalize_schema(raw_branch, root, _seen)
            b_props = branch.get("properties")
            if isinstance(b_props, dict):
                merged_props.update(b_props)
            b_req = branch.get("required")
            if isinstance(b_req, list):
                for r in b_req:
                    if r not in merged_req:
                        merged_req.append(r)
            for k in _SCALAR_CONSTRAINT_KEYS:
                if k in branch and k not in result:
                    result[k] = branch[k]
        if merged_props:
            result["properties"] = merged_props
        if merged_req:
            result["required"] = merged_req

    # 3. Collapse nullable anyOf / oneOf unions to the first non-null branch
    for union_key in ("anyOf", "oneOf"):
        branches = result.pop(union_key, None)
        if not isinstance(branches, list) or not branches:
            continue
        has_null = False
        chosen: dict[str, Any] | None = None
        for raw_branch in branches:
            norm = normalize_schema(raw_branch, root, _seen)
            if _is_null_branch(norm):
                has_null = True
                continue
            if chosen is None and norm:
                chosen = norm
        if chosen is not None:
            merged_union = dict(chosen)
            merged_union.update(result)
            result = merged_union
        if has_null:
            result["nullable"] = True

    # 4. Collapse OpenAPI 3.1 type list (e.g. ["array", "null"] -> "array", nullable=True)
    raw_type = result.get("type")
    if isinstance(raw_type, list):
        has_null = "null" in raw_type
        non_null = [t for t in raw_type if isinstance(t, str) and t != "null"]
        if non_null:
            result["type"] = non_null[0]
        elif has_null:
            result["type"] = "null"
        if has_null:
            result["nullable"] = True

    return result


def resolve_schema(
    schema: dict[str, Any] | None,
    root: dict[str, Any],
    _seen: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """Resolve local ``#/components/...`` ``$ref`` pointers and normalize OpenAPI 3.1 forms."""
    return normalize_schema(schema, root, _seen)


def synthesize_sample(
    schema: dict[str, Any] | None,
    root: dict[str, Any],
    _depth: int = 0,
) -> Any:
    """Synthesize a minimal valid JSON value from an OpenAPI schema."""
    if _depth > 5 or not isinstance(schema, dict):
        return None
    s = resolve_schema(schema, root)
    if "example" in s:
        return copy.deepcopy(s["example"])
    if "default" in s:
        return copy.deepcopy(s["default"])
    if isinstance(s.get("enum"), list) and s["enum"]:
        return copy.deepcopy(s["enum"][0])

    s_type = s.get("type")
    if isinstance(s_type, list):
        non_null = [t for t in s_type if t != "null"]
        s_type = non_null[0] if non_null else "string"

    if s_type == "object" or "properties" in s:
        props = s.get("properties") or {}
        required = list(s.get("required") or [])
        obj: dict[str, Any] = {}
        for key in required:
            if key in props:
                obj[key] = synthesize_sample(props[key], root, _depth + 1)
        if not obj and props:
            first_key = next(iter(props))
            obj[first_key] = synthesize_sample(props[first_key], root, _depth + 1)
        return obj

    if s_type == "array":
        item_schema = s.get("items") or {"type": "string"}
        return [synthesize_sample(item_schema, root, _depth + 1)]

    if s_type == "integer":
        if "minimum" in s:
            return int(s["minimum"])
        return 1

    if s_type == "number":
        if "minimum" in s:
            return float(s["minimum"])
        return 1.0

    if s_type == "boolean":
        return True

    fmt = s.get("format", "")
    if fmt == "uuid":
        return "00000000-0000-0000-0000-000000000001"
    if fmt == "date-time":
        return "2026-01-01T00:00:00Z"
    if fmt == "date":
        return "2026-01-01"
    if fmt == "email":
        return "test@example.com"
    if fmt in {"uri", "url"}:
        return "http://localhost/example"
    return "x"


def _fill_path_params(path: str, params: list[dict[str, Any]], root: dict[str, Any]) -> str:
    filled = path
    for param in params:
        if param.get("in") != "path":
            continue
        name = param.get("name", "")
        val = synthesize_sample(param.get("schema"), root)
        if val is None:
            val = "1"
        filled = filled.replace("{" + name + "}", str(val))
    return filled


def _extract_json_body_schema(op: dict[str, Any], root: dict[str, Any]) -> dict[str, Any]:
    req_body = op.get("requestBody")
    if not isinstance(req_body, dict):
        return {}
    req_body = resolve_schema(req_body, root)
    content = req_body.get("content") or {}
    media = content.get("application/json") or next(iter(content.values()), None)
    if not isinstance(media, dict):
        return {}
    return resolve_schema(media.get("schema"), root)


def _merge_parameters(
    path_item: dict[str, Any],
    op: dict[str, Any],
    root: dict[str, Any],
) -> list[dict[str, Any]]:
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    for source in (path_item.get("parameters") or [], op.get("parameters") or []):
        if not isinstance(source, list):
            continue
        for raw_param in source:
            p = resolve_schema(raw_param, root)
            if "name" in p and "in" in p:
                merged[(str(p["in"]), str(p["name"]))] = p
    return list(merged.values())


def _response_looks_like_list(op: dict[str, Any], root: dict[str, Any]) -> bool:
    responses = op.get("responses") or {}
    for code in ("200", "201"):
        resp = responses.get(code)
        if not isinstance(resp, dict):
            continue
        resp = resolve_schema(resp, root)
        content = resp.get("content") or {}
        media = content.get("application/json")
        if not isinstance(media, dict):
            continue
        schema = resolve_schema(media.get("schema"), root)
        if schema.get("type") == "array":
            return True
        props = schema.get("properties") or {}
        if isinstance(props, dict):
            for prop_schema in props.values():
                if resolve_schema(prop_schema, root).get("type") == "array":
                    return True
    return False


def _build_query_defaults(params: list[dict[str, Any]], root: dict[str, Any]) -> dict[str, Any]:
    query: dict[str, Any] = {}
    for p in params:
        if p.get("in") != "query" or not p.get("required"):
            continue
        query[str(p["name"])] = synthesize_sample(p.get("schema"), root)
    return query


def _has_nested_object_items(array_schema: dict[str, Any], root: dict[str, Any]) -> bool:
    item_schema = resolve_schema(array_schema.get("items"), root)
    return item_schema.get("type") == "object" or "properties" in item_schema


_DISTINCT_ITEM_KEYS = frozenset({"sku", "code", "key", "name", "title", "id", "email"})


def _make_distinct_item_template(sample: Any, item_schema: dict[str, Any]) -> Any:
    """Inject ``{j}`` into plain identifying string fields so duplicate checks pass (BL-7)."""
    if isinstance(sample, str):
        if item_schema.get("enum") or item_schema.get("format", "") in _SKIP_STRING_FORMATS:
            return sample
        return f"{sample}-{{j}}" if "{j}" not in sample else sample
    if isinstance(sample, dict):
        props = item_schema.get("properties") or {}
        out = copy.deepcopy(sample)
        for k, v in list(out.items()):
            if k not in _DISTINCT_ITEM_KEYS or not isinstance(v, str):
                continue
            prop_meta = props.get(k) if isinstance(props, dict) else {}
            if isinstance(prop_meta, dict) and (
                prop_meta.get("enum") or prop_meta.get("format", "") in _SKIP_STRING_FORMATS
            ):
                continue
            if "{j}" in v:
                continue
            out[k] = f"u-{{j}}@example.com" if k == "email" else f"{v}-{{j}}"
        return out
    return sample


def _is_large_or_unbounded_array(prop: dict[str, Any]) -> bool:
    if prop.get("type") != "array":
        return False
    max_items = prop.get("maxItems")
    if max_items is None:
        return True
    return isinstance(max_items, int) and not isinstance(max_items, bool) and max_items >= 50


def _build_array_list_macro(prop: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]:
    item_raw_schema = prop.get("items") or {"type": "string"}
    item_schema = resolve_schema(item_raw_schema, schema)
    item_sample = synthesize_sample(item_schema, schema)
    item_sample = _make_distinct_item_template(item_sample, item_schema)
    return {"$list": {"of": item_sample, "count": "{n}"}}


def generate_schema_findings(schema: dict[str, Any]) -> list[dict[str, Any]]:
    """Inspect an OpenAPI schema and return structured findings shared by rules & patterns."""
    findings: list[dict[str, Any]] = []
    paths = schema.get("paths") or {}
    if not isinstance(paths, dict):
        return findings

    for raw_path, path_item in sorted(paths.items()):
        if not isinstance(path_item, dict):
            continue
        post_op = path_item.get("post") if isinstance(path_item.get("post"), dict) else None
        post_params = _merge_parameters(path_item, post_op, schema) if post_op else []
        post_body_schema = _extract_json_body_schema(post_op, schema) if post_op else {}
        post_base_body = synthesize_sample(post_body_schema, schema) if post_body_schema else {}
        if not isinstance(post_base_body, dict):
            post_base_body = {}
        post_repeat_body = copy.deepcopy(post_base_body)
        for k, v in list(post_repeat_body.items()):
            if isinstance(v, str) and k in {"name", "title", "key", "code", "email"}:
                post_repeat_body[k] = f"item-{{i}}" if k != "email" else "user-{i}@example.com"

        for method_key, raw_op in sorted(path_item.items()):
            method = method_key.upper()
            if method not in _HTTP_METHODS or not isinstance(raw_op, dict):
                continue
            params = _merge_parameters(path_item, raw_op, schema)
            concrete_path = _fill_path_params(raw_path, params, schema)
            query_defaults = _build_query_defaults(params, schema)
            body_schema = _extract_json_body_schema(raw_op, schema)
            base_body = synthesize_sample(body_schema, schema) if body_schema else {}
            if not isinstance(base_body, dict):
                base_body = {}

            props = body_schema.get("properties") or {}
            if isinstance(props, dict):
                for field_name, raw_prop in sorted(props.items()):
                    prop = resolve_schema(raw_prop, schema)
                    p_type = prop.get("type")
                    if _is_large_or_unbounded_array(prop):
                        body = copy.deepcopy(base_body)
                        body[field_name] = _build_array_list_macro(prop, schema)
                        max_it = prop.get("maxItems") if isinstance(prop.get("maxItems"), int) else None
                        findings.append(
                            {
                                "kind": "unbounded_array",
                                "nested_object": _has_nested_object_items(prop, schema),
                                "method": method,
                                "path": concrete_path,
                                "raw_path": raw_path,
                                "field": field_name,
                                "location": "body",
                                "max_items": max_it,
                                "query": dict(query_defaults),
                                "json": body,
                            }
                        )
                    elif p_type == "object" or "properties" in prop:
                        sub_props = prop.get("properties") or {}
                        for sub_name, sub_raw in sorted(sub_props.items()):
                            sub_prop = resolve_schema(sub_raw, schema)
                            if not _is_large_or_unbounded_array(sub_prop):
                                continue
                            body = copy.deepcopy(base_body)
                            if not isinstance(body.get(field_name), dict):
                                sample_obj = synthesize_sample(prop, schema)
                                body[field_name] = sample_obj if isinstance(sample_obj, dict) else {}
                            body[field_name][sub_name] = _build_array_list_macro(sub_prop, schema)
                            max_it = sub_prop.get("maxItems") if isinstance(sub_prop.get("maxItems"), int) else None
                            findings.append(
                                {
                                    "kind": "unbounded_array",
                                    "nested_object": _has_nested_object_items(sub_prop, schema),
                                    "method": method,
                                    "path": concrete_path,
                                    "raw_path": raw_path,
                                    "field": f"{field_name}.{sub_name}",
                                    "location": "body",
                                    "max_items": max_it,
                                    "query": dict(query_defaults),
                                    "json": body,
                                }
                            )
                    elif (
                        p_type == "string"
                        and "maxLength" not in prop
                        and not prop.get("enum")
                        and prop.get("format", "") not in _SKIP_STRING_FORMATS
                    ):
                        body = copy.deepcopy(base_body)
                        body[field_name] = {"$text": {"of": "a", "count": "{n}"}}
                        findings.append(
                            {
                                "kind": "unbounded_string",
                                "method": method,
                                "path": concrete_path,
                                "raw_path": raw_path,
                                "field": field_name,
                                "location": "body",
                                "query": dict(query_defaults),
                                "json": body,
                            }
                        )
                    elif (
                        p_type in {"integer", "number"}
                        and "maximum" not in prop
                        and field_name.lower() in _LIMIT_PARAM_NAMES
                    ):
                        body = copy.deepcopy(base_body)
                        body[field_name] = "{n}"
                        findings.append(
                            {
                                "kind": "unbounded_limit_number",
                                "method": method,
                                "path": concrete_path,
                                "raw_path": raw_path,
                                "field": field_name,
                                "location": "body",
                                "query": dict(query_defaults),
                                "json": body,
                            }
                        )

            for p in params:
                if p.get("in") != "query":
                    continue
                p_name = str(p["name"])
                p_schema = resolve_schema(p.get("schema"), schema)
                p_type = p_schema.get("type")
                if (
                    p_type in {"integer", "number"}
                    and "maximum" not in p_schema
                    and p_name.lower() in _LIMIT_PARAM_NAMES
                ):
                    q = dict(query_defaults)
                    q[p_name] = "{n}"
                    findings.append(
                        {
                            "kind": "unbounded_limit_number",
                            "method": method,
                            "path": concrete_path,
                            "raw_path": raw_path,
                            "field": p_name,
                            "location": "query",
                            "query": q,
                            "json": {},
                        }
                    )
                elif (
                    p_type == "string"
                    and "maxLength" not in p_schema
                    and not p_schema.get("enum")
                    and p_schema.get("format", "") not in _SKIP_STRING_FORMATS
                ):
                    q = dict(query_defaults)
                    q[p_name] = {"$text": {"of": "a", "count": "{n}"}}
                    findings.append(
                        {
                            "kind": "unbounded_string",
                            "method": method,
                            "path": concrete_path,
                            "raw_path": raw_path,
                            "field": p_name,
                            "location": "query",
                            "query": q,
                            "json": {},
                        }
                    )

            if method == "GET" and _response_looks_like_list(raw_op, schema):
                query_names = {
                    str(p["name"]).lower() for p in params if p.get("in") == "query"
                }
                if not (query_names & _PAGING_PARAM_NAMES):
                    post_path = _fill_path_params(raw_path, post_params, schema) if post_op else None
                    findings.append(
                        {
                            "kind": "unpaged_list",
                            "method": method,
                            "path": concrete_path,
                            "raw_path": raw_path,
                            "field": "",
                            "query": dict(query_defaults),
                            "json": {},
                            "post_path": post_path,
                            "post_json": post_repeat_body if post_op else None,
                        }
                    )

            if method in _WRITE_METHODS:
                findings.append(
                    {
                        "kind": "write",
                        "method": method,
                        "path": concrete_path,
                        "raw_path": raw_path,
                        "field": "",
                        "query": dict(query_defaults),
                        "json": copy.deepcopy(base_body),
                    }
                )

    return findings


def iter_operations(schema: dict[str, Any]) -> list[dict[str, Any]]:
    """Return one descriptor per operation with merged params, defaults, and body sample.

    Keys: method, raw_path, path (path params filled), params, query_defaults,
    body_schema, base_body, op.
    """
    ops: list[dict[str, Any]] = []
    paths = schema.get("paths") or {}
    if not isinstance(paths, dict):
        return ops
    for raw_path, path_item in sorted(paths.items()):
        if not isinstance(path_item, dict):
            continue
        for method_key, raw_op in sorted(path_item.items()):
            method = method_key.upper()
            if method not in _HTTP_METHODS or not isinstance(raw_op, dict):
                continue
            params = _merge_parameters(path_item, raw_op, schema)
            body_schema = _extract_json_body_schema(raw_op, schema)
            base_body = synthesize_sample(body_schema, schema) if body_schema else {}
            if not isinstance(base_body, dict):
                base_body = {}
            ops.append(
                {
                    "method": method,
                    "raw_path": raw_path,
                    "path": _fill_path_params(raw_path, params, schema),
                    "params": params,
                    "query_defaults": _build_query_defaults(params, schema),
                    "body_schema": body_schema,
                    "base_body": base_body,
                    "op": raw_op,
                }
            )
    return ops


def response_id_pointer(op: dict[str, Any], schema: dict[str, Any]) -> str:
    """Guess the JSON Pointer of the created resource id from a 2xx JSON response schema."""
    responses = op.get("responses") or {}
    for code in ("201", "200"):
        resp = responses.get(code)
        if not isinstance(resp, dict):
            continue
        resp = resolve_schema(resp, schema)
        media = (resp.get("content") or {}).get("application/json")
        if not isinstance(media, dict):
            continue
        props = resolve_schema(media.get("schema"), schema).get("properties") or {}
        if "id" in props:
            return "/id"
        for name in sorted(props):
            if name.lower().endswith("id"):
                return "/" + name
    return "/id"


def param_info(params: list[dict[str, Any]], name: str, location: str, root: dict[str, Any]) -> dict[str, Any] | None:
    """Return the resolved schema of parameter ``name`` in ``location`` or None."""
    for p in params:
        if p.get("in") == location and str(p.get("name")) == name:
            return resolve_schema(p.get("schema"), root)
    return None
