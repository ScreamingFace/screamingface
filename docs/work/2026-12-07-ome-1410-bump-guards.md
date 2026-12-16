---
ticket: OME-1410
stack: screamingface-engine
status: done   # planned | in_progress | done | blocked
started: 2026-12-07
finished: 2026-12-08
---

# ome-1410-bump-guards — comparability-version and upstream scorer-source guards

## Intent

Narrow an inspect-ai / inspect-evals bump from "every fingerprint moved" to "these Benchmarks
may have changed", with two offline unit tests: upstream's per-eval comparability version (D1)
and a hash of each upstream scorer package (D2). Spec:
`docs/spec/2026-12-07-ome-1410-bump-guards.md`.

## Planned changes

Plan: `docs/plan/2026-12-07-ome-1410-bump-guards.md` (approved by the owner, 2026-12-08).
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

- **Actual files:** under `apps/screamingface-engine/`: `scripts/upstream_pins.py`,
  `tests/unit/inspect/test_upstream_comparability.py` (80 rows),
  `tests/unit/inspect/test_upstream_scorer_sources.py` (14 dirs),
  `tests/unit/inspect/test_upstream_pins_script.py`, `justfile` (`upstream-pins`),
  `docs/adding-an-imported-benchmark.md` (two paragraphs), `CHANGELOG.md` (one line). Nothing under `src/`.
- **Commits:** PR #2317, squash-merged as `e067cfe55` on 2026-12-08.
- **Gates (Engine):** `uv run ruff check` and `ruff format --check` clean; `uv run --isolated --frozen
  pyright` 0 errors; `check_layering.py` OK; `uv run --isolated --frozen pytest -n auto --dist worksteal
  --cov ...` 14813 passed, 723 skipped, 96.68% coverage; `uv run --isolated --extra inspect pytest -q -rs
  tests/unit/inspect` 4088 passed, 3 skipped (the 3 are pre-existing pypdf skips; none in the new files).
- **Bite proof (local, reverted):** literal `gsm8k` 2-A -> 3-A and `inspect_ai/scorer` digest edited:
  both tests red with readable messages. Installed `gsm8k/eval.yaml` set to 3-A and one line appended to
  `inspect_ai/scorer/__init__.py`: red naming gsm8k and the 45 Benchmarks. All reverted; 108 new tests green.
- **Not done:** acceptance 2 with a real `inspect-evals==0.21.0` swap (not tried; needs a throwaway venv and network).
- **Closed on reduced scope (owner, 2026-12-08):** the ticket's bump report, lifting the Dependabot hold and the
  revision-hash question moved to OME-2154. The Dependabot hold on inspect stays until that lands.
- **Deviations:** the script was written before its tests (RED was shown on the two table files with empty
  literals, 98 failed, then filled from the script); the table files carry file-level `ruff: noqa: E501` for
  64-hex digests; the `just` binary is absent here, so the recipe was checked by running its command via `uv`.
