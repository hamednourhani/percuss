# Percuss: Design Review & Recommendations

**Source reviewed:** [`docs/design/draft-discussions.md`](./draft-discussions.md) (27–29 December 2026 notes)  
**Status:** Proposal for discussion — nothing in this document is locked.  
**Review lens:** Hamed's three stated goals: (1) learn by building using his reliability background, (2) deeply understand how the system works rather than only steering an AI, and (3) produce a strong portfolio piece — guided by the `agenttrial` vs. earlier blueprint-harness lesson.

---

## 1. Executive Assessment

### What is already sharp (keep and double down on)

1. **AI plans & reviews; plain code runs, measures, and records.**  
   This is the strongest architectural decision in the draft. It guarantees replayability, lets hard budgets and safety checks live in code instead of prompts, and ensures Hamed owns the core engine.
2. **Honest `"not found"` with explicit bounds.**  
   Recording what was actually tried (input size, request rate, load, duration) turns negative results into a coverage boundary map instead of a misleading clean bill of health.
3. **Hybrid hypothesis generation (deterministic schema rules + failure-pattern library + AI).**  
   Avoids pure-LLM non-determinism and makes the AI's marginal value directly measurable against a deterministic baseline.

### The #1 risk: scope creep repeating the blueprint-harness failure

The voice call started with a weekend-sized experiment (*plain HTTP only*). By the end of *The engine*, the design already pulls in:

- Five external tools (`Schemathesis`, `RESTler`, `EvoMaster`, `k6`, `Toxiproxy`)
- Stateful, concurrency, load, and memory failures
- Parallel branching task runners
- A growing failure-pattern library

Building even half of that in v0 risks turning Percuss into AI-steered glue code—the exact failure mode that ended the earlier blueprint harness.

### The #1 untapped positioning insight: "valid-but-adversarial" failure testing

The 7-year production incident is a sharp differentiator: an AI agent changed an upstream service and sent a **schema-valid array of 10,000 items**. Traditional API fuzzers mostly spray malformed bytes or invalid types to break parsers.

In the AI-agent era, implicit contracts between neighboring services are breaking through **schema-valid, structurally plausible inputs at extreme scale, state, or concurrency** — unbounded arrays, deep nesting, huge pagination limits, unindexed filters on large tables, and concurrent duplicate writes.

Framing Percuss around **unspoken operational assumptions and resource-amplification cliffs** — rather than generic fuzzing — immediately separates it from `Schemathesis` and `RESTler` and plays directly to Hamed's reliability background.

---

## 2. Framing v0 Around One Crisp Question (The `agenttrial` Lesson)

`agenttrial` succeeded because it started with one falsifiable question (*"how does code structure change when an agent has no guidance?"*). Percuss currently has a compelling direction and architecture sketch, but no locked v0 question.

### Recommended v0 question

> *"Given only an OpenAPI schema and a running HTTP service, can an LLM-guided plan–run–review hypothesis engine find realistic operational failure cliffs (input amplification, query/state degradation, and concurrency/resource limits) with fewer requests and fewer false positives than both a schema-based fuzzer (`Schemathesis`) and a deterministic schema-rule baseline?"*

### Pre-registered v0 success criteria

Compare three modes against the same running HTTP service under the **same request and wall-clock budget**, across 3–5 trials for the LLM mode to capture variance:

| Mode | Description | Role in experiment |
| --- | --- | --- |
| `Schemathesis` | Run head-to-head as an external CLI (not yet integrated into Percuss) | Strong external fuzzer baseline |
| `Percuss (rules-only)` | Deterministic OpenAPI rules + fixed probe templates, no LLM | Measures what plain code achieves alone |
| `Percuss (rules + AI loop)` | Deterministic rules + LLM ranking, hypothesis synthesis, and iterative drill-down | Measures the marginal value of the AI loop |

Define win conditions *before* writing code:

- **Recall:** finds strictly more non-trivial failures (response-visible, stateful, concurrency/cliff) than both `Schemathesis` and `rules-only`.
- **Efficiency:** lower requests-per-failure-found and faster time-to-first-minimal-reproducer.
- **Precision:** `<= 1` false positive per run (target: `0`).
- **Honesty:** if `rules + AI` only wins on specific failure classes (e.g., drill-down and stateful escalation) while `Schemathesis` wins on raw schema boundary sweeps, publishing that exact trade-off is a stronger, more credible result than beating naive random fuzzing.

---

## 3. Architectural Blind Spots & Recommendations

### 1. Upgrade the baseline (drop "plain random fuzzing")

Beating plain random fuzzing on an OpenAPI service is a strawman—a 50-line script can do it. Using the 3-way comparison (`Schemathesis` vs. `rules-only` vs. `rules + AI`) proves whether the AI loop actually earns its complexity.

### 2. Fix the black-box observability mismatch ("memory" isn't in HTTP responses)

The draft specifies OpenAPI + URL + plain HTTP as inputs, yet the loop inspects *"response times, errors and memory."* Over plain HTTP you only observe status codes, headers, bodies, timeouts/connection resets, and client-measured latency.

Make **Observers** a first-class, pluggable interface with explicit tiers:

| Tier | Mode | Signals collected |
| --- | --- | --- |
| Tier 0 | Pure black-box HTTP | Status codes, latency distribution (`p50`/`p95`/`p99`), response size, timeouts, connection resets |
| Tier 1 | Side-channel metrics *(optional future)* | External process/container telemetry when the operator chooses to supply it |
| Tier 2 | White-box *(future)* | Source code, application logs, traces |

### 3. Prevent state pollution & parallel branch interference

The draft notes that *"tasks can run separately on different branches."* Against a single running service, parallel probes corrupt each other's latency curves, and a prior probe that inserts 10,000 rows or crashes the service contaminates every probe after it.

**Recommendation:** Run probes **sequentially** against a single URL in v0, invoking the operator-supplied reset command between hypotheses.

### 4. Define quantitative oracles in plain code

The draft names invariants, version comparison, and crashes/hangs, but leaves non-crash thresholds undefined. Linear $O(N)$ slowdown on a 10x payload can be normal; the following are real findings:

- Superlinear scaling (e.g., latency grows much faster than input size)
- Latency cliffs (crossing a threshold or timing out)
- Sustained `5xx` error spikes
- Unrecovered latency after the probe stops
- Connection resets / refused connections
- Business invariant violations (deferred until rules can be supplied)

Encode these checks deterministically in plain code for v0 so the AI cannot hallucinate `"confirmed"` verdicts from network jitter.

### 5. Enforce safety guardrails & hard budgets in code

Percuss intentionally tries to break running services. Hard limits must live in the runner—never only in prompts:

- Target URL allowlist (`localhost` / `127.0.0.1` / explicit sandbox opt-in)
- Max requests per probe and per run
- Max payload bytes
- Max concurrency
- Max wall-clock time
- Automatic circuit breaker on sustained `5xx` or unresponsive target

### 6. Keep evaluation blind & repeatable

- Percuss receives only the running URL, the OpenAPI schema, the failure limits, and an optional reset command.
- Run 3–5 trials per LLM configuration to report variance rather than one lucky run.

---

## 4. Proposed v0 Scope (Weekend Vertical Slice)

**Language note:** Pick one language Hamed enjoys writing by hand so Goal #3 holds. **Python** is a strong fit for fast iteration and `httpx`/`asyncio` (and aligns well with `agenttrial`-style experimentation); **Go** is a strong fit if single-binary concurrency ergonomics are preferred. Either way, write the runner, ledger, and schema rules directly.

| In v0 | Explicitly deferred (v1+) |
| --- | --- |
| Plain HTTP probe runner with 4 primitives: `single`, `size_ramp` (e.g., 10 → 100 → 1k → 10k), `concurrency_burst`, `sequence` (ordered calls) | Integrating `RESTler`, `EvoMaster`, `k6`, `Toxiproxy` |
| Deterministic OpenAPI rule extractor (unbounded arrays/strings, missing pagination caps, unvalidated numeric bounds, write endpoints missing idempotency keys) | White-box (source code) mode and URL-only (no-schema) discovery |
| Append-only JSONL hypothesis & probe ledger + deterministic Markdown report renderer | Parallel probe branches against multiple isolated environments |
| Plan → Run → Review loop (start single-round in v0, then drill-down child hypotheses in next stage) | Persistent cross-service failure-pattern database |
| Tier 0 HTTP observer | Full distributed tracing / log ingestion |
| External comparison against `Schemathesis` vs. `rules-only` vs. `rules + AI` | UI / web dashboard |

---

## 5. Proposed Hypothesis Record Schema (Draft v0)

To address the draft's next step (*"sketch the fields of the hypothesis record"*), store records as append-only JSONL so every run is inspectable and replayable:

```json
{
  "id": "hyp_012",
  "parent_id": "hyp_004",
  "run_id": "run_2026-12-30_001",
  "created_at": "2026-12-30T14:05:12Z",
  "source": "schema_rule | pattern_catalog | llm_synthesis | probe_followup",
  "claim": "POST /orders items[] has no upper bound and degrades superlinearly above 2000 items",
  "evidence_refs": [
    "openapi:/paths/~1orders/post/requestBody/properties/items",
    "hyp_004"
  ],
  "target": {
    "method": "POST",
    "path": "/orders",
    "field_or_param": "items"
  },
  "probe_plan": {
    "primitive": "size_ramp",
    "parameters": {
      "sizes": [10, 100, 1000, 5000, 10000]
    },
    "budget": {
      "max_requests": 20,
      "max_payload_bytes": 5242880,
      "timeout_ms": 10000,
      "max_concurrency": 1
    }
  },
  "oracle": {
    "type": "crash_or_5xx | latency_cliff | superlinear_scaling",
    "threshold": {
      "p95_latency_ms": 2000,
      "growth_ratio_vs_size": 3.0
    }
  },
  "observation": {
    "requests_sent": 5,
    "status_counts": { "201": 4, "500": 1 },
    "latency_ms": { "p50": 48, "p95": 3120, "p99": 3120, "max": 3120 },
    "errors": ["http_500_at_size_5000"],
    "minimal_reproducer": {
      "method": "POST",
      "path": "/orders",
      "array_len": 5000
    }
  },
  "verdict": "confirmed | refuted | not_found | unclear | aborted_budget",
  "tested_bounds": {
    "max_array_len_tested": 5000,
    "max_concurrency_tested": 1
  },
  "followup_ids": ["hyp_015"]
}
```

Key design choices:
- `parent_id` and `followup_ids` model drill-down trees cleanly without extra graph infrastructure.
- `verdict` distinguishes **`refuted`** (server actively rejected/handled it cleanly) from **`not_found`** (no failure appeared within tested bounds).
- `tested_bounds` guarantees every negative result can be reopened later with stronger probes or load.

---

## 6. Decision Checklist (To Lock v0)

- [ ] **v0 Question & 3-way comparison:** Confirm `Schemathesis` vs. `Percuss (rules-only)` vs. `Percuss (rules + AI)` under matched budgets.
- [ ] **v0 scope boundaries:** Confirm plain HTTP + 4 probe primitives + Tier 0 HTTP observer; defer `k6`, `Toxiproxy`, `RESTler`, and `EvoMaster`.
- [ ] **Implementation language:** Pick Python or Go for the core engine.
- [ ] **Hypothesis record fields:** Confirm or adjust the JSONL schema above.
