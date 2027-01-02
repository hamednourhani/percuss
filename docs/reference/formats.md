# Formats & Schemas

Percuss's data formats: probe examples, step placeholders, `LIMITS.md`, `patterns.yaml`, schema rules, and AI planner JSON contract.

## 1. `ledger.jsonl`

One JSON object per line, each with a `"type"`: `run_started`, `hypothesis`, `disposition` or `run`. `run.sqlite` is the source of truth and the ledger is generated from it. The examples come from the [quick start](../start/quickstart.md), with some fields left out.

### `"run_started"` line

```json
{
  "type": "run_started",
  "run_id": "quickstart-1",
  "started_at": "2027-01-02T09:07:17Z",
  "planner": "rules",
  "target_url": "http://127.0.0.1:8000",
  "schema_path": "openapi.json",
  "limits_path": "LIMITS.md",
  "resolved_limits": {
    "hang_timeout_s": 1.5,
    "slow_threshold_s": 0.12,
    "slow_samples": 5,
    "error_on_5xx": true,
    "crash_on_conn_error": true
  },
  "model": null
}
```

It also holds `fingerprints`, which `--resume` compares.

### `"hypothesis"` line

One per executed idea:

```json
{
  "type": "hypothesis",
  "id": "pattern-001",
  "case_id": "273bc742e7eb",
  "parent_id": "",
  "depth": 0,
  "source": "pattern",
  "rule_or_pattern_id": "oversized-array-neighbor",
  "field_or_param": "items",
  "claim": "POST /items accepts unbounded array 'items' (pattern: oversized-array-neighbor)",
  "endpoint": {
    "method": "POST",
    "path": "/items",
    "template": "/items"
  },
  "probe": {
    "kind": "ramp",
    "steps": [
      {
        "method": "POST",
        "path": "/items",
        "query": {},
        "json": {
          "items": {
            "$list": {
              "of": "x-{j}",
              "count": "{n}"
            }
          }
        },
        "repeat": 1,
        "parallel": 1,
        "save": {}
      }
    ],
    "ramp_sizes": [
      10,
      100,
      1000,
      10000
    ]
  },
  "budget": {
    "max_requests": 50,
    "max_parallel": 1,
    "max_payload_bytes": 5242880,
    "timeout_s": 1.5
  },
  "curve": [
    {
      "size": 10,
      "status": {
        "200": 1
      },
      "median_ms": 5.17
    },
    {
      "size": 100,
      "status": {
        "200": 5
      },
      "median_ms": 164.76
    }
  ],
  "verdict": "confirmed",
  "verdict_reason": "slow: median of 5 sends was 0.165s (> 0.120s); confirmed without reset",
  "breaks": "slow",
  "confirmed_without_reset": true,
  "tested_bounds": {
    "ramp_sizes_tested": [
      10,
      100
    ],
    "auto_extended": 0,
    "requests_sent": 6,
    "max_parallel": 1,
    "max_payload_bytes_sent": 701
  },
  "reproducer_path": "reproducers/pattern-001.json",
  "duration_s": 1.7188
}
```

The full line also holds `observation`, `attempts`, `confirmation_replay`, `reproducer` and timestamps.

| Field | Meaning |
| --- | --- |
| `source` | `rule`, `pattern` or `ai` |
| `parent_id`, `depth` | Set on child ideas added after a finding or a strong signal |
| `verdict` | `confirmed`, `refuted`, `not_found`, `unclear`, `blocked`, `flaky` or `not_confirmed`, see [verdict rules](judge-and-safety.md#3-verdict-rules-decide_verdict) |
| `breaks` | `crash`, `hang`, `error`, `slow` or `null` |
| `curve` | Latency per size, step or time slice |
| `untrusted_response_snippet` | Up to 200 characters of a `4xx`/`5xx` body, control characters removed |
| `observer_data` | Telemetry from attached `Observer` adapters, empty when none |
| `reproducer`, `reproducer_path` | Set only for `confirmed` |

### `"disposition"` line

One per generated idea, including those that never ran:

```json
{
  "type": "disposition",
  "id": "pattern-001",
  "case_id": "273bc742e7eb",
  "parent_id": "",
  "depth": 0,
  "source": "pattern",
  "family": "oversized-array-neighbor",
  "endpoint": "POST /items",
  "status": "confirmed",
  "reason": "slow: median of 5 sends was 0.165s (> 0.120s); confirmed without reset",
  "duplicate_of": "",
  "score": null
}
```

`status` is one of `waiting`, `running`, `suspected`, `confirmed`, `flaky`, `not_confirmed`, `no_bug_found`, `refuted`, `blocked`, `not_run`, `dropped_by_ai`, `invalid` or `duplicate`. The verdict `not_found` appears here as `no_bug_found`.

### `"run"` summary line

```json
{
  "type": "run",
  "run_id": "quickstart-1",
  "duration_s": 8.9363,
  "planner": "rules",
  "requests_sent": 2227,
  "hypotheses_planned": 5,
  "hypotheses_run": 5,
  "verdict_counts": {
    "confirmed": 1,
    "not_found": 4
  },
  "stopped_reason": "queue_empty",
  "resumable": false,
  "endpoint_coverage": {
    "total": 1,
    "tested": 1
  },
  "tokens": {
    "input": 0,
    "output": 0,
    "total": 0
  },
  "cost_usd": null,
  "time_split": {
    "preflight_s": 0.026,
    "probes_s": 8.4574,
    "resets_s": 0.1184,
    "ai_s": 0.0,
    "child_s": 0.0
  }
}
```

`stopped_reason` is `queue_empty`, `test_budget`, `time_limit`, `child_time_budget` or `user_interrupt`. `cost_usd` is `null` when the provider reports nothing that can be priced.

## 2. `events.jsonl`

Written line by line during the run. Every event has `ts`, `run_id` and `event`:

| `event` | Emitted when | Key fields |
| --- | --- | --- |
| `run_started` | A run begins | `planner`, `policy`, `target_url`, `model`, `resume` |
| `resume_loaded` | A saved run is loaded | `pending_count`, `prior_results` |
| `preflight_step` | A normal request was sent to an endpoint | `endpoint`, `status_code`, `ok`, `latency_ms`, `error` |
| `ai_fixture_repair` | The AI repair call for failed preflights ran | |
| `preflight_repair_step` | A repaired request was retried | |
| `plan_ready` | Ideas were queued | `total`, `by_source`, `cap`, `dropped_ai_count` |
| `hypothesis_started` | Before an idea runs | `hypothesis_id`, `source`, `endpoint`, `probe_kind`, `index`, `total` |
| `reset_done` | After each `--reset` | `phase` (`post_preflight`, `post_preflight_repair`, `initial`, `post_confirm`), `exit_code`, `duration_s`, `error` |
| `probe_tick` | After each size or step | `hypothesis_id`, `step_index`, `ramp_size`, `requests_sent`, `status_counts`, `latency_ms`, `payload_bytes`, `errors` |
| `confirmation_replay` | After the retest | `hypothesis_id`, `broke_again`, `breaks`, `reason` |
| `hypothesis_done` | The result was saved | `hypothesis_id`, `verdict`, `breaks`, `duration_s`, `reason` |
| `hypothesis_interrupted` | An idea was cut off and stays resumable | |
| `idea_skipped_duplicate` | The same case was already settled | `hypothesis_id`, `case_id`, `duplicate_of` |
| `policy_done` | The deepening policy added or declined child ideas | `round`, `added_count`, `decisions_count` |
| `run_done` | The run stops | `duration_s`, `requests_sent`, `verdict_counts`, `stopped_reason`, `resumable` |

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
- Optional `"setup"` (omitted when empty): prerequisite steps run sequentially before `"steps"`, populating `save` and `save_collect` variables for all 3 modes (`sequential`, `concurrent`, `soak`).
- Optional `"mode"` (default `"sequential"`, omitted when default):
  - `"concurrent"` (from `mixed` or `workload` probes): all steps run at the same time; each step is judged on its own and the worst one by failure precedence is the result.
  - `"soak"` (from `soak` probes): steps rotate for `"duration_s"` seconds (capped at the hard soak limit) with varying `{i}`; all sends are judged together.

## 4. Step template placeholders (`template.py`)

Small placeholders that let compact JSON describe large or multi-step HTTP requests:

| Placeholder | Meaning |
| --- | --- |
| `{"$list": {"of": <val>, "count": <int>}}` | Expands to an array of `count` deep copies of `<val>` (with `{i}` / `{var}` resolved). |
| `{"$text": {"of": "a", "count": <int>, "prefix": <str>}}` | Expands to `"of"` repeated `count` times; optional `prefix` (rendered with `{i}`/`{var}`) is prepended and truncated/padded cleanly to `count` characters. |
| `{"$seq": {"start": <num>, "step": <num>, "mod": <int>}}` | Generates a per-send numeric value from 1-based `{i}` (`start + idx * step`, optional positive `mod` wraparound). |
| `"save": {"tid": "/id"}` | Extracts an RFC 6901 JSON Pointer from the step's JSON response body into variable `tid`. On `repeat > 1`, saves from the last successful response. |
| `"{tid}"` | Substitutes saved variable `tid` in `path`, `query`, or `json`. Whole-string match preserves native JSON type; embedded match interpolates as text. |
| `"{i}"` | **1-based** send counter (`1, 2, 3, ...`) for the current step (avoids duplicate-key errors on repeated creates). |
| `"{n}"` | Used only inside `ramp` probes; replaced by the current ramp size at runtime and resolved to the concrete breaking size in emitted reproducers. |
| `"{j}"` | **0-based** element index (`0, 1, 2, ...`) bound inside `$list` expansion for distinct elements. |
| `"save_collect": {"ids": "/id"}` | Extracts an RFC 6901 JSON Pointer from **every** `2xx` response of the step into a list variable `ids`. |
| `"{ids[j]}"` / `"{ids[0]}"` | Indexed lookup into a collected list variable (preserving native JSON type on whole-string match). |

## 5. Probe examples

**`workload` (unified `setup[] -> parallel steps[] -> judge each step`)**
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

Runner telemetry added to `curve` (see [§1](#1-ledgerjsonl)): `ramp` curves can grow past the planned `ramp_sizes` (`tested_bounds.auto_extended`); sequential repeats of 20 or more add `{"quartile": 1..4, "median_ms": ...}` entries; `soak` adds `{"slice": 1..6, "median_ms": ...}` entries. These show whether latency is rising.

## 6. `LIMITS.md`

A short text file that says what counts as broken. Percuss reads the thresholds from these phrasings:

```markdown
# Limits

- crash: connection refused or reset
- hang: request timeout 10 s
- error: any HTTP 5xx
- slow: median of 5 sends over 500 ms
```

Anything not stated keeps its default:

| Field | Default | Meaning |
| --- | --- | --- |
| `hang_timeout_s` | `10.0` | A request running this long is a `hang` |
| `slow_threshold_s` | `1.0` | A median above this is `slow` |
| `slow_samples` | `5` | Sends used for the median |
| `error_on_5xx` | `true` | Any `500`-`599` is an `error`; write `ignore 5xx` to turn off |
| `crash_on_conn_error` | `true` | A refused or reset connection is a `crash`; write `ignore crash` to turn off |

Times accept `ms` or `s`. Check the values Percuss read in the `run_started` line of `ledger.jsonl` (`resolved_limits`). In AI mode the whole file is also sent to the model.

## 7. Deterministic rules (`rules/` package) & `patterns.yaml`

### Behavior rules

| Rule id | Category | Probe | What it does |
| --- | --- | --- | --- |
| `boundary-values` | boundaries | `single` | Top-level and up to 2-level nested numeric fields (including explicit `0` when `minimum < 0`, per-container combined zeros, respecting `exclusiveMinimum`), non-default enum variants (standalone & paired with zero), equal pairs (`from`/`to`, `min`/`max`, `low`/`high`), and empty arrays/strings |
| `date-range-cross-field` | cross-field | `single` | Widest legal date range combined with the smallest legal numeric step on one endpoint |
| `deep-pagination` | pagination | `ramp` / `sequence` | `offset` ramp with `limit` at its legal maximum; grow-then-page when a matching `POST` exists |
| `lifecycle` | workflows | `sequence` | create (saves id) -> update/transition -> delete -> read-after-delete, plus chained state-advancing -> terminal action workflows |
| `repeated-operations` | repeated | `burst` / `sequence` | Many sequential calls (`heavier_body` `maxLength`-capped text padding + canary `GET`) without reset (quartile drift curve) |
| `mixed-concurrency` | concurrency | `mixed` | Concurrent read + write on the same resource |
| `sustained-load` | load | `soak` | Short sustained mixed traffic (or `POST`-only load via `allow_write_only`) with optional heavier `maxLength`/`maxItems`-capped payloads |
| `wildcard-search` | strings | `sequence` | Seeds `maxLength`-capped text (top-level + 1-level nested) via companion `POST`, then searches matching params with configured glob/LIKE/regex patterns |
| `same-resource-contention` | concurrency | `workload` | Creates one real item, then fires parallel `PATCH`/`PUT`/`DELETE` calls at that same `{tid}` |
| `setup-mixed-concurrency` | concurrency | `workload` | Creates one real item, then runs parallel mutate + read calls against that same `{tid}` |
| `transfer-deadlock` | concurrency | `workload` | Seeds two distinct real IDs (`POST` creator or `GET` list) and fires parallel opposite-direction (`A->B` \|\| `B->A`) transfers |
| `reference-array` | arrays | `single` / `ramp` (+`setup`) | Collects real IDs (`seed_counts: [50, 1050]`) via `save_collect` and fills scalar ID arrays or nested `*_id` object arrays via `{ref_ids[j]}`, plus a cheap 1-ID `ramp` up to `10000` items |

All built-in rules can be toggled on/off under `rules.enabled.<rule-id>` and tuned under `rules.settings.<rule-id>` in `percuss.yaml` (or `--config <file.yaml>`).

### 5 OpenAPI schema rules

1. `unbounded-array` - array field/param (top-level or 1-level nested object) without `maxItems` or with large `maxItems >= 50` -> `ramp` `[10, 100, 1000, 10000]` (clamped `<= maxItems`)
2. `unbounded-string` - string field/param without `maxLength` (skips enums, UUIDs, dates) -> `ramp` `[100, 1000, 10000, 100000]`
3. `unbounded-limit-number` - numeric `limit`/`page_size`/`per_page`/`count`/`size`/`top`/`max`/`offset` without `maximum` -> `ramp` `[10, 100, 1000, 10000]`
4. `unpaged-list` - `GET` returning a list without paging params -> `sequence` (matching `POST` setup + `GET`, or `single` `GET`)
5. `concurrent-write` - `POST`/`PUT`/`PATCH`/`DELETE` endpoint -> `burst` (`repeat: 20, parallel: 20`)

### 6 starter patterns (`patterns.yaml`)

Each entry has `id`, `title`, `description`, `match`, `probe_kind`, `default_params`, and `claim_template`:

1. `oversized-array-neighbor` - valid request with a far longer array (`10 -> 100 -> 1,000 -> 10,000`)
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
- `order` keeps only known IDs (deduped), then appends any remaining valid hypotheses in original order, capped at `planning.max_hypotheses` (default `20`). Execution order is then decided by plain-code scoring.

## 9. AI deepening contract

With `--deepen-policy ai_decides` (the default with `rules+ai`), Percuss asks the model what to do after a finding or a strong signal. The prompt holds the candidate results, `LIMITS.md`, a compact endpoint index and the remaining budget. Response snippets are marked as untrusted data.

Expected response:

```json
{
  "decisions": [
    {
      "parent_id": "rule-001",
      "action": "narrow_down",
      "reason": "find the smallest size that still fails",
      "children": [
        {
          "claim": "POST /orders fails at 500 items",
          "rationale": "halve the confirmed size",
          "endpoint": { "method": "POST", "path": "/orders" },
          "probe": {
            "kind": "single",
            "steps": [
              { "method": "POST", "path": "/orders", "json": { "items": { "$list": { "of": { "sku": "a" }, "count": 500 } } } }
            ],
            "ramp_sizes": []
          },
          "budget": { "max_requests": 50, "max_parallel": 1, "max_payload_bytes": 5242880, "timeout_s": 10.0 }
        }
      ]
    }
  ]
}
```

`action` is `narrow_down`, `explore` or `stop`. `parent_id` must be one of the candidates. Children are validated like any AI idea, and invalid entries are dropped with a recorded reason.

## 10. Per-run SQLite (`run.sqlite`), Case IDs, and Dispositions

- **Run folder & locking:** each run owns one folder containing `run.sqlite` (WAL mode, `PRAGMA synchronous=FULL`, single source of truth), `run.lock` (`flock` exclusive single-process lock), `inputs/` (copies of `openapi.json`, `LIMITS.md`, `patterns.yaml`, `percuss.yaml`, and optional `scoring.yaml` - never API keys), `events.jsonl`, `ledger.jsonl`, `report.md`, `details.md`, `reproducers/`, and optional `exports/` (JSONL + CSV from `percuss export`).
- **Tables in `run.sqlite`:** `run_meta` (including input/version fingerprints and time split), `ideas`, `attempts` (`UNIQUE(case_id, attempt_num)`), `results`, `scores` (full parts & weights history), `ai_traces` (prompt, raw response, finish reason, duration, tokens, rejected items, queues before/after), `policy_decisions`, `preflight_results`, and `dropped_ai_items`.
- **Optional fields:** `Endpoint.template` (optional OpenAPI template path used for coverage matching via `op_key()`) and `Step.expected_statuses` (optional list of HTTP codes expected as healthy on that step, e.g. `[404, 410]` for read-after-delete).
- **Content-hashed Case ID:** 12-hex SHA-256 prefix over canonical JSON of `{"method", "path", "probe"}` (excluding `claim`, `rationale`, `id`, and `source`). Each attempt is `<case_id>-<attempt_num>`. Settled statuses (`confirmed`, `no_bug_found`, `refuted`, `flaky`, `not_confirmed`) never re-run in the same run.
- **Disposition record:** emitted in `ledger.jsonl` (with `"type": "disposition"`) and `details.md` for every generated idea: `waiting`, `running`, `suspected`, `confirmed`, `flaky`, `not_confirmed`, `no_bug_found`, `refuted`, `blocked`, `not_run`, `dropped_by_ai`, `invalid`, or `duplicate`.
- **Resume guard:** `--resume` validates `schema_sha256`, `limits_sha256`, `patterns_sha256`, `percuss_version`, `code_sha256`, and `config_sha256`; refuses to resume if any changed.

## 11. Preflight AI fixture repair contract (`fixture-repair-v1`)

Used once after plain-code preflight in `rules+ai` mode when any endpoint returned `4xx`.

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
