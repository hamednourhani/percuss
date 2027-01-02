# 0005: Rules, Patterns and Preflight

**Status:** Accepted

## Context
Coverage should come from the schema even without an AI, and stress is meaningless on an endpoint whose normal request already fails.

## Decision
- Rules live in `rules/` behind a registry. Each can be switched off or tuned in `percuss.yaml`.
- Rules cover unbounded sizes, boundary and cross-field values, pagination, lifecycles, concurrency, deadlocks, wildcard search, reference arrays, and repeated and sustained load.
- A YAML catalog adds known failure patterns.
- OpenAPI 3.1 nullable and combined schemas are normalized first.
- Preflight sends one normal request per endpoint before any stress.
- With AI enabled, one batch call may repair requests that returned `4xx`. Repairs are validated and retried once; the rest stay `blocked`.

## Consequences
A new rule is a small class and a registration, with no change to the engine.

## Revisit when
Endpoints need multi-turn repair or longer setup, or users need to extend the bundled patterns.
