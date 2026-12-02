---
ticket: OME-2072
stack: url4
status: done
started: 2026-11-30
finished: 2026-11-30
---

# URL4 authored carrier sites

## Intent

Expose opt-in site identities so callers can distinguish repeated observations of one call from
separate calls with identical text. Preserve traversal and default report semantics.

## Planned changes

- `packages/url4/src/url4/dag/execution_carriers.py`: opt-in metadata and provenance wiring (≤350 lines).
- `packages/url4/src/url4/dag/_carrier_sites.py`: private graph index and origin handling (≤200 lines).
- `packages/url4/tests/unit/test_execution_carrier_sites.py`: opt-in regression tests (≤440 lines).
- This ledger (≤100 lines).

## Test plan

- Qualify text/structure variants across supported evaluator profiles before product changes.
- Add RED for shared and copied origins, distinct identical positions, dynamic and static
  observations at one position, typed dispatch kinds, and held/lazy/iteration edges.
- Check opaque graph dependencies without resolver or child hooks; pin legacy constructors,
  equality, representation, and observation order.
- Check that an earlier bind, positional or wait reference cannot take the coordinate of a later
  owning source. Run the same test against a version with reference deferral disabled.

## Acceptance

- One stable identity for the same authored position, independent of evaluator or traversal.
- Existing inspector tests plus new focused matrix and full URL4 and repository gates on
  CPython 3.12 and 3.13.

## Outcome

- **Actual files:** the four planned paths, all within budget.
- **Variant qualification:** before product edits, 48 no-dispatch pairs of forwarded Router
  fragments reached the same decoded image through the Candidate, answer and corrective evaluator
  routes. The probes covered direct, deferred and iteration shapes, another linked evaluator layer
  and the chat input environment. Text depending on a runtime input was dynamic rather than a
  second static image. A synthetic different-image test proves that when the same origin does
  yield two images, both observations remain, but neither claims matching authored positions.
- **RED/GREEN:** the first 22 new cases failed on the base, which lacked the opt-in parameter.
  A named literal source exposed a second failure: the two evaluator observations initially
  inherited separate evaluator positions. The fixed index tracks the text producer. The three
  owner-priority cases fail if reference deferral is disabled, each naming the earlier reference
  instead of the owning source. All 54 new cases pass, including 14 opaque-node and 18 closed-profile
  cases, with the original 29 unchanged. The 48-pair variant check passed on both versions.
- **API wording:** `authored_site` is opaque and equality-only within a report; `None` never proves
  shared identity. The indexing behavior is unchanged.
- **Gates:** full URL4 suite on CPython 3.12.9 and 3.13.11: 3,717 passed and 17 xfailed, coverage
  98.88% and 98.89% respectively; Ruff, format, Pyright, module-size and suppression checks passed.
  Repo gates, including append-only verification, passed on both versions.
- **Commit:** this reviewed change is published as one focused commit.
