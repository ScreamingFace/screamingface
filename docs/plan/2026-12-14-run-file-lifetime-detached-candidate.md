---
status: approved
ticket: OME-2130
spec: docs/spec/2026-12-14-run-file-lifetime-detached-candidate.md
---

# Plan: correct the texts on the run-file lifetime, and pin the new lifetime after an expiry (OME-2130)

One PR, two stacks (`aigateway`, `screamingface`), branch `OME-2130-run-file-lifetime-texts` from
`origin/main`. Paths are relative to the repository root. No behaviour changes.

## U1 · Gateway: tests, then the comment

1. Add two tests at the end of `apps/aigateway/tests/unit/core/test_media_store.py`:
   - `test_an_expired_scope_starts_a_new_lifetime_when_its_run_uploads_again`: put, pass the
     lifetime, the read gives nothing, put again, the file is there 59 s later and gone at 60 s.
   - `test_an_upload_after_the_expiry_with_no_read_between_starts_a_new_lifetime`: the same, but
     the second put is the first call after the expiry (the `put` drops the expired scope).
   These tests pin behaviour that exists, so they pass at once. To show that they can fail, run
   them one time against a store whose `put` keeps the old deadline, then restore the code.
2. Correct the comment of `blob_scope_ttl_seconds` in `apps/aigateway/src/aigateway/config.py`.
3. One old test changes, in its comment only: `tests/unit/test_blob_store_settings.py:41`
   ("+ 1 h" becomes "+ 20 min"), with the owner's approval record
   `.claude/test-change-approvals/OME-2130.json` (approved 2026-12-14).

## U2 · Client SDK text

`packages/screamingface/README.md` (the "Known limit" paragraph) and `CHANGELOG.md` (the last
sentence of the detached Run entry under `## Unreleased`).

## U3 · Records

The two older specs (correction notes), the mirror, the ledger, and the Linear issue text.

## Verification

- `uv run .claude/scripts/run_gates.py aigateway`, then `uv run .claude/scripts/run_gates.py
  screamingface`, one after the other. Then `uv sync --dev --locked` in the Engine if the SDK gate
  made an Engine environment.

## Commits

One commit for each unit. No push and no PR without the owner's word.
