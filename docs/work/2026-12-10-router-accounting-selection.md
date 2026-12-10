---
ticket: OME-2184
stack: screamingface
status: in_progress
started: 2026-12-10
finished:
---

# router-accounting-selection — Omit proven-unopened Router calls

## Intent

Make completed standalone Router accounting known when selected calls were recorded and every missing
row is proven unopened. Keep selected failed, missing, unmeasured and inconsistent work unknown.

## Planned changes

- Update `packages/screamingface/src/screamingface/accounting.py`.
- Add `packages/screamingface/src/screamingface/_evaluation/router_accounting.py`.
- Add `packages/screamingface/tests/test_router_accounting_selection.py`.
- Add `docs/tasks/2026-12-10-router-accounting-selection.md`.
- Add this work ledger at `docs/work/2026-12-10-router-accounting-selection.md`.

## Test plan

- Verify selected Model and Vote member accounting and proven-unopened omission.
- Verify selected HTTP failure, pre-attempt missing work and retained null accounting remain unknown.
- Verify default, abstention, classifier mode, scoring partition, quorum, cache and malformed evidence.
- Verify aggregate, global-context and per-Case projections share one proof.
- Run focused accounting/Router reader suites and the full SDK and repository gate sets.
- Reproduce the bounded stored-result witness without network access.

## Acceptance

- The exact three SDK postimages match the reviewed hashes.
- Only proven-unopened absent rows are omitted.
- Selected failed, missing and null-accounting rows remain unknown.
- Existing serialized report and public SDK surfaces remain unchanged.
- Exactly these five repository paths differ and all required gates are green.

## Outcome

- **Actual files:** pending publication; limited to the five planned paths.
- **Commits:** pending publication.
- **Gates:** local candidate passed the 11-case matrix, 539 focused SDK checks, 62 paired SDK checks,
  184 Engine writer checks and every SDK gate. Final publication-byte SDK and repository gates remain
  required.
- **Deviations:** an additional network-denied 50-file selection passed 2,241 tests; one loopback
  socket test failed identically on the unchanged base because the profile denies socket binding.
  The stored-result witness is offline, single-Case, uses a scripted gateway and stub grading, and
  proves calls/tokens but not price, transport, deployment, release or Unit 6 completion.
