# Changelog

All notable changes to `percuss` are documented in this file.

## [Unreleased]

## [0.1.0a2] - 2027-01-01

- The package summary and README now describe Percuss as a service behavior explorer, and separate what works today from what is planned. No change in behavior.

## [0.1.0a1] - 2027-01-01

First public alpha.

- Fixed: an installed `percuss` crashed because `patterns.yaml` and `percuss.yaml` were not in the package. A `percuss.yaml` in the current folder now only overrides the defaults; `./patterns.yaml` is no longer picked up ([ADR 0022](docs/decisions/0022-bundled-defaults-and-local-config.md)).
- Repository renamed to `percuss` (`src/percuss`, `percuss.yaml`), documentation overhauled for onboarding (`install.md`, `quickstart.md`, `GLOSSARY.md`), and CI/release workflows plus repository hardening added.

### Before the first release

Initial v1 foundation and empirical iterations (`ADRs 0001-0020`):

- **Core engine & safety (`ADRs 0001, 0005-0006, 0009, 0014`):** isolated `models`, `safety` (`localhost`/`127.0.0.1` allowlist, no redirects, 5 MB payload cap, request/parallel/soak/time ceilings), deterministic `judge` (`crash > hang > error > slow`), per-run `run.sqlite` (`PRAGMA synchronous=FULL`), `--resume` fingerprint verification, `percuss report`, `percuss export`, and component-nested `percuss.yaml`.
- **Preflight, scoring & deepening (`ADRs 0002-0003, 0005, 0008, 0020`):** `D6` preflight smoke + optional single-batch `fixture-repair-v1`, `D14` protected cheap baseline sweep, extendable `ScoreRegistry`, `D16` confirm-before-reset, pluggable `policy/` (`never`, `fixed_depth`, `ai_decides`), and two-pass exact/lineage finding grouping (`grouping.py`).
- **Unified probes & 17 configurable rules (`ADRs 0011-0013, 0015-0020`):** 7 probe kinds (`single`, `ramp`, `burst`, `sequence`, `mixed`, `soak`, `workload` with `setup`, `save_collect`, `{j}`, `$text.prefix`, `$seq`) and 17 YAML-toggleable rules covering arrays, strings, numeric bounds/enums/equal pairs, pagination, workflows, contention, deadlocks, wildcard search, reference arrays, and repeated/sustained load.
- **Verification:** `160` deterministic unit/integration tests, 12-pair internal planted-bug benchmark (`D5`), and `13 / 13` unique fault recall (`0` false positives) on the held-out `LIMITS.md` evaluation service (`Eval #8`).
