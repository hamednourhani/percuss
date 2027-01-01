# Percuss Documentation

Each fact has **one home**. Update the owning file when behavior or decisions change, and link to it elsewhere instead of duplicating.

## Get started

| Page | What you get |
| --- | --- |
| [Install](start/install.md) | Python 3.12+ and uv setup, verify `percuss --help` |
| [Quick start](start/quickstart.md) | 5-minute free demo against `tests/sample_service.py` (no API key required) |

## How-to guides

| Page | Use it when you want to |
| --- | --- |
| [Run with AI or rules](how-to/run-stage-1.md) | Run against DeepSeek, Gemini, OpenRouter, replay reproducers, or wrap CLI targets |
| [Develop & test](how-to/develop-and-test.md) | Run the test suite, run the `D5` benchmark, or extend rules, patterns, and ADRs |

## Reference

| Page | What is in it |
| --- | --- |
| [CLI & outputs](reference/cli.md) | Every command (`run`, `replay`, `export`, `report`), flags, env vars, output files |
| [Formats & schemas](reference/formats.md) | `ledger.jsonl`, `events.jsonl`, reproducer JSON, probe DSL (`$list`, `$text`, `$seq`), rules, `LIMITS.md`, AI JSON |
| [Judge & safety](reference/judge-and-safety.md) | Hard blast-radius safety caps (`safety.py`), failure precedence, confirmation rules |
| [Glossary](GLOSSARY.md) | Canonical definitions of Percuss terms |

## Concepts, design & history

| Page | What is in it |
| --- | --- |
| [Architecture overview](architecture/overview.md) | Single-pick engine flow, module isolation, where AI sits |
| [Stage 1 blueprint](architecture/stage-1.md) | Stage 1 core layout (`models`, `safety`, `judge`, `runner`) and sample service |
| [Stage 2 blueprint](architecture/stage-2.md) | Multi-round review (`stage2-v1`), `signals.py`, and drill-down loop |
| [Design decisions (ADRs)](decisions/README.md) | Complete index (`0001`–`0020`) of locked architectural choices |
| [Staged plan](roadmap/staged-plan.md) | Evaluation stages and pass criteria |
| [Backlog](roadmap/backlog.md) | Blind evaluation history (Eval #1–#8) and deferred work |
| [Release readiness](roadmap/release-readiness.md) | Alpha/beta readiness tracker and audit notes |
| [v1 journey journal](history/v1-journey-journal.md) | Week 1 narrative: `7/13` to `13/13` blind recall, architecture, and post outline |
| [History archive](history/) | Early design discussions, Eval #2 review, and PR #4 review (historical context) |

## Docs-first rule

1. Update the single owning doc **before** or alongside any behavior, CLI, schema, or design change.
2. Run `make check-docs` to verify every relative link, heading anchor, and the `CLAUDE.md -> AGENTS.md` symlink.
