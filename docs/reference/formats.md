# Formats & Schemas

Single home for Percuss's data formats, probe examples, step placeholders, `LIMITS.md`, `patterns.yaml`, schema rules, and AI planner JSON contract.

## 1. `ledger.jsonl` (rendered from `run.sqlite`)

Every line is a JSON object with a `"type"` field (`"run_started"`, `"hypothesis"`, `"disposition"`, or `"run"`). Under [ADR 0005](../decisions/0005-resumable-scored-engine.md), `run.sqlite` is the single source of truth; `ledger.jsonl` is generated from it at run end (while live progress streams immediately to `events.jsonl` and `stderr`).

### `"run_started"` line

```json
{
  "type": "run_started",
  "run_id": "run-20261230-211500",
  "started_at": "2026-12-30T21:15:00Z",
  "planner": "rules+ai",
  "target_url": "http://localhost:8000",
  "schema_path": "openapi.json",
  "limits_path": "LIMITS.md",
  "resolved_limits": {
    "hang_timeout_s": 10.0,
    "slow_threshold_s": 1.0,
    "slow_samples": 5,
    "error_on_5xx": true,
    "crash_on_conn_error": true
  },
  "model": "deepseek-chat"
}
```

### `"hypothesis"` line

One record appended immediately after each hypothesis finishes (including confirmation replay, if triggered):

```json
{
  "type": "hypothesis",
  "id": "hyp-001",
  "parent_id": "",
  "source": "rule",
  "rule_or_pattern_id": "unbounded-array",
  "claim": "POST /orders items[] has no maxItems and turns slow at large sizes",
  "endpoint": { "method": "POST", "path": "/orders" },
  "probe": {
    "kind": "ramp",
    "steps": [
      {
        "method": "POST",
        "path": "/orders",
        "query": {},
        "json": { "items": { "$list": { "of": { "sku": "x" }, "count": "{n}" } } },
        "repeat": 1,
        "parallel": 1,
        "save": {}
      }
    ],
    "ramp_sizes": [10, 100, 1000, 10000]
  },
  "budget": {
    "max_requests": 100,
    "max_parallel": 1,
    "max_payload_bytes": 5242880,
    "timeout_s": 10.0
  },
  "reset_duration_s": 0.42,
  "observation": {
    "requests_sent": 8,
    "status_counts": { "200": 8 },
    "latencies_ms": { "min": 12.1, "median": 1140.5, "p95": 1210.0, "max": 1230.2 },
    "connection_failures": 0,
    "timeouts": 0,
    "step_failures": [],
    "final_step_summary": {
      "requests_sent": 5,
      "status_counts": { "200": 5 },
      "latencies_ms": { "min": 1102.0, "median": 1140.5, "p95": 1210.0, "max": 1230.2 },
      "connection_failures": 0,
      "timeouts": 0
    }
  },
  "verdict": "confirmed",
  "verdict_reason": "slow: median of 5 sends at size 1000 was 1140.5 ms (> 1000.0 ms); reproduced after reset",
  "breaks": "slow",
  "tested_bounds": {
    "ramp_sizes_tested": [10, 100, 1000],
    "requests_sent": 8,
    "max_parallel": 1,
    "max_payload_bytes_sent": 14120
  },
  "confirmation_replay": {
    "attempted": true,
    "reset_duration_s": 0.39,
    "broke_again": true,
    "breaks": "slow",
    "reason": "slow: median of 5 sends was 1138.2 ms (> 1000.0 ms)"
  },
  "reproducer_path": "reproducers/hyp-001.json",
  "reproducer": {
    "claim": "POST /orders items[] turns slow at 1000 items",
    "breaks": "slow",
    "steps": [
      {
        "method": "POST",
        "path": "/orders",
        "query": {},
        "json": { "items": { "$list": { "of": { "sku": "x" }, "count": 1000 } } },
        "repeat": 5,
        "parallel": 1,
        "save": {}
      }
    ]
  },
  "duration_s": 11.4
}
```

Field constraints:
- `parent_id`: `""` for root hypotheses; executed hypothesis ID for Stage 2 drill-down children.
- `round`: 1-based round index (defaults to `1` in Stage 1 ledgers).
- `rationale`: short AI reason for spawning a child hypothesis (optional, `""` for rules/patterns).
- `curve`: list of per-size / per-step latency ticks (`[{"size": 100, "status": {"200": 1}, "median_ms": 3.7}]`) recorded by `runner.py` for Stage 2 signal extraction.
- `untrusted_response_snippet`: sanitized `<= 200`-char excerpt from a `4xx`/`5xx` body (control characters stripped; treated strictly as untrusted data).
- `started_at` / `finished_at`: UTC ISO-8601 hypothesis execution window (used to correlate external telemetry collectors; see [ADR 0003](../decisions/0003-extensibility-seams.md)).
- `observer_data`: optional dict of keyed telemetry returned by attached `Observer` adapters (empty `{}` in Tier 0 HTTP mode).
- `source`: `"rule" | "pattern" | "ai"`.
- `verdict`: `"confirmed" | "refuted" | "not_found" | "unclear"`.
- `breaks`: `"crash" | "hang" | "error" | "slow" | null`.
- `reproducer_path` and `reproducer`: set only when `verdict == "confirmed"`; otherwise `null`.

### `"run"` summary line

```json
{
  "type": "run",
  "run_id": "run-20261230-211500",
  "started_at": "2026-12-30T21:15:00Z",
  "finished_at": "2026-12-30T21:18:42Z",
  "duration_s": 222.4,
  "planner": "rules+ai",
  "target_url": "http://localhost:8000",
  "schema_path": "openapi.json",
  "limits_path": "LIMITS.md",
  "model": "deepseek-chat",
  "prompt": "<exact prompt sent to the AI, or empty for rules-only>",
  "tokens": { "input": 3420, "output": 910, "total": 4330 },
  "cost_usd": null,
  "requests_sent": 47,
  "hypotheses_planned": 14,
  "hypotheses_run": 14,
  "verdict_counts": { "confirmed": 2, "refuted": 3, "not_found": 7, "unclear": 2 },
  "dropped_ai_items": [
    { "index": 3, "reason": "unknown probe kind 'fuzz'" }
  ],
  "stopped_reason": "completed"
}
```

`cost_usd` is recorded when the provider returns cost/usage metadata we can price, or `null` otherwise.

Additive Stage 2 fields on `"run"`:
- `endpoint_coverage`: `{"total": <schema endpoints>, "tested": <distinct endpoints executed>}` (breadth signal; see [ADR 0004](../decisions/0004-coverage-gap-closure.md)).
- `max_rounds`: configured round cap (`1..3`).
- `rounds_completed`: number of rounds executed.
- `dropped_branches`: list of `{"id", "round", "reason"}` dropped by AI review.
- `ai_rounds`: per-round AI metadata (`round`, `phase`, `model`, `tokens`, `cost_usd`, `stop`, `stop_reason`).

## 2. `events.jsonl` (live telemetry, line-flushed)

Every event line includes `ts` (UTC ISO-8601), `run_id`, and `event`:

| `event` | Emitted when | Key fields |
| --- | --- | --- |
| `run_started` | Run begins | `planner`, `target_url`, `resolved_limits`, `model` |
| `plan_ready` | Hypotheses finalized | `total`, `by_source`, `dropped_ai_count`, `truncated_count` |
| `hypothesis_started` | Before a hypothesis runs | `index`, `total`, `hypothesis_id`, `source`, `endpoint`, `probe_kind` |
| `reset_done` | After each `--reset` call | `hypothesis_id`, `phase` (`"initial"` or `"confirmation"`), `exit_code`, `duration_s`, `error` |
| `probe_tick` | After each ramp size, sequence step, single, or burst | `hypothesis_id`, `step_index`, `ramp_size`, `requests_sent`, `status_counts`, `latency_ms`, `payload_bytes`, `errors` |
| `confirmation_replay` | After confirmation replay finishes | `hypothesis_id`, `broke_again`, `breaks`, `reason` |
| `hypothesis_done` | After ledger write for a hypothesis | `hypothesis_id`, `verdict`, `breaks`, `duration_s`, `reason` |
| `run_done` | Run finishes or hits deadline | `duration_s`, `requests_sent`, `verdict_counts`, `stopped_reason` |
| `round_started` | Stage 2 round begins | `round`, `max_rounds`, `batch_size`, `remaining_hypotheses` |
| `review_done` | Stage 2 AI review completes | `round`, `stop`, `stop_reason`, `added_count`, `dropped_branches_count`, `dropped_invalid_count` |
| `round_done` | Stage 2 round finishes | `round`, `ran_count`, `verdict_counts` |

## 3. Standalone reproducer (`reproducers/<id>.json`)

Written only for `confirmed` hypotheses so external harnesses can replay findings without Percuss internals:

```json
{
  "claim": "short text",
  "breaks": "crash | hang | error | slow",
  "steps": [
    {
      "method": "POST",
      "path": "/things",
      "query": {},
      "json": {},
      "repeat": 1,
      "parallel": 1,
      "save": { "tid": "/id" }
    }
  ]
}
```

- Steps run strictly in order; **only the last step is judged** (all sends of the last step are judged together).
- For `"slow"` findings, the last step sets `"repeat": 5` so replay checks the median of 5 sends.
- Optional `"setup"` (omitted when empty, [ADR 0011](../decisions/0011-d10-unified-probe-language.md)): prerequisite steps run sequentially before `"steps"`, populating `save` and `save_collect` variables for all 3 modes (`sequential`, `concurrent`, `soak`).
- Optional `"mode"` (default `"sequential"`, omitted when default):
  - `"concurrent"` (from `mixed` or `workload` probes): all steps run at the same time; each step is judged on its own and the worst one by failure precedence is the result.
  - `"soak"` (from `soak` probes): steps rotate for `"duration_s"` seconds (capped at the hard soak limit) with varying `{i}`; all sends are judged together.

## 4. Step template placeholders (`template.py`)

Small placeholders that let compact JSON describe large or multi-step HTTP requests:

| Placeholder | Meaning |
| --- | --- |
| `{"$list": {"of": <val>, "count": <int>}}` | Expands to an array of `count` deep copies of `<val>` (with `{i}` / `{var}` resolved). |
| `{"$text": {"of": "a", "count": <int>, "prefix": <str>}}` | Expands to `"of"` repeated `count` times; optional `prefix` (rendered with `{i}`/`{var}`) is prepended and truncated/padded cleanly to `count` characters ([ADR 0019](../decisions/0019-eval6-iteration-4-remaining-gaps.md)). |
| `{"$seq": {"start": <num>, "step": <num>, "mod": <int>}}` | Generates a per-send numeric value from 1-based `{i}` (`start + idx * step`, optional positive `mod` wraparound) ([ADR 0019](../decisions/0019-eval6-iteration-4-remaining-gaps.md)). |
| `"save": {"tid": "/id"}` | Extracts an RFC 6901 JSON Pointer from the step's JSON response body into variable `tid`. On `repeat > 1`, saves from the last successful response. |
| `"{tid}"` | Substitutes saved variable `tid` in `path`, `query`, or `json`. Whole-string match preserves native JSON type; embedded match interpolates as text. |
| `"{i}"` | **1-based** send counter (`1, 2, 3, ...`) for the current step (avoids duplicate-key errors on repeated creates). |
| `"{n}"` | Used only inside `ramp` probes; replaced by the current ramp size at runtime and resolved to the concrete breaking size in emitted reproducers. |
| `"{j}"` | **0-based** element index (`0, 1, 2, ...`) bound inside `$list` expansion for distinct elements ([ADR 0011](../decisions/0011-d10-unified-probe-language.md)). |
| `"save_collect": {"ids": "/id"}` | Extracts an RFC 6901 JSON Pointer from **every** `2xx` response of the step into a list variable `ids` ([ADR 0011](../decisions/0011-d10-unified-probe-language.md)). |
| `"{ids[j]}"` / `"{ids[0]}"` | Indexed lookup into a collected list variable (preserving native JSON type on whole-string match). |

## 5. Probe examples

**`workload` (unified `setup[] -> parallel steps[] -> judge each step`, [ADR 0011](../decisions/0011-d10-unified-probe-language.md))**
```json
{
  "kind": "workload",
  "setup": [
    { "method": "POST", "path": "/accounts", "json": { "name": "a" }, "repeat": 1, "parallel": 1, "save": { "aid": "/id" } }
  ],
  "steps": [
    { "method": "PATCH", "path": "/accounts/{aid}", "json": { "name": "u-{i}" }, "repeat": 20, "parallel": 20 }
  ],
  "ramp_sizes": []
}
```

**`single`**
```json
{
  "kind": "single",
  "steps": [
    { "method": "GET", "path": "/orders", "query": { "limit": 100000 }, "json": {}, "repeat": 1, "parallel": 1, "save": {} }
  ],
  "ramp_sizes": []
}
```

**`ramp`**
```json
{
  "kind": "ramp",
  "steps": [
    { "method": "POST", "path": "/orders", "query": {}, "json": { "items": { "$list": { "of": { "sku": "a" }, "count": "{n}" } } }, "repeat": 1, "parallel": 1, "save": {} }
  ],
  "ramp_sizes": [10, 100, 1000, 10000]
}
```

**`burst`**
```json
{
  "kind": "burst",
  "steps": [
    { "method": "POST", "path": "/checkout", "query": {}, "json": { "order_id": "ord-1" }, "repeat": 20, "parallel": 20, "save": {} }
  ],
  "ramp_sizes": []
}
```

**`sequence`**
```json
{
  "kind": "sequence",
  "steps": [
    { "method": "POST", "path": "/things", "query": {}, "json": { "name": "item-{i}" }, "repeat": 500, "parallel": 5, "save": { "tid": "/id" } },
    { "method": "GET", "path": "/things", "query": {}, "json": {}, "repeat": 1, "parallel": 1, "save": {} }
  ],
  "ramp_sizes": []
}
```

**`mixed`** - all steps run concurrently (each step has its own `repeat`/`parallel`; at least 2 steps)
```json
{
  "kind": "mixed",
  "steps": [
    { "method": "POST", "path": "/things", "query": {}, "json": { "name": "t-{i}" }, "repeat": 20, "parallel": 10, "save": {} },
    { "method": "GET", "path": "/things", "query": {}, "json": {}, "repeat": 20, "parallel": 10, "save": {} }
  ],
  "ramp_sizes": []
}
```

**`soak`** - steps rotate for `duration_s` seconds (hard cap in [Judge & Safety](judge-and-safety.md#1-hard-safety-limits-safetypy))
```json
{
  "kind": "soak",
  "duration_s": 20,
  "steps": [
    { "method": "POST", "path": "/things", "query": {}, "json": { "name": "t-{i}" }, "repeat": 5, "parallel": 5, "save": {} },
    { "method": "GET", "path": "/things", "query": {}, "json": {}, "repeat": 5, "parallel": 5, "save": {} }
  ],
  "ramp_sizes": []
}
```

Runner telemetry added to `curve` (see [§1](#1-ledgerjsonl-rendered-from-runsqlite)): `ramp` curves can grow past the planned `ramp_sizes` (`tested_bounds.auto_extended`); sequential repeats of 20 or more add `{"quartile": 1..4, "median_ms": ...}` entries; `soak` adds `{"slice": 1..6, "median_ms": ...}` entries. `signals.py` turns any of these into `curve_growth_ratio`.

## 6. `LIMITS.md` parsed defaults

`limits.py` reads `LIMITS.md` (also passed verbatim to the AI) and extracts custom numeric thresholds when present, falling back to Stage 1 defaults:

| Field | Default | Meaning |
| --- | --- | --- |
| `hang_timeout_s` | `10.0` | Per-request timeout counted as `hang` |
| `slow_threshold_s` | `1.0` | Median latency threshold counted as `slow` |
| `slow_samples` | `5` | Number of sends used to compute median latency |
| `error_on_5xx` | `true` | Any HTTP `500..599` counts as `error` |
| `crash_on_conn_error` | `true` | Connection refused / reset / EOF counts as `crash` |

## 7. Deterministic rules (`rules/` package) & `patterns.yaml`

### Coverage rules added by [ADR 0004](../decisions/0004-coverage-gap-closure.md)

| Rule id | Category | Probe | What it does |
| --- | --- | --- | --- |
| `boundary-values` | boundaries | `single` | Top-level and up to 2-level nested numeric fields (including explicit `0` when `minimum < 0`, per-container combined zeros, respecting `exclusiveMinimum`), non-default enum variants (standalone & paired with zero), equal pairs (`from`/`to`, `min`/`max`, `low`/`high`), and empty arrays/strings ([ADR 0015](../decisions/0015-eval3-missed-faults-iteration-1.md), [ADR 0016](../decisions/0016-eval3-missed-faults-iteration-2.md), [ADR 0018](../decisions/0018-eval3-iteration-3-remaining-faults.md)) |
| `date-range-cross-field` | cross-field | `single` | Widest legal date range combined with the smallest legal numeric step on one endpoint |
| `deep-pagination` | pagination | `ramp` / `sequence` | `offset` ramp with `limit` at its legal maximum; grow-then-page when a matching `POST` exists |
| `lifecycle` | workflows | `sequence` | create (saves id) -> update/transition -> delete -> read-after-delete, plus chained state-advancing -> terminal action workflows ([ADR 0013](../decisions/0013-coverage-probe-upgrades-and-m1.md), [ADR 0016](../decisions/0016-eval3-missed-faults-iteration-2.md)) |
| `repeated-operations` | repeated | `burst` / `sequence` | Many sequential calls (`heavier_body` `maxLength`-capped text padding + canary `GET`, [ADR 0016](../decisions/0016-eval3-missed-faults-iteration-2.md)) without reset (quartile drift curve) |
| `mixed-concurrency` | concurrency | `mixed` | Concurrent read + write on the same resource |
| `sustained-load` | load | `soak` | Short sustained mixed traffic (or `POST`-only load via `allow_write_only`) with optional heavier `maxLength`/`maxItems`-capped payloads ([ADR 0016](../decisions/0016-eval3-missed-faults-iteration-2.md), [ADR 0018](../decisions/0018-eval3-iteration-3-remaining-faults.md)) |
| `wildcard-search` | strings | `sequence` | Seeds `maxLength`-capped text (top-level + 1-level nested) via companion `POST`, then searches matching params with configured glob/LIKE/regex patterns ([ADR 0012](../decisions/0012-bl19-wildcard-search-and-rule-config.md), [ADR 0015](../decisions/0015-eval3-missed-faults-iteration-1.md)) |
| `same-resource-contention` | concurrency | `workload` | Creates one real item, then fires parallel `PATCH`/`PUT`/`DELETE` calls at that same `{tid}` ([ADR 0013](../decisions/0013-coverage-probe-upgrades-and-m1.md)) |
| `setup-mixed-concurrency` | concurrency | `workload` | Creates one real item, then runs parallel mutate + read calls against that same `{tid}` ([ADR 0013](../decisions/0013-coverage-probe-upgrades-and-m1.md)) |
| `transfer-deadlock` | concurrency | `workload` | Seeds two distinct real IDs (`POST` creator or `GET` list) and fires parallel opposite-direction (`A->B` \|\| `B->A`) transfers ([ADR 0016](../decisions/0016-eval3-missed-faults-iteration-2.md)) |
| `reference-array` | arrays | `single` / `ramp` (+`setup`) | Collects real IDs (`seed_counts: [50, 1050]`) via `save_collect` and fills scalar ID arrays or nested `*_id` object arrays via `{ref_ids[j]}`, plus a cheap 1-ID `ramp` up to `10000` items ([ADR 0013](../decisions/0013-coverage-probe-upgrades-and-m1.md), [ADR 0016](../decisions/0016-eval3-missed-faults-iteration-2.md), [ADR 0018](../decisions/0018-eval3-iteration-3-remaining-faults.md)) |

All built-in rules can be toggled on/off under `rules.enabled.<rule-id>` and tuned under `rules.settings.<rule-id>` in `percuss.yaml` (or `--config <file.yaml>`).

### 5 OpenAPI schema rules

1. `unbounded-array` - array field/param (top-level or 1-level nested object) without `maxItems` or with large `maxItems >= 50` -> `ramp` `[10, 100, 1000, 10000]` (clamped `<= maxItems`, [ADR 0016](../decisions/0016-eval3-missed-faults-iteration-2.md))
2. `unbounded-string` - string field/param without `maxLength` (skips enums, UUIDs, dates) -> `ramp` `[100, 1000, 10000, 100000]`
3. `unbounded-limit-number` - numeric `limit`/`page_size`/`per_page`/`count`/`size`/`top`/`max`/`offset` without `maximum` -> `ramp` `[10, 100, 1000, 10000]`
4. `unpaged-list` - `GET` returning a list without paging params -> `sequence` (matching `POST` setup + `GET`, or `single` `GET`)
5. `concurrent-write` - `POST`/`PUT`/`PATCH`/`DELETE` endpoint -> `burst` (`repeat: 20, parallel: 20`)

### 6 starter patterns (`patterns.yaml`)

Each entry has `id`, `title`, `description`, `match`, `probe_kind`, `default_params`, and `claim_template`:

1. `oversized-array-neighbor` *(origin incident)* - valid request with a far longer array (`10 -> 100 -> 1,000 -> 10,000`)
2. `huge-string-field` - valid request with a very long string (`1,000 -> 10,000 -> 100,000`)
3. `huge-pagination-limit` - oversized list limit (`100 -> 1,000 -> 10,000 -> 100,000`)
4. `deep-or-wide-nested-items` - large array of nested objects
5. `concurrent-duplicate-write` - same mutating request fired in parallel (`20` concurrent)
6. `grow-then-list` - create many records (`500`), then list them

Deduplication key: `(method, path, field_or_param, probe_kind)`.

## 8. AI planner response schema (`ai_planner.py`)

Expected JSON from the OpenAI-compatible Chat Completions call:

```json
{
  "order": ["rule-001", "ai-001", "pattern-002"],
  "hypotheses": [
    {
      "claim": "Short hypothesis statement",
      "endpoint": { "method": "POST", "path": "/orders" },
      "probe": {
        "kind": "sequence",
        "steps": [],
        "ramp_sizes": []
      },
      "budget": {
        "max_requests": 200,
        "max_parallel": 10,
        "max_payload_bytes": 1048576,
        "timeout_s": 10.0
      }
    }
  ]
}
```

Validation drops any malformed entry (recording index and reason in `dropped_ai_items`) and continues:
- Invalid JSON -> log and fall back to rules + patterns order.
- Per hypothesis: requires `claim`, `endpoint` (allowed HTTP method + relative path starting with `/`), valid `probe.kind`, `1 <= len(steps) <= 5`, positive integer `ramp_sizes` for `ramp`, and valid placeholder syntax.
- `budget` values are clamped down to `SafetyLimits` (see [Judge & Safety](judge-and-safety.md)).
- `order` keeps only known IDs (deduped), then appends any remaining valid hypotheses in original order, capped at `20`.

## 9. Stage 2 two-way AI review contract (`stage2-v1`)

Used between rounds (`round = 2..max_rounds`) by `ai_contract.py` (see [ADR 0002](../decisions/0002-stage-2-review-and-drilldown.md)). Plan and review prompts pass a compact endpoint index (`schema_index.py`) and summarized baseline coverage instead of raw `openapi.json` / `patterns.yaml` dumps (see [ADR 0003](../decisions/0003-extensibility-seams.md)).

### Engine → AI (compact JSON digest)

```json
{
  "contract_version": "stage2-v1",
  "round": 2,
  "max_rounds": 3,
  "remaining_budget": {
    "hypotheses_left": 12,
    "seconds_left": 480,
    "batch_limit": 6
  },
  "coverage": {
    "tested_endpoints": ["POST /quotes", "GET /reports/daily"],
    "untested_endpoints": ["GET /depots"],
    "confirmed_endpoints": [
      { "method": "GET", "path": "/reports/daily", "breaks": "crash", "id": "ai-001" }
    ]
  },
  "results": [
    {
      "id": "pattern-007",
      "parent_id": "",
      "round": 1,
      "endpoint": { "method": "POST", "path": "/quotes" },
      "probe_kind": "ramp",
      "probe": { "kind": "ramp", "steps": [], "ramp_sizes": [10, 100, 1000, 5000] },
      "tested_bounds": { "ramp_sizes_tested": [10, 100, 1000, 5000], "requests_sent": 4 },
      "verdict": "not_found",
      "verdict_reason": "no limit broken within tested bounds",
      "curve": [
        { "size": 10, "status": { "200": 1 }, "median_ms": 3.1 },
        { "size": 100, "status": { "200": 1 }, "median_ms": 3.7 },
        { "size": 1000, "status": { "200": 1 }, "median_ms": 6.9 },
        { "size": 5000, "status": { "200": 1 }, "median_ms": 96.1 }
      ],
      "setup_failure": null,
      "untrusted_response_snippet": ""
    }
  ],
  "unrun_queue": [
    { "id": "rule-001", "source": "rule", "endpoint": { "method": "GET", "path": "/depots" }, "claim": "..." }
  ]
}
```

### AI → Engine (strictly validated JSON response)

```json
{
  "stop": false,
  "stop_reason": "",
  "drop": [
    { "id": "pattern-009", "reason": "POST /quotes already healthy at 30 parallel" }
  ],
  "hypotheses": [
    {
      "parent_id": "pattern-007",
      "rationale": "Latency jumped 14x from 6.9ms (1000) to 96.1ms (5000); push to 10k-25k",
      "claim": "POST /quotes turns slow above 5000 parcels",
      "endpoint": { "method": "POST", "path": "/quotes" },
      "probe": { "kind": "ramp", "steps": [], "ramp_sizes": [10000, 25000] },
      "budget": { "max_requests": 50, "max_parallel": 1, "max_payload_bytes": 5242880, "timeout_s": 10.0 }
    }
  ],
  "order": ["ai-r2-001", "rule-001"]
}
```

Validation rules (plain code in `ai_contract.py`):
- `stop`: boolean (defaults to `false` if omitted); when `true`, the loop stops cleanly and records `stop_reason`.
- `drop`: only IDs currently in `unrun_queue` are dropped (recorded in `dropped_branches` and `events.jsonl`); unknown IDs are ignored.
- `hypotheses`: validated with the exact same schema, path, probe, macro, duplicate, and budget-clamping checks as Round 1. `parent_id` must be `""` or an already-executed hypothesis ID (otherwise rejected into `dropped_ai_items`).
- `order`: under [ADR 0005](../decisions/0005-resumable-scored-engine.md) (`D8`, `D13`, `D14`), plain-code scoring and protected cheap-check ordering govern execution order rather than the AI's `order` field.
- `untrusted_response_snippet` in AI digests is always truncated to `<= 200` chars with control characters stripped and explicitly fenced as untrusted target output.

## 10. Per-run SQLite (`run.sqlite`), Case IDs, and Dispositions ([ADR 0005](../decisions/0005-resumable-scored-engine.md))

- **Run folder & locking (`D19`, `D23`):** each run owns one folder containing `run.sqlite` (WAL mode, `PRAGMA synchronous=FULL`, single source of truth), `run.lock` (`flock` exclusive single-process lock), `inputs/` (copies of `openapi.json`, `LIMITS.md`, `patterns.yaml`, `percuss.yaml`, and optional `scoring.yaml` - never API keys), `events.jsonl`, `ledger.jsonl`, `report.md`, `details.md`, `reproducers/`, and optional `exports/` (JSONL + CSV from `percuss export`).
- **Tables in `run.sqlite`:** `run_meta` (including input/version fingerprints and time split), `ideas`, `attempts` (`UNIQUE(case_id, attempt_num)`), `results`, `scores` (full parts & weights history), `ai_traces` (prompt, raw response, finish reason, duration, tokens, rejected items, queues before/after), `policy_decisions`, `preflight_results`, and `dropped_ai_items`.
- **Additive [ADR 0006](../decisions/0006-d4-engine-defects.md) fields:** `Endpoint.template` (optional OpenAPI template path used for coverage matching via `op_key()`) and `Step.expected_statuses` (optional list of HTTP codes expected as healthy on that step, e.g. `[404, 410]` for read-after-delete).
- **Content-hashed Case ID (`D17`):** 12-hex SHA-256 prefix over canonical JSON of `{"method", "path", "probe"}` (excluding `claim`, `rationale`, `id`, and `source`). Each attempt is `<case_id>-<attempt_num>`. Settled statuses (`confirmed`, `no_bug_found`, `refuted`, `flaky`, `not_confirmed`) never re-run in the same run.
- **Disposition record (`D2`):** emitted in `ledger.jsonl` (with `"type": "disposition"`) and `details.md` for every generated idea: `waiting`, `running`, `suspected`, `confirmed`, `flaky`, `not_confirmed`, `no_bug_found`, `refuted`, `blocked`, `not_run`, `dropped_by_ai`, `invalid`, or `duplicate`.
- **Resume guard (`D18`, [ADR 0014](../decisions/0014-runtime-durability-and-recovery.md)):** `--resume` validates `schema_sha256`, `limits_sha256`, `patterns_sha256`, `percuss_version`, `code_sha256`, and `config_sha256`; refuses to resume if any changed.

## 11. Preflight AI fixture repair contract (`fixture-repair-v1`)

Used once after plain-code preflight in `rules+ai` mode when any endpoint returned `4xx` ([ADR 0008](../decisions/0008-d6-ai-fixture-repair.md)).

- **Prompt context (isolated):** failed endpoints' OpenAPI specs, failing requests sent, fenced `untrusted_response_snippet` error bodies, and a compact list of working endpoints (`ok == True`) with saved IDs.
- **Expected JSON response:**

```json
{
  "repairs": [
    {
      "endpoint": "POST /orders",
      "setup_steps": [
        {"method": "POST", "path": "/items", "json": {"name": "seed"}, "save": {"item_id": "/id"}}
      ],
      "path": "/orders",
      "query": {},
      "json": {"currency": "USD", "item_ids": ["{item_id}"]},
      "reason": "currency requires USD; item_ids must reference an existing item"
    }
  ]
}
```

- **Hard validation caps:** `endpoint` must be in the failed preflight set (deduplicated); `path` must pass `validate_relative_path`; `setup_steps` max `2`, schema paths only, forced `repeat=1` and `parallel=1`; `save` values must be valid RFC 6901 JSON Pointers. Invalid entries are dropped with logged reasons.
- **Retry & patching:** each valid repair is retried once; successful repairs are saved in `preflight_results` (`request.repaired = true`) and patched into matching baseline hypotheses (`apply_repaired_fixtures`) while preserving `$list`/`$text`/`{n}`/`{i}` templates and `field_or_param` stress targets. Unrepaired or still-`4xx` endpoints stay `blocked`.
