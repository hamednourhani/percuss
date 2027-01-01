# Percuss staged plan

30 December 2026. Based on [draft-discussions.md](../history/draft-discussions.md) and the two reviews next to it. The numbers are proposals until the first run.

## The bet and the stages

Percuss has to prove one thing: **with the same time budget, it finds hidden failures that a good existing fuzzer misses, without raising more false alarms.** Every stage tests that claim a little harder. Each one ends with a decision to continue, stay or change direction.

| Stage | What you work on | What you measure | Continue when |
| --- | --- | --- | --- |
| 1. First Percuss | The smallest Percuss with schema rules, pattern catalog, and single-round AI planning | Failures found by Schemathesis, by rules only, and by rules plus AI | The AI finds a failure the other two miss |
| 2. Review and drill down | AI reads the results and digs deeper against an unseen service | Same score, plus a plain coding agent as a fourth competitor | Percuss beats Schemathesis and earns its place next to the plain agent |
| 3. A service you did not write | Open source services with real failures | Real failures reproduced, and reports worth reading | At least one real failure, with a reproducer |
| 4. Grow one direction | Load, source code or several services | Depends on the direction | Decided then |

Two rules keep the measuring honest:

- **Fix the pass mark before the run.** The numbers here are proposals. Change them now, not after seeing a result.
- **A finding counts only if it can be replayed.** Replaying the reproducer on a fresh copy of the service decides whether a finding is real. An AI saying "confirmed" counts for nothing.

## Stage 1: the first Percuss

A small trial supports this direction. On 30 December 2026, Schemathesis 4.36.5 ran against a two-endpoint service that turned slow above 1,000 array items. In two one-minute runs it sent about 13,900 requests and never an array longer than 55 items. It reported nothing, while one valid request with 10,000 items took 2 seconds. This is one easy case with short runs, so the real baseline still has to be measured.

### Brief: the first Percuss

```text
# Task: build the first version of Percuss (repo: percuss)

## Why
Percuss runs against a working service and finds valid inputs and conditions that
break it. Load generators and fuzzers already exist. The part worth building is
deciding where to look, and keeping an honest record of what was tried.

This version answers one question: does an AI find weak points that plain rules do
not?

## What it gets
- openapi.json, the API schema
- LIMITS.md, what counts as broken: crash, hang (10 s), any 5xx, or slow (median of
  5 sends over 1 s)
- the URL of a running service
- a shell command that resets the service to a clean state

It gets nothing else. Build and test against your own tiny sample service inside
the tests. Do not run Docker commands, and do not read files outside this repo.

## How it works
1. Plan. Collect hypotheses from the sources, remove duplicates, put them in order.
2. Run. Plain code runs each probe, one at a time, resetting the service in between.
3. Record. Every hypothesis and result goes into the ledger.
4. Report. Build a readable report from the ledger alone.

The AI only writes hypotheses and orders them. It never sends a request and never
decides a verdict. Treat its output as untrusted data: check it against the format
and drop what does not fit, with a logged reason.

## Where hypotheses come from
- Rules over the schema: arrays without maxItems, strings without maxLength, numbers
  without a maximum that control how much is returned, lists without paging, writes
  that several clients could send to the same resource at once.
- patterns.yaml, a small library of known failure patterns. Start with the outage
  behind this project: a neighbour sends a valid request with a far longer array
  than ever before. Add at most 5 more general ones.
- The AI: gets the schema, the limits, the patterns and the rule results. It adds
  hypotheses that no rule covers, especially ones that need stored data, a certain
  order or parallel requests. It also sets the order of the whole list.

percuss run --planner rules uses the first two. --planner rules+ai uses all three.
Everything else must be the same in both.

## The four probes
- single:   one request
- ramp:     the same request with one dimension growing, for example 10, 100, 1,000,
            10,000. Send each size once; if a send takes over 1 s, send 4 more times
            to check the median of 5. Stop at the first broken limit.
- burst:    the same request sent in parallel
- sequence: up to 5 ordered steps, for example create 1,000 records and then list them

## The ledger
Append-only JSONL. One record per hypothesis:
id, parent id (empty for now), source (rule, pattern or ai), claim, endpoint,
probe with its parameters, budget, what came back (status counts, response times,
connection failures), verdict, the bounds that were tested, and the reproducer.
Per run, also store: planner, model name, prompt, tokens, cost, requests, duration.

Verdicts, decided by plain code:
- confirmed:  a limit broke, and broke again after a reset
- refuted:    the service refused the final step's input with a clean 4xx (a 4xx or
              failed "save" on an earlier setup step in a sequence is "unclear")
- not found:  no limit broke within the tested bounds. Always show those bounds.
- unclear:    the probe did not work, or the budget ran out

Every confirmed hypothesis also writes one reproducer file:
{
  "claim": "short text",
  "breaks": "crash | hang | error | slow",
  "steps": [
    {"method": "POST", "path": "/things", "query": {}, "json": {},
     "repeat": 1, "parallel": 1, "save": {"tid": "/id"}}
  ]
}
- Steps run in order. The last step is the one judged.
  If it is sent more than once, all its sends are judged together.
- "repeat" is the total number of sends, "parallel" how many run at once.
- "save" keeps a value from the response (JSON pointer). Use it later as "{tid}".
- "{i}" is the send counter.
- {"$list": {"of": <value>, "count": 100}} builds a long array.
- {"$text": {"of": "a", "count": 100}} builds a long string.
- For "slow", set "repeat": 5 on the last step.

## Safety, enforced in code and not in a prompt
- Only localhost and 127.0.0.1. Refuse any other address, and do not follow redirects.
- At most 5 MB per request, 2,000 requests per hypothesis, 50 in parallel, 20
  hypotheses and 10 minutes per run, planning included. These are fixed maximums; a
  hypothesis can only ask for less.

## Build it so that I understand it
Language, libraries and structure are your choice. Keep dependencies few, and keep
planning, running, judging and reporting separate, so that each can be read and tested
alone. The model name and provider are configuration. Before writing code, show me the
hypothesis record and the runner's interface and wait for my OK. After that, work in
small commits I can read.

## Tests
Write a tiny sample service inside the tests, with one obvious weak point, one
field that is refused cleanly and one healthy endpoint. Test that:
- the weak point is confirmed, the refused field is refuted, the healthy endpoint is
  "not found" with its bounds
- the reproducer breaks a freshly started sample service again
- each safety maximum stops a probe, and a non-local address is refused
- broken AI output is dropped and logged, and the run continues
Use a fake AI in tests, so that they cost nothing and always behave the same.

## Out of scope
A second AI round, automatic drill-down, k6, Schemathesis inside the tool, source
code reading, URL without a schema, memory readings, parallel probes, a UI, a plugin
system, wrong business results.

## Done when
- All tests pass.
- This works against your sample service, and nothing in it depends on that service:
  percuss run --schema openapi.json --limits LIMITS.md --url http://localhost:8000 \
    --reset "curl -fsS -X POST <reset url>" --planner rules+ai --out runs/001
- runs/001 holds the ledger, the report and the reproducers.
- You tell me what you could not do or had to change.
```

### Measure stage 1

Run every setup against a clean external service with 10 minutes per run, and replay the emitted reproducers externally to score them.

| Setup | Runs | What it tells you |
| --- | --- | --- |
| Schemathesis | 3 seeds × 2 modes (10 min each) | What exists today |
| Percuss, rules only | 2 | What plain code can do |
| Percuss, rules plus AI | 5, same model and prompt | What the AI adds |

For each run, write down:

- failures found, per difficulty group (schema-visible, response-visible, state/order/concurrency)
- false alarms
- time until the first confirmed failure
- requests sent, and AI cost

### Decide after stage 1

| Result | Decision |
| --- | --- |
| In at least 3 of 5 runs, the AI setup finds a failure that both rules-only and Schemathesis's best single 10-minute run miss (still record Schemathesis's 6-run union alongside it), with at most 1 false alarm per run | **Continue** to stage 2 |
| The ledger shows the right suspicion, but the probe did not trigger it | **Stay.** Improve the probes |
| The AI never suspects the right place | **Stay.** Improve its context or try another model |
| After two rounds of improvement, the AI still adds nothing to the rules | **Change direction.** Make Percuss a rules tool with a good ledger, or stop and publish the result |

Response-visible failures may stay mostly unfound in Stage 1, because this version cannot react to what it sees. That is the reason for Stage 2, not a failure of Stage 1.

## Later stages

### Stage 2: review and drill down

**Work on:** After each round, the AI reads the ledger and decides what to drop and what to examine further. Each deeper question becomes a child hypothesis: which endpoint, how many requests, which input, what size. Limit it to 3 rounds. Evaluate against unseen failures.

**Measure:** Same Stage 1 score, 5 runs per setup. Add a fourth competitor: a plain coding agent with the same schema, URL and 10 minutes, and no Percuss. Anyone can do that today, so Percuss has to justify itself against it.

- **Continue:** Percuss finds at least 2 more failures than Schemathesis (median of runs). Against the plain agent, it finds more, or finds the same with lower cost or steadier results.
- **Stay:** It sees signals but does not narrow them down to a reproducer.
- **Change direction:** The plain agent does as well for the same cost. Then turn the runner, ledger and safety limits into something coding agents use, and drop your own planner.

With 5 runs, treat a difference of one failure as a tie.

### Stage 3: a service you did not write

**Work on:** Run Percuss unchanged against 3 open source services in local containers. Pick versions with a known crash or slowdown that was fixed later.

**Measure:** Known failures found, new failures found, false alarms, and the time you need to understand a report.

- **Continue:** At least one real failure with a reproducer that you confirmed yourself.
- **Stay:** It finds things, but the reports are noisy or hard to trust.
- **Change direction:** It finds nothing in all 3. Revisit the hypotheses and probes against real incidents.

The AI may remember famous bugs from its training. Prefer lesser-known projects, and count new failures as stronger evidence.

### Stage 4: grow in one direction

Pick the one direction where the earlier scores were weakest:

- **Load:** latency trend and throughput under pressure, with a tool such as k6
- **Source code:** more precise suspicions
- **Normal traffic samples:** learn the usual range, then push past it, as in your incident
- **Several services:** failures that travel from one service to another

Finding a system from only a URL stays last, because it is the hardest.

## Choices made for you

These were open in the notes. Change any of them before you start:

- **Crashes, hangs, errors and slowness only.** Wrong business results need rules that somebody has to write first.
- **No memory readings.** They are not visible over HTTP.
- **The pass marks:** 10 minutes, 5 runs and the thresholds in the tables.

To learn from this and not only steer an agent, read the hypothesis record and the runner line by line before you accept them. Those parts hold most of the idea.
