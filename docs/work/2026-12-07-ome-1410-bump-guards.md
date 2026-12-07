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

Plan: `docs/plan/2026-12-07-ome-1410-bump-guards.md` (DRAFT, awaiting owner approval).
Owner decisions Q1-Q3 recorded in the spec, 2026-12-07.

- `apps/screamingface-engine/scripts/upstream_pins.py` (new; prints both tables)
- `apps/screamingface-engine/tests/unit/inspect/test_upstream_comparability.py` (new)
- `apps/screamingface-engine/tests/unit/inspect/test_upstream_scorer_sources.py` (new)
- `apps/screamingface-engine/tests/unit/inspect/test_upstream_pins_script.py` (new)
- `apps/screamingface-engine/justfile` (recipe `upstream-pins`)
- `apps/screamingface-engine/docs/adding-an-imported-benchmark.md` (two lines)
- `apps/screamingface-engine/CHANGELOG.md` (one line, if the convention asks)
- No `src/`, fingerprint, published-id, CI workflow or Dependabot change.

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
