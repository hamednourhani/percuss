# 0004: One Probe Language

**Status:** Accepted

## Context
Many failures need state, order or parallel requests. Rules, the AI and reproducers should describe them the same way.

## Decision
- Seven probe kinds: `single`, `ramp`, `burst`, `sequence`, `mixed`, `soak` and `workload`.
- Any probe or reproducer may declare `setup` steps. `save` keeps one value and `save_collect` keeps a list.
- Compact placeholders build large or varied inputs: `$list`, `$text`, `$seq`, `{i}`, `{j}`, `{var}` and `{var[j]}`. Undefined variables are rejected before a run.
- A `ramp` extends itself while latency keeps rising, and searches between the last accepted and first rejected size.
- Narrowing a finding keeps the probe kind and setup.

Schemas and examples are in [Formats & Schemas](../reference/formats.md).

## Consequences
New fields must stay optional so that existing case IDs do not change.

## Revisit when
Probes need more than five steps or conditional branching.
