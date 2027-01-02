# 0001: Foundation

**Status:** Accepted

## Context
A tool that stresses a running service must stay predictable and safe, even when a language model helps to steer it.

## Decision
- The AI proposes ideas and branching choices. Plain code sends every request, judges every result and confirms every failure.
- Targets are local HTTP APIs. Safety limits are fixed in code.
- Python 3.12 with few dependencies. Modules exchange dataclasses from `models.py`, so each can be replaced alone.
- Any OpenAI-compatible endpoint can be used. Flags name the base URL, the model and the environment variable holding the key.
- Progress is written while a run is in progress, not only at the end.
- AI prompts receive a compact endpoint index and coverage summary, not the raw schema.
- Extra telemetry attaches through an `Observer` hook. Observer errors never change a verdict.
- Percuss is developed and tested against services inside this repository, without target-specific logic.

## Consequences
- No provider lock-in and no AI SDKs.
- Python may limit very high parallelism.

## Revisit when
Python limits parallel load or latency measurement, or a target model has no OpenAI-compatible endpoint.
