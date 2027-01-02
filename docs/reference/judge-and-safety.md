# Judge & Safety Reference

Single home for the hard safety caps enforced in `safety.py` / `runner.py` and the deterministic verdict logic in `judge.py`.

## 1. Hard safety limits (`safety.py`)

A hypothesis (from rules, patterns, or AI) can only request **less** than these limits - never more:

| Guardrail | Fixed ceiling / rule |
| --- | --- |
| Allowed hosts | Strictly `localhost` or `127.0.0.1` (checked via `urlparse(url).hostname`) |
| Allowed schemes | `http`, `https` only |
| Step paths | Relative paths starting with `/` only (rejects `//host` or URL overrides) |
| Redirects | Disabled (`follow_redirects=False`) |
| Max payload per request | `5 MB` (`5 * 1024 * 1024` bytes, measured on serialized body *before* sending) |
| Max requests per hypothesis | `2,000` |
| Max parallel sends | `50` |
| Max sequence steps | `5` |
| Max run wall-clock | `1800 s` (`30 min` hard cap; default `600 s` in `percuss.yaml`, planning included; single `time.monotonic()` deadline) |
| Max review rounds (Stage 2) | `3` (`--max-rounds` clamped `1..3`) |
| Max `soak` duration per hypothesis | `60 s` (`duration_s` is clamped; also bounded by remaining run time) |
| `mixed` probe parallelism | Sum of all step `parallel` values is scaled down to the `50` cap; requests are split evenly across steps |
| Max response snippet passed to AI | `200` chars (control characters stripped; fenced as untrusted data) |

### Clamping & safety-stop behavior

- Effective budget per hypothesis: `min(requested, HARD_LIMIT)`.
- `max_hypotheses` is a configurable planning setting (`planning.max_hypotheses` in `percuss.yaml`, default `20`), not a hard safety ceiling ([ADR 0009](../decisions/0009-d7-component-config-yaml.md)).
- Per-request timeout: `min(budget.timeout_s, limits.hang_timeout_s, remaining_run_time)`.
- **5 MB payload cap during `ramp`:** If smaller sizes were already sent cleanly and the next size exceeds `5 MB`, stop without sending that size and record `not_found` with `tested_bounds` noting the cap. If the very first size exceeds `5 MB` (`0` requests sent), record `unclear`.
- **Global deadline expired:** finish the active hypothesis as `unclear` (`run time budget exhausted`) and stop starting further hypotheses.

## 2. Failure precedence (`check_limit_break`)

Evaluated on the **final step** of a probe (or reproducer replay), from worst to mildest - first match wins:

| Priority | `breaks` | Condition |
| --- | --- | --- |
| 1 | `crash` | `connection_failures > 0` (refused, reset, EOF, remote disconnect) |
| 2 | `hang` | `timeouts > 0` (request reached `hang_timeout_s`, default `10.0 s`) |
| 3 | `error` | Any HTTP status `500 <= code <= 599` |
| 4 | `slow` | `len(latencies_s) >= slow_samples` (`5`) and `median(latencies_s) > slow_threshold_s` (`1.0 s`) |

When a single send on `single`, `ramp`, or a `sequence` final step (`repeat == 1`) exceeds `slow_threshold_s`, `runner.py` sends 4 more times at the same input to compute the median of 5.

## 3. Verdict rules (`decide_verdict`)

Evaluated in order after probe execution (and confirmation replay, if a limit broke):

| Order | Condition | Verdict | `breaks` |
| --- | --- | --- | --- |
| 1 | `--reset` failed or timed out | `unclear` | `null` |
| 2 | Earlier setup step (`0 .. k-2`) in a `sequence` returned `4xx`/`5xx`/error/timeout or failed a `save` JSON Pointer | `unclear` | `null` |
| 3 | `0` requests were sent (e.g., first size > 5 MB or deadline expired before start) | `unclear` | `null` |
| 4 | Final step broke a limit **and** immediate confirmation try (without reset, `D16`) broke with a compatible kind (`slow`/`hang` compatible) | `confirmed` | `<kind>` |
| 5a | Final step broke a limit **but** immediate confirmation try failed with an incompatible kind | `not_confirmed` | `null` |
| 5b | Final step broke a limit **but** immediate confirmation try passed | `flaky` | `null` |
| 6 | Budget/deadline aborted before completing any bound | `unclear` | `null` |
| 7 | Unexpected `3xx` redirect response (redirects are disabled) | `unclear` | `null` |
| 8a | Final step returned its declared `expected_statuses` (e.g. `404`/`410` on read-after-delete) | `not_found` | `null` |
| 8b | **All** sends of the final step returned `4xx` (`400..499`) with `baseline_ok is False`, or first-size `404` without a working baseline ([ADR 0006](../decisions/0006-d4-engine-defects.md)) | `blocked` | `null` |
| 8c | **All** sends of the final step returned `4xx` (`400..499`) after a working baseline | `refuted` | `null` |
| 9 | Everything else (including mixed `200` + `409`/`429` bursts with no broken limit) | `not_found` | `null` |

Under [ADR 0005](../decisions/0005-resumable-scored-engine.md) (`D16`) and [ADR 0006](../decisions/0006-d4-engine-defects.md) (`D4`):
- **Confirm before reset:** every failure is re-tested immediately without resetting first; confirmed findings explicitly record `"confirmed without reset"`, and `--reset` runs afterwards before the next test.
- **Unclear retries:** separate from confirmation, unclear/no-reply results retry up to `--max-unclear-retries` (default `3`), noting `"the service did not reply"` if all retries fail.
- **Every sequence step judged:** a `crash`, `hang`, or `5xx` in a setup step becomes a candidate break confirmed by replaying up to that step.
- **Timeout floor:** probe/AI `timeout_s` is floored to `limits.hang_timeout_s` so short timeouts cannot manufacture false `hang` verdicts.
- **Per-step `soak` judging:** each step in a `soak` probe is judged separately and the worst step wins (matching `mixed`).

Every `not_found` record includes `tested_bounds` (sizes tested, requests sent, max parallel, max payload bytes sent). Every `confirmed` record writes a standalone file under `reproducers/<id>.json` (see [Formats & Schemas](formats.md#3-standalone-reproducer-reproducersidjson)).
