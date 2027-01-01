"""Registry, YAML/JSON config loader, and picker for extendable scoring (D12)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

import yaml

from percuss.events import utc_now_iso
from percuss.models import Hypothesis, ScoreBreakdown, ScorePart
from percuss.scoring.base import ScoreCombiner, ScoreComponent, ScoringState, weighted_sum_combiner
from percuss.scoring.builtins import ChanceScore, CostScore, NewnessScore


@dataclass
class ScoringConfig:
    """Externalizable weights and enable flags for scoring components (D12)."""

    weights: dict[str, float] = field(default_factory=dict)
    enabled: dict[str, bool] = field(default_factory=dict)
    strange_slow_fraction: float = 0.70

    def weight_for(self, name: str) -> float:
        return float(self.weights.get(name, 1.0))

    def is_enabled(self, name: str) -> bool:
        return bool(self.enabled.get(name, True))

    @classmethod
    def from_file(cls, path: str | Path) -> ScoringConfig:
        p = Path(path)
        raw = p.read_text(encoding="utf-8")
        if p.suffix.lower() in {".yaml", ".yml"}:
            data = yaml.safe_load(raw) or {}
        else:
            data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError(f"Scoring config must be an object: {p}")
        weights: dict[str, float] = {}
        enabled: dict[str, bool] = {}
        raw_scores = data.get("scores")
        if isinstance(raw_scores, dict):
            for name, cfg in raw_scores.items():
                if isinstance(cfg, dict):
                    if "weight" in cfg:
                        weights[str(name)] = float(cfg["weight"])
                    if "enabled" in cfg:
                        enabled[str(name)] = bool(cfg["enabled"])
                elif isinstance(cfg, (int, float)):
                    weights[str(name)] = float(cfg)
        if isinstance(data.get("weights"), dict):
            for name, val in data["weights"].items():
                weights[str(name)] = float(val)
        if isinstance(data.get("enabled"), dict):
            for name, val in data["enabled"].items():
                enabled[str(name)] = bool(val)
        frac = float(data.get("strange_slow_fraction", 0.70))
        return cls(weights=weights, enabled=enabled, strange_slow_fraction=max(0.1, min(1.0, frac)))


class ScoreRegistry:
    """Holds ScoreComponent plugins, applies weights/combiner, and picks the next idea."""

    def __init__(
        self,
        components: Sequence[ScoreComponent] | None = None,
        *,
        combiner: ScoreCombiner = weighted_sum_combiner,
        config: ScoringConfig | None = None,
    ) -> None:
        self._components: list[ScoreComponent] = list(components or [])
        self._combiner = combiner
        self.config = config or ScoringConfig()

    def register(self, component: ScoreComponent) -> None:
        self._components = [c for c in self._components if c.name != component.name]
        self._components.append(component)

    @property
    def component_names(self) -> list[str]:
        return [c.name for c in self._components]

    def score_idea(self, idea: Hypothesis, state: ScoringState) -> ScoreBreakdown:
        parts: list[ScorePart] = []
        for comp in self._components:
            if not self.config.is_enabled(comp.name):
                continue
            raw_val, reason = comp.score(idea, state)
            clamped = max(1, min(5, int(raw_val)))
            weight = self.config.weight_for(comp.name)
            parts.append(ScorePart(name=comp.name, value=clamped, weight=weight, reason=str(reason)))
        total = self._combiner(parts)
        return ScoreBreakdown(total=total, parts=parts, computed_at=utc_now_iso())

    def pick_next(
        self,
        waiting: Sequence[Hypothesis],
        state: ScoringState,
        tie_order: dict[str, int] | None = None,
    ) -> tuple[Hypothesis, ScoreBreakdown, dict[str, ScoreBreakdown]]:
        """Score every waiting idea and return ``(best, best_breakdown, all_breakdowns)``."""
        if not waiting:
            raise ValueError("Cannot pick from an empty waiting queue")
        order = tie_order or {}
        breakdowns: dict[str, ScoreBreakdown] = {}
        best_idx = 0
        best_key: tuple[float, int] | None = None

        for idx, idea in enumerate(waiting):
            bd = self.score_idea(idea, state)
            breakdowns[idea.id] = bd
            key = (-bd.total, order.get(idea.id, idx))
            if best_key is None or key < best_key:
                best_key = key
                best_idx = idx

        chosen = waiting[best_idx]
        return chosen, breakdowns[chosen.id], breakdowns


def build_default_score_registry(config: ScoringConfig | None = None) -> ScoreRegistry:
    return ScoreRegistry(
        components=[ChanceScore(), CostScore(), NewnessScore()],
        combiner=weighted_sum_combiner,
        config=config,
    )


DEFAULT_SCORE_REGISTRY = build_default_score_registry()
