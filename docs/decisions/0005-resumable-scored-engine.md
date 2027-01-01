# 0005: Resumable Scored Engine, Full Dispositions, and Immediate Confirmation

**Date:** 2026-12-31  
**Status:** Accepted

## Context

Following Blind Evaluation #2 ([`eval-2-review.md`](../history/eval-2-review.md)) and the architecture discussion ([`eval-2-discussion.md`](../history/eval-2-discussion.md)), seventeen core decisions (`D1`, `D2`, `D3`, `D6` core, `D8`, `D12`, `D13`, `D14`, `D15`, `D16`, `D17`, `D18`, `D19`, `D20`, `D21`, `D22`, `D23`) were confirmed. Remaining Proposed and Open items (`D4`, `D5`, `D6-blocked`, `D7`, `D9`, `D10`, `D11`, and the 9 open questions) were tracked in a separate open-decisions list (since resolved: see the [ADR index](README.md) and [backlog](../roadmap/backlog.md)).

## Decision

1. **Keep core separation (`D1`) and v1 HTTP scope (`D15`):** AI proposes ideas and branching decisions; plain code executes, scores, judges, and confirms. Target HTTP API endpoints only in v1 (non-HTTP protocols, AI chance hints, and unified probe language `D10` stay out of v1).
2. **Per-run SQLite, immutable run folders, and export (`D19`, `D23`):**
   - Each run owns a unique folder (`<out>/<name>-<n>/` when named, or an unused `--out` directory) protected by an exclusive file lock (`run.lock`). Starting a new run on a folder that already contains a run fails immediately without modifying existing files.
   - `run.sqlite` is the single source of truth for **within-run** state (ideas, attempts, results, scores, AI traces, policy decisions, preflight results, run metadata). Raw inputs are copied into `inputs/` (API keys are never saved).
   - `percuss export <run-dir>` opens `run.sqlite` read-only and exports JSONL and CSV files under `exports/`.
   - `ledger.jsonl` continues to be generated from SQLite for human readability and backwards compatibility.
3. **Content-hashed Case IDs & settled-case guard (`D17`):**
   - Every test case gets a deterministic 12-hex SHA-256 `case_id` computed from `method`, `path`, and canonical `probe` (excluding `claim`, `rationale`, `id`, and `source`).
   - Each execution attempt gets `<case_id>-<attempt_num>` (enforced unique in SQLite).
   - Once a case reaches a settled status (`confirmed`, `no_bug_found`, `refuted`, `flaky`, `not_confirmed`), it never runs again in the same run (including across resumes). New runs always start fresh.
4. **Full dispositions, always-on AI traces, and dual reports (`D2`, `D3`, `D22`):**
   - Every generated idea ends with one final disposition (`waiting`, `running`, `suspected`, `confirmed`, `flaky`, `not_confirmed`, `no_bug_found`, `refuted`, `blocked`, `not_run`, `dropped_by_ai`, `invalid`, `duplicate`).
   - Prompts, raw AI responses, finish reasons, durations, parsed decisions, rejected items, and before/after queues are persisted immediately as each call completes.
   - Every run writes two reports built strictly from `run.sqlite`: concise `report.md` (confirmed bugs with root-to-child path trees, reproducers, endpoint summary, stop/resume status) and `details.md` (time split, full disposition/score table, AI traces, policy decisions).
5. **Preflight working requests (`D6` core):**
   - Before stressing endpoints, Percuss sends one unmodified normal request per endpoint (ordered so creates/lists supply IDs for parameterized paths) and records the preflight results, then resets once.
6. **Confirm-before-reset & unclear retries (`D16`):**
   - Any failure is confirmed **immediately without resetting first**. It is `confirmed` only if the second try fails with a compatible break kind (`slow`/`hang` compatible); otherwise `flaky` (second try passed) or `not_confirmed` (different failure kind). Confirmed reports explicitly state `"confirmed without reset"`. Reset runs **after** confirmation before the next test.
   - Separate from confirmation, unclear/no-reply results retry up to 3 times (configurable) and note `"the service did not reply"` if all retries fail.
7. **Protected cheap sweep & extendable plain-code scoring (`D7` partial, `D8`, `D12`, `D13`, `D14`):**
   - Cheap catalog and schema checks (`is_cheap=True`) are protected, **do not count towards the 20-test per-part limit** (`D7`, decided 2026-12-31), and run **before** the Round 1 AI plan in breadth-first order so the AI cannot drop, block, delay, or starve them (`H7`). The run's wall-clock time limit still governs cheap checks (large APIs may span multiple resumed parts). AI calls are capped by remaining run time.
   - AI `stop: true` only stops AI branches.
   - After cheap checks, a single-pick loop scores waiting ideas in plain code using an extendable `ScoreRegistry` (`chance`, `cost`, `newness`, 1–5 each, pluggable combiner, optional YAML/JSON config file). Score parts and reasons are saved on every pick.
   - The AI adds new ideas and child branches bounded by `max_depth` (default `3`), `max_children_per_idea` (default `3`), and `child_time_fraction` (default `1/3`).
   - Deepening policies (`D21`) are governed by AI calls, depth, children, and child time — **not** by `max_rounds` (`C3`).
8. **Clean auto-stop & resume (`D18`, `D20`):**
   - State is committed after every change. Runs stop cleanly on time limit, test budget, AI call limit, empty queue, or `SIGINT`/`SIGTERM`, keeping cut-off work marked `running` and waiting work resumable.
   - `percuss run --resume <run-dir>` validates input/version fingerprints (`schema`, `limits`, `patterns`, Percuss version), skips settled cases, finishes `suspected`/`running` work, and continues waiting ideas.
9. **Pluggable deepening policy (`D21`):**
   - A replaceable `DeepeningPolicy` (`never`, `fixed_depth`, `ai_decides` with fallback to `fixed_depth`) decides whether to `explore`, `narrow_down`, or `stop` for new failures/signals, recording every decision (including `stop`). Narrowing children are exempt from the confirmed-bug newness penalty so they can isolate the smallest trigger.

## Relationship to Earlier ADRs

- **Updates [ADR 0001](0001-stage-1-foundation.md):** confirm-before-reset (`D16`), content-hashed Case IDs (`D17`), non-overwriting run folders (`D23`).
- **Updates [ADR 0002](0002-stage-2-review-and-drilldown.md):** single-pick scored loop (`D8`, `D12`, `D13`) replacing AI-ordered fixed batches; protected cheap checks and branch-scoped AI stop (`D14`); pluggable deepening policy (`D21`).
- **Updates [ADR 0003](0003-extensibility-seams.md):** adopts per-run `run.sqlite` (`D19`) for within-run state and resume; keeps cross-run SQLite (`BL-15`) deferred.

## Consequences

- Zero extra runtime dependencies (`sqlite3`, `fcntl`, `hashlib`, `csv` are all stdlib).
- Single-process folder locking prevents two resumes from corrupting one run; network filesystems with flaky `flock`/SQLite locking (e.g., some Kubernetes PVCs) should be tested separately before shared deployment.
- Because `D16` confirms without a reset, a second failure could reflect residual state from the first; reports disclose this explicitly and `percuss replay` remains available for clean-target checks.
- All Proposed/Open choices were tracked in a separate open-decisions list (since resolved; see the [ADR index](README.md) and [backlog](../roadmap/backlog.md)).

## Revisit when

- Proposed items (`D4`, `D5`, `D6-blocked`, `D7`, `D9`, `D10`, `D11`) are approved in a follow-up ADR.
- Cross-run historical comparison motivates `BL-15`.
- Shared-storage Kubernetes runs reveal SQLite locking issues (fall back to local disk + snapshot sync).
