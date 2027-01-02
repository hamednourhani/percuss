# 0007: Configuration

**Status:** Accepted

## Context
Tuning should not need code changes, and an installed package must work from any folder.

## Decision
- `percuss.yaml` and `patterns.yaml` ship in the package under `src/percuss/defaults/`.
- Later layers win: bundled file, then `./percuss.yaml` (announced on `stderr`), then `--config`, then CLI flags.
- Custom patterns are used only through `--patterns`.
- Unknown keys are errors.
- Safety ceilings are not configurable above the values in `safety.py`.
- The resolved configuration is saved with the run and reused on `--resume`.

## Consequences
A local `./patterns.yaml` is ignored unless passed explicitly.

## Revisit when
Users need to extend the bundled patterns instead of replacing them.
