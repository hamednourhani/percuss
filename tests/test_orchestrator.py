"""Tests for ADR 0005 single-pick orchestrator, D14 cheap protection, D21 policy, and D22 bug paths."""

from __future__ import annotations

import argparse
import io
import json
from pathlib import Path

from percuss.cli import execute_run
from percuss.ledger import read_ledger
from percuss.orchestrator import compute_round_batches
from percuss.storage import RunStore
from tests.fake_ai import FakeAIPlanner
from tests.sample_service import SAMPLE_LIMITS_MD, SAMPLE_OPENAPI, SampleService


def test_compute_round_batches() -> None:
    assert compute_round_batches(20, 3) == [8, 6, 6]
    assert compute_round_batches(20, 1) == [20]
    assert compute_round_batches(2, 3) == [1, 1]
    assert compute_round_batches(10, 3, round_size=3) == [3, 3, 3]


def test_adr0005_cheap_sweep_policy_narrowing_and_bug_path_tree(tmp_path: Path) -> None:
    """Verify D14 cheap sweep runs first, D21 policy narrows confirmed bug, and D22 renders tree."""
    schema_path = tmp_path / "openapi.json"
    limits_path = tmp_path / "LIMITS.md"
    out_dir = tmp_path / "runs" / "s2-001"
    minimal_schema = {
        "openapi": "3.0.3",
        "paths": {
            "/items": {
                "post": {
                    "requestBody": {
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["items"],
                                    "properties": {
                                        "items": {
                                            "type": "array",
                                            "items": {"type": "object", "properties": {"sku": {"type": "string"}}},
                                        }
                                    },
                                }
                            }
                        }
                    },
                    "responses": {"200": {"description": "ok"}},
                }
            }
        },
    }
    schema_path.write_text(json.dumps(minimal_schema), encoding="utf-8")
    limits_path.write_text(SAMPLE_LIMITS_MD, encoding="utf-8")

    # Round 1 plan tries to push ai-001 ahead of baseline cheap checks.
    # D14 protects cheap baseline checks, which run first and confirm POST /items slow/error.
    # Then AIDecidesPolicy (phase='policy') receives the confirmed result + working baseline
    # and spawns a narrowing child targeting a smaller array size.
    def _policy_response(parent_id: str) -> dict:
        return {
            "decisions": [
                {
                    "parent_id": parent_id,
                    "action": "narrow_down",
                    "reason": "test smaller array size right at threshold",
                    "children": [
                        {
                            "claim": "POST /items fails with 120 items",
                            "rationale": "narrow down confirmed failure",
                            "endpoint": {"method": "POST", "path": "/items"},
                            "probe": {
                                "kind": "single",
                                "steps": [
                                    {
                                        "method": "POST",
                                        "path": "/items",
                                        "json": {"items": {"$list": {"of": {"sku": "x"}, "count": 120}}},
                                        "repeat": 5,
                                        "parallel": 1,
                                    }
                                ],
                            },
                        }
                    ],
                }
            ]
        }

    class _DynamicPolicyAI:
        def __init__(self) -> None:
            self.model = "fake-policy"
            self.calls: list[object] = []

        def propose(self, ctx: object):
            from percuss.ai_planner import AIPlanRawResponse

            self.calls.append(ctx)
            phase = getattr(ctx, "phase", "plan")
            if phase == "plan":
                return AIPlanRawResponse(
                    content=json.dumps(
                        {
                            "order": ["ai-001"],
                            "hypotheses": [
                                {
                                    "claim": "AI extra POST /items probe",
                                    "endpoint": {"method": "POST", "path": "/items"},
                                    "probe": {
                                        "kind": "single",
                                        "steps": [
                                            {"method": "POST", "path": "/items", "json": {"items": [{"sku": "a"}]}}
                                        ],
                                    },
                                }
                            ],
                        }
                    ),
                    model=self.model,
                    tokens={"input": 100, "output": 50, "total": 150},
                    cost_usd=0.001,
                    finish_reason="stop",
                )
            prompt = getattr(ctx, "prompt", "")
            # Extract first candidate parent_id from the ## Candidates JSON section
            cand_section = prompt.split("## Candidates", 1)[-1]
            cand_list = json.loads(cand_section.strip())
            parent_id = cand_list[0]["parent_id"]
            return AIPlanRawResponse(
                content=json.dumps(_policy_response(parent_id)),
                model=self.model,
                tokens={"input": 120, "output": 60, "total": 180},
                cost_usd=0.001,
                finish_reason="stop",
            )

    fake_ai = _DynamicPolicyAI()
    stderr_buf = io.StringIO()
    with SampleService(
        slow_array_threshold=100,
        error_array_threshold=500,
        slow_sleep_s=0.16,
    ) as svc:
        args = argparse.Namespace(
            schema=str(schema_path),
            limits=str(limits_path),
            url=svc.base_url,
            reset=svc.reset_cmd,
            reset_timeout=15.0,
            planner="rules+ai",
            out=str(out_dir),
            name=None,
            resume=None,
            patterns=None,
            scoring_config=None,
            deepen_policy="ai_decides",
            max_hypotheses=12,
            max_seconds=60.0,
            max_rounds=3,
            round_size=2,
            max_depth=3,
            max_children=3,
            max_ai_calls=6,
            max_unclear_retries=3,
            api_base_url=None,
            api_key_env=None,
            model=None,
        )
        rc = execute_run(args, ai_client_override=fake_ai, stderr_stream=stderr_buf)
        assert rc == 0

    phases = [getattr(c, "phase", "") for c in fake_ai.calls]
    assert phases[0] == "plan"
    assert "policy" in phases

    with RunStore(out_dir, resume=True) as store:
        traces = store.get_ai_traces()
        assert len(traces) >= 2
        assert any(t["phase"] == "policy" for t in traces)
        p_decs = store.get_policy_decisions()
        assert p_decs
        assert any(d["action"] == "narrow_down" for d in p_decs)
        results = store.get_results()
        narrow_results = [r for r in results if r.get("parent_id")]
        assert narrow_results, "Expected at least one narrowing child to execute"

    report_text = (out_dir / "report.md").read_text(encoding="utf-8")
    assert "### Bug Paths (Root to Leaf)" in report_text
    assert "`-- " in report_text
    assert "confirmed without reset" in report_text

    details_text = (out_dir / "details.md").read_text(encoding="utf-8")
    assert "## 3. Policy Decisions" in details_text
    assert "## 4. AI Traces" in details_text


def test_stage2_clamps_max_rounds_and_preserves_max_hypotheses(tmp_path: Path) -> None:
    schema_path = tmp_path / "openapi.json"
    limits_path = tmp_path / "LIMITS.md"
    out_dir = tmp_path / "runs" / "s2-cap"
    schema_path.write_text(json.dumps(SAMPLE_OPENAPI), encoding="utf-8")
    limits_path.write_text(SAMPLE_LIMITS_MD, encoding="utf-8")

    fake_ai = FakeAIPlanner({"order": [], "hypotheses": []})
    with SampleService() as svc:
        args = argparse.Namespace(
            schema=str(schema_path),
            limits=str(limits_path),
            url=svc.base_url,
            reset=svc.reset_cmd,
            reset_timeout=15.0,
            planner="rules+ai",
            out=str(out_dir),
            name=None,
            resume=None,
            patterns=None,
            scoring_config=None,
            deepen_policy="never",
            max_hypotheses=4,
            max_seconds=60.0,
            max_rounds=99,  # must clamp to 3
            round_size=None,
            max_depth=3,
            max_children=3,
            max_ai_calls=6,
            max_unclear_retries=3,
            api_base_url=None,
            api_key_env=None,
            model=None,
        )
        rc = execute_run(args, ai_client_override=fake_ai, stderr_stream=io.StringIO())
        assert rc == 0

    _, hyps, summary = read_ledger(out_dir / "ledger.jsonl")
    assert summary is not None
    assert summary["max_rounds"] == 3
    # D7: all cheap checks run exempt from max_hypotheses=4
    assert len(hyps) >= 4
