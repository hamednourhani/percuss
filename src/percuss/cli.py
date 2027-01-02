"""CLI entrypoints: `percuss run`, `percuss replay`, and `percuss export`."""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import threading
import time
from pathlib import Path
from typing import Any, Sequence

from percuss.config import PercussConfig, load_config, local_config_path
from percuss.events import EventStream, utc_now_iso
from percuss.judge import check_limit_break
from percuss.ledger import Ledger
from percuss.limits import parse_limits_text
from percuss.models import Reproducer
from percuss.orchestrator import Orchestrator
from percuss.patterns import load_patterns
from percuss.policy import create_policy
from percuss.reporter import write_reports_from_store
from percuss.runner import Runner
from percuss.safety import HARD_LIMITS, SafetyError, validate_base_url
from percuss.scoring import ScoringConfig, build_default_score_registry
from percuss.storage import (
    RunStore,
    allocate_run_dir,
    compute_fingerprints,
    export_run,
)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="percuss", description="See how your service behaves under valid stress")
    sub = parser.add_subparsers(dest="command", required=True)

    run_p = sub.add_parser("run", help="Plan, probe, judge, confirm, record, and report")
    run_p.add_argument("--schema", default=None, help="Path to OpenAPI JSON schema (reloaded on --resume)")
    run_p.add_argument("--limits", default=None, help="Path to LIMITS.md (reloaded on --resume)")
    run_p.add_argument("--url", default=None, help="Target base URL (localhost or 127.0.0.1 only)")
    run_p.add_argument("--reset", default=None, help="Shell command that resets target service")
    run_p.add_argument("--reset-timeout", type=float, default=None, help="Reset timeout in seconds (default: runner.reset_timeout_s)")
    run_p.add_argument("--planner", choices=("rules", "rules+ai"), default=None)
    run_p.add_argument("--out", default=None, help="Output directory (must be unused for a new run)")
    run_p.add_argument("--name", default=None, help="Experiment name for monotonic folder <out>/<name>-<n>")
    run_p.add_argument("--resume", default=None, help="Resume an existing saved run directory")
    run_p.add_argument("--patterns", default=None, help="Path to patterns.yaml")
    run_p.add_argument("--config", default=None, help="Path to component-nested percuss.yaml config file")
    run_p.add_argument("--scoring-config", default=None, help="Path to YAML/JSON scoring weights config")
    run_p.add_argument(
        "--deepen-policy",
        choices=("never", "fixed_depth", "ai_decides"),
        default=None,
        help="Post-failure deepening policy (default: ai_decides for rules+ai, never for rules)",
    )
    run_p.add_argument("--max-hypotheses", type=int, default=None, help="Max non-cheap hypotheses (default: planning.max_hypotheses)")
    run_p.add_argument("--max-seconds", type=float, default=None, help="Wall-clock budget for this part (default: runner.max_seconds)")
    run_p.add_argument("--max-rounds", type=int, default=None, help="Max rounds (1..3; default 1 for rules, planning.max_rounds for rules+ai)")
    run_p.add_argument("--round-size", type=int, default=None, help="Ideas between policy checkpoints")
    run_p.add_argument("--max-depth", type=int, default=None, help="Max branching depth (D14; default: deepening.max_depth)")
    run_p.add_argument("--max-children", type=int, default=None, help="Max children per idea (D14; default: deepening.max_children_per_idea)")
    run_p.add_argument("--max-ai-calls", type=int, default=None, help="Max AI calls per run part (D20; default: ai.max_calls_per_part)")
    run_p.add_argument("--max-unclear-retries", type=int, default=None, help="Max retries for unclear/no-reply results (D16; default: runner.max_unclear_retries)")
    run_p.add_argument("--api-base-url", default=os.environ.get("PERCUSS_API_BASE_URL"))
    run_p.add_argument("--api-key-env", default=os.environ.get("PERCUSS_API_KEY_ENV"))
    run_p.add_argument("--model", default=os.environ.get("PERCUSS_MODEL"))

    rep_p = sub.add_parser("replay", help="Replay a standalone reproducer JSON file")
    rep_p.add_argument("--url", required=True, help="Target base URL (localhost or 127.0.0.1 only)")
    rep_p.add_argument("--limits", required=True, help="Path to LIMITS.md")
    rep_p.add_argument("--reproducer", required=True, help="Path to reproducer JSON file")

    exp_p = sub.add_parser("export", help="Export a saved run.sqlite to JSONL and CSV files (read-only)")
    exp_p.add_argument("run_dir", help="Saved run directory containing run.sqlite")
    exp_p.add_argument("--out", default=None, help="Optional export output directory (default: <run_dir>/exports)")

    rpt_p = sub.add_parser("report", help="Rebuild ledger.jsonl, report.md, and details.md from run.sqlite (M3)")
    rpt_p.add_argument("run_dir", help="Saved run directory containing run.sqlite")
    return parser


def _resolve_ai_client(
    *,
    planner: str,
    api_base_url: str | None,
    api_key_env: str | None,
    model: str | None,
    timeout_s: float = 90.0,
    temperature: float = 0.2,
) -> Any:
    if planner != "rules+ai":
        return None
    missing = [
        name
        for name, val in (
            ("--api-base-url / PERCUSS_API_BASE_URL", api_base_url),
            ("--api-key-env / PERCUSS_API_KEY_ENV", api_key_env),
            ("--model / PERCUSS_MODEL", model),
        )
        if not val
    ]
    if missing:
        raise ValueError(f"--planner rules+ai requires: {', '.join(missing)}")
    assert api_key_env is not None and api_base_url is not None and model is not None
    api_key = os.environ.get(api_key_env)
    if not api_key:
        raise ValueError(f"Environment variable {api_key_env!r} is not set or empty")

    from percuss.ai_planner import OpenAICompatibleClient

    return OpenAICompatibleClient(
        api_base_url=api_base_url,
        api_key=api_key,
        model=model,
        timeout_s=timeout_s,
        temperature=temperature,
    )


def _note_local_config(stream: Any = None) -> None:
    local = local_config_path()
    if local is not None:
        print(f"Using config overrides from {local.resolve()}", file=stream or sys.stderr, flush=True)


def execute_run(
    args: argparse.Namespace,
    *,
    ai_client_override: Any = None,
    stderr_stream: Any = None,
    stop_event: threading.Event | None = None,
) -> int:
    """Execute ``percuss run`` (fresh or standalone ``--resume``; H3)."""
    t_start = time.monotonic()
    cfg_arg = getattr(args, "config", None)
    base_cfg = load_config(cfg_arg)
    raw_max_seconds = getattr(args, "max_seconds", None)
    max_seconds = max(
        1.0,
        min(
            float(raw_max_seconds if raw_max_seconds is not None else base_cfg.runner.max_seconds),
            HARD_LIMITS.max_run_seconds,
        ),
    )
    deadline = t_start + max_seconds
    started_at = utc_now_iso()

    resume_arg = getattr(args, "resume", None)
    out_arg = getattr(args, "out", None)
    name_arg = getattr(args, "name", None)
    is_resume = bool(resume_arg)

    if is_resume:
        run_dir = Path(resume_arg)
        run_id = ""
    else:
        missing_req = [
            flag
            for flag, val in (
                ("--schema", getattr(args, "schema", None)),
                ("--limits", getattr(args, "limits", None)),
                ("--url", getattr(args, "url", None)),
                ("--reset", getattr(args, "reset", None)),
                ("--out", out_arg),
            )
            if not val
        ]
        if missing_req:
            raise ValueError(f"Fresh run requires: {', '.join(missing_req)}")
        run_dir, run_id = allocate_run_dir(out_arg, experiment_name=name_arg)

    evt = stop_event if stop_event is not None else threading.Event()
    prev_sigint = signal.getsignal(signal.SIGINT)
    prev_sigterm = signal.getsignal(signal.SIGTERM)
    in_main_thread = threading.current_thread() is threading.main_thread()

    def _handle_stop(signum: int, _frame: Any) -> None:
        evt.set()

    if in_main_thread and stop_event is None:
        signal.signal(signal.SIGINT, _handle_stop)
        signal.signal(signal.SIGTERM, _handle_stop)

    try:
        with RunStore(run_dir, resume=is_resume) as store:
            if is_resume:
                meta = store.get_run_meta()
                saved_settings = meta.get("settings") or {}
                run_id = str(meta.get("run_id") or run_dir.name)
                prior_duration = float(meta.get("duration_s", 0.0))
                parts_completed = int(meta.get("parts_completed", 0))

                # H3: refuse resuming against a different target URL
                saved_url = str(meta.get("target_url") or "")
                if getattr(args, "url", None):
                    provided_url = validate_base_url(args.url, HARD_LIMITS)
                    if provided_url != saved_url:
                        raise ValueError(
                            f"Cannot resume against a different URL: saved={saved_url!r}, got={provided_url!r}"
                        )
                target_url = validate_base_url(saved_url, HARD_LIMITS)
                reset_cmd = getattr(args, "reset", None) or str(saved_settings.get("reset_cmd", ""))
                planner = str(saved_settings.get("planner") or meta.get("planner") or "rules")
                saved_cfg_data = saved_settings.get("config")
                use_saved_cfg = isinstance(saved_cfg_data, dict) and not cfg_arg
                cfg = PercussConfig.from_dict(saved_cfg_data) if use_saved_cfg else base_cfg
                if not use_saved_cfg:
                    _note_local_config(stderr_stream)
                policy_name = str(
                    saved_settings.get("deepen_policy")
                    or cfg.deepening.policy
                    or ("ai_decides" if planner == "rules+ai" else "never")
                )
                max_rounds = int(
                    saved_settings.get("max_rounds")
                    or (min(cfg.planning.max_rounds, HARD_LIMITS.max_rounds) if planner == "rules+ai" else 1)
                )
                max_depth = int(saved_settings.get("max_depth", cfg.deepening.max_depth))
                max_children = int(saved_settings.get("max_children", cfg.deepening.max_children_per_idea))
                max_unclear_retries = int(saved_settings.get("max_unclear_retries", cfg.runner.max_unclear_retries))
                raw_max_hyps = getattr(args, "max_hypotheses", None)
                max_hypotheses = max(
                    1,
                    int(
                        raw_max_hyps
                        if raw_max_hyps is not None
                        else saved_settings.get("max_hypotheses", cfg.planning.max_hypotheses)
                    ),
                )
                raw_max_ai = getattr(args, "max_ai_calls", None)
                max_ai_calls = max(
                    0,
                    int(
                        raw_max_ai
                        if raw_max_ai is not None
                        else saved_settings.get("max_ai_calls", cfg.ai.max_calls_per_part)
                    ),
                )
                raw_reset_timeout = getattr(args, "reset_timeout", None)
                reset_timeout_s = float(
                    raw_reset_timeout if raw_reset_timeout is not None else cfg.runner.reset_timeout_s
                )
                if raw_max_seconds is None and "max_seconds" in saved_settings:
                    max_seconds = max(1.0, min(float(saved_settings["max_seconds"]), HARD_LIMITS.max_run_seconds))
                    deadline = t_start + max_seconds
                api_base_url = getattr(args, "api_base_url", None) or saved_settings.get("api_base_url")
                api_key_env = getattr(args, "api_key_env", None) or saved_settings.get("api_key_env")
                model_name = getattr(args, "model", None) or saved_settings.get("model") or meta.get("model")

                schema_path_in = getattr(args, "schema", None) or str(run_dir / "inputs" / "openapi.json")
                limits_path_in = getattr(args, "limits", None) or str(run_dir / "inputs" / "LIMITS.md")
                saved_patterns_path = run_dir / "inputs" / "patterns.yaml"
                patterns_path_in = getattr(args, "patterns", None) or (
                    str(saved_patterns_path) if saved_patterns_path.is_file() else None
                )

                schema_text = Path(schema_path_in).read_text(encoding="utf-8")
                schema = json.loads(schema_text)
                limits_text = Path(limits_path_in).read_text(encoding="utf-8")
                break_limits = parse_limits_text(limits_text)
                patterns, patterns_text = load_patterns(patterns_path_in)
                config_text = json.dumps(cfg.to_dict(), sort_keys=True, indent=2)
                fingerprints = compute_fingerprints(
                    schema_text, limits_text, patterns_text, config_text=config_text
                )
                store.verify_resume_fingerprints(fingerprints)

                saved_scoring = saved_settings.get("scoring_config_data")
                scoring_cfg = (
                    ScoringConfig(
                        weights=dict(saved_scoring.get("weights") or {}),
                        enabled=dict(saved_scoring.get("enabled") or {}),
                        strange_slow_fraction=float(saved_scoring.get("strange_slow_fraction", 0.70)),
                    )
                    if isinstance(saved_scoring, dict)
                    else None
                )
            else:
                prior_duration = 0.0
                parts_completed = 0
                target_url = validate_base_url(args.url, HARD_LIMITS)
                reset_cmd = str(args.reset)
                planner = getattr(args, "planner", None) or "rules"
                cfg = base_cfg
                _note_local_config(stderr_stream)
                raw_max_rounds = getattr(args, "max_rounds", None)
                if raw_max_rounds is None:
                    max_rounds = (
                        min(cfg.planning.max_rounds, HARD_LIMITS.max_rounds)
                        if planner == "rules+ai"
                        else 1
                    )
                else:
                    max_rounds = max(1, min(int(raw_max_rounds), HARD_LIMITS.max_rounds))
                raw_max_hyps = getattr(args, "max_hypotheses", None)
                max_hypotheses = max(
                    1,
                    int(raw_max_hyps if raw_max_hyps is not None else cfg.planning.max_hypotheses),
                )
                raw_max_depth = getattr(args, "max_depth", None)
                max_depth = int(raw_max_depth if raw_max_depth is not None else cfg.deepening.max_depth)
                raw_max_children = getattr(args, "max_children", None)
                max_children = int(
                    raw_max_children if raw_max_children is not None else cfg.deepening.max_children_per_idea
                )
                raw_max_ai = getattr(args, "max_ai_calls", None)
                max_ai_calls = max(
                    0,
                    int(raw_max_ai if raw_max_ai is not None else cfg.ai.max_calls_per_part),
                )
                raw_unclear = getattr(args, "max_unclear_retries", None)
                max_unclear_retries = int(
                    raw_unclear if raw_unclear is not None else cfg.runner.max_unclear_retries
                )
                raw_reset_timeout = getattr(args, "reset_timeout", None)
                reset_timeout_s = float(
                    raw_reset_timeout if raw_reset_timeout is not None else cfg.runner.reset_timeout_s
                )
                api_base_url = getattr(args, "api_base_url", None)
                api_key_env = getattr(args, "api_key_env", None)
                model_name = getattr(args, "model", None)

                schema_text = Path(args.schema).read_text(encoding="utf-8")
                schema = json.loads(schema_text)
                limits_text = Path(args.limits).read_text(encoding="utf-8")
                break_limits = parse_limits_text(limits_text)
                patterns, patterns_text = load_patterns(args.patterns)
                config_text = json.dumps(cfg.to_dict(), sort_keys=True, indent=2)
                fingerprints = compute_fingerprints(
                    schema_text, limits_text, patterns_text, config_text=config_text
                )

                scoring_cfg_path = getattr(args, "scoring_config", None)
                scoring_cfg_text = (
                    Path(scoring_cfg_path).read_text(encoding="utf-8")
                    if scoring_cfg_path
                    else None
                )
                scoring_cfg = (
                    ScoringConfig.from_file(scoring_cfg_path)
                    if scoring_cfg_path
                    else cfg.scoring
                )
                scoring_cfg_data = (
                    {
                        "weights": dict(scoring_cfg.weights),
                        "enabled": dict(scoring_cfg.enabled),
                        "strange_slow_fraction": scoring_cfg.strange_slow_fraction,
                    }
                    if scoring_cfg is not None
                    else None
                )
                policy_name = (
                    getattr(args, "deepen_policy", None)
                    or cfg.deepening.policy
                    or ("ai_decides" if (ai_client_override is not None or planner == "rules+ai") else "never")
                )

                store.save_inputs(
                    schema_text=schema_text,
                    limits_text=limits_text,
                    patterns_text=patterns_text,
                    config_text=config_text,
                    scoring_config_text=scoring_cfg_text,
                )
                store.init_run(
                    run_id=run_id,
                    started_at=started_at,
                    planner=planner,
                    target_url=target_url,
                    schema_path=str(args.schema),
                    limits_path=str(args.limits),
                    resolved_limits=break_limits,
                    model=getattr(ai_client_override, "model", None) or model_name,
                    fingerprints=fingerprints,
                    settings={
                        "planner": planner,
                        "reset_cmd": reset_cmd,
                        "max_hypotheses": max_hypotheses,
                        "max_seconds": max_seconds,
                        "max_rounds": max_rounds,
                        "max_depth": max_depth,
                        "max_children": max_children,
                        "max_ai_calls": max_ai_calls,
                        "max_unclear_retries": max_unclear_retries,
                        "deepen_policy": policy_name,
                        "scoring_config_data": scoring_cfg_data,
                        "config": cfg.to_dict(),
                        "api_base_url": api_base_url,
                        "api_key_env": api_key_env,
                        "model": model_name,
                    },
                )

            ai_client = (
                ai_client_override
                if ai_client_override is not None
                else _resolve_ai_client(
                    planner=planner,
                    api_base_url=api_base_url,
                    api_key_env=api_key_env,
                    model=model_name,
                    timeout_s=cfg.ai.timeout_s,
                    temperature=cfg.ai.temperature,
                )
            )
            score_registry = build_default_score_registry(scoring_cfg)
            deepening_policy = create_policy(
                policy_name,
                ai_client=ai_client,
                safety=HARD_LIMITS,
                break_limits=break_limits,
            )
            round_size = getattr(args, "round_size", None)
            if round_size is None:
                round_size = cfg.planning.round_size

            with (
                EventStream(run_dir / "events.jsonl", run_id, stderr_stream=stderr_stream) as events,
                Ledger(run_dir) as ledger,
            ):
                events.emit(
                    "run_started",
                    message=(
                        f"Percuss {run_id} {'resumed' if is_resume else 'started'}: "
                        f"planner={planner} policy={policy_name} target={target_url}"
                    ),
                    planner=planner,
                    resume=is_resume,
                    policy=policy_name,
                    max_rounds=max_rounds,
                    target_url=target_url,
                    model=getattr(ai_client, "model", None),
                )

                orchestrator = Orchestrator(
                    safety=HARD_LIMITS,
                    score_registry=score_registry,
                    deepening_policy=deepening_policy,
                )
                with Runner(
                    base_url=target_url,
                    limits=break_limits,
                    reset_cmd=reset_cmd,
                    deadline=deadline,
                    safety=HARD_LIMITS,
                    reset_timeout_s=reset_timeout_s,
                    events=events,
                    stop_event=evt,
                ) as runner:
                    orch = orchestrator.run(
                        schema=schema,
                        patterns=patterns,
                        limits_text=limits_text,
                        patterns_text=patterns_text,
                        break_limits=break_limits,
                        max_hypotheses=max_hypotheses,
                        max_rounds=max_rounds,
                        round_size=round_size,
                        deadline=deadline,
                        runner=runner,
                        ledger=ledger,
                        events=events,
                        ai_client=ai_client,
                        store=store,
                        resume=is_resume,
                        max_depth=max_depth,
                        max_children_per_idea=max_children,
                        child_time_fraction=cfg.deepening.child_time_fraction,
                        max_ai_calls=max_ai_calls,
                        max_unclear_retries=max_unclear_retries,
                        stop_event=evt,
                        run_budget_seconds=max_seconds,
                        cheap_max_planned_requests=cfg.planning.cheap_max_planned_requests,
                        fixture_repair_enabled=cfg.fixture_repair.enabled,
                        fixture_repair_max_setup_steps=cfg.fixture_repair.max_setup_steps,
                        rules_enabled=cfg.rules.enabled,
                        rules_settings=cfg.rules.settings,
                        heavy_time_reserve_fraction=cfg.planning.heavy_time_reserve_fraction,
                    )

                duration_s = prior_duration + (time.monotonic() - t_start)
                finished_at = utc_now_iso()
                store.update_run_meta(
                    {
                        "finished_at": finished_at,
                        "duration_s": round(duration_s, 4),
                        "parts_completed": parts_completed + 1,
                    }
                )
                store.write_ledger_jsonl(run_dir / "ledger.jsonl")
                write_reports_from_store(run_dir, store=store)

                events.emit(
                    "run_done",
                    message=(
                        f"Done in {duration_s:.2f}s: req={orch.total_requests} "
                        f"verdicts={orch.verdict_counts} stopped={orch.stopped_reason} "
                        f"resumable={orch.resumable}"
                    ),
                    duration_s=round(duration_s, 4),
                    requests_sent=orch.total_requests,
                    verdict_counts=orch.verdict_counts,
                    stopped_reason=orch.stopped_reason,
                    resumable=orch.resumable,
                    rounds_completed=orch.rounds_completed,
                    max_rounds=orch.max_rounds,
                    endpoint_coverage=orch.endpoint_coverage,
                )
        return 0
    finally:
        if in_main_thread and stop_event is None:
            signal.signal(signal.SIGINT, prev_sigint)
            signal.signal(signal.SIGTERM, prev_sigterm)


def execute_replay(args: argparse.Namespace) -> int:
    """Replay a standalone reproducer file; exit 0 if a limit breaks, 1 otherwise."""
    target_url = validate_base_url(args.url, HARD_LIMITS)
    break_limits = parse_limits_text(Path(args.limits).read_text(encoding="utf-8"))
    reproducer = Reproducer.from_dict(
        json.loads(Path(args.reproducer).read_text(encoding="utf-8"))
    )
    deadline = time.monotonic() + HARD_LIMITS.max_run_seconds
    with Runner(
        base_url=target_url,
        limits=break_limits,
        reset_cmd="",
        deadline=deadline,
        safety=HARD_LIMITS,
    ) as runner:
        obs = runner.replay(reproducer)
    breaks, reason = check_limit_break(obs, break_limits)
    if breaks is not None:
        print(f"REPRODUCED ({breaks}): {reason}")
        return 0
    print(f"NOT REPRODUCED: status={obs.status_counts}, errors={obs.errors}")
    return 1


def execute_export(args: argparse.Namespace) -> int:
    """Export ``run.sqlite`` read-only to JSONL and CSV files."""
    written = export_run(args.run_dir, args.out)
    for path in written:
        print(path)
    return 0


def execute_report(args: argparse.Namespace) -> int:
    """Rebuild ``ledger.jsonl``, ``report.md``, and ``details.md`` from ``run.sqlite`` (M3)."""
    run_dir = Path(args.run_dir)
    with RunStore(run_dir, resume=True) as store:
        ledger_path = store.write_ledger_jsonl(run_dir / "ledger.jsonl")
        rep_path, det_path = write_reports_from_store(run_dir, store=store)
    print(ledger_path)
    print(rep_path)
    print(det_path)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "run":
            return execute_run(args)
        if args.command == "replay":
            return execute_replay(args)
        if args.command == "export":
            return execute_export(args)
        if args.command == "report":
            return execute_report(args)
    except (SafetyError, ValueError, FileNotFoundError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
