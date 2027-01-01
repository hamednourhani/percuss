# Percuss Documentation

Each fact has **one home**. Update the owning file when behavior or decisions change, and link to it elsewhere instead of copying.

| Folder | Owns | Read / update when |
| --- | --- | --- |
| [`architecture/`](architecture/) | System boundaries, flows, module isolation, stage blueprints | Designing or changing how Percuss is structured |
| [`decisions/`](decisions/) | Architecture Decision Records (ADRs) — what was chosen and why | Locking, changing, or revisiting a design choice |
| [`roadmap/`](roadmap/) | Staged plan, evaluation gates, and deferred backlog | Planning stages, checking pass marks, or deferring work |
| [`reference/`](reference/) | Exact CLI flags, file schemas, rules, judge logic, safety caps | Implementing, consuming, or verifying exact contracts |
| [`how-to/`](how-to/) | Step-by-step run and development recipes | Running Percuss, configuring AI providers, or contributing |
| [`history/`](history/) | Early discussion notes and pre-implementation reviews | Understanding origin context (historical, not live spec) |

## Quick map

- **Understand the system:** [Architecture Overview](architecture/overview.md)
- **Build stages:** [Stage 1 Blueprint](architecture/stage-1.md) ([ADR 0001](decisions/0001-stage-1-foundation.md)) · [Stage 2 Blueprint](architecture/stage-2.md) ([ADR 0002](decisions/0002-stage-2-review-and-drilldown.md)) · [Resumable Scored Engine](decisions/0005-resumable-scored-engine.md) · [ADR Index (0001–0020)](decisions/README.md)
- **Exact contracts:** [CLI Reference](reference/cli.md) · [Formats & Schemas](reference/formats.md) · [Judge & Safety](reference/judge-and-safety.md)
- **Run or develop:** [Run Stage 1](how-to/run-stage-1.md) · [Develop & Test](how-to/develop-and-test.md)
- **Plan & defer:** [Staged Plan](roadmap/staged-plan.md) · [Backlog](roadmap/backlog.md) · [Release Readiness](roadmap/release-readiness.md)
- **Journey & discussions:** [v1 Journey Journal (Week 1 Milestone)](history/v1-journey-journal.md) · [Eval #2 questions, answers and decisions](history/eval-2-discussion.md)

## Docs-first rule

1. Discuss and update the owning doc **before** writing code for a design change.
2. When code changes behavior, flags, schemas, or decisions, update its owning doc in the same turn/commit.
3. Run `make check-docs` to verify links, anchors, and the `CLAUDE.md -> AGENTS.md` symlink.
