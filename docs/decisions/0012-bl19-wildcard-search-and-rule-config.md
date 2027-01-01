# 0012: BL-19 Wildcard Search Rule & Config-Driven Rule Toggles

**Date:** 2026-12-31  
**Status:** Accepted

## Context

Under Blind Evaluation #2, adversarial string/pattern searches (`BL-19`) were lost at **Stage 1 (Generated)** because no deterministic rule seeded long text before searching with wildcards. At the same time, built-in rules inside `DEFAULT_RULE_REGISTRY` had no YAML toggle or per-rule settings — disabling or tuning a rule required editing Python code.

## Decision

1. **Add `rules:` config section (`percuss.yaml` + `src/percuss/config.py`):**
   - `rules.enabled.<rule-id>`: boolean flag to enable or disable any registered rule without touching code.
   - `rules.settings.<rule-id>`: per-rule settings dictionary forwarded via an optional `with_settings(settings)` method on the rule.
2. **Extend `RuleRegistry.generate` (`src/percuss/rules/registry.py`):**
   - Accept keyword arguments `enabled` and `rule_settings` (default `None` for backwards compatibility).
   - Skip disabled rules and pass per-rule settings to rules implementing `with_settings`.
3. **Add `WildcardSearchRule` (`src/percuss/rules/search.py`, `id="wildcard-search"`):**
   - Matches `GET` operations (no path params) with a string search query parameter (`q`, `query`, `search`, `filter`, `pattern`, `keyword`, `term`, `contains`, `like`, `match`, `name`, `text`, `title`) paired with a companion `POST` operation (same path or parent collection path, e.g. `POST /notes` + `GET /notes/search`) that accepts a string body field.
   - Emits a 2-step `sequence` per configured wildcard/pattern string: seed `seed_count` records with `seed_text_length` `"a"` chars, then query with the pattern.
   - Defaults live in `percuss.yaml`: `seed_count: 20`, `seed_text_length: 2000`, `patterns: ["%a%a%a%a%a%", ".*a+a+a+!"]`.
   - Skips search endpoints with no companion `POST` to avoid noisy empty-table single queries.

## Consequences

- Every built-in rule can now be turned on/off (and `wildcard-search` tuned) directly in `percuss.yaml` or a `--config` override.
- `BL-19` wildcard/regex search bugs against seeded data are caught deterministically with zero AI calls.
- Future rules can adopt the same `with_settings(dict)` hook without changing `orchestrator.py` or `cli.py`.

## Revisit when

- Additional built-in rules (e.g. `deep-pagination`, `repeated-operations`, `sustained-load`) benefit from exposing `with_settings(dict)` tuning keys in `percuss.yaml`.
