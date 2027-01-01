"""Load patterns.yaml and match starter failure patterns against OpenAPI schemas."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from percuss.models import Budget, Endpoint, Hypothesis, Probe, Step
from percuss.rules import generate_schema_findings


def default_patterns_path() -> Path:
    """Locate bundled ``patterns.yaml`` in cwd or repository root."""
    cwd_path = Path("patterns.yaml")
    if cwd_path.is_file():
        return cwd_path
    repo_path = Path(__file__).resolve().parent.parent.parent / "patterns.yaml"
    return repo_path


def load_patterns(path: str | Path | None = None) -> tuple[list[dict[str, Any]], str]:
    """Return ``(patterns_list, raw_yaml_text)`` from ``patterns.yaml``."""
    target = Path(path) if path is not None else default_patterns_path()
    raw_text = target.read_text(encoding="utf-8")
    parsed = yaml.safe_load(raw_text) or {}
    if isinstance(parsed, dict):
        items = parsed.get("patterns") or []
    elif isinstance(parsed, list):
        items = parsed
    else:
        raise ValueError(f"Invalid patterns.yaml structure in {target}")
    return [dict(item) for item in items if isinstance(item, dict)], raw_text


def _matches(match_tag: str, finding: dict[str, Any]) -> bool:
    kind = finding["kind"]
    if match_tag == "has_unbounded_array":
        return kind == "unbounded_array"
    if match_tag == "has_unbounded_object_array":
        return kind == "unbounded_array" and bool(finding.get("nested_object"))
    if match_tag == "has_unbounded_string":
        return kind == "unbounded_string"
    if match_tag == "has_unbounded_limit_number":
        return kind == "unbounded_limit_number"
    if match_tag == "has_write":
        return kind == "write"
    if match_tag == "has_unpaged_list_with_post":
        return kind == "unpaged_list" and finding.get("post_path") is not None
    return False


def generate_pattern_hypotheses(
    schema: dict[str, Any],
    patterns: list[dict[str, Any]],
) -> list[Hypothesis]:
    """Match loaded failure patterns against an OpenAPI schema."""
    findings = generate_schema_findings(schema)
    hypotheses: list[Hypothesis] = []
    idx = 1

    for pattern in patterns:
        p_id = str(pattern.get("id", f"pattern-{idx}"))
        match_tag = str(pattern.get("match", ""))
        probe_kind = str(pattern.get("probe_kind", "single"))
        params = dict(pattern.get("default_params") or {})
        claim_tpl = str(pattern.get("claim_template", "{method} {path} ({pattern_id})"))

        for f in findings:
            if not _matches(match_tag, f):
                continue
            method = f["method"]
            path = f["path"]
            field_name = f["field"]
            hyp_id = f"pattern-{idx:03d}"

            fmt_ctx = {
                "method": method,
                "path": path,
                "field": field_name,
                "pattern_id": p_id,
                "parallel": params.get("parallel", 20),
                "setup_repeat": params.get("setup_repeat", 500),
            }
            claim = claim_tpl.format(**fmt_ctx)

            if probe_kind == "ramp":
                sizes = [int(s) for s in params.get("ramp_sizes", [10, 100, 1000, 10000])]
                probe = Probe(
                    kind="ramp",
                    steps=[Step(method=method, path=path, query=f["query"], json=f["json"])],
                    ramp_sizes=sizes,
                )
                budget = Budget(max_requests=50, max_parallel=1)
            elif probe_kind == "burst":
                repeat = int(params.get("repeat", 20))
                parallel = int(params.get("parallel", 20))
                probe = Probe(
                    kind="burst",
                    steps=[
                        Step(
                            method=method,
                            path=path,
                            query=f["query"],
                            json=f["json"],
                            repeat=repeat,
                            parallel=parallel,
                        )
                    ],
                )
                budget = Budget(max_requests=repeat + 5, max_parallel=parallel)
            elif probe_kind == "sequence" and f.get("post_path") is not None:
                setup_repeat = int(params.get("setup_repeat", 500))
                setup_parallel = int(params.get("setup_parallel", 5))
                probe = Probe(
                    kind="sequence",
                    steps=[
                        Step(
                            method="POST",
                            path=f["post_path"],
                            json=f["post_json"] or {},
                            repeat=setup_repeat,
                            parallel=setup_parallel,
                        ),
                        Step(method="GET", path=path, query=f["query"]),
                    ],
                )
                budget = Budget(max_requests=setup_repeat + 20, max_parallel=setup_parallel)
            else:
                probe = Probe(
                    kind="single",
                    steps=[Step(method=method, path=path, query=f["query"], json=f["json"])],
                )
                budget = Budget(max_requests=10, max_parallel=1)

            hypotheses.append(
                Hypothesis(
                    id=hyp_id,
                    source="pattern",
                    rule_or_pattern_id=p_id,
                    field_or_param=field_name,
                    claim=claim,
                    endpoint=Endpoint(method, path, template=f.get("raw_path", "")),
                    probe=probe,
                    budget=budget,
                )
            )
            idx += 1

    return hypotheses
