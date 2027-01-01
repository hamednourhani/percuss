# Percuss Staged Plan: Review & Discussion Items

**Source reviewed:** [`docs/roadmap/staged-plan.md`](../roadmap/staged-plan.md)  
**Scope:** Percuss-side decisions and deferred improvements only.

---

## Overall Verdict

This is a strong plan and a clear upgrade over jumping into a generic tool:

- **Evidence before platform:** measure-first stages with explicit continue / stay / change-direction gates protect against scope creep.
- **Replay-only scoring:** findings count only when replayed on a fresh service instance (an AI claiming `"confirmed"` counts for nothing).
- **Strong baselines:** comparing against Schemathesis upfront and adding a plain coding agent as the 4th competitor in Stage 2.
- **Grounded starting point:** the Dec 30 Schemathesis trial (13,900 requests, max array length 55) already anchors the bet in real data.

---

## Summary Tracker

| # | Topic | Scope | Status |
| --- | --- | --- | --- |
| 1 | `slow` median vs. reproducer `repeat` and `ramp` | Percuss runner | Decided (Simple) |
| 2 | `sequence` setup `4xx` vs. `refuted` verdict | Percuss runner & judge | Decided (Simple) |
| 3 | Apples-to-apples baseline comparison rule in Stage 1 gate | Stage 1 gate | Decided (Simple) |

---

## Item 1: `slow` median vs. reproducer `repeat` and `ramp`

- **Issue:** `LIMITS.md` defines `slow` as *median of 5 sends of the same request > 1s*, while `ramp` stops at the first broken limit and emits a reproducer.
- **Decision:** `Decided (Simple)` — During `ramp`, send each size once and send 4 more times only when a send exceeds `1s`; set `repeat: 5` on emitted `slow` reproducers so the file is self-contained. Resetting between each of the 5 sends for mutating `POST`s is deferred to Backlog #1.

---

## Item 2: `sequence` setup `4xx` vs. `refuted` verdict

- **Issue:** In Stage 1, the AI is single-round and never sees a live response. If an early setup step in a `sequence` fails with `400`/`422` or a missing `save` JSON pointer, marking it `refuted` disguises a broken setup probe as a clean negative result.
- **Decision:** `Decided (Simple)` — Only a `4xx` on the **final (target) step** counts as `refuted`. Any `4xx` or failed `save` JSON pointer on an earlier setup step in a `sequence` records `unclear` with the step index and reason. Live `GET` smoke discovery is deferred to Backlog #2.

---

## Item 3: Apples-to-apples baseline comparison rule in Stage 1 gate

- **Issue:** Comparing a single 10-minute Percuss run against a 60-minute 6-run Schemathesis union silently changes the time-budget claim unless chosen deliberately upfront.
- **Decision:** `Decided (Simple)` — Stage 1 gate compares against Schemathesis's **best single 10-minute run** (apples-to-apples budget), while still recording the 6-run union alongside it as an upper bound. Union gating and statistical tests are deferred to Backlog #4.

---

## Backlog (Deferred Improvements)

| # | Improvement | Related Item | Pull into scope when... |
| --- | --- | --- | --- |
| 1 | Reset between each of the 5 `slow` sends | Item 1 | A mutating `POST` flakes across sequential 5-send checks |
| 2 | Deterministic pre-plan live `GET` smoke discovery | Item 2 | Single-round AI still fails `save` JSON pointers despite accurate response schemas |
| 3 | Per-hypothesis reset timing telemetry in ledger | Runner | Resets unexpectedly consume `> 10%` of the 10-minute run budget |
| 4 | Gate against 6-run Schemathesis union + statistical tests | Item 3 | Stage 2+ single-run comparisons are too noisy |
