# Architecture Decisions

Short records of the decisions behind the current design, and what would cause us to revisit them.

| ADR | Decision |
| --- | --- |
| [0001](0001-foundation.md) | AI proposes, plain code decides; local targets; isolated modules |
| [0002](0002-run-engine.md) | Resumable, scored run engine with per-run SQLite |
| [0003](0003-judging.md) | Deterministic verdicts and confirm before reset |
| [0004](0004-probe-language.md) | One probe language with seven kinds |
| [0005](0005-rules-and-preflight.md) | Pluggable rules, pattern catalog and preflight repair |
| [0006](0006-finding-grouping.md) | Conservative grouping of findings |
| [0007](0007-configuration.md) | Bundled defaults with local overrides |
| [0008](0008-planted-bug-benchmark.md) | Planted-bug benchmark with healthy twins |

## Template

Create new records as `NNNN-short-title.md`:

```markdown
# NNNN: Short title

**Status:** Proposed | Accepted | Superseded by NNNN

## Context
Why this decision came up.

## Decision
What we chose.

## Consequences
Trade-offs and constraints accepted.

## Revisit when
The concrete signal that justifies changing this decision.
```
