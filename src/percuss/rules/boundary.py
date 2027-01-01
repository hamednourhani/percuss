"""Lower-boundary and cross-field input rules (BL-8)."""

from __future__ import annotations

import copy
from typing import Any

from percuss.models import Budget, Endpoint, Hypothesis, Probe, Step
from percuss.rules.openapi import iter_operations, resolve_schema, synthesize_sample

_WRITE_BODY_METHODS = frozenset({"POST", "PUT", "PATCH"})
_LOW_NAMES = ("from", "start", "since", "begin", "after")
_HIGH_NAMES = ("to", "end", "until", "before")
_STEP_NAMES = ("interval", "step", "granularity", "bucket", "resolution", "minutes", "seconds")
_EQUAL_PAIR_PREFIXES: tuple[tuple[str, str], ...] = (
    ("from", "to"),
    ("origin", "destination"),
    ("source", "destination"),
    ("source", "target"),
    ("src", "dst"),
    ("sender", "receiver"),
    ("start", "end"),
    ("min", "max"),
    ("low", "high"),
)


def _is_number(schema: dict[str, Any]) -> bool:
    return schema.get("type") in {"integer", "number"}


def _exclusive_min_step(bound: int | float, is_int: bool) -> Any:
    return int(bound) + 1 if is_int else round(float(bound) + 0.0001, 6)


def _legal_boundary_values(schema_prop: dict[str, Any]) -> list[Any]:
    """Return legal inclusive lower/zero boundary values for a numeric schema."""
    is_int = schema_prop.get("type") == "integer"
    zero: Any = 0 if is_int else 0.0
    excl = schema_prop.get("exclusiveMinimum")
    if isinstance(excl, (int, float)) and not isinstance(excl, bool):
        val = _exclusive_min_step(excl, is_int)
        return [val, zero] if excl < 0 and val != zero else [val]
    if excl is True:
        m = schema_prop.get("minimum")
        if isinstance(m, (int, float)) and not isinstance(m, bool):
            val = _exclusive_min_step(m, is_int)
            return [val, zero] if m < 0 and val != zero else [val]
        return []
    if "minimum" in schema_prop:
        m = schema_prop["minimum"]
        if isinstance(m, (int, float)) and not isinstance(m, bool) and m < 0:
            return [m, zero]
        return [m]
    return [zero]


def _legal_min_value(schema_prop: dict[str, Any]) -> Any | None:
    """Return the lowest legal inclusive value for a numeric schema, or ``None`` if unsafe."""
    vals = _legal_boundary_values(schema_prop)
    return vals[0] if vals else None


def _collect_nested_numeric(
    props: dict[str, Any],
    schema: dict[str, Any],
    *,
    depth: int,
    max_depth: int,
    path_steps: tuple[tuple[str, str, dict[str, Any]], ...],
    prefix_label: str,
    out: list[tuple[str, tuple[tuple[str, str, dict[str, Any]], ...], str, Any]],
) -> None:
    if depth > max_depth or not isinstance(props, dict):
        return
    for name, raw in sorted(props.items()):
        p = resolve_schema(raw, schema)
        p_type = p.get("type")
        if p_type == "object" or "properties" in p:
            sub_props = p.get("properties") or {}
            next_steps = (*path_steps, ("obj", str(name), p))
            next_prefix = f"{prefix_label}.{name}" if prefix_label else str(name)
            for sub_name, sub_raw in sorted(sub_props.items()):
                sp = resolve_schema(sub_raw, schema)
                if _is_number(sp):
                    for bval in _legal_boundary_values(sp):
                        out.append((f"{next_prefix}.{sub_name}", next_steps, str(sub_name), bval))
            if depth < max_depth:
                _collect_nested_numeric(
                    sub_props,
                    schema,
                    depth=depth + 1,
                    max_depth=max_depth,
                    path_steps=next_steps,
                    prefix_label=next_prefix,
                    out=out,
                )
        elif p_type == "array":
            item_schema = resolve_schema(p.get("items"), schema)
            if not (item_schema.get("type") == "object" or "properties" in item_schema):
                continue
            sub_props = item_schema.get("properties") or {}
            next_steps = (*path_steps, ("arr", str(name), item_schema))
            next_prefix = f"{prefix_label}.{name}[]" if prefix_label else f"{name}[]"
            for sub_name, sub_raw in sorted(sub_props.items()):
                sp = resolve_schema(sub_raw, schema)
                if _is_number(sp):
                    for bval in _legal_boundary_values(sp):
                        out.append((f"{next_prefix}.{sub_name}", next_steps, str(sub_name), bval))
            if depth < max_depth:
                _collect_nested_numeric(
                    sub_props,
                    schema,
                    depth=depth + 1,
                    max_depth=max_depth,
                    path_steps=next_steps,
                    prefix_label=next_prefix,
                    out=out,
                )


def _apply_nested_mutations(
    base_body: dict[str, Any],
    path_steps: tuple[tuple[str, str, dict[str, Any]], ...],
    mutations: list[tuple[str, Any]],
    schema: dict[str, Any],
) -> dict[str, Any]:
    body = copy.deepcopy(base_body)
    cur: Any = body
    for kind, key, container_schema in path_steps:
        if kind == "obj":
            if not isinstance(cur.get(key), dict):
                sample_obj = synthesize_sample(container_schema, schema)
                cur[key] = sample_obj if isinstance(sample_obj, dict) else {}
            cur = cur[key]
        else:
            arr = cur.get(key)
            if not isinstance(arr, list) or not arr or not isinstance(arr[0], dict):
                sample_item = synthesize_sample(container_schema, schema)
                arr = [sample_item if isinstance(sample_item, dict) else {}]
                cur[key] = arr
            cur = cur[key][0]
    for sub_name, min_val in mutations:
        cur[sub_name] = min_val
    return body


def _find_equal_field_pairs(props: dict[str, Any]) -> list[tuple[str, str]]:
    """Detect exact, prefix, and suffix source/destination-style field pairs in one mapping."""
    names = sorted(props)
    lowered = {n.lower(): n for n in names}
    pairs: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for name in names:
        low = name.lower()
        for a_tok, b_tok in _EQUAL_PAIR_PREFIXES:
            # 1. Exact pair (e.g. from/to, origin/destination, min/max)
            if low == a_tok:
                partner = lowered.get(b_tok)
                if partner and partner != name and (name, partner) not in seen:
                    seen.add((name, partner))
                    pairs.append((name, partner))
            for sep in ("_", ""):
                # 2. Prefix pair (e.g. from_depot_id/to_depot_id, min_weight/max_weight)
                prefix = a_tok + sep
                if low.startswith(prefix) and len(low) > len(prefix):
                    rest = low[len(prefix) :]
                    partner = lowered.get(b_tok + sep + rest)
                    if partner and partner != name and (name, partner) not in seen:
                        seen.add((name, partner))
                        pairs.append((name, partner))
                # 3. Suffix pair (e.g. window_start/window_end, date_from/date_to)
                suffix = sep + a_tok
                if sep and low.endswith(suffix) and len(low) > len(suffix):
                    rest = low[: -len(suffix)]
                    partner = lowered.get(rest + sep + b_tok)
                    if partner and partner != name and (name, partner) not in seen:
                        seen.add((name, partner))
                        pairs.append((name, partner))
    return pairs


class BoundaryValuesRule:
    """Numeric fields at their legal minimum / zero; arrays/strings emptied; equal pairs (BL-8, BL-25)."""

    id = "boundary-values"
    category = "boundaries"

    def __init__(
        self,
        *,
        single_field_first: bool = True,
        include_combined: bool = True,
        include_nested: bool = True,
        max_nested_fields: int = 8,
        max_nested_depth: int = 2,
        include_equal_pairs: bool = True,
        include_enum_variants: bool = True,
        max_enum_variants: int = 4,
    ) -> None:
        self.single_field_first = bool(single_field_first)
        self.include_combined = bool(include_combined)
        self.include_nested = bool(include_nested)
        self.max_nested_fields = max(0, int(max_nested_fields))
        self.max_nested_depth = max(1, int(max_nested_depth))
        self.include_equal_pairs = bool(include_equal_pairs)
        self.include_enum_variants = bool(include_enum_variants)
        self.max_enum_variants = max(0, int(max_enum_variants))

    def with_settings(self, settings: dict[str, Any]) -> BoundaryValuesRule:
        return BoundaryValuesRule(
            single_field_first=bool(settings.get("single_field_first", self.single_field_first)),
            include_combined=bool(settings.get("include_combined", self.include_combined)),
            include_nested=bool(settings.get("include_nested", self.include_nested)),
            max_nested_fields=int(settings.get("max_nested_fields", self.max_nested_fields)),
            max_nested_depth=int(settings.get("max_nested_depth", self.max_nested_depth)),
            include_equal_pairs=bool(settings.get("include_equal_pairs", self.include_equal_pairs)),
            include_enum_variants=bool(settings.get("include_enum_variants", self.include_enum_variants)),
            max_enum_variants=int(settings.get("max_enum_variants", self.max_enum_variants)),
        )

    def apply(self, findings: list[dict[str, Any]], schema: dict[str, Any]) -> list[Hypothesis]:
        out: list[Hypothesis] = []
        for op in iter_operations(schema):
            props = op["body_schema"].get("properties") or {} if op["body_schema"] else {}
            body_numeric_lists: dict[str, list[Any]] = {}
            body_empty: dict[str, Any] = {}
            for name, raw in sorted(props.items()):
                p = resolve_schema(raw, schema)
                if _is_number(p):
                    vals = _legal_boundary_values(p)
                    if vals:
                        body_numeric_lists[name] = vals
                elif p.get("type") == "array" and not p.get("minItems"):
                    body_empty[name] = []
                elif p.get("type") == "string" and not p.get("minLength") and not p.get("enum") and not p.get("format"):
                    body_empty[name] = ""
            query_numeric_lists: dict[str, list[Any]] = {}
            for prm in op["params"]:
                if prm.get("in") != "query":
                    continue
                p = resolve_schema(prm.get("schema"), schema)
                if _is_number(p):
                    vals = _legal_boundary_values(p)
                    if vals:
                        query_numeric_lists[str(prm["name"])] = vals
            numeric_lists = {**query_numeric_lists, **body_numeric_lists}
            numeric = {k: vals[0] for k, vals in numeric_lists.items()}
            empties = body_empty
            method, path = op["method"], op["path"]

            def _emit(label: str, values: dict[str, Any], field_key: str | None = None) -> None:
                query = dict(op["query_defaults"])
                body = copy.deepcopy(op["base_body"])
                for k, v in values.items():
                    if k in query_numeric_lists:
                        query[k] = v
                    else:
                        body[k] = v
                send_body = body if method in _WRITE_BODY_METHODS else {}
                out.append(
                    Hypothesis(
                        id="",
                        source="rule",
                        rule_or_pattern_id=self.id,
                        field_or_param=field_key if field_key is not None else ",".join(sorted(values)),
                        claim=f"{method} {path} with {label}: {', '.join(sorted(values))}",
                        endpoint=Endpoint(method, path, template=op["raw_path"]),
                        probe=Probe(kind="single", steps=[Step(method=method, path=path, query=query, json=send_body)]),
                        budget=Budget(max_requests=10, max_parallel=1),
                    )
                )

            if self.single_field_first:
                for k in sorted(numeric_lists):
                    vals = numeric_lists[k]
                    for val in vals:
                        fk = k if len(vals) == 1 else f"{k}={val!r}"
                        _emit(f"single-field boundary ({k}={val!r})", {k: val}, field_key=fk)
            if self.include_combined and numeric and (not self.single_field_first or len(numeric) > 1):
                _emit("numeric fields at their legal minimum", numeric)
            if empties:
                if self.single_field_first:
                    for k in sorted(empties):
                        _emit(f"single-field boundary ({k}={empties[k]!r})", {k: empties[k]})
                if self.include_combined and (not self.single_field_first or len(empties) > 1):
                    _emit("empty arrays/strings", empties)

            # BL-25: recursive (up to max_nested_depth) nested numeric boundaries + combined bounds
            by_container: dict[
                tuple[tuple[str, str], ...],
                tuple[tuple[tuple[str, str, dict[str, Any]], ...], list[tuple[str, str, Any]]],
            ] = {}
            if self.include_nested and self.max_nested_fields > 0 and method in _WRITE_BODY_METHODS:
                collected: list[tuple[str, tuple[tuple[str, str, dict[str, Any]], ...], str, Any]] = []
                _collect_nested_numeric(
                    props,
                    schema,
                    depth=1,
                    max_depth=self.max_nested_depth,
                    path_steps=(),
                    prefix_label="",
                    out=collected,
                )
                nested_emitted = 0
                for field_label, steps_key, sub_name, bval in collected:
                    if nested_emitted >= self.max_nested_fields:
                        break
                    body = _apply_nested_mutations(op["base_body"], steps_key, [(sub_name, bval)], schema)
                    out.append(
                        Hypothesis(
                            id="",
                            source="rule",
                            rule_or_pattern_id=self.id,
                            field_or_param=field_label,
                            claim=f"{method} {path} with nested boundary ({field_label}={bval!r})",
                            endpoint=Endpoint(method, path, template=op["raw_path"]),
                            probe=Probe(
                                kind="single",
                                steps=[Step(method=method, path=path, query=dict(op["query_defaults"]), json=body)],
                            ),
                            budget=Budget(max_requests=10, max_parallel=1),
                        )
                    )
                    nested_emitted += 1
                    ckey = tuple((k, n) for k, n, _ in steps_key)
                    if ckey not in by_container:
                        by_container[ckey] = (steps_key, [])
                    by_container[ckey][1].append((field_label, sub_name, bval))

                if self.include_combined:
                    for steps_key, group in by_container.values():
                        dedup_muts = list(dict.fromkeys((sub_name, bval) for _, sub_name, bval in group))
                        if len(dedup_muts) < 2 or nested_emitted >= self.max_nested_fields + len(by_container):
                            continue
                        body = _apply_nested_mutations(op["base_body"], steps_key, dedup_muts, schema)
                        combined_label = ",".join(dict.fromkeys(lbl for lbl, _, _ in group))
                        out.append(
                            Hypothesis(
                                id="",
                                source="rule",
                                rule_or_pattern_id=self.id,
                                field_or_param=combined_label,
                                claim=f"{method} {path} with combined nested boundaries ({combined_label})",
                                endpoint=Endpoint(method, path, template=op["raw_path"]),
                                probe=Probe(
                                    kind="single",
                                    steps=[Step(method=method, path=path, query=dict(op["query_defaults"]), json=body)],
                                ),
                                budget=Budget(max_requests=10, max_parallel=1),
                            )
                        )
                        nested_emitted += 1

            # BL-25: non-default enum variants (standalone & combined with top-level/nested lower bounds)
            if self.include_enum_variants and self.max_enum_variants > 0 and method in _WRITE_BODY_METHODS and isinstance(props, dict):
                enum_total = 0
                enum_total_cap = 2 * self.max_enum_variants
                zero_top_field = next(
                    (k for k, vals in sorted(body_numeric_lists.items()) if 0 in vals or 0.0 in vals),
                    None,
                )
                min_top_field = zero_top_field or next(iter(sorted(body_numeric_lists)), None)
                first_nested_combo: tuple[tuple[tuple[str, str, dict[str, Any]], ...], list[tuple[str, str, Any]]] | None = None
                if by_container:
                    first_steps, first_group = next(iter(by_container.values()))
                    mut_map: dict[str, Any] = {}
                    for _, sub_name, bval in first_group:
                        if sub_name not in mut_map:
                            mut_map[sub_name] = bval
                    if mut_map:
                        first_nested_combo = (first_steps, list(mut_map.items()))
                for name, raw in sorted(props.items()):
                    if enum_total >= enum_total_cap:
                        break
                    p = resolve_schema(raw, schema)
                    enum_vals = p.get("enum")
                    if not isinstance(enum_vals, list) or len(enum_vals) < 2:
                        continue
                    field_emitted = 0
                    for ev in enum_vals[1 : 1 + self.max_enum_variants]:
                        if field_emitted >= self.max_enum_variants or enum_total >= enum_total_cap:
                            break
                        _emit(f"enum variant ({name}={ev!r})", {name: ev}, field_key=f"{name}={ev!r}")
                        if min_top_field is not None:
                            top_vals = body_numeric_lists[min_top_field]
                            is_zero_int = resolve_schema(props[min_top_field], schema).get("type") == "integer"
                            z_candidate: Any = 0 if is_zero_int else 0.0
                            tval = z_candidate if (0 in top_vals or 0.0 in top_vals) else top_vals[0]
                            _emit(
                                f"enum+min ({name}={ev!r}, {min_top_field}={tval!r})",
                                {name: ev, min_top_field: tval},
                                field_key=f"{name}={ev!r}+{min_top_field}={tval!r}",
                            )
                        if first_nested_combo is not None:
                            n_steps, n_muts = first_nested_combo
                            base_enum = copy.deepcopy(op["base_body"])
                            base_enum[name] = ev
                            combo_body = _apply_nested_mutations(base_enum, n_steps, n_muts, schema)
                            out.append(
                                Hypothesis(
                                    id="",
                                    source="rule",
                                    rule_or_pattern_id=self.id,
                                    field_or_param=f"{name}={ev!r}+nested_min",
                                    claim=f"{method} {path} with enum+nested_min ({name}={ev!r})",
                                    endpoint=Endpoint(method, path, template=op["raw_path"]),
                                    probe=Probe(
                                        kind="single",
                                        steps=[
                                            Step(
                                                method=method,
                                                path=path,
                                                query=dict(op["query_defaults"]),
                                                json=combo_body,
                                            )
                                        ],
                                    ),
                                    budget=Budget(max_requests=10, max_parallel=1),
                                )
                            )
                        field_emitted += 1
                        enum_total += 1

            # BL-25: equal source/destination pairs (body & GET query parameters)
            if self.include_equal_pairs and method in _WRITE_BODY_METHODS and isinstance(props, dict):
                for a_name, b_name in _find_equal_field_pairs(props):
                    body = copy.deepcopy(op["base_body"])
                    a_val = body.get(a_name)
                    if a_val is None:
                        a_val = synthesize_sample(props[a_name], schema)
                        body[a_name] = copy.deepcopy(a_val)
                    body[b_name] = copy.deepcopy(a_val)
                    out.append(
                        Hypothesis(
                            id="",
                            source="rule",
                            rule_or_pattern_id=self.id,
                            field_or_param=f"{a_name}={b_name}",
                            claim=f"{method} {path} with equal pair ({b_name}={a_name})",
                            endpoint=Endpoint(method, path, template=op["raw_path"]),
                            probe=Probe(
                                kind="single",
                                steps=[Step(method=method, path=path, query=dict(op["query_defaults"]), json=body)],
                            ),
                            budget=Budget(max_requests=10, max_parallel=1),
                        )
                    )
            if self.include_equal_pairs and method == "GET":
                query_props = {
                    str(prm["name"]): resolve_schema(prm.get("schema"), schema)
                    for prm in op["params"]
                    if prm.get("in") == "query"
                }
                for a_name, b_name in _find_equal_field_pairs(query_props):
                    query = dict(op["query_defaults"])
                    a_val = query.get(a_name)
                    if a_val is None:
                        a_val = synthesize_sample(query_props[a_name], schema)
                        query[a_name] = copy.deepcopy(a_val)
                    query[b_name] = copy.deepcopy(a_val)
                    out.append(
                        Hypothesis(
                            id="",
                            source="rule",
                            rule_or_pattern_id=self.id,
                            field_or_param=f"{a_name}={b_name}",
                            claim=f"{method} {path} with equal query pair ({b_name}={a_name})",
                            endpoint=Endpoint(method, path, template=op["raw_path"]),
                            probe=Probe(kind="single", steps=[Step(method=method, path=path, query=query)]),
                            budget=Budget(max_requests=10, max_parallel=1),
                        )
                    )
        return out


class DateRangeCrossFieldRule:
    """Widest legal date range combined with the smallest legal step (cross-field amplification)."""

    id = "date-range-cross-field"
    category = "cross-field"

    @staticmethod
    def _low_high(names: list[str]) -> tuple[str, str] | None:
        lows = [n for n in names if any(t in n.lower() for t in _LOW_NAMES)]
        highs = [n for n in names if any(t in n.lower() for t in _HIGH_NAMES)]
        if lows and highs and lows[0] != highs[0]:
            return lows[0], highs[0]
        if len(names) == 2:
            return names[0], names[1]
        return None

    def apply(self, findings: list[dict[str, Any]], schema: dict[str, Any]) -> list[Hypothesis]:
        out: list[Hypothesis] = []
        for op in iter_operations(schema):
            if op["method"] != "GET":
                continue
            dates: dict[str, str] = {}
            steps_param: dict[str, Any] = {}
            for prm in op["params"]:
                if prm.get("in") != "query":
                    continue
                name = str(prm["name"])
                p = resolve_schema(prm.get("schema"), schema)
                fmt = p.get("format", "")
                if fmt in {"date", "date-time"}:
                    dates[name] = fmt
                elif _is_number(p) and any(t in name.lower() for t in _STEP_NAMES):
                    steps_param[name] = p.get("minimum", 1)
            pair = self._low_high(sorted(dates))
            if pair is None:
                continue
            low, high = pair
            query = dict(op["query_defaults"])
            query[low] = "1970-01-01" if dates[low] == "date" else "1970-01-01T00:00:00Z"
            query[high] = "9999-12-31" if dates[high] == "date" else "9999-12-31T23:59:59Z"
            for name, value in steps_param.items():
                query[name] = value
            method, path = op["method"], op["path"]
            out.append(
                Hypothesis(
                    id="",
                    source="rule",
                    rule_or_pattern_id=self.id,
                    field_or_param=",".join(sorted([low, high, *steps_param])),
                    claim=(
                        f"{method} {path} with the widest date range ({low}..{high})"
                        + (f" and smallest step ({', '.join(sorted(steps_param))})" if steps_param else "")
                    ),
                    endpoint=Endpoint(method, path, template=op["raw_path"]),
                    probe=Probe(kind="single", steps=[Step(method=method, path=path, query=query)]),
                    budget=Budget(max_requests=10, max_parallel=1),
                )
            )
        return out
