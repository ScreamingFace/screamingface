---
ticket: OME-1410
stack: screamingface-engine
status: planned   # planned | in_progress | done | blocked
started: 2026-12-07
finished:
---

# ome-1410-bump-guards — comparability-version and upstream scorer-source guards

## Intent

Narrow an inspect-ai / inspect-evals bump from "every fingerprint moved" to "these Benchmarks
may have changed", with two offline unit tests: upstream's per-eval comparability version (D1)
and a hash of each upstream scorer package (D2). Spec only so far:
`docs/spec/2026-12-07-ome-1410-bump-guards.md` (DRAFT, awaiting owner approval).

## Planned changes

- `apps/screamingface-engine/tests/unit/inspect/test_upstream_comparability.py` (new)
- `apps/screamingface-engine/tests/unit/inspect/test_upstream_scorer_sources.py` (new)
- No source, fingerprint, published-id or Dependabot change.

## Test plan

- See the spec's "Tests to write first": RED on a changed version / one-byte source edit,
  loud failure on unreadable `eval.yaml`, coverage tests for missing and stale entries.

## Acceptance

- See the spec's "Acceptance".

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** spec + this ledger only (no implementation yet)
- **Commits:** see branch `ome-1410-bump-guards-spec`
- **Gates:** n/a (docs only)
- **Deviations:** none so far
