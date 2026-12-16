---
ticket: OME-2130
stack: aigateway, screamingface
status: done
started: 2026-12-14
finished: 2026-12-14
---

# run-file-lifetime-texts — the run-file lifetime is not a limit on a long Candidate

## Intent

`OME-2130` asked if the files of a detached Run's Candidate must live until the Run's deadline.
The code shows that the 16 h 20 min lifetime does not fail a long Candidate: at each expiry the
Engine uploads the file again and the gateway starts a new lifetime. The owner decided on
2026-12-14 to keep the lifetime and to correct the texts that call it a limit, in one issue.
Spec: `docs/spec/2026-12-14-run-file-lifetime-detached-candidate.md`.

## Planned changes

- `apps/aigateway/src/aigateway/config.py` (comment only)
- `apps/aigateway/tests/unit/core/test_media_store.py` (two new tests at the end)
- `packages/screamingface/README.md`, `packages/screamingface/CHANGELOG.md`
- `docs/spec/2026-11-30-detached-candidate-deadline.md`, `docs/spec/2026-11-11-attachment-blob-refs.md`
- `docs/spec/2026-12-14-run-file-lifetime-detached-candidate.md`, `docs/plan/2026-12-14-run-file-lifetime-detached-candidate.md`
- `docs/tasks/2026-12-05-OME-2130-run-file-lifetime-detached-candidate.md`

## Test plan

- An expired scope starts a new lifetime when its run uploads again (a read finds the expiry).
- The same when the upload is the first call after the expiry.
- Boundary: the file is there 1 s before the new expiry and gone at the new expiry.
- The tests pin behaviour that exists. They are seen to fail one time against a changed `put`.

## Acceptance

- The decision is recorded in a spec.
- The gateway comment gives the correct sum and does not say that every run ends after 16 h.
- No text says that a long Candidate loses its files after 16 h 20 min.
- The gates of both stacks are green.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned.
- **Commits:** `0bfc5aa62` test(aigateway): pin the new file lifetime after an expiry, and correct the
  lifetime comment; `a73c770db` docs(screamingface): Case files do not limit the length of a Candidate;
  then one docs commit for the spec, the plan, the two spec corrections, the mirror and this ledger.
- **Merged:** PR #2386, squash commit `43b661b14`, 2026-12-14. `OME-2130` closed in Linear the
  same day.
- **Gates:** `run_gates.py aigateway` ALL GATES GREEN; `run_gates.py screamingface` ALL GATES
  GREEN; run one after the other on 2026-12-14.
- **Deviations:** the two new tests pin behaviour that exists, so they passed at once. Each one
  was seen to fail one time against a changed store, which was then restored: the first test
  against a `get` that keeps the expired scope, the second against a `put` that keeps the old
  deadline. The comment in `apps/aigateway/tests/unit/test_blob_store_settings.py:41` ("16 h run
  deadline + 1 h") was added to the unit after the first three commits: the owner approved the
  change on 2026-12-14 ("yes, approved. push it and open the pr"), record
  `.claude/test-change-approvals/OME-2130.json`. The gateway gates ran again after it. The Linear
  issue text was replaced and the issue set to In Progress on 2026-12-14. Pushed and PR opened on
  the owner's word, 2026-12-14.
