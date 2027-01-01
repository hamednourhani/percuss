# Glossary

Single home for Percuss domain terms.

| Term | Meaning | Where it lives |
| --- | --- | --- |
| **LIMITS.md** | Plain-text target contract defining what counts as `crash`, `hang`, `error`, and `slow` (including sample count and latency threshold). | [`formats.md`](reference/formats.md) |
| **Preflight (`D6`)** | Sends one unmodified baseline request per endpoint before stress probes start, optionally repaired once in batch via `fixture-repair-v1`. | [`overview.md`](architecture/overview.md) · [`0008`](decisions/0008-d6-ai-fixture-repair.md) |
| **Hypothesis** | One testable failure claim targeting an endpoint with a typed `Probe` and `Budget`, stored with a deterministic `case_id` and disposition. | [`models.py`](../src/percuss/models.py) |
| **Probe** | Execution plan in one of 7 kinds: `single`, `ramp`, `burst`, `sequence`, `mixed`, `soak`, or `workload` (supporting `setup`, `save`, `save_collect`, `{i}`, `{j}`, `$list`, `$text`, `$seq`). | [`formats.md`](reference/formats.md) · [`0011`](decisions/0011-d10-unified-probe-language.md) |
| **Cheap sweep (`D14`)** | Protected deterministic checks (`is_cheap=true`) that always run breadth-first before AI/heavy ideas compete in the scored queue. | [`0005`](decisions/0005-resumable-scored-engine.md) |
| **Case ID (`D17`)** | Content hash of a normalized hypothesis shape; settled cases (`confirmed`, `refuted`, `no_bug_found`) are never re-run inside the same run. | [`0005`](decisions/0005-resumable-scored-engine.md) |
| **Confirm before reset (`D16`)** | Immediate re-test of a suspected break *without* calling `--reset` first, so cumulative leaks and stateful faults confirm accurately before cleanup. | [`judge-and-safety.md`](reference/judge-and-safety.md) |
| **Deepening policy (`D21`)** | Pluggable component (`never`, `fixed_depth`, `ai_decides`) deciding whether to bisect/narrow a finding within `max_depth` and `max_children`. | [`overview.md`](architecture/overview.md) |
| **Finding group (`D9`)** | Grouped row (`F1`, `F2`, ...) in `report.md` merging exact-match keys plus same-endpoint refinement lineage without deleting raw records. | [`0010`](decisions/0010-d9-finding-grouping.md) · [`0020`](decisions/0020-eval7-iteration-5-subresource-repeat-and-refinement-grouping.md) |
| **Reproducer** | Standalone JSON file (`reproducers/<id>.json`) emitted for every confirmed failure so `percuss replay` can verify it independently. | [`formats.md`](reference/formats.md) |
| **Run store (`D19`)** | Per-run `run.sqlite` (`PRAGMA synchronous=FULL`) inside a locked folder holding ideas, attempts, results, scores, and AI traces for safe `--resume`. | [`0014`](decisions/0014-runtime-durability-and-recovery.md) |
