"""Reference-array rule using D10 save_collect (BL-22, BL-30 / ADR 0013, ADR 0016)."""

from __future__ import annotations

import copy
import re
from typing import Any

from percuss.models import Budget, Endpoint, Hypothesis, Probe, Step
from percuss.rules.openapi import iter_operations, resolve_schema, response_id_pointer, synthesize_sample

_ID_ARRAY_SUFFIX_RE = re.compile(r"^(.*?)(?:_ids|Ids)$")
_SINGLE_ID_SUFFIX_RE = re.compile(r"^(.*?)(?:_id|Id)$")
_UNIQUE_KEYS = frozenset({"name", "title", "key", "code", "email"})


def _creator_matches_stem(raw_path: str, stem: str) -> bool:
    if not stem:
        return False
    stem_l = stem.lower()
    segments = [seg.lower() for seg in raw_path.strip("/").split("/") if seg and not seg.startswith("{")]
    for seg in segments:
        if stem_l in seg or (seg.endswith("s") and seg[:-1] == stem_l) or (stem_l.endswith("s") and stem_l[:-1] in seg):
            return True
    return False


def _allows_large_reference_array(prop: dict[str, Any]) -> int | None:
    """Return ``None`` if unbounded, positive ``maxItems`` if >= 20, or ``-1`` if disallowed."""
    if prop.get("type") != "array":
        return -1
    max_items = prop.get("maxItems")
    if max_items is None:
        return None
    if isinstance(max_items, int) and not isinstance(max_items, bool) and max_items >= 20:
        return max_items
    return -1


def _find_object_id_field(item_schema: dict[str, Any], schema: dict[str, Any]) -> tuple[str, str] | None:
    """Return ``(id_field_name, stem)`` if an object item schema has a ``*_id`` / ``*Id`` property."""
    props = item_schema.get("properties") or {}
    if not isinstance(props, dict):
        return None
    for fname in sorted(props):
        m = _SINGLE_ID_SUFFIX_RE.match(str(fname))
        if m and m.group(1):
            p = resolve_schema(props[fname], schema)
            if p.get("type") in {"string", "integer", None}:
                return str(fname), m.group(1)
    return None


class ReferenceArrayRule:
    """Seed real IDs via save_collect and send them to ID arrays or nested ``*_id`` object arrays (BL-22, BL-30)."""

    id = "reference-array"
    category = "arrays"

    def __init__(
        self,
        *,
        seed_counts: tuple[int, ...] = (50, 1050),
        setup_parallel: int = 10,
        seed_count: int | None = None,
        include_repeat_id_ramp: bool = True,
        ramp_sizes: tuple[int, ...] = (100, 1000, 5000, 10000),
    ) -> None:
        if seed_count is not None:
            self.seed_counts: tuple[int, ...] = (max(2, int(seed_count)),)
        else:
            counts = [max(2, int(c)) for c in seed_counts if int(c) >= 2]
            self.seed_counts = tuple(counts) if counts else (50,)
        self.setup_parallel = max(1, min(20, int(setup_parallel)))
        self.include_repeat_id_ramp = bool(include_repeat_id_ramp)
        rs = [max(2, int(s)) for s in ramp_sizes if int(s) >= 2]
        self.ramp_sizes = tuple(rs) if rs else (100, 1000, 5000, 10000)

    def with_settings(self, settings: dict[str, Any]) -> ReferenceArrayRule:
        if "seed_counts" in settings and isinstance(settings["seed_counts"], (list, tuple)):
            counts = tuple(int(c) for c in settings["seed_counts"])
        elif "seed_count" in settings:
            counts = (int(settings["seed_count"]),)
        else:
            counts = self.seed_counts
        raw_ramp = settings.get("ramp_sizes", self.ramp_sizes)
        rs = tuple(int(s) for s in raw_ramp) if isinstance(raw_ramp, (list, tuple)) else self.ramp_sizes
        return ReferenceArrayRule(
            seed_counts=counts,
            setup_parallel=int(settings.get("setup_parallel", self.setup_parallel)),
            include_repeat_id_ramp=bool(settings.get("include_repeat_id_ramp", self.include_repeat_id_ramp)),
            ramp_sizes=rs,
        )

    def apply(self, findings: list[dict[str, Any]], schema: dict[str, Any]) -> list[Hypothesis]:
        ops = iter_operations(schema)
        creators = [o for o in ops if o["method"] == "POST" and "{" not in o["raw_path"]]
        out: list[Hypothesis] = []
        for op in ops:
            if op["method"] not in {"POST", "PUT", "PATCH"} or "{" in op["raw_path"]:
                continue
            body_schema = op.get("body_schema") or {}
            props = body_schema.get("properties") or {}
            if not isinstance(props, dict):
                continue
            for field_name, raw_prop in sorted(props.items()):
                prop = resolve_schema(raw_prop, schema)
                max_items = _allows_large_reference_array(prop)
                if max_items == -1:
                    continue

                item_schema = resolve_schema(prop.get("items") or {"type": "string"}, schema)
                nested_obj_id: tuple[str, str] | None = None
                stem = ""
                m = _ID_ARRAY_SUFFIX_RE.match(str(field_name))
                if item_schema.get("type") == "object" or "properties" in item_schema:
                    nested_obj_id = _find_object_id_field(item_schema, schema)
                    if nested_obj_id is not None:
                        stem = nested_obj_id[1]
                elif m and m.group(1):
                    stem = m.group(1)
                elif item_schema.get("type") in {"string", "integer"} and any(
                    _creator_matches_stem(c["raw_path"], str(field_name))
                    for c in creators
                    if c["raw_path"] != op["raw_path"]
                ):
                    stem = str(field_name)
                if not stem:
                    continue

                matched = [
                    c for c in sorted(creators, key=lambda x: x["raw_path"])
                    if c["raw_path"] != op["raw_path"] and _creator_matches_stem(c["raw_path"], stem)
                ]
                if not matched:
                    continue

                eff_counts: list[int] = []
                for raw_cnt in self.seed_counts:
                    eff = min(raw_cnt, max_items) if max_items is not None else raw_cnt
                    if eff >= 2 and eff not in eff_counts:
                        eff_counts.append(eff)

                # Cap at <= 2 matching creators per target field to avoid hypothesis explosion
                for creator in matched[:2]:
                    pointer = response_id_pointer(creator["op"], schema)
                    seed_body = copy.deepcopy(creator["base_body"])
                    for k, v in list(seed_body.items()):
                        if isinstance(v, str) and k in _UNIQUE_KEYS:
                            seed_body[k] = "u-{i}@example.com" if k == "email" else "item-{i}"
                    for eff_count in eff_counts:
                        setup = [
                            Step(
                                method="POST",
                                path=creator["path"],
                                query=dict(creator["query_defaults"]),
                                json=seed_body,
                                repeat=eff_count,
                                parallel=min(self.setup_parallel, eff_count),
                                save_collect={"ref_ids": pointer},
                            )
                        ]
                        target_body = copy.deepcopy(op["base_body"])
                        if nested_obj_id is not None:
                            sample_item = synthesize_sample(item_schema, schema)
                            if not isinstance(sample_item, dict):
                                sample_item = {}
                            sample_item[nested_obj_id[0]] = "{ref_ids[j]}"
                            target_body[field_name] = {"$list": {"of": sample_item, "count": eff_count}}
                        else:
                            target_body[field_name] = "{ref_ids}"
                        out.append(
                            Hypothesis(
                                id="",
                                source="rule",
                                rule_or_pattern_id=self.id,
                                field_or_param=str(field_name),
                                claim=(
                                    f"{op['method']} {op['path']} with {eff_count} real distinct "
                                    f"'{field_name}' seeded from {creator['path']}"
                                ),
                                endpoint=Endpoint(op["method"], op["path"], template=op["raw_path"]),
                                probe=Probe(
                                    kind="single",
                                    setup=setup,
                                    steps=[
                                        Step(
                                            method=op["method"],
                                            path=op["path"],
                                            query=dict(op["query_defaults"]),
                                            json=target_body,
                                        )
                                    ],
                                ),
                                budget=Budget(max_requests=min(2000, eff_count + 20), max_parallel=self.setup_parallel),
                            )
                        )

                    # BL-30: cheap 1-ID setup + large ramp probe (up to 10k / maxItems)
                    if self.include_repeat_id_ramp:
                        if max_items is not None:
                            r_sizes = sorted({s for s in self.ramp_sizes if s <= max_items} | {max_items})
                        else:
                            r_sizes = list(self.ramp_sizes)
                        ramp_setup = [
                            Step(
                                method="POST",
                                path=creator["path"],
                                query=dict(creator["query_defaults"]),
                                json=seed_body,
                                repeat=1,
                                parallel=1,
                                save={"ref_id": pointer},
                            )
                        ]
                        ramp_body = copy.deepcopy(op["base_body"])
                        if nested_obj_id is not None:
                            sample_item = synthesize_sample(item_schema, schema)
                            if not isinstance(sample_item, dict):
                                sample_item = {}
                            sample_item[nested_obj_id[0]] = "{ref_id}"
                            ramp_body[field_name] = {"$list": {"of": sample_item, "count": "{n}"}}
                        else:
                            ramp_body[field_name] = {"$list": {"of": "{ref_id}", "count": "{n}"}}
                        out.append(
                            Hypothesis(
                                id="",
                                source="rule",
                                rule_or_pattern_id=self.id,
                                field_or_param=str(field_name),
                                claim=(
                                    f"{op['method']} {op['path']} real-ID '{field_name}' ramp "
                                    f"up to {r_sizes[-1]} items (seeded from {creator['path']})"
                                ),
                                endpoint=Endpoint(op["method"], op["path"], template=op["raw_path"]),
                                probe=Probe(
                                    kind="ramp",
                                    setup=ramp_setup,
                                    steps=[
                                        Step(
                                            method=op["method"],
                                            path=op["path"],
                                            query=dict(op["query_defaults"]),
                                            json=ramp_body,
                                        )
                                    ],
                                    ramp_sizes=r_sizes,
                                ),
                                budget=Budget(max_requests=50, max_parallel=1),
                            )
                        )
        return out
