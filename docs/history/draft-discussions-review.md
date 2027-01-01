# Percuss: review of the discussion notes

Review of [draft-discussions.md](draft-discussions.md), 30 December 2026. Nothing here is decided.

## Verdict

The idea is worth building. The core shape is right: the AI proposes, plain code probes and measures, and a ledger records it. The weak part is how success would be judged. As written, Percuss could look good without being good. Fix that before writing the engine.

## Keep

- The hypothesis record, including an honest "not found".
- The split between AI and runner. It gives you replayable probes and a safety boundary.
- Reusing existing load, fuzz and fault tools.

## Change before building

### 1. Random fuzzing is too weak a baseline

[Schemathesis](https://schemathesis.readthedocs.io/en/stable/reference/cli/) already has `--max-response-time` to report slow responses as failures, and `--generation-maximize response_time` to steer generation toward slower inputs. It also supports stateful testing, custom checks and hooks. A reader who knows it will ask what Percuss adds.

Compare three setups with the same budget (requests, wall time, money):

1. Schemathesis, configured well.
2. Percuss with schema rules only.
3. Percuss with rules and AI.

The gap between 2 and 3 is what the AI is worth. The gap between 1 and 3 is what Percuss is worth.

### 2. Group findings by what it takes to find them

An array without `maxItems` is visible in the schema, so a simple rule finds it. Group results by what it took to find them, and report each group separately:

| Group | Found by | What it shows |
| --- | --- | --- |
| Visible in the schema | rules | the minimum any tool should reach |
| Visible only in responses | probing, then narrowing down | whether drill-down works |
| Needs state, order or concurrency | a reasoned guess about internals | where the AI could matter |

### 3. "Broke" needs a definition

"Slow" means nothing without a limit. Use explicit limits (for example p95 latency, error rate, timeout). Count a finding only if it comes with a small request sequence that reproduces it on a fresh instance.

For the first version I would cover crashes, hangs and limit breaches only. Wrong business results need rules that someone has to state, so add them later.

### 4. Two gaps in the loop

- **Memory is not visible over HTTP.** The loop says "look at response times, errors and memory", but the first version has only a schema, a URL and HTTP. Either drop memory from what the engine sees, or make telemetry an explicit knowledge level.
- **State contaminates probes.** A crash or 10,000 leftover records changes every later result. Reset the system under test between hypotheses and repeat latency measurements.

## An angle worth considering

Your incident was not only "an unbounded array". For over seven years the neighbors sent inputs within some normal range, and then one of them left it.

Percuss could take the schema **and a sample of normal traffic**, then push one dimension at a time beyond what has been seen: array size, string length, nesting, repetition, concurrency. The report would read like this (numbers invented):

> `items` is normally 1 to 20. Latency passes the limit at 900. The service stops responding at 8,000.

This gives a result that an operator can act on, and the ramping is plain code. The AI chooses which dimensions and combinations to try first. It also connects to your reliability background more directly than "AI API fuzzer" does.

Cost: it adds an input you may not always have. It can start as a handful of example requests.

## Prior art to read

I checked these lightly. Apart from the first and the Schemathesis options, I saw only search summaries.

| Work | Why it matters |
| --- | --- |
| [Defects4REST](https://github.com/ANSWER-OSU/Defects4REST-ReplicationPackage) | Four tools, including Schemathesis and RESTler, found 3 of 30 real defects. There is room, and it may serve as a later real-world test. I read the README, not the paper. |
| [LogiAgent](https://arxiv.org/pdf/2503.15079) | LLM agents that test business logic in REST APIs. About a third of its reports were reported as false positives. |
| [AutoRestTest](https://arxiv.org/html/2607.01063v1) | Strong recent REST fuzzer using LLM-generated values. |
| [ChaosEater](https://github.com/ntt-dkiku/chaos-eater) | A hypothesis, experiment and analysis loop with LLMs, for infrastructure faults. |

So "an LLM that tests APIs" is not new. What may set Percuss apart is load and latency behavior, a hypothesis ledger with drill-down, and an honest measured comparison. I found no tool doing exactly this, but my search was short.

On the tools you listed: [Toxiproxy](https://github.com/Shopify/toxiproxy) injects network faults only, and the first version does not need it. [RESTler](https://github.com/microsoft/restler-fuzzer) is not archived, but its last commit was in February 2026.

## Scope and priority

The later part of the notes already grows: five tools, several services, and extra infrastructure. That is the pattern you described from the harness you left. You also said Percuss is a tool to examine a system, not an experiment. Keep it that way, and use one question only as the measuring stick:

> With the same budget, does Percuss find more real failures than Schemathesis, without more false alarms?

Suggested order:

1. Run Schemathesis first as the baseline. What it misses is your real gap to beat.
2. Write the pass mark before building.
3. Define the hypothesis record. Add a parent id, the budget used, the reproducer and the model.
4. Build the runner and the rules. No AI yet.
5. Add the AI as one more source of hypotheses.

Leave out for now: k6, RESTler, EvoMaster, Toxiproxy, source-code reading, URL-only discovery, multiple services.

**Your learning goal:** write the record format and the runner yourself, or review them line by line. These are the parts that teach how it works.

## Safety

Percuss is built to take services down, so put these in the first version:

- Local targets only by default. Anything else needs an explicit allowlist.
- Hard limits on request rate, payload size and run time, enforced by the runner, not by the AI.
- Treat responses as untrusted text, since they reach the model. The AI should return structured probe plans that the runner validates.

## Using agenttrial

Don't build the engine on it. It may later run your comparisons: each setup as an arm and each run scored externally. Its containers have no network unless a stage asks for it, so reaching an external URL needs setup. I have not tried this.

## Writing about it

Your posts work because they measure, publish the raw runs and say what a result does not prove. The same fits here.

## Questions for you

1. Is the traffic-sample angle the product, or one feature?
2. Is "load behavior" (latency trend, throughput) part of version one, or only breaking points? I would start with breaking points.
3. Would you be satisfied if rules alone did nearly as well as the AI? It is a real possible result, and worth publishing.
