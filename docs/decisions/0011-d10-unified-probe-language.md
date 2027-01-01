# 0011: D10 Unified Probe Language

**Date:** 2026-12-31  
**Status:** Accepted

## Context

Percuss's 6 original probe kinds (`single`, `ramp`, `burst`, `sequence`, `mixed`, `soak`) could not express three real-world bug shapes:

1. **Setup before parallel workloads (`BL-12`, `BL-20b`):** `mixed` and `burst` could not create a resource first and then fire parallel reads/writes against that same `{id}`.
2. **Distinct elements in `$list` (`BL-7`):** `$list` repeated identical copies of `"of"`, failing endpoints that reject duplicate SKUs/IDs.
3. **Collecting saves across repeated setup calls (`BL-22`):** `save` captured only a single scalar from the last `2xx` response instead of collecting all created IDs into a list.

## Decision

Extend the existing probe language **additively** (keeping all 6 existing probe kinds and existing `case_id` hashes 100% backwards compatible):

1. **`{j}` per-element index & indexed lookup `{var[j]}` (`src/percuss/template.py`):**
   - Inside `$list`, each element binds `j = 0 .. count - 1`.
   - `{var[j]}` and `{var[0]}` resolve elements from a saved list variable while preserving native JSON type on whole-string match.
   - Pre-allocation payload size estimation checks both `j=0` and `j=count-1`.
2. **Collecting save (`Step.save_collect`, `src/percuss/models.py` / `src/percuss/runner.py`):**
   - Extracts an RFC 6901 JSON Pointer from **every** `2xx` response of a step into a list variable (e.g. `{"ids": "/id"}` -> `[1, 2, 3]`).
   - Omitted from `to_dict()` when empty so existing `case_id` hashes never change.
3. **Unified `Probe.setup`, `kind="workload"`, and `Reproducer.setup`:**
   - Any probe (and any `Reproducer`) may declare `setup: list[Step]`, executed sequentially first with full per-step judging (`crash`/`hang`/`error`/`slow`) and variable extraction (`save` + `save_collect`).
   - `kind="workload"` executes `steps[]` concurrently (1 or more steps) with those saved variables and judges every step via `_pick_worst`.
   - `len(setup) + len(steps)` is enforced against `HARD_LIMITS.max_sequence_steps`.

## Consequences

- Same-resource contention (`BL-20b`), distinct reference arrays (`BL-7`/`BL-22`), and setup + mixed read/write concurrency (`BL-12`) are expressible and replayable after reset.
- Existing `single`/`ramp`/`burst`/`sequence`/`mixed`/`soak` probes behave identically and keep identical `case_id` hashes.

## Revisit when

- Real evaluations reveal a need for >5 total (`setup + steps`) steps per probe or conditional branching between setup steps.
