"""Component-nested YAML configuration loader for Percuss (ADR 0009 / D7).

Loads bundled ``percuss.yaml`` defaults, deep-merges ``./percuss.yaml`` and an
optional ``--config`` override file, rejects unknown sections or keys, and exposes plain frozen
dataclasses. Real blast-radius safety ceilings remain strictly in ``safety.py``.
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from percuss.scoring.registry import ScoringConfig

_KNOWN_SECTIONS = frozenset({"planning", "runner", "deepening", "ai", "fixture_repair", "scoring", "rules"})
_SECTION_KEYS: dict[str, frozenset[str]] = {
    "planning": frozenset(
        {"max_hypotheses", "max_rounds", "round_size", "cheap_max_planned_requests", "heavy_time_reserve_fraction"}
    ),
    "runner": frozenset({"max_seconds", "reset_timeout_s", "max_unclear_retries"}),
    "deepening": frozenset({"policy", "max_depth", "max_children_per_idea", "child_time_fraction"}),
    "ai": frozenset({"max_calls_per_part", "timeout_s", "temperature"}),
    "fixture_repair": frozenset({"enabled", "max_setup_steps"}),
    "scoring": frozenset({"strange_slow_fraction", "weights", "enabled"}),
    "rules": frozenset({"enabled", "settings"}),
}
_VALID_POLICIES = frozenset({"never", "fixed_depth", "ai_decides"})


@dataclass(frozen=True)
class PlanningConfig:
    max_hypotheses: int = 20
    max_rounds: int = 3
    round_size: int | None = None
    cheap_max_planned_requests: int = 250
    heavy_time_reserve_fraction: float = 0.0


@dataclass(frozen=True)
class RunnerConfig:
    max_seconds: float = 600.0
    reset_timeout_s: float = 60.0
    max_unclear_retries: int = 3


@dataclass(frozen=True)
class DeepeningConfig:
    policy: str | None = None
    max_depth: int = 3
    max_children_per_idea: int = 3
    child_time_fraction: float = 1.0 / 3.0


@dataclass(frozen=True)
class AIConfig:
    max_calls_per_part: int = 6
    timeout_s: float = 90.0
    temperature: float = 0.2


@dataclass(frozen=True)
class FixtureRepairConfig:
    enabled: bool = True
    max_setup_steps: int = 2


@dataclass(frozen=True)
class RulesConfig:
    enabled: dict[str, bool] = field(default_factory=dict)
    settings: dict[str, dict[str, Any]] = field(default_factory=dict)


@dataclass(frozen=True)
class PercussConfig:
    planning: PlanningConfig = field(default_factory=PlanningConfig)
    runner: RunnerConfig = field(default_factory=RunnerConfig)
    deepening: DeepeningConfig = field(default_factory=DeepeningConfig)
    ai: AIConfig = field(default_factory=AIConfig)
    fixture_repair: FixtureRepairConfig = field(default_factory=FixtureRepairConfig)
    scoring: ScoringConfig = field(default_factory=ScoringConfig)
    rules: RulesConfig = field(default_factory=RulesConfig)

    def to_dict(self) -> dict[str, Any]:
        return {
            "planning": {
                "max_hypotheses": int(self.planning.max_hypotheses),
                "max_rounds": int(self.planning.max_rounds),
                "round_size": self.planning.round_size,
                "cheap_max_planned_requests": int(self.planning.cheap_max_planned_requests),
                "heavy_time_reserve_fraction": float(self.planning.heavy_time_reserve_fraction),
            },
            "runner": {
                "max_seconds": float(self.runner.max_seconds),
                "reset_timeout_s": float(self.runner.reset_timeout_s),
                "max_unclear_retries": int(self.runner.max_unclear_retries),
            },
            "deepening": {
                "policy": self.deepening.policy,
                "max_depth": int(self.deepening.max_depth),
                "max_children_per_idea": int(self.deepening.max_children_per_idea),
                "child_time_fraction": float(self.deepening.child_time_fraction),
            },
            "ai": {
                "max_calls_per_part": int(self.ai.max_calls_per_part),
                "timeout_s": float(self.ai.timeout_s),
                "temperature": float(self.ai.temperature),
            },
            "fixture_repair": {
                "enabled": bool(self.fixture_repair.enabled),
                "max_setup_steps": int(self.fixture_repair.max_setup_steps),
            },
            "scoring": {
                "strange_slow_fraction": float(self.scoring.strange_slow_fraction),
                "weights": dict(self.scoring.weights),
                "enabled": dict(self.scoring.enabled),
            },
            "rules": {
                "enabled": dict(self.rules.enabled),
                "settings": copy.deepcopy(self.rules.settings),
            },
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PercussConfig:
        _validate_config_dict(data, source="config dict")
        p = data.get("planning") or {}
        r = data.get("runner") or {}
        d = data.get("deepening") or {}
        a = data.get("ai") or {}
        f = data.get("fixture_repair") or {}
        s = data.get("scoring") or {}
        rl = data.get("rules") or {}

        max_hypotheses = int(p.get("max_hypotheses", 20))
        if max_hypotheses < 1:
            raise ValueError(f"planning.max_hypotheses must be >= 1, got {max_hypotheses}")
        max_rounds = int(p.get("max_rounds", 3))
        if max_rounds < 1:
            raise ValueError(f"planning.max_rounds must be >= 1, got {max_rounds}")
        raw_round_size = p.get("round_size", None)
        round_size = int(raw_round_size) if raw_round_size is not None else None
        if round_size is not None and round_size < 1:
            raise ValueError(f"planning.round_size must be >= 1 or null, got {round_size}")
        cheap_max = int(p.get("cheap_max_planned_requests", 250))
        if cheap_max < 1:
            raise ValueError(f"planning.cheap_max_planned_requests must be >= 1, got {cheap_max}")
        heavy_reserve = float(p.get("heavy_time_reserve_fraction", 0.0))
        if not (0.0 <= heavy_reserve <= 0.8):
            raise ValueError(
                f"planning.heavy_time_reserve_fraction must be in [0.0, 0.8], got {heavy_reserve}"
            )

        max_seconds = float(r.get("max_seconds", 600.0))
        if max_seconds <= 0:
            raise ValueError(f"runner.max_seconds must be > 0, got {max_seconds}")
        reset_timeout_s = float(r.get("reset_timeout_s", 60.0))
        if reset_timeout_s <= 0:
            raise ValueError(f"runner.reset_timeout_s must be > 0, got {reset_timeout_s}")
        max_unclear_retries = int(r.get("max_unclear_retries", 3))
        if max_unclear_retries < 0:
            raise ValueError(f"runner.max_unclear_retries must be >= 0, got {max_unclear_retries}")

        policy = d.get("policy", None)
        if policy is not None:
            policy = str(policy)
            if policy not in _VALID_POLICIES:
                raise ValueError(
                    f"deepening.policy must be one of {sorted(_VALID_POLICIES)} or null, got {policy!r}"
                )
        max_depth = int(d.get("max_depth", 3))
        if max_depth < 1:
            raise ValueError(f"deepening.max_depth must be >= 1, got {max_depth}")
        max_children = int(d.get("max_children_per_idea", 3))
        if max_children < 1:
            raise ValueError(f"deepening.max_children_per_idea must be >= 1, got {max_children}")
        child_frac = float(d.get("child_time_fraction", 1.0 / 3.0))
        if not (0.0 <= child_frac <= 1.0):
            raise ValueError(f"deepening.child_time_fraction must be in [0.0, 1.0], got {child_frac}")

        max_calls = int(a.get("max_calls_per_part", 6))
        if max_calls < 0:
            raise ValueError(f"ai.max_calls_per_part must be >= 0, got {max_calls}")
        ai_timeout_s = float(a.get("timeout_s", 90.0))
        if ai_timeout_s <= 0:
            raise ValueError(f"ai.timeout_s must be > 0, got {ai_timeout_s}")
        temperature = float(a.get("temperature", 0.2))
        if not (0.0 <= temperature <= 2.0):
            raise ValueError(f"ai.temperature must be in [0.0, 2.0], got {temperature}")

        fr_enabled = bool(f.get("enabled", True))
        fr_max_setup = int(f.get("max_setup_steps", 2))
        if fr_max_setup < 0:
            raise ValueError(f"fixture_repair.max_setup_steps must be >= 0, got {fr_max_setup}")

        scoring_cfg = ScoringConfig(
            weights={str(k): float(v) for k, v in (s.get("weights") or {}).items()},
            enabled={str(k): bool(v) for k, v in (s.get("enabled") or {}).items()},
            strange_slow_fraction=float(s.get("strange_slow_fraction", 0.70)),
        )
        raw_rl_enabled = rl.get("enabled") or {}
        if not isinstance(raw_rl_enabled, dict):
            raise ValueError("rules.enabled must be a mapping/object")
        raw_rl_settings = rl.get("settings") or {}
        if not isinstance(raw_rl_settings, dict):
            raise ValueError("rules.settings must be a mapping/object")
        rl_settings: dict[str, dict[str, Any]] = {}
        for rk, rv in raw_rl_settings.items():
            if rv is None:
                continue
            if not isinstance(rv, dict):
                raise ValueError(f"rules.settings.{rk} must be a mapping/object")
            rl_settings[str(rk)] = copy.deepcopy(rv)
        rules_cfg = RulesConfig(
            enabled={str(k): bool(v) for k, v in raw_rl_enabled.items()},
            settings=rl_settings,
        )

        return cls(
            planning=PlanningConfig(
                max_hypotheses=max_hypotheses,
                max_rounds=max_rounds,
                round_size=round_size,
                cheap_max_planned_requests=cheap_max,
                heavy_time_reserve_fraction=heavy_reserve,
            ),
            runner=RunnerConfig(
                max_seconds=max_seconds,
                reset_timeout_s=reset_timeout_s,
                max_unclear_retries=max_unclear_retries,
            ),
            deepening=DeepeningConfig(
                policy=policy,
                max_depth=max_depth,
                max_children_per_idea=max_children,
                child_time_fraction=child_frac,
            ),
            ai=AIConfig(
                max_calls_per_part=max_calls,
                timeout_s=ai_timeout_s,
                temperature=temperature,
            ),
            fixture_repair=FixtureRepairConfig(
                enabled=fr_enabled,
                max_setup_steps=fr_max_setup,
            ),
            scoring=scoring_cfg,
            rules=rules_cfg,
        )


def _validate_config_dict(data: Any, *, source: str) -> None:
    if not isinstance(data, dict):
        raise ValueError(f"Config {source} must be a mapping/object")
    unknown_sections = sorted(set(data.keys()) - _KNOWN_SECTIONS)
    if unknown_sections:
        raise ValueError(
            f"Unknown config section(s) in {source}: {unknown_sections}; "
            f"allowed: {sorted(_KNOWN_SECTIONS)}"
        )
    for section, val in data.items():
        if val is None:
            continue
        if not isinstance(val, dict):
            raise ValueError(f"Config section '{section}' in {source} must be a mapping/object")
        allowed = _SECTION_KEYS[section]
        unknown_keys = sorted(set(val.keys()) - allowed)
        if unknown_keys:
            raise ValueError(
                f"Unknown key(s) in section '{section}' ({source}): {unknown_keys}; "
                f"allowed: {sorted(allowed)}"
            )


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    for key, val in override.items():
        if isinstance(val, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], val)
        else:
            merged[key] = copy.deepcopy(val)
    return merged


def _read_mapping_file(path: Path) -> dict[str, Any]:
    raw_text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        parsed = json.loads(raw_text)
    else:
        parsed = yaml.safe_load(raw_text) or {}
    _validate_config_dict(parsed, source=str(path))
    return parsed


def default_config_path() -> Path:
    """Return the ``percuss.yaml`` shipped inside the package."""
    return Path(__file__).resolve().parent / "defaults" / "percuss.yaml"


def local_config_path() -> Path | None:
    """Return ``./percuss.yaml`` if the current folder has one."""
    path = Path("percuss.yaml")
    return path if path.is_file() else None


def load_config(path: str | Path | None = None) -> PercussConfig:
    """Layer configs: bundled defaults, then ``./percuss.yaml``, then ``path`` (ADR 0022)."""
    base_data = _deep_merge(PercussConfig().to_dict(), _read_mapping_file(default_config_path()))
    local = local_config_path()
    if local is not None:
        base_data = _deep_merge(base_data, _read_mapping_file(local))
    if path is not None:
        override_path = Path(path)
        if not override_path.is_file():
            raise FileNotFoundError(f"Config file not found: {override_path}")
        base_data = _deep_merge(base_data, _read_mapping_file(override_path))
    return PercussConfig.from_dict(base_data)
