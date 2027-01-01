# Percuss review: questions and answers

31 December 2026. Notes from a discussion between Hamed and Claude about [eval-2-review.md](eval-2-review.md). This is a record of the discussion, not live spec: agreed points should move to an [ADR](../decisions/README.md) or the [backlog](../roadmap/backlog.md).

Percuss's core idea is sound, but it needs fixes to how it picks and runs its tests. After that, compare it with simpler tools to decide whether to continue.

These are the questions from the voice call on 31 December 2026, in order. The questions are tidied up because the call transcript has misheard words. Answers that were wrong or too strong on the call are corrected here and listed at the end.

## The review's main points

### Can we go through the main points one by one, in simple words?

**1. Some "missing" bugs had been found before.** Earlier runs confirmed three types of failure that the second blind test missed:

- One test was waiting in the list but never ran.
- One test was never suggested.
- One test used an ID that didn't exist, so it never tested the real problem.

**2. Many tests were wasted.** Percuss could run 20 tests.

- 3 of them found the same bugs again.
- 7 were rejected by the service, 5 of those on the first request.
- The run used 350 of its 600 seconds and left 20 ideas untested.

**3. Percuss has bugs of its own.** The review lists ten. For example, one test creates, updates and deletes an item, but Percuss only judges the last step. If the update step gives a server error, Percuss marks the test "unclear" and doesn't report a bug.

**4. There isn't enough proof yet.** Each version was run once, and results change from run to run. You can't tell whether a change helped or you got lucky.

## The comparison and the next step

### What is the main point of the comparison?

It answers one question: is Percuss worth building?

There are two easier options. Schemathesis is a free tool that creates many API requests automatically. You could also ask a normal coding agent to find bugs in the API. If either finds as many real bugs as Percuss, the extra work in Percuss isn't paying off.

The review found no recorded result for this comparison. It calls it the project's central bet.

### So what should I do?

1. Fix Percuss's own bugs and make the three fixes in the next section.
2. Run Percuss, Schemathesis and a normal coding agent on the same service, several times each. The review asks for at least 5 runs per version.
3. Count the different real bugs each one finds.
4. If Percuss clearly wins, continue. If it doesn't, change direction.

Decide what counts as a win before you start. The review also advises using a new service, because Percuss has already been tuned with feedback from the current one.

## The three fixes

### What are the three fixes?

1. **Write down what happened to every idea.** This includes ideas that never ran.
2. **Start with a normal request that works.** Attack an endpoint only after that. If the attack is then rejected, you know the attack caused it.
3. **Always run the simple, cheap checks.** The AI shouldn't be able to skip them.

### What does the first fix mean?

Percuss creates ideas such as "maybe this endpoint breaks with a huge list". Some are tested and some are not. For the ideas that never ran, Percuss saves only how many there were, not which ones. When a bug is missed, it is hard to find out why.

The fix is a simple log with one final status for every idea: tested, blocked, never reached, dropped by the AI, invalid or duplicate.

## The list of ideas: queue and scoring

The first three answers are general background. They don't come from the review. The last part describes Percuss's own code.

### Do these systems keep a database of ideas, try them, and add more detailed ones to the end, like a queue?

That is close. A common way is a priority queue: a list where the best idea goes next, not the oldest one. Each idea has a status, such as waiting, running, done or skipped. When a test finds something interesting, the tool adds deeper ideas, and those can jump ahead.

It doesn't need a big database. A small local one or plain files can be enough. D19 covers that choice for Percuss.

### What does "breadth first" mean?

It means trying a little of everything first: one or two simple ideas on every endpoint. The tool goes deeper only where something looks suspicious, such as a slow reply or a strange error.

### How do they score ideas? Is it mostly time?

Time is only one part. A simple score can mix three things:

| Part of the score | Question | Gets a higher score |
| --- | --- | --- |
| Chance | How likely is it to find a bug? | An endpoint that already acted strangely |
| Cost | How quick is it to try? | One fast request, not a long load test |
| Newness | Has this been tried before? | An endpoint or bug type not tested yet |

### What does Percuss do today?

This wasn't covered on the call. I checked the code afterwards.

- Percuss already has a waiting list, and its built-in ideas start breadth first.
- It has a fixed ranking by type of test, but no score that changes with results.
- When the AI is on, the AI's order replaces the starting order.
- After each round, the AI can add deeper ideas. They go to the front unless the AI chooses another order.

The review doesn't ask for a scoring system. It suggests running all the cheap checks first, then letting the AI investigate what they find. It also advises against abstract cost scores, because measured time is enough.

## Design and architecture decisions

D1, D2, D3, D6, D8, D12, D13, D14, D15, D16, D17, D18, D19, D20, D21, D22 and D23 are decided. D1 was already accepted in the repository, and Hamed agreed to the others on 31 December 2026. Everything else is a recommendation until Hamed agrees to it.

**For the coding agent:** use this section to discuss and prepare the backlog. Don't implement items marked Proposed or Open. A change to an accepted decision needs a new decision record in [`docs/decisions/`](../decisions/README.md) first.

| ID | Decision | Status | Main code affected |
| --- | --- | --- | --- |
| D1 | The AI suggests tests. Plain code runs them, judges them and repeats each break to confirm it ([ADR 0001](../decisions/0001-stage-1-foundation.md)). | Decided | None, keep as is |
| D2 | Save one final status for every idea, including ideas that never ran. | Decided | `orchestrator.py`, `ledger.py` |
| D3 | Always save the AI's prompts and raw answers, plus the version and settings of each run. | Decided | `ai_planner.py`, `orchestrator.py` |
| D4 | Fix the ten engine defects in section 3 of the review, each with a regression test. | Proposed | `judge.py`, `runner.py`, rules |
| D5 | Add planted bugs to the sample service, each with a healthy twin. Measure how many Percuss finds over 5 runs. | Proposed | `tests/sample_service.py` |
| D6 | Start every run with one normal request to every endpoint, before any attack. Marking an endpoint "blocked" when none works is still proposed. | Decided | `runner.py`, `judge.py` |
| D7 | Run all cheap checks outside the AI's budget. Treat the 20-test cap as a planning limit, not a safety limit. | Proposed | `orchestrator.py`, `safety.py` |
| D8 | Give each waiting idea a score: chance + cost + newness, 1 to 5 each. The highest total runs next, and scores change with results. This is the starting version. | Decided | `planner.py`, `ai_contract.py`, `orchestrator.py` |
| D9 | Group duplicate findings by endpoint, type of failure and what caused the stress. Never delete the records. | Proposed | `reporter.py` |
| D10 | Extend the test language: setup first, then different requests in parallel, with every step judged. | Proposed | `models.py`, `runner.py`, `template.py` |
| D11 | Compare Percuss with Schemathesis and a plain coding agent on a new service, with the pass mark set first. | Proposed | None |
| D12 | Make scoring and metrics extendable. Adding a metric or a score, or changing the calculation, must not mean editing the main loop. | Decided | New scoring package, `signals.py`, `orchestrator.py` |
| D13 | Plain code calculates the score. The AI may only give a hint about the chance, and the hint is saved. | Decided | `ai_contract.py`, new scoring package |
| D14 | Protect the cheap catalog and schema checks so they always run. The AI adds ideas on top and branches from results, within limits. Start with 3 levels and 3 children per idea, both adjustable. | Decided | `orchestrator.py`, `ai_contract.py`, `planner.py` |
| D15 | Keep the first version simple, and test HTTP API endpoints only. Other kinds of connection may come later. | Decided | None, sets the scope |
| D16 | Test every failure once more straight away, then reset the service. It counts as a bug only if it fails the same way. Retry unclear results, such as network problems, up to 3 times, then report them. Save every result. | Decided | `runner.py`, `judge.py`, `ledger.py` |
| D17 | Give every test case a unique ID made from its content, plus a number that goes up each time it runs. Check its saved status first. A case with a sure result, failure or success, never runs again in the same run, and no case is repeated by accident. | Decided | `models.py`, `ledger.py`, `orchestrator.py` |
| D18 | Make a stopped run resumable from the same state. Finished cases must not run again. The design below is still proposed. | Decided | `ledger.py`, `orchestrator.py`, `cli.py` |
| D19 | Save everything about a run on disk, in SQLite. A command exports the data to files. Using SQLite needs a new decision record. | Decided | New storage module, `ledger.py`, `reporter.py` |
| D20 | Stop a run automatically in several ways. Save everything before stopping, so the run can continue another time. The list of stop rules is still proposed. | Decided | `orchestrator.py`, `cli.py`, `runner.py` |
| D21 | When a test fails, a flexible policy decides whether to go deeper towards the cause. The AI makes the decision, with enough context. The details are still proposed. | Decided | New policy module, `ai_contract.py`, `signals.py`, `orchestrator.py` |
| D22 | End every run with a full report and a saved snapshot. Every bug must be traceable from the first idea to the last child. The contents are still proposed. | Decided | `reporter.py`, `ledger.py`, `orchestrator.py` |
| D23 | Never overwrite a saved run. It can only be resumed. Every run gets its own folder and a unique ID with a number that always goes up. If the folder already contains a run, Percuss stops. | Decided | `cli.py`, `ledger.py`, New storage module |

The review suggests roughly this order: D2 and D3, D4, D5, D6, D7, D9, D10, then D11. D8, D12, D13 and D14 belong with D7, because they all change how tests are chosen. D16 to D20 and D23 belong with D2, because they use the same saved status. D21 comes after D14 and D16, because it needs child ideas and confirmed bugs. D22 needs the records from D2 and D3, so build those two first.

### D15: the first version, kept simple

The order below is decided. For example, with three endpoints:

1. **Basic calls.** The three endpoints go at the top of the list, with one normal request each.
2. **Cheap checks.** Checks from the catalog and the API schema come next.
3. **AI ideas.** New ideas and child ideas go underneath.

Plain code reads the endpoints and request bodies from the API schema, as it does today. The AI isn't needed for that. Some endpoints need an ID that already exists, so their basic call must come after a request that creates or lists one.

**What to leave for later (proposed)**

- Connections other than HTTP APIs.
- The AI's hint about chance. The AI still suggests ideas and child ideas.
- The larger test language (D10).

Keep the scoring modules separate from the start (D12), so these can be added without a big refactor.

### D8: how ideas are scored

Each idea gets three numbers from 1 to 5. They are added up, and the highest total runs next.

| Part | 5 means | 1 means |
| --- | --- | --- |
| Chance | Very likely to find a bug | Unlikely |
| Cost | Very cheap to run | Slow or heavy |
| Newness | Nothing like it was tried | Almost the same test already ran |

When an endpoint acts strangely, the chance goes up for every idea on that endpoint. Here is an invented example, after `POST /orders` gives a slow reply:

| Idea | Chance | Cost | Newness | Total |
| --- | --- | --- | --- | --- |
| First check of `GET /reports` | 3 | 5 | 5 | 13 |
| Bigger list on `POST /orders` | 3 → 5 | 4 | 3 | 10 → 12 |
| 60-second load test on `POST /orders` | 2 → 4 | 1 | 5 | 8 → 10 |

**Rules to keep the score safe (proposed)**

- **Cheap checks always run (D7).** The score decides their order, not whether they run.
- **Heavy tests get reserved time.** Their low cost score could otherwise keep them waiting forever.
- **A confirmed bug lowers the newness of similar ideas.** Otherwise the higher chance would send Percuss back to the same bug, which caused duplicates in the second blind test.
- **Cost comes from facts:** the number of requests, data size and duration.
- **Ties need a fixed rule.** Three small numbers often give the same total. Use the current breadth-first order.

These rules replace the earlier idea of three fixed levels. They keep its two useful parts: cheap checks always run, and heavy tests have their own time.

### D12: how to make it extendable

The requirement is decided. The design here is proposed.

1. **One small module per score.** Each takes an idea and the results so far, and returns a number and a short reason.
2. **A registry holds the modules.** Percuss's rules already work this way (`RuleRegistry`), so the pattern is familiar.
3. **One separate, replaceable function combines the scores.** It starts as a simple sum.
4. **Settings live in a file.** Turning a score off or giving it more weight needs no code change.
5. **Metrics are collected separately from scores.** Several scores can use the same metric.
6. **The main loop only asks for the next idea.** It knows no score by name.
7. **Every score is saved with its parts and reasons,** so you can see why an idea ran or waited.

Percuss already has two places to add metrics: `Observer` in `observers.py` and the extra signal extractors in `signals.py`. Their data reaches only the records and the AI's review today, so it must also reach the scores. Neither can be switched on from the command line yet.

**Done when:** a test adds a new metric and a new score without changing `orchestrator.py`, and another test changes a weight using only the settings file.

### D13: who gives the score

Plain code calculates it. The same results then always give the same order, which makes runs easier to compare, test and explain.

The AI still helps in two ways. It suggests new ideas, and it may give a hint from 1 to 5 about how likely an idea is to find a bug. The hint is only one input to the chance score. It is checked, limited and saved. If the AI gives no hint, scoring still works.

### What happens after the first round?

This came up at the end of the call and is not settled yet. The idea was that the first round has no scores, because there are no signals yet. Percuss starts with a few signals, and more can be added later (D12). After the first round:

1. Plain code scores the waiting ideas, using the signals.
2. The idea with the highest score runs.
3. The result and any new signals are saved. Every failure is tested again straight away (D16).
4. Plain code updates the scores. A confirmed bug lowers the score of similar ideas.
5. Between rounds, the AI adds child ideas where something looked strange.

This repeats until the time or the test budget runs out, or the list is empty.

### D14: where ideas come from and how they branch

The main idea is decided: the cheap checks always run first and cover every endpoint, and the AI adds to them but can't block them. The limits of 3 levels and 3 children per idea are also decided, and both can be adjusted. The other two limits below are still proposed.

```mermaid
flowchart TD
    catalog["Failure catalog<br/>cheap ones always run"] --> list
    schema["Rules on the API schema<br/>cheap ones always run"] --> list
    ai["New AI ideas<br/>added on top"] --> list
    list["One waiting list<br/>basic calls to every endpoint first,<br/>then plain code picks by score"]
    list -- "next idea" --> run["Run and judge the test<br/>plain code, after every pick"]
    run -- "new scores" --> list
    run -- "results" --> review["AI reviews the signals<br/>between rounds"]
    review -- "child ideas, within limits" --> list
```

**How it works**

1. **Start wide.** Send one normal request to every endpoint. Then run one cheap check on every endpoint, then a second one on every endpoint, until all cheap checks are done. In each pass, the riskiest endpoints go first.
2. **Let the AI plan at the same time.** Its ideas join the list, but they can't remove or delay the cheap checks.
3. **Go deeper where there is a signal.** Between rounds, the AI reads the results and adds child ideas. Each child must name its parent and the signal that caused it.
4. **Score the children like every other idea.** They don't jump to the front automatically.
5. **Finish with heavy tests,** in their reserved time.

**Limits on branching**

A child idea can create its own child, so the depth needs a limit. The policy in D21 decides whether to go deeper. The limits here are only the hard stop. An idea that is too deep is saved as "not run", with the reason. These starting numbers are guesses. They belong in the settings file, and the run logs should correct them.

| Limit | Start with | Why |
| --- | --- | --- |
| Depth | 3 levels in total: an idea, its child and its grandchild | Today's three rounds already allow no more |
| Children per idea | 3 | One strange result can't fill the list |
| Time for all child ideas | One third of the run | Other ideas still get a turn |
| No new signal | That branch stops | Avoids repeating the same bug |

**What is the same today, and what is different**

| Topic | Today | New flow |
| --- | --- | --- |
| Sources | Catalog, schema rules and AI already share one list | Same |
| First step | The AI plans before any test runs | Basic calls, then cheap checks, start straight away |
| Order | The AI's order comes first | Plain code's score decides |
| Basic checks | The AI can drop them or leave them waiting | Cheap ones always run |
| Early stop | The AI can end the whole run | The AI can end only its own branches |
| Children | The link to a parent is optional | Parent and signal are required |
| Limits | Only the total: 20 ideas, 3 rounds, 600 seconds | Also depth, children per idea and time |

The review also asks for a first pass of cheap checks and then an AI investigation. The single score and the branching limits are additions from this discussion.

If the 600 seconds run out during the first pass, the remaining checks are saved as "not run". They are never lost silently.

### D16: how a bug is confirmed

**The rule (decided)**

1. **Always confirm.** Every failure is tested once more before it counts as a bug, also when the API replied with a clear error.
2. **If it fails the same way again,** it is "confirmed" and reported as a bug. From then on, that case never runs again in this run (D17).
3. **If the second try passes,** it is saved as "flaky".
4. **If the result is unclear,** Percuss can't say whether it is a failure, for example because of a network problem. Only then does it use retries, 3 at most. This is separate from confirming a failure. If there is still no reply, it reports the failure, because a crashed service can look just like a network problem.

**When to test again (decided):** straight away, not at the end of the run. Hamed's reason is that the failure may only happen when the service is at its limit. Later, Percuss would have to send all the calls that led to that peak again.

**Confirm first, then reset (decided).** Hamed wants to keep this simple for now. Percuss sends the failing test again without a reset, while the service is still in the same state. After that, it resets the service and moves on to the next test.

**One limit to know:** without a reset, the second try can fail only because the first failure left the service broken. The report should say that the bug was confirmed without a reset. A second check after a reset is left for later.

**The details (proposed)**

- The user can change the maximum of 3 retries.
- If the second try fails in a different way, the case is saved as "not confirmed", with both results.
- A failure with no reply after 3 retries is reported with the note "the service did not reply", so the reader can tell it apart from an error the API returned.

**Today:** Percuss repeats a break once, straight away. These parts have to change:

- It resets the service before the second try. The reset has to come after it.
- It accepts any failure the second time, even a different one.
- It doesn't repeat a failure in a setup step.
- It saves nothing until the repeat is finished.
- It has no extra retries for unclear results.

### D17: one unique ID per test case

The ID is a short code calculated from the content of the test:

- the method and the endpoint
- the request data
- the type of test
- the load: size, repeats, parallel requests and duration

The same test always gets the same ID, whoever suggested it. The AI's description is not part of the ID, because the same test can be described in different words.

Before a test runs, code looks up its ID. If the case is settled, it leaves the waiting list and is saved as "duplicate", with a link to the first one.

**Never run a settled case again (decided).** Hamed called this very important. A case is settled when Percuss is sure of its result, whether that is a failure or a success. Percuss saves the result and never runs that case again in that run, even after a resume. Its child ideas can still run, because they are different cases.

It is the same case when the method, the endpoint, the request data and the load are all the same. For example, a GET call to `/profile` with the same payload and the same number of items is the same case. With a different number of items, it is a new case.

**Which statuses are settled (proposed).** "Confirmed" and "no bug found" are clearly settled. "Flaky" and "not confirmed" also count as settled once the retries are done, so Percuss doesn't keep repeating an unclear case.

**A number at the end (decided).** The same test may run several times, so each run of it gets the ID plus a number that goes up. If Percuss finds that the ID is already there, it uses the next number. For example, `a3f9-1` is the first run of a test and `a3f9-2` is the second.

**When a repeat is allowed (proposed).** The ID says which test it is, and the number says which try it is.

- **Skipped:** the same idea suggested again by accident, for example by the AI.
- **Allowed, with the next number:** a repeat on purpose before the case is settled, such as the second try after a failure (D16). After that, no more repeats.

**Statuses:** waiting, running, suspected, confirmed, flaky, not confirmed, no bug found, blocked, not run, dropped by the AI, invalid and duplicate. This is the same list that D2 needs.

**Today:** IDs are only numbers in order, such as `rule-001`, so they can mean something else in the next run. Percuss compares new AI ideas with earlier ones, but only inside one run.

**Two limits to know**

- The ID finds the same test, not the same bug. Two different tests can find one bug. D9 handles that.
- Settled cases are skipped only inside one run, also after a resume. A new run starts fresh and never checks the results of past runs, however many there are (decided). This also lets Percuss notice when a bug is fixed.

### D18: how to resume a run

A run can stop because the machine shuts down, someone stops it or the time runs out. It must continue from the same state, not from the start.

**One long run in parts (decided).** Hamed's example: a run needs 2 hours, but it can't run for 2 hours without a break. It is split into 8 parts, and each part resumes the same run. When all scenarios are done, the run is complete. After the service is fixed, the user starts a new run, which doesn't look at the old one (D17).

**What this changes:** 2 hours in 8 parts is 15 minutes per part. Today's hard limits are 10 minutes and 20 tests for the whole run, so both must change. The user needs to be able to set the limits for each part and for the whole run (proposed).

**What to save, after every change**

- The run's settings, plus a fingerprint of the API schema, the limits, the catalog and the Percuss version.
- Every idea, with its ID, parent, status and score.
- Every result and signal.
- The AI's answers, so they are not requested again.
- The time, tests and rounds already used.

**What happens on resume**

| Status when it stopped | What Percuss does |
| --- | --- |
| Finished, with or without a bug | Doesn't run it again |
| Suspected | Continues with the confirmation and any retries that are left |
| Running | Runs that one test again from its start |
| Waiting | Keeps it in the list, with its score |

The state of the tested service doesn't need saving, because Percuss already resets it before each test.

If the schema, limits, catalog or Percuss version changed, Percuss should refuse to resume and say what changed. Otherwise old and new results would be mixed.

**Today:** Percuss can't resume. It saves each result as soon as the test ends, which is a good base. These parts are missing:

- The waiting list is only in memory, so it is lost when the run stops.
- Running again with the same output folder starts from scratch and adds to the same files, so the report mixes both runs.
- A shutdown can leave a half-written last line, and the reader would fail on it.

D19 covers where to save all this.

**Done when:** a test stops Percuss in the middle of a run and resumes it. No finished case runs twice, no idea is lost, and the report shows one run.

### D19: where to save it

Everything is saved in SQLite, because it is easier to query and manage than files. The data must also be exportable to files, so people and other tools can analyze it.

| Need | SQLite | Files like today's |
| --- | --- | --- |
| Change a case's status or score | Update one row | Add a new line, then work out the latest one |
| Stop the same case running twice | The database can refuse a repeated ID | Our own code must check |
| Machine shuts down during a save | The unfinished change is undone | A half-written line must be repaired |
| Easy to read by eye | Needs a tool | Yes |
| Extra installation | None, it comes with Python | None |

**How to use it simply (proposed)**

- One small database file per run, in the run's own folder (D23).
- The database is the only source of truth.
- `ledger.jsonl` is still written from it at the end of every run, so people can read it and `report.md` keeps working.
- One small storage module does all the saving, so the choice can change later.

**Exporting the data**

The command is decided. The details are proposed:

- One command, such as `percuss export <run folder>`, writes the saved data to files.
- It exports ideas, results, signals, scores and AI decisions, each with its ID and parent, so the path to a bug stays traceable.
- It writes JSON Lines for tools and CSV for spreadsheets.
- It only reads the database, so it can run at any time and can't damage the saved run.

**This changes an earlier decision.** [ADR 0003](../decisions/0003-extensibility-seams.md) postponed SQLite, and the review also advised against it for now. Both came before the resume requirement. ADR 0003 planned SQLite for comparing many runs, which is still for later. This use is only for the state of one run. A new decision record should say so.

### D20: when a run stops

The AI can keep adding child ideas, so the list may never become empty. A run needs clear rules for when to stop.

**Stop rules (proposed)**

| Rule | Today | Proposed |
| --- | --- | --- |
| Time limit | 600 seconds at most | Keep |
| Number of tests | 20 at most | Keep a limit, but cheap checks don't count (D7) |
| AI use | 3 rounds at most | Also limit the number of AI calls |
| Empty list | Stops | Keep |
| Someone stops it | Ends without a summary or report | Save, then stop cleanly |

The first rule that is reached stops the run. The limits belong in the settings file.

**What happens at a stop**

1. Don't start new tests.
2. If a test was cut off, keep it as "running", so a resume runs it again.
3. Save everything, including the reason for the stop.
4. Write the report. If ideas are still waiting, say that the run can be resumed.

**Saving only at the stop isn't enough.** A crash or a power cut gives no chance to save. Percuss must save after every change (D18), so the save at a stop is only the last small step.

**Today:** Percuss saves a reason when it stops, but "completed" can mean two things: the list was empty, or the test limit was reached. A test cut off by the time limit is saved as "unclear", as if it had finished.

### D21: when to go deeper after a failure

Hamed's example was Antithesis, a testing tool that doesn't stop at the first failure but goes down towards the real cause. This finds better answers, but it can cost a lot. So Percuss needs a policy, not only a fixed depth number.

**There are two reasons to go deeper**

| Reason | Question | Example |
| --- | --- | --- |
| Explore | Is there a bug further on? | 1,000 items are slow, so try 5,000 |
| Narrow down | What is the smallest thing that causes this bug? | 20 parallel writes with a big list fail. Try one write, then a small list |

**Today:** the AI is asked only to explore. Nothing narrows a bug down after it is confirmed. A size test stops at the first size that fails, and doesn't look for the exact limit.

**One limit to know:** Percuss sees only the service's replies. It can find the smallest request that causes a bug, but not the line of code behind it.

**How the policy works (proposed)**

1. A failure is confirmed (D16), or a strong signal appears.
2. Plain code collects the context for the AI.
3. The AI answers: go deeper or stop, explore or narrow down, the reason, and the child ideas.
4. Plain code checks the answer against the hard limits. The AI can't pass them.
5. The decision and its reason are saved, also when the answer is "stop".

To save cost, the AI decides about all new failures in one call between rounds, not in one call per failure.

**Context the AI gets**

- The failing request and reply, and a normal request that works.
- The endpoint's part of the API schema, and the service's limits.
- The protocol. This is only HTTP in the first version.
- What was already tried on this branch, and the results.
- The time, tests and depth that are left.

**What can be configured**

- **The policy itself:** "never go deeper", "fixed depth" or "AI decides". Each is a separate module, like the scores in D12, so new ones can be added.
- **The hard limits:** depth, children per idea and time for child ideas (D14).
- **When it applies:** for example, only for crashes and server errors.

If the AI doesn't answer, or the answer is invalid, Percuss uses "fixed depth".

**How it fits the other decisions**

- The AI still can't block the cheap checks (D14), and plain code still gives the score (D13). The AI decides only whether a branch continues.
- A confirmed bug lowers the score of similar ideas (D8). Ideas that narrow down that bug need an exception, or they would wait at the bottom of the list.
- Failures found while narrowing down are grouped under the first bug (D9), so they don't count as new bugs.

### D22: the report, the snapshot and the path to a bug

A run is only useful if someone can analyze it afterwards. There are two readers:

1. **The user of Percuss** wants to see what failed, and how Percuss got from the first failure to the cause.
2. **The developer of Percuss** wants to see why a bug was found or missed, to improve the tool.

**The path to a bug**

For every confirmed bug, the report shows the whole path from the first idea to the last child. This is an invented example:

```text
POST /orders, 20 at the same time, 500 items each  -> server error (first idea, from a rule)
|-- 1 request, 500 items                           -> works, so the size alone is not the cause
`-- 2 at the same time, 500 items each             -> server error
    `-- 2 at the same time, 1 item each            -> server error (smallest case)

Result: two orders at the same time are enough to cause the error.
```

Each step shows what changed from its parent, the result, who suggested it (rule, catalog or AI), and why Percuss went deeper or stopped. Steps that worked stay in the path, because they show what is not the cause.

**What the report contains (proposed)**

| Part | For the user | For improving Percuss |
| --- | --- | --- |
| Confirmed bugs, each with its path and a way to repeat it | Yes | Yes |
| What was tested, blocked and not run, for each endpoint | Yes | Yes |
| Why the run stopped, and whether it can be resumed | Yes | Yes |
| Every idea with its final status and score history |  | Yes |
| The AI's prompts, answers and reasons |  | Yes |
| Where the time went: AI, tests, resets and retries |  | Yes |

The user's report should stay short. The rest goes in a second, detailed report.

**The snapshot** is the saved run itself (D18 and D19), plus the settings and the Percuss version. Both reports are built from it, so they can be made again later without running any test. It can contain data from the tested service, so it should stay on the user's machine unless they share it.

**Today:** `report.md` lists confirmed bugs with a way to repeat them, and a flat table of child ideas with their parents. These parts are missing:

- The path from the first idea to the last child, shown as one story.
- The names of ideas that never ran. Only their number is saved.
- The AI's raw answers, and where the time went.
- A report when a run crashes or is stopped by hand.

**One limit to know:** the path shows requests to the tested API only. If that API calls other services inside, Percuss can't see them. The `Observer` hook could add that information later.

**Done when:** for every confirmed bug, a test can follow the path from the last child back to the first idea without a gap, and the report can be built again from the snapshot alone.

### D23: keep every run safe

This is decided: a run can be resumed, but never overwritten. Every run gets its own folder and unique ID, and a new run can't reuse that folder. The data stays safe for later analysis.

**Hamed's example:** Percuss runs in a Kubernetes pod with mounted storage. The results of one experiment are kept on that storage. If someone else could overwrite them, the experiment would be lost.

**The rules (decided)**

1. **Percuss adds a number at the end of every run ID,** and the number always goes up. The same experiment gets a new number each time, so the ID is always unique.
2. **Percuss checks the folder before it starts.** If the folder already contains a run, Percuss stops and changes nothing. This protects the data when someone picks an old folder by mistake.
3. **Only a resume can go back into an existing folder.** It uses the same run ID.

**The details (proposed)**

- The run ID is the experiment's name plus the number, such as orders-test-1 and then orders-test-2. The start time is saved inside the run.
- If two runs start at the same moment, only one can create the folder. The other takes the next number.
- Everything about the run is in its folder. A resume adds new results and never changes finished ones.
- **Only one Percuss process can use a folder at a time.** This stops two resumes from mixing their data.
- The user chooses where the run folders are created, such as the mounted storage. Percuss creates the new folder inside it.

**Two things to check for Kubernetes**

- **Shared network storage:** SQLite's file locking can be unreliable on some network drives. The coding agent should test this, or keep the database on the pod's own disk and copy it after every change.
- **The tested service:** Percuss only accepts `localhost` and `127.0.0.1` today. In a pod, that means the tested service must run in the same pod, or the safety rule needs its own decision.

```text
runs/orders-test-1/
|-- run.sqlite      all ideas, results, scores and AI answers
|-- inputs/         copies of the API schema, limits and catalog
|-- report.md       short report for the user
|-- details.md      detailed report for improving Percuss
|-- ledger.jsonl    readable copy of the results
|-- reproducers/    one file per confirmed bug
`-- exports/        files made by the export command
```

The whole run can then be copied, shared or archived as one folder. The AI key is never saved in it.

**Two kinds of ID**

| ID | Belongs to | Changes in a new run |
| --- | --- | --- |
| Run ID | One experiment | Yes, always |
| Case ID (D17) | One test, calculated from its content. A number at the end counts its runs | No, so two runs can be compared |

**Today:** the user chooses the folder with `--out`, and nothing checks whether it is already used. A second run in the same folder mixes its results with the old ones. It replaces the old report, and can replace the files that repeat a bug. The run ID contains only the date and time, so two runs in the same second get the same ID.

**Done when:** a test starts a second run on an existing folder and gets an error, with every old file unchanged.

### What has to change in the code

- **The AI's order wins today.** `validate_and_merge_ai_plan` and `validate_review_response` both apply it. The score has no effect until they change.
- **Tests run in fixed batches.** The loop takes a batch from the list and runs it to the end. For new scores to matter straight away, it must pick one idea at a time.
- **Only the AI creates follow-up ideas, and only between rounds.** Scoring can move waiting ideas up, but it can't create deeper ones.
- **Ideas have no cost, and results have no "strange" mark.** Both have to be added.

### Questions to decide

- [ ] Does the first round run without scores? If yes, it uses a fixed order: basic calls, then cheap checks, one endpoint at a time. Recommended: yes, because it is simpler.
- [ ] Should all child ideas together get at most one third of the run's time (D14)? Recommended: yes, as an adjustable starting value.
- [ ] Is the "leave for later" list right (D15)? Recommended: yes.
- [ ] Are the safety rules under D8 right? Recommended: yes, mainly the first three.
- [ ] What counts as strange? Recommended: a reply close to the slow limit, time that grows with size, a server error in a setup step, or a flaky case.
- [ ] When are scores updated? Recommended: after every test.
- [ ] How much time is reserved for heavy tests? No recommendation yet. The run logs from D2 should inform it.
- [ ] When the time limit stopped a run, how much time does the resumed run get? Recommended: a fresh time and test limit for each part, set by the user, with the total shown in the report.
- [ ] Which failures should Percuss narrow down first (D21)? Recommended: every confirmed crash and server error, and slow replies only if time is left.

## What I corrected from the call

- **Order of work.** One answer said to run the comparison before any redesign. The review puts it last, after the fixes.
- **Size of the fixes.** The call described the three fixes as small. The log is small, but the review treats the other two as design changes that need a written decision first.
- **Dropped ideas.** The call said nothing records them. Percuss does record ideas the AI drops, with a reason. The ones it loses are those that never got a turn.
- **Other tools.** The call said most tools use a priority list and that AFL works roughly this way. That was too broad. AFL keeps a queue of test inputs and favours the useful ones, which is related but not the same.

## Sources

- [The coding agent's write-up](eval-2-review-prompt.md)
- [Claude's review](eval-2-review.md)
- Percuss's code: [planner.py](../../src/percuss/planner.py), [ai_contract.py](../../src/percuss/ai_contract.py) and [orchestrator.py](../../src/percuss/orchestrator.py)

The numbers come from the review. I didn't rerun the tests. The descriptions of AFL and Antithesis are not checked against their documentation.
