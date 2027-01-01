"""Deep pagination and query latency scaling rules (BL-9)."""

from __future__ import annotations

from typing import Any

from percuss.models import Budget, Endpoint, Hypothesis, Probe, Step
from percuss.rules.openapi import iter_operations, param_info

_OFFSET_NAMES = {"offset": [1000, 100000, 10000000], "skip": [1000, 100000, 10000000], "page": [100, 10000, 1000000]}


class DeepPaginationRule:
    id = "deep-pagination"
    category = "pagination"

    def __init__(
        self,
        *,
        seed_count: int = 200,
        offset_sizes: tuple[int, ...] | None = None,
    ) -> None:
        self.seed_count = max(1, int(seed_count))
        self.offset_sizes = tuple(int(x) for x in offset_sizes) if offset_sizes else None

    def with_settings(self, settings: dict[str, Any]) -> DeepPaginationRule:
        raw_sizes = settings.get("offset_sizes")
        parsed_sizes = (
            tuple(int(x) for x in raw_sizes)
            if isinstance(raw_sizes, (list, tuple)) and raw_sizes
            else self.offset_sizes
        )
        return DeepPaginationRule(
            seed_count=int(settings.get("seed_count", self.seed_count)),
            offset_sizes=parsed_sizes,
        )

    def apply(self, findings: list[dict[str, Any]], schema: dict[str, Any]) -> list[Hypothesis]:
        ops = iter_operations(schema)
        posts_by_path = {o["raw_path"]: o for o in ops if o["method"] == "POST"}
        out: list[Hypothesis] = []
        for op in ops:
            if op["method"] != "GET":
                continue
            for name, default_sizes in _OFFSET_NAMES.items():
                info = param_info(op["params"], name, "query", schema)
                if info is None or info.get("type") not in {"integer", "number"}:
                    continue
                sizes = list(self.offset_sizes) if (self.offset_sizes and name in {"offset", "skip"}) else default_sizes
                query = dict(op["query_defaults"])
                limit_info = param_info(op["params"], "limit", "query", schema)
                if limit_info is not None:
                    query["limit"] = limit_info.get("maximum", 100)
                query[name] = "{n}"
                method, path = op["method"], op["path"]
                out.append(
                    Hypothesis(
                        id="",
                        source="rule",
                        rule_or_pattern_id=self.id,
                        field_or_param=name,
                        claim=f"{method} {path} deep '{name}' with limit at its legal maximum",
                        endpoint=Endpoint(method, path, template=op["raw_path"]),
                        probe=Probe(kind="ramp", steps=[Step(method=method, path=path, query=query)], ramp_sizes=sizes),
                        budget=Budget(max_requests=50, max_parallel=1),
                    )
                )
                post = posts_by_path.get(op["raw_path"])
                if post is not None:
                    body = dict(post["base_body"])
                    for key, val in list(body.items()):
                        if isinstance(val, str) and key in {"name", "title", "key", "code"}:
                            body[key] = "item-{i}"
                    deep = dict(op["query_defaults"])
                    if limit_info is not None:
                        deep["limit"] = limit_info.get("maximum", 100)
                    deep[name] = min(150, max(1, self.seed_count - 1))
                    out.append(
                        Hypothesis(
                            id="",
                            source="rule",
                            rule_or_pattern_id=self.id,
                            field_or_param=f"{name}+grow",
                            claim=f"{method} {path} paged deep after growing the collection",
                            endpoint=Endpoint(method, path, template=op["raw_path"]),
                            probe=Probe(
                                kind="sequence",
                                steps=[
                                    Step(method="POST", path=post["path"], query=post["query_defaults"], json=body, repeat=self.seed_count, parallel=5),
                                    Step(method=method, path=path, query=deep),
                                ],
                            ),
                            budget=Budget(max_requests=self.seed_count + 50, max_parallel=5),
                        )
                    )
                break
        return out
