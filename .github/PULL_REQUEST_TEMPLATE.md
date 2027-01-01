## Summary

- Scope (linked issue, backlog ID, or ADR):
- What changed:

## Verification Checklist

- [ ] `./scripts/check.sh` passes locally (`make check-docs` + `uv run pytest -q`, exit `0`).
- [ ] Unit, contract, or regression tests added for new behavior (blind mocks/stubs only, no target-service coupling).
- [ ] Docs updated cleanly in their single owning home under `docs/` (`make check-docs` reports 0 errors).
- [ ] No API keys, local secrets, or `runs/` artifacts staged.
- [ ] Added or updated an ADR in `docs/decisions/` if locking or changing design behavior.
