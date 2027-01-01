"""Tests for D7 component-nested percuss.yaml config (ADR 0009)."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
import yaml

from percuss.cli import _build_parser, execute_run
from percuss.config import PercussConfig, load_config
from percuss.patterns import load_patterns
from percuss.safety import HARD_LIMITS
from percuss.storage import RunStore
from tests.sample_service import SAMPLE_LIMITS_MD, SAMPLE_OPENAPI, SampleService


def test_load_bundled_percuss_yaml() -> None:
    cfg = load_config(None)
    assert cfg.planning.max_hypotheses == 20
    assert cfg.planning.max_rounds == 3
    assert cfg.planning.cheap_max_planned_requests == 250
    assert cfg.runner.max_seconds == 600.0
    assert cfg.runner.reset_timeout_s == 60.0
    assert cfg.runner.max_unclear_retries == 3
    assert cfg.deepening.max_depth == 3
    assert cfg.deepening.max_children_per_idea == 3
    assert abs(cfg.deepening.child_time_fraction - 0.3333) < 0.001
    assert cfg.ai.max_calls_per_part == 6
    assert cfg.ai.timeout_s == 90.0
    assert cfg.ai.temperature == 0.2
    assert cfg.fixture_repair.enabled is True
    assert cfg.fixture_repair.max_setup_steps == 2
    assert cfg.scoring.strange_slow_fraction == 0.70
    assert cfg.scoring.weights["chance"] == 1.0
    assert cfg.rules.enabled["wildcard-search"] is True
    assert cfg.rules.settings["wildcard-search"]["seed_count"] == 20


def test_partial_config_override_merges_cleanly(tmp_path: Path) -> None:
    override_path = tmp_path / "custom.yaml"
    override_path.write_text(
        yaml.safe_dump(
            {
                "planning": {"max_hypotheses": 45},
                "fixture_repair": {"enabled": False},
                "scoring": {"weights": {"cost": 2.5}},
            }
        ),
        encoding="utf-8",
    )
    cfg = load_config(override_path)
    assert cfg.planning.max_hypotheses == 45
    # Untouched keys keep bundled defaults
    assert cfg.planning.max_rounds == 3
    assert cfg.fixture_repair.enabled is False
    assert cfg.fixture_repair.max_setup_steps == 2
    assert cfg.scoring.weights["cost"] == 2.5
    assert cfg.scoring.weights["chance"] == 1.0


def test_unknown_config_key_raises(tmp_path: Path) -> None:
    bad_section = tmp_path / "bad_section.yaml"
    bad_section.write_text("bogus:\n  x: 1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Unknown config section"):
        load_config(bad_section)

    bad_key = tmp_path / "bad_key.yaml"
    bad_key.write_text("planning:\n  unknown_field: 10\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Unknown key"):
        load_config(bad_key)


def test_config_roundtrip_dict() -> None:
    cfg = load_config(None)
    assert PercussConfig.from_dict(cfg.to_dict()) == cfg


def test_cli_respects_config_and_allows_over_20_hypotheses(tmp_path: Path) -> None:
    schema_path = tmp_path / "openapi.json"
    limits_path = tmp_path / "LIMITS.md"
    cfg_path = tmp_path / "cfg.yaml"
    schema_path.write_text(json.dumps(SAMPLE_OPENAPI), encoding="utf-8")
    limits_path.write_text(SAMPLE_LIMITS_MD, encoding="utf-8")
    cfg_path.write_text(
        yaml.safe_dump(
            {
                "planning": {"max_hypotheses": 40},
                "runner": {"max_seconds": 9999.0},
            }
        ),
        encoding="utf-8",
    )

    with SampleService() as svc:
        # 1. Config value 40 is honored (no longer clamped to 20); max_seconds still clamped to HARD_LIMITS
        run1 = tmp_path / "run1"
        args1 = _build_parser().parse_args(
            [
                "run",
                "--schema",
                str(schema_path),
                "--limits",
                str(limits_path),
                "--url",
                svc.base_url,
                "--reset",
                svc.reset_cmd,
                "--config",
                str(cfg_path),
                "--out",
                str(run1),
            ]
        )
        assert execute_run(args1, stderr_stream=io.StringIO()) == 0
        with RunStore(run1, resume=True) as store:
            settings1 = store.get_run_meta()["settings"]
        assert settings1["max_hypotheses"] == 40
        assert settings1["max_seconds"] == HARD_LIMITS.max_run_seconds
        assert settings1["config"]["planning"]["max_hypotheses"] == 40

        # 2. Explicit CLI flag overrides YAML config
        run2 = tmp_path / "run2"
        args2 = _build_parser().parse_args(
            [
                "run",
                "--schema",
                str(schema_path),
                "--limits",
                str(limits_path),
                "--url",
                svc.base_url,
                "--reset",
                svc.reset_cmd,
                "--config",
                str(cfg_path),
                "--max-hypotheses",
                "55",
                "--out",
                str(run2),
            ]
        )
        assert execute_run(args2, stderr_stream=io.StringIO()) == 0
        with RunStore(run2, resume=True) as store:
            settings2 = store.get_run_meta()["settings"]
        assert settings2["max_hypotheses"] == 55


def test_local_percuss_yaml_layers_between_defaults_and_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "percuss.yaml").write_text("planning:\n  max_hypotheses: 7\n  max_rounds: 2\n", encoding="utf-8")
    override = tmp_path / "custom.yaml"
    override.write_text("planning:\n  max_hypotheses: 45\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert load_config(None).planning.max_hypotheses == 7
    cfg = load_config(override)
    assert (cfg.planning.max_hypotheses, cfg.planning.max_rounds) == (45, 2)
    assert cfg.rules.settings["wildcard-search"]["seed_count"] == 20


def test_local_patterns_yaml_is_ignored(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "patterns.yaml").write_text("patterns: []\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    patterns, _ = load_patterns(None)
    assert patterns
