# 0022: Bundled Defaults and Local Config

**Date:** 2027-01-01  
**Status:** Accepted

## Context
`percuss.yaml` and `patterns.yaml` lived in the repo root and were not in the built package. An installed `percuss run` crashed on the missing `patterns.yaml`, and silently used different defaults without `percuss.yaml`. A file with either name in the current folder also replaced the bundled one without saying so.

## Decision
- Both files move to `src/percuss/defaults/` and ship in the package. They are the only built-in defaults.
- Config layers, later wins: bundled `percuss.yaml`, then `./percuss.yaml`, then `--config`. The CLI prints the path when `./percuss.yaml` is applied.
- Custom patterns are used only through `--patterns`.
- `scripts/check.sh` builds the package, installs it in a clean environment and runs it from an empty folder.

This amends where [ADR 0009](0009-d7-component-config-yaml.md) looks for its defaults.

## Consequences
- A `./percuss.yaml` that relied on replacing the defaults now merges with them.
- A `./patterns.yaml` is ignored unless passed with `--patterns`.
- The check needs `uv` and may download packages.

## Revisit when
Users need to extend the bundled patterns instead of replacing them.
