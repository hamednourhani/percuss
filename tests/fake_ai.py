"""Deterministic fake AI planner/reviewer for offline, zero-cost Stage 1 & 2 tests."""

from __future__ import annotations

import json
from typing import Any

from percuss.ai_planner import AIPlanContext, AIPlanRawResponse


class FakeAIPlanner:
    """Stub implementing AIPlannerClient without touching the network.

    Accepts either a single response (reused) or a sequence of responses returned
    in order across planning and review rounds.
    """

    def __init__(
        self,
        raw_content: str | dict[str, Any] | list[str | dict[str, Any]],
        *,
        model: str = "fake-deepseek-flash",
        tokens: dict[str, int] | None = None,
        cost_usd: float | None = 0.001,
    ) -> None:
        self.model = model
        if isinstance(raw_content, list):
            self._responses = [
                item if isinstance(item, str) else json.dumps(item) for item in raw_content
            ]
        else:
            single = raw_content if isinstance(raw_content, str) else json.dumps(raw_content)
            self._responses = [single]
        self._tokens = tokens or {"input": 320, "output": 110, "total": 430}
        self._cost_usd = cost_usd
        self.calls: list[AIPlanContext] = []

    def propose(self, ctx: AIPlanContext) -> AIPlanRawResponse:
        self.calls.append(ctx)
        idx = min(len(self.calls) - 1, len(self._responses) - 1)
        return AIPlanRawResponse(
            content=self._responses[idx],
            model=self.model,
            tokens=dict(self._tokens),
            cost_usd=self._cost_usd,
        )
