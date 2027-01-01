# Review of PR #4: does the code follow the decisions?

31 December 2026. Review of [PR #4](https://github.com/hamednourhani/percuss/pull/4) at commit `44ad6b1`, checked against the Decided items in [eval-2-discussion.md](eval-2-discussion.md) and [ADR 0005](../decisions/0005-resumable-scored-engine.md). The decisions themselves are taken as given. This is a review, not live spec.

## 1. Verdict

**Don't merge yet.** The structure is right: SQLite storage, case IDs, locked run folders, separate scoring and policy modules, and two reports. The normal path works. The problems are in the paths this PR was built for: stopping, resuming, retrying and going deeper.

| Criticality | Count | Meaning |
| --- | --- | --- |
| Critical | 4 | Loses or invents a result, or a decided feature doesn't work. Fix before merge. |
| High | 7 | Breaks part of a decision in normal use. Fix before the next blind evaluation. |
| Medium | 9 | Wrong in some cases, or misleading. Can follow in a second PR. |
| Low | 6 | Clean-up. |

**How it was checked.** I read the changed code and reproduced behaviour with small in-process stub services, never the evaluation target. Findings marked **[Reproduced]** were seen running. **[Read]** means found in the code only.

- `make check-docs` passes.
- `pytest` has one failure, `test_bl7_curve_is_rising_and_adaptive_ramp_auto_extends`. The PR reports it, and it also failed before this PR.
- The PR has no CI checks.

## 2. Decision by decision

| Decision | Status | Findings |
| --- | --- | --- |
| D1 AI suggests, code judges | Followed | |
| D2 one final status per idea | Partly | M4 |
| D3 save prompts and raw answers | Partly | H5 |
| D6 one normal request per endpoint | Partly | H4 |
| D8 scoring | Partly | H6 |
| D12 extendable scoring | Followed | M7 is a gap in the proposed details |
| D13 plain code scores | Followed | |
| D14 cheap checks first, limits on branches | Partly | C3, H7, M8 |
| D15 simple first version | Partly | M5 |
| D16 confirm first, retry unclear results | **Not followed for retries** | C1, C4 |
| D17 a settled case never runs again | Partly | C1, H1 |
| D18 resume | **Not reliable** | C2, H2, H3 |
| D19 SQLite and export | Followed | M9, L5 |
| D20 automatic stop, save first | Partly | C1, H1 |
| D21 go-deeper policy | **Mostly inactive** | C3, M1 |
| D22 report, snapshot, bug path | Partly | H2, M3 |
| D23 never overwrite a run | Mostly | M2 |

## 3. Critical: fix before merge

### C1. When time runs out, the cut-off test gets a false, final result

**Breaks D16, D17, D20. [Reproduced]**

The request timeout is shortened to the time left in the run (`runner.py:242`), so the end of the run looks like a hang. If no time is left for the second try, nothing is sent, but that counts as "second try passed".

| Service | Run ends | Saved result |
| --- | --- | --- |
| Always returns 500 (a real bug) | During the second try | `not_confirmed`: "second try failed differently (hang)" |
| Healthy, answers in 1 s | During the first request | `flaky`: "hang… second try passed" |

Both statuses are settled, so a resume never runs the case again. In the end-to-end check, resuming sent 0 new requests. A real bug can be lost for good.

**Fix:** treat "the run's time ended" as its own outcome, not as a timeout. Leave the idea as `running`, write no verdict, and end with `time_limit` and `resumable`. Never decide `flaky` when the second try sent no requests.

### C2. After an early crash, resume says the run is finished with nothing tested

**Breaks D18. [Reproduced]**

On resume, the code only loads saved ideas. It never checks whether preflight and planning had finished (`orchestrator.py:266-315`).

- **Crash after preflight, before ideas are saved:** resume ran 0 tests and reported `queue_empty`, not resumable.
- **Crash during the AI plan call:** resume never asks the AI again, so the run silently continues without AI ideas.

**Fix:** save a phase marker (`preflight_done`, `baseline_done`, `ai_plan_done`) and continue from the first unfinished phase. Save all baseline ideas and their marker in one transaction.

### C3. The go-deeper policy almost never runs

**Breaks D14, D21. [Reproduced]**

There are three separate causes:

1. **`--deepen-policy fixed_depth` does nothing with the rules planner.** The default is one round, and the policy returns immediately on the last round (`orchestrator.py:473`). One confirmed bug gave 0 policy decisions.
2. **With AI, there are only two checkpoints per run part,** and every confirmed bug can use one straight away (`orchestrator.py:750`). With 9 confirmed bugs, the AI was shown 4. The other 5 were never considered.
3. **Cheap checks use the 20-test limit first.** The policy can't run while any cheap check is waiting.

| Operations in a simple schema | Cheap checks | Limit per part |
| --- | --- | --- |
| 6 | 24 | 20 |
| 12 | 45 | 20 |
| 20 | 73 | 20 |

In the 12-operation run, 14 bugs were confirmed, the AI plan was paid for, 0 AI ideas ran and 0 policy decisions were made. A resume doesn't repair this, because bugs from earlier parts are ignored (H2).

**Fix:** remove the link between the policy and `max_rounds`; limit it by AI calls, depth, children and time, as decided. Collect new failures and ask once per batch. Run it for rules-only runs too.

**Decided on 31 December 2026, after this review:** cheap checks don't count towards the 20-test limit (this part of D7). That fixes cause 3 once it is implemented. The run's time limit still applies to cheap checks, so large APIs may need several parts.

### C4. Retries don't cover network problems

**Breaks D16. Known gap in the PR, but the cause is wider. [Reproduced]**

- **Lost connection:** two dropped connections and then a healthy service gave `confirmed crash`. That is a false bug.
- **Why:** retries run only if 0 requests were sent (`runner.py:1426-1434`). A lost connection counts as a sent request, so it never gets there.
- **What does get retried:** an invalid test template. It was tried 3 more times and reported as "the service did not reply", although nothing was ever sent.

**Fix:** put no-reply results in their own class before the verdict. Retry them up to the maximum, then report the failure with the note "the service did not reply". Mark template errors `invalid` with no retry.

## 4. High: fix before the next blind evaluation

### H1. Stopping is slow and throws away finished results

**Breaks D17, D20. [Reproduced]**

- The stop signal is only checked between tests. With a stub taking 0.2 s per request, `SIGTERM` during a burst took 24 s to end the run. A soak can run for up to 60 s and an AI call for up to 90 s. Kubernetes normally kills a pod 30 s after `SIGTERM`.
- If the stop arrives during a test, the result is thrown away even when it is complete (`orchestrator.py:714-720`). A failure already confirmed was set back to `running` and confirmed again after the resume.

**Fix:** pass the stop event into the runner's request loops. If the test finished, save its result before stopping.

### H2. Resume loses more state than the PR lists

**Breaks D18, D22. [Reproduced, except where noted]**

- **Known:** earlier confirmed bugs aren't considered for going deeper, and verdict counts cover only the last part.
- **Coverage is also wrong.** All 5 endpoints were tested over two parts, but `report.md` said 2 / 5.
- **Usage is saved only at a clean stop.** After `kill -9`, requests, AI calls, tokens and duration were all 0.
- **`--max-ai-calls` is documented as per part but counts the whole run.** With a limit of 2, part 2 made no AI calls.
- **The time for child ideas has the same mix-up.** Total use is compared with one part's budget, so later parts can lose all child time. [Read]
- **Scores start again from zero,** so the same waiting idea can get a different score after a resume. [Read]

**Fix:** rebuild `executed` and the scoring state from the saved results, calculate counts and coverage from SQLite, and save usage after every test and AI call. Keep "this part" and "whole run" as separate counters.

### H3. The resume command in the report doesn't work

**Breaks D18. [Reproduced]**

- `report.md` prints `percuss run --resume <dir>`. That exits with "the following arguments are required: --schema, --limits, --url, --reset".
- Resuming against a different `--url` is accepted. Results from two services were mixed in one run, under the first address.
- `--planner` defaults to `rules`, so forgetting it on resume silently turns the AI off. The policy and scoring settings have the same risk. [Read]

**Fix:** on resume, load everything from the saved run and `inputs/`. Allow only new limits for the part. Refuse a different URL. The API key must still come from the environment.

### H4. Preflight fails on healthy endpoints

**Breaks D6. [Reproduced]**

On a healthy service with accounts and orders, 5 of 8 normal requests returned 404:

- **It deletes the item first.** Requests with an ID run in alphabetical order, so `DELETE` comes before `GET` and `PUT` (`runner.py:1106`).
- **It mixes up IDs.** Only the first `id` is kept, so order endpoints were called with an account's ID (`runner.py:1169`).

This also lowers the chance score of those endpoints, and the AI doesn't get their working request.

**Fix:** keep IDs per resource, run `DELETE` last, and create a new item if needed. A preflight request that gets a 5xx or no reply should become a waiting idea, because D16 says every failure is tested again. Using the working request inside the later tests would be a good next step.

### H5. The AI's answer is lost when it matters most

**Breaks D3, D21. [Reproduced]**

- If the policy answer is invalid or cut off, the saved raw answer is empty, with 0 tokens and no cost (`policy/builtins.py:386-402`). The run's total cost is then too low.
- The policy's finish reason is always saved as `stop`, even when the provider said `length` (`policy/builtins.py:356`). A cut-off answer looks complete.
- If the AI leaves out a bug, no decision is saved, but the bug is marked as handled and never asked about again.

**Fix:** save the raw answer, usage and real finish reason before parsing. Record "no decision returned" for missing bugs, and use `fixed_depth` for them.

### H6. A confirmed bug pushes the whole endpoint down the list

**Breaks D8. [Reproduced]**

- After a confirmed 500, a different type of test on the same endpoint dropped from 13 to 9. Newness went from 5 to 1 for the whole endpoint, not only for similar ideas (`scoring/builtins.py`, `NewnessScore`).
- Chance didn't go up, because a fast 500 doesn't count as "strange".
- A 500 in a setup step should count as strange, but never does. The score looks for `status_codes`, which the runner doesn't write.

An earlier run found a separate 5xx on an endpoint already confirmed as slow, so this can hide real bugs.

**Fix:** lower newness only for the same endpoint **and** test type. Mark confirmed crashes and 5xx as strange. Write `status_codes` in `step_failures`.

### H7. A slow AI can stop the cheap checks from running

**Breaks D14. [Reproduced]**

The AI plan runs before the first cheap check and isn't limited by the time left. With a 2 s AI answer in a 1.5 s run, 0 tests ran. In a real run, one call can take up to 90 of the 600 seconds.

**Fix:** run the cheap checks first, then ask the AI. This is simpler than running both at once, and the AI can then see the results. In all cases, limit AI calls to the time left.

## 5. Medium: can follow in a second PR

| ID | Finding | Fix |
| --- | --- | --- |
| M1 | **Narrowing a `mixed` bug changes the test. [Reproduced]** The child becomes a `sequence`, so the steps no longer run at the same time, and only the last step is reduced. A "works" result then proves nothing. From reading, `soak` has a similar problem. (D21) | Keep the probe type and reduce one thing at a time. Skip types that can't be narrowed. |
| M2 | **Run numbers can repeat. [Reproduced]** Deleting `exp-2` makes the next run `exp-2` again. Without `--name`, `x/test` and `y/test` both get the ID `test-1`. (D23) | Keep the last number in a small counter file, and add a unique ID to the run's data. |
| M3 | **No report after a crash. [Reproduced]** After `kill -9` there is no `report.md`, and no command to build it, although the function exists. (D22) | Add `percuss report <run-dir>`. |
| M4 | **`unclear` isn't in the decided status list. [Read]** It is neither settled nor picked up on resume, so failed resets and setup problems stay stuck. (D2, D18) | Decide what it means. I suggest running it again on resume, with a maximum. |
| M5 | **The AI chance hint is active. [Reproduced]** ADR 0005 and D15 leave it for later. The prompts don't ask for it, but a hint in an answer changes the score. | Remove it, or update the ADR. |
| M6 | **The version check is weak. [Read]** The Git commit is saved but not compared, and it is read from the current folder, not Percuss's. Code can change under the same version number. Scoring settings aren't saved. (D18, D22) | Compare a hash of Percuss's own code, and save the scoring file. |
| M7 | **Only the chosen idea's score is saved. [Read]** You can't see why another idea waited, although all scores were calculated. (D12, D22) | Save every score, or save when it changes. |
| M8 | **The child time limit isn't enforced when a test is picked. [Read]** It is only checked before adding children. (D14) | Check it before running a child, and keep the rest as `waiting`. |
| M9 | **A power cut can lose the latest saves. [Read]** SQLite uses `synchronous=NORMAL` with WAL, which protects the file but not always the last change. (D18, D20) | Use `synchronous=FULL`. There are few writes, so the cost should be small. |

## 6. Low: clean-up

- **L1. The core is growing.** `Orchestrator.run` is about 600 lines, and the confirm code is written twice in `runner.py`. This PR's own rule in `AGENTS.md` asks for a small core. Split it into recover, plan, pick, record and policy steps.
- **L2. Unused code.** `compute_round_batches`, `build_review_prompt`, `validate_review_response`, `plan_hypotheses` and `write_report` are no longer used by a run. Some are still tested, which makes coverage look better than it is.
- **L3. Outdated docs.** `cli.md` still says the reset runs before the confirmation. `formats.md` still says `ledger.jsonl` is never rewritten and that the AI's order is used.
- **L4. A lost safety note.** The edit to `formats.md` removed the line saying response snippets in the AI digest are cut to 200 characters and marked as untrusted. The code still does this, so restore the line.
- **L5. Export and report gaps.** `percuss export` leaves out run settings and rejected AI items. Rejected items also appear as an endpoint called `? ?` in `report.md`.
- **L6. Extra reset.** After a failure, the service is reset twice: after the confirmation and before the next test. With a slow reset command, skip the second one if the first worked.

## 7. Tests to add

The new tests mostly cover the normal path. For example, the interrupt test sets the stop signal before the run starts, so nothing is ever interrupted. These tests would have caught the Critical findings:

1. Time runs out during the first request, and during the second try. No final status is saved.
2. The process dies after each phase. Resume ends with the same ideas and results as a run that wasn't stopped.
3. Two lost connections, then a healthy service: not a bug. Four lost connections: reported with "the service did not reply".
4. More cheap checks than the test limit: AI ideas and policy decisions still happen.
5. Five or more confirmed bugs: every one gets a policy decision.
6. The exact command printed in `report.md` works.
7. Preflight on a healthy service with two resources: every request succeeds.

Add a CI job that runs `pytest` and `make check-docs`, because the PR currently has no automatic checks.

## 8. Suggested order

1. **Stop counting cheap checks towards the 20-test limit** (section 3, C3). This is now decided, and needs a line in an ADR before the code changes.
2. **C1, C4 and H1 together.** They all concern what counts as a finished result.
3. **C2, H2 and H3 together.** They are all part of resume.
4. **C3, H5 and H7 together.** They are all about when and how the AI is asked.
5. **H4 and H6**, then merge.
6. Medium and Low in a second PR.

Don't start the next blind evaluation before step 5. With C3 open, it would mostly measure the cheap checks and not the new design.

## 9. What works well

- Starting a new run in a used folder is refused, and a lock stops two processes from sharing a run.
- The AI can't drop, block or reorder cheap checks in the waiting list.
- Case IDs come only from the test's content, and the database refuses a repeated attempt number.
- Confirmation happens before the reset, needs the same type of failure, and the report says so.
- Scores and policies are separate modules, and a test adds a new score without changing the main loop.
- The PR separates decided from open items and lists two of its own gaps.
