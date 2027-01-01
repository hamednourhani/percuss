# Reported Bugs & Issues (Percuss run `parcel-final-1`)

Issues in **Percuss itself** observed during the run against the parcel service (`runs/parcel-final-1`, `rules+ai`, run + one `--resume`). Target-service findings live in `runs/parcel-final-1/report.md`, not here.

| ID | Issue | Evidence | Impact | Suggested direction |
| --- | --- | --- | --- | --- |
| RB-1 | AI proposes a template variable that no setup step defines | `ai-002` (`GET /shipments/{id}/events`, `mixed`) → `invalid: Undefined template variable '{sid}'`, 0 requests sent | An AI idea is wasted; the endpoint gets less coverage | **Fixed ([ADR 0015](docs/decisions/0015-eval3-missed-faults-iteration-1.md))** — static `find_undefined_variables` check rejects undefined `{var}` in `ai_contract` |
| RB-2 | AI sequences with no working setup fixture end `unclear` | `ai-003` (`GET /reports/daily`) and `ai-004` (`POST /shipments/{id}/cancel`) → `setup step 0 failed: HTTP [404]` | Those endpoints/flows were not really tested (e.g. cancel lifecycle); `unclear`, not `blocked` | **Partially addressed ([ADR 0016](docs/decisions/0016-eval3-missed-faults-iteration-2.md))** — Round 1 AI planner receives verified working preflight baselines & saved IDs; baseline chained lifecycle (`BL-26`) & transfer deadlock (`BL-28`) handle state setups in rules. Treating AI setup-404 as `blocked` stays open |
| RB-3 | `unclear` caused by request budget, not by the target | `ai-p2-pattern-008-c1` (`POST /quotes`, `parcels` count 20000) → `request budget exhausted` | The parent `POST /quotes` was confirmed, but the child that should narrow it never gave a verdict | Re-plan the child with a smaller step or higher `max_requests` for that kind; or retry it with a larger budget on `--resume` |
| RB-4 | Policy depth cap leaves possible bugs unexplored | 6 ideas `not_run: max_depth (3) reached` (on `rule-018`, `pattern-010`, `rule-023` branches) | Narrowing stops before the minimal trigger is found | Make `max_depth` and per-branch priority configurable by family; report these branches as "not narrowed" |
| RB-5 | Near-duplicate AI children waste test budget | `ai-p3-ai-p2-pattern-008-c1-c1` skipped as `duplicate` of `ai-p2-pattern-008-c2`; 5 `GET /reports/daily` crash findings differ only in range/interval | Wasted AI calls and ~5 findings for one probable bug | Show already-run siblings to the policy prompt; consider an opt-in "possible same root cause" hint in `report.md` (never merge automatically, per `D9`) |
| RB-6 | The run stopped at the test budget with work waiting | First run: `stopped=test_budget`, `resumable=True`, `GET /shipments` children still `waiting` | Findings incomplete until `--resume` | Show waiting count and a "resume to finish" hint in `report.md`; consider auto-extending the budget while confirmed bugs still have waiting children |
| RB-7 | Reported model name differs from the requested one | Requested `--model deepseek-chat`; `report.md` shows `deepseek-flash` | Reports can mislead about which model ran | Record both the requested model and the provider-returned model |
| RB-8 | Noisy test output | `tests/test_pr4_review_regressions.py` prints a `BrokenPipeError` traceback from its mock HTTP handler (tests still pass) | Cosmetic only | **Fixed ([ADR 0016](docs/decisions/0016-eval3-missed-faults-iteration-2.md))** — caught `(BrokenPipeError, ConnectionResetError)` in the mock handler |

## Status

All items are **open / not yet planned**. Move any item you want to work on into [backlog.md](docs/roadmap/backlog.md).
