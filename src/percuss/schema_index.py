"""Compact OpenAPI endpoint index and coverage summaries for tight AI prompts."""

from __future__ import annotations

from typing import Any

import yaml

from percuss.models import Hypothesis
from percuss.rules.openapi import resolve_schema

_HTTP_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"})
_CONSTRAINT_KEYS = ("minimum", "maximum", "minLength", "maxLength", "minItems", "maxItems", "enum", "format")


def _compact_schema(schema: dict[str, Any] | None, root: dict[str, Any], depth: int = 0) -> dict[str, Any]:
    s = resolve_schema(schema, root)
    if not s:
        return {}
    out: dict[str, Any] = {}
    s_type = s.get("type")
    if s_type is not None:
        out["type"] = s_type
    elif "properties" in s:
        out["type"] = "object"
    for key in _CONSTRAINT_KEYS:
        if key in s:
            out[key] = s[key]
    if depth < 3:
        if s.get("type") == "array" or "items" in s:
            items = _compact_schema(s.get("items"), root, depth + 1)
            if items:
                out["items"] = items
        props = s.get("properties")
        if isinstance(props, dict) and props:
            req = set(s.get("required") or [])
            compact_props: dict[str, Any] = {}
            for name, raw_prop in sorted(props.items()):
                info = _compact_schema(raw_prop, root, depth + 1)
                if name in req:
                    info["required"] = True
                compact_props[name] = info
            out["properties"] = compact_props
    return out


def _compact_param(raw_param: dict[str, Any], root: dict[str, Any]) -> dict[str, Any]:
    p = resolve_schema(raw_param, root)
    entry: dict[str, Any] = {"name": str(p.get("name", ""))}
    if p.get("required"):
        entry["required"] = True
    schema_info = _compact_schema(p.get("schema"), root, depth=1)
    if schema_info:
        entry.update(schema_info)
    return entry


def build_endpoint_index(schema: dict[str, Any]) -> list[dict[str, Any]]:
    """Return a compact, description-free endpoint index from an OpenAPI schema."""
    paths = schema.get("paths") or {}
    if not isinstance(paths, dict):
        return []
    index: list[dict[str, Any]] = []
    for raw_path, path_item in sorted(paths.items()):
        if not isinstance(path_item, dict):
            continue
        shared_params = path_item.get("parameters") or []
        for method_key, raw_op in sorted(path_item.items()):
            method = str(method_key).upper()
            if method not in _HTTP_METHODS or not isinstance(raw_op, dict):
                continue
            params_merged: dict[tuple[str, str], dict[str, Any]] = {}
            for source in (shared_params, raw_op.get("parameters") or []):
                if not isinstance(source, list):
                    continue
                for rp in source:
                    resolved = resolve_schema(rp, schema)
                    if "in" in resolved and "name" in resolved:
                        params_merged[(str(resolved["in"]), str(resolved["name"]))] = resolved

            entry: dict[str, Any] = {"method": method, "path": raw_path}
            path_params = [
                _compact_param(p, schema)
                for (loc, _), p in sorted(params_merged.items())
                if loc == "path"
            ]
            query_params = [
                _compact_param(p, schema)
                for (loc, _), p in sorted(params_merged.items())
                if loc == "query"
            ]
            if path_params:
                entry["path_params"] = path_params
            if query_params:
                entry["query_params"] = query_params

            req_body = raw_op.get("requestBody")
            if isinstance(req_body, dict):
                req_body = resolve_schema(req_body, schema)
                content = req_body.get("content") or {}
                media = content.get("application/json") or next(iter(content.values()), None)
                if isinstance(media, dict):
                    body_info = _compact_schema(media.get("schema"), schema, depth=0)
                    if body_info:
                        entry["body"] = body_info

            responses = raw_op.get("responses")
            if isinstance(responses, dict) and responses:
                entry["responses"] = sorted(str(code) for code in responses.keys())

            index.append(entry)
    return index


def summarize_baseline_coverage(hypotheses: list[Hypothesis]) -> list[dict[str, Any]]:
    """Group baseline hypotheses by ``METHOD /path`` so AI prompts stay compact."""
    grouped: dict[str, list[dict[str, str]]] = {}
    for h in hypotheses:
        key = h.endpoint.op_key()
        grouped.setdefault(key, []).append(
            {
                "id": h.id,
                "source": h.source,
                "rule_or_pattern": h.rule_or_pattern_id,
                "kind": h.probe.kind,
                "field": h.field_or_param,
            }
        )
    return [
        {"endpoint": ep, "covered_by": items}
        for ep, items in sorted(grouped.items())
    ]


def summarize_patterns_catalog(patterns_text: str) -> list[dict[str, str]]:
    """Summarize ``patterns.yaml`` into compact rows without long prose."""
    if not patterns_text or not patterns_text.strip():
        return []
    try:
        parsed = yaml.safe_load(patterns_text) or {}
    except yaml.YAMLError:
        return []
    items = parsed.get("patterns") if isinstance(parsed, dict) else parsed
    if not isinstance(items, list):
        return []
    summary: list[dict[str, str]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        summary.append(
            {
                "id": str(item.get("id", "")),
                "match": str(item.get("match", "")),
                "probe_kind": str(item.get("probe_kind", "")),
                "title": str(item.get("title", "")),
            }
        )
    return summary
