---
ticket: OME-2198, OME-2218
stack: screamingface-engine
status: done
started: 2026-12-17
finished: 2026-12-17
---

# run-result-lost — say a Candidate's result is lost, not expired, when its object is missing

## Intent

Item 4 of `OME-1967`. The run-results store is one Garage server, and a VM or host crash can
lose results written in about the last 30 s while the Candidate still reads `succeeded`
(OME-1966). Reading that result answers `result_not_found`, which reads as if it expired. A
Run's rows go after 30 days and its objects after 31 (spec R13), so while the Engine still has
the record that names a result, a missing or damaged object is a loss. The result route then
answers `run_result_lost`, a code the Client already knows, with a hint to run that Candidate
again.

## Planned changes

- `apps/screamingface-engine/src/screamingface_engine/rest/runs_objects.py`: `get_result` answers
  404 `run_result_lost` when the record names a result whose object is missing or not the size
  recorded; `result_not_found` stays for a Candidate that has not ended or has no result.
- `apps/screamingface-engine/tests/unit/test_runs_context_and_results.py`: tests (below).
- `apps/screamingface-engine/README.md` and `docs/spec/2026-11-04-e5-p2-detached-run.md`: the
  route's 404 codes.
- The context route is unchanged: the Client already reads `context_not_found` as lost.

## Test plan

- A result whose object is gone from the store → 404 `run_result_lost`, detail names the
  Candidate and says to run it again.
- A result replaced in the store (size differs) → 404 `run_result_lost`, the warning kept.
  (Prior test changed, approved by the user on 2026-12-17; `gone-from-store` moved out of the
  not-found parametrization for the same reason.)
- Unchanged: not ended, no result, unknown index, foreign digest, malformed digest →
  `result_not_found`.

## Acceptance

- The two lost cases answer `run_result_lost`; every other case is unchanged; the OpenAPI 404
  text names both codes.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned (`rest/runs_objects.py`, its unit tests, the Engine README, the
  E5 P2 spec's route table).
- **Commits:** `fix(engine): say a Candidate's result is lost, not missing, when the store lost it`
- **Gates:** `test_runs_context_and_results.py` 22 passed (SQLite; Postgres runs in CI);
  `pytest tests/unit -k "runs or openapi"` 811 passed; ruff check + format and pyright clean on
  the touched files. The full gate run is left to CI.
- **Deviations:** the `foreign-digest` case also moved from `result_not_found` to
  `run_result_lost`: its record names this Run's key, which the store does not hold, so it is the
  same loss. Its invariant (another Run's bytes are never served) is still asserted. With no
  store configured, a record that names a result also answers `run_result_lost`; no runner writes
  one then, so that only follows a store taken away under live Runs.
- **Review of #2408 (2026-12-21), fixed in a second commit:**
  - The Client turned every 404 from the result route into `result_expired`, so the new code
    never reached a user. `result_download` now reads a 404 Problem's bounded body and raises
    `run_result_lost` with the Engine's hint; a bare 404 or 410 is still an expiry, its body unread.
  - An App with no store, or one pointed at a bucket that does not exist, reported every result
    lost. No store now answers `503 result_store_unavailable` on both object routes; the S3 store
    reads `NoSuchBucket` off a GET after a HEAD's 404 and raises, which the route answers 503.
  - Rows can outlive objects when retention is set past the bucket's 31-day rule. `lost` now
    holds only while the Run is younger than `OBJECT_LIFETIME` (31 days), by the registry's
    clock (a new `RunRegistry.now()`); an older Run's missing result is `result_not_found`.
- **Review round 2 of #2408 (2026-12-21):** the bucket check failed open: any answer but a body
  naming `NoSuchBucket` (a 503, no answer, a compressed body) read as a lost result. Inverted:
  `S3ArtifactStore.key_absent` confirms an absent key only from a 404 naming `NoSuchKey`, asked
  for uncompressed; anything else makes `open` raise, which the route answers 503. The test
  fake's GET of an absent key now answers `NoSuchKey` (prior helper changed, owner-approved,
  pinned in `OME-2198.json`).
