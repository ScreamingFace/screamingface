---
ticket: unfiled   # slug-named ledger; set to OME-N when the issue is filed at PR-open
stack: repo
status: in_progress
started: 2026-12-22
finished:
---

# e30-model-registry-spec — engineering design for the E30 model registry

## Intent

Write the engineering design (ERD) for E30 ([OME-2195](https://linear.app/openmined/issue/OME-2195)):
a model object that every public run points to, with identity, ownership, credit, names, submit
rules, migration, rollout, the models API and the SDK surface. It turns Irina's 2026-12-21 answers
and the 2026-12-22 design session with Filip into one contract before any plan or code.

## Planned changes

- `docs/spec/2026-12-22-e30-model-registry.md` (new)
- this ledger

## Test plan

Docs only. Checks: every decision from the design session appears in the spec; every number matches
the prod evidence (B 1,079 rows, C 1,070 rows with 9 groups, 20 multi-composition names, 14 with
several submitters); code references point at `origin/main` `18868bcdb`.

## Acceptance

- Filip approves the spec.
- Irina reviews section 14 (differences from the PRD).

## Outcome (fill at the end — required before COMMIT)

- **Actual files:**
- **Commits:**
- **Gates:** docs only
- **Deviations:**
