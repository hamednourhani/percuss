# Glossary

Single home for Percuss domain terms.

| Term | Meaning | Where it lives |
| --- | --- | --- |
| **LIMITS.md** | Plain-text target contract defining what counts as `crash`, `hang`, `error`, and `slow` (including sample count and latency threshold). | [`formats.md`](reference/formats.md) |
| **Preflight** | Sends one unmodified baseline request per endpoint before stress probes start, optionally repaired once in batch via `fixture-repair-v1`. | [`overview.md`](architecture/overview.md) · [`0005`](decisions/0005-rules-and-preflight.md) |
| **Hypothesis** | One testable failure claim targeting an endpoint with a typed `Probe` and `Budget`, stored with a deterministic `case_id` and disposition. | [`models.py`](../src/percuss/models.py) |
| **Probe** | Execution plan in one of 7 kinds: `single`, `ramp`, `burst`, `sequence`, `mixed`, `soak`, or `workload` (supporting `setup`, `save`, `save_collect`, `{i}`, `{j}`, `$list`, `$text`, `$seq`). | [`formats.md`](reference/formats.md) · [`0004`](decisions/0004-probe-language.md) |
| **Cheap sweep** | Protected deterministic checks (`is_cheap=true`) that always run breadth-first before AI/heavy ideas compete in the scored queue. | [`0002`](decisions/0002-run-engine.md) |
| **Case ID** | Content hash of a normalized hypothesis shape; settled cases (`confirmed`, `refuted`, `no_bug_found`, `flaky`, `not_confirmed`) are never re-run inside the same run. | [`0002`](decisions/0002-run-engine.md) |
| **Confirm before reset** | Immediate re-test of a suspected break *without* calling `--reset` first, so cumulative leaks and stateful faults confirm accurately before cleanup. | [`judge-and-safety.md`](reference/judge-and-safety.md) |
| **Deepening policy** | Pluggable component (`never`, `fixed_depth`, `ai_decides`) deciding whether to bisect/narrow a finding within `max_depth` and `max_children`. | [`overview.md`](architecture/overview.md) |
| **Verdict** | The result of one executed idea, decided by plain code. | [`judge-and-safety.md`](reference/judge-and-safety.md#3-verdict-rules-decide_verdict) |
| **Disposition** | The final status of every generated idea, including ideas that never ran. | [`formats.md`](reference/formats.md#disposition-line) |
| **Finding group** | Grouped row (`F1`, `F2`, ...) in `report.md` merging exact-match keys plus same-endpoint refinement lineage without deleting raw records. | [`0006`](decisions/0006-finding-grouping.md) |
| **Reproducer** | Standalone JSON file (`reproducers/<id>.json`) emitted for every confirmed failure so `percuss replay` can verify it independently. | [`formats.md`](reference/formats.md) |
| **Run store** | Per-run `run.sqlite` (`PRAGMA synchronous=FULL`) inside a locked folder holding ideas, attempts, results, scores, and AI traces for safe `--resume`. | [`0002`](decisions/0002-run-engine.md) |
