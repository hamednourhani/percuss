# 0003: Deterministic Verdicts and Confirm Before Reset

**Status:** Accepted

## Context
A report is only useful if a finding is real. Resetting before a retest hides failures that depend on accumulated state, such as leaks.

## Decision
- A broken limit is retested at once, **without** reset. It is `confirmed` only if it breaks again in a compatible way; otherwise `flaky` or `not_confirmed`. The reset follows.
- Every step of a sequence is judged, including setup steps for crashes, hangs and `5xx`.
- `blocked` (no working baseline) is separate from `refuted` (cleanly rejected input).
- A probe can never use a timeout shorter than the hang limit.
- A slow single send is repeated to take the median of 5.
- Soak probes judge each step, including the last time slice, so late degradation is not hidden by the average.

The exact rules are in [Judge & Safety](../reference/judge-and-safety.md).

## Consequences
A second failure may reflect residual state. Reports say "confirmed without reset", and `percuss replay` checks on a fresh service.

## Revisit when
Confirmed findings often fail to replay on a clean service.
