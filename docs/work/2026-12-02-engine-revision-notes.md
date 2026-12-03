---
ticket: OME-2001
stack: screamingface-engine
status: done   # planned | in_progress | done | blocked
started: 2026-12-02
finished: 2026-12-02
---

# engine-revision-notes — each Benchmark lists its past revisions and a short note per revision

## Intent

PR 1 of 3 for OME-2001. A reader who switches a leaderboard's revision dropdown sees the same
text for every revision, because the reason a revision moved never leaves the Engine changelog
and code comments, and the Engine keeps no list of a Benchmark's past ids at all. This unit
gives every Benchmark two fields in the Engine: `previous_revisions`, its earlier ids exactly as
the live leaderboard lists them (snapshot of 2 Dec 2026), and `revision_notes`, one short line
per id saying what changed. A note may only sit on the current id or a previous id. The public
catalogue serves the notes. No published revision moves. The scoreboard (PR 2) and the page
(PR 3) are out of scope.

## Planned changes

- `apps/screamingface-engine/src/screamingface_engine/benchmarks/definition.py`: two fields on
  `Benchmark`, construction checks, `revision_notes` served in the catalogue entry.
- `apps/screamingface-engine/src/screamingface_engine_inspect/benchmarks.py`: the same two fields
  on `BenchmarkSpec`, threaded to the Benchmark; filled for the Benchmarks with board history.
- `apps/screamingface-engine/src/screamingface_engine_inspect/single_shot.py`: thread the fields.
- `apps/screamingface-engine/src/screamingface_engine/benchmarks/medxpert/definition.py`: fill both.
- `apps/screamingface-engine/tests/fixtures/board_revisions_2026-12-02.json`: the
  board snapshot.
- New tests: `tests/unit/test_benchmark_revision_notes.py` (the refusals, no inspect extra) and
  `tests/unit/inspect/test_previous_revisions_match_board.py` (every Benchmark against the
  snapshot).
- `tests/unit/test_benchmark_foundation.py`: the exact catalogue-shape test gains
  `"revision_notes": {}` (owner-approved 2026-12-02).
- `apps/screamingface-engine/CHANGELOG.md`, `docs/adding-an-imported-benchmark.md`: one line each.
- `docs/tasks/2026-11-23-OME-2001-revision-notes.md`: the ticket mirror.

## Test plan

- Refusals at construction: a note key that is neither the current nor a previous id; a key
  that is not 16 lowercase hex characters; a duplicate key; a blank note; a two-line note; a
  121-character note (120 passes); a previous id equal to the current id; a duplicate previous
  id; a malformed previous id.
- Catalogue: `revision_notes` is `{}` when none and the id → text object when set.
- Fingerprint: neither field moves the revision (the pinned-revision and fingerprint tests are
  left byte-identical).
- Snapshot: for every registered Benchmark, `previous_revisions` equals the snapshot's ids minus
  the current id; a Benchmark absent from the snapshot has none.

## Acceptance

- Every note key is a real revision of its Benchmark, proven at construction and against the
  board snapshot.
- 100 published revisions unchanged: `test_published_revisions.py` and
  `test_benchmark_fingerprints.py` untouched and green.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned, plus `.claude/test-change-approvals/OME-2001.json` (the approved
  edit to `test_benchmark_foundation.py`). The snapshot fixture lives at
  `apps/screamingface-engine/tests/fixtures/board_revisions_2026-12-02.json`.
- **Commits:** `f9d55bbf7` feat(screamingface-engine): list each Benchmark's previous revisions
  and a short note per revision; draft PR https://github.com/ScreamingFace/screamingface/pull/2218.
- **Gates:** relevant tests only, per the owner's rule: 177 passed in 8 extra-less files, 388
  passed in 10 inspect-lane files; ruff and pyright clean on the touched files. The new tests
  fail on `main` (20 of 20 construction tests; 2 of 3 snapshot tests, the third is a guard that
  holds on `main` too). 7 of 7 hand-made mutants of the checks caught (no mutation tool is set
  up in the Engine). The repo's pre-push gates passed on `f9d55bbf7`.
- **Deviations:** (1) the rule "re-gradable ids must be previous ids" was dropped: WMDP Bio, Chem
  and Cyber are unlisted, the board has no history for them, and their re-gradable ids would
  fail it (owner decision, 2026-12-02). (2) The board still lists `inspect-stereoset` and
  `inspect-worldsense`, the ids those Benchmarks had before they became local Tasks; the
  snapshot test names them as renamed, not as history of the new ids. (3) MedXpertQA's
  `952ea002b0f5e3b0` never reached the board, so the note on its current id covers both OME-1980
  and OME-2018.
- **Review round (2026-12-02, one commit):** a reviewer found what the tests did not hold. Fixed:
  a note is now required on the current id of any Benchmark with a previous revision (owner
  decision; a deleted FrontierScience note now fails); the "oldest first" claim is dropped
  (nothing reads the order); the test that could not fail (`test_neither_field_moves_the_revision`)
  is deleted, the real pins being the pinned-revision and fingerprint tests; a trailing-space note
  and a 17-character previous id are now refused by test (both mutants caught); MedXpertQA's
  two notes say scores do not compare; `scripts/board_revisions_snapshot.py` commits the refresh,
  and the snapshot test reads the newest dated fixture. The script's live re-read on 2 Dec matched
  the committed fixture id for id; the file was replaced by its output, which orders `draco`
  before `draco-3pass`. Relevant tests after the round: 178 + 389 passed.
- **Second review round (2026-12-03, one commit):** (1) the three wrapped-letter rows whose old
  id also spans the 9 Nov Case change (CyberSecEval 4 threat intelligence, MMMU multiple choice,
  MathVista) get their own note, "Results from before 9 Nov need a fresh run.", instead of the
  re-grade promise the other 41 carry; (2) the current-note rule moved into `Benchmark`, so a
  Benchmark built outside the catalogue is held too, and the catalogue test stays as the
  catalogue-wide proof; (3) `just engine benchmark-bump` prints the `previous_revisions` line
  and a `revision_notes` stub with the real ids. 5 new tests, all red on `c9b06d00a` and green
  after; 282 passed in the 8 note, bump, foundation, published-revision and fingerprint files;
  ruff and pyright clean on the touched files.
