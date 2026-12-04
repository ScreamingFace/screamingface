---
ticket: OME-1978
stack: screamingface-engine
status: done   # planned | in_progress | done | blocked
started: 2026-12-02
finished: 2026-12-02
---

# enigmaeval-held-out-puzzles — serve EnigmaEval's 3 held-out puzzles as a new revision

## Intent

EnigmaEval serves 1,158 of its 1,161 puzzles: three are held out in
`ENIGMAEVAL_HELD_OUT_OVER_CASE_CAP` because each was over the 8,000,000-byte Case cap with its
pictures inline. OME-1970 PR 9 raises the Case cap to 28,000,000 bytes, so the seven-scan
PuzzledPint puzzle (row 283, 20.37 MB) now fits as stored. The two Puzzle Potluck puzzles (rows
257 and 258) are single tall pictures over both per-picture limits of the host floor (5,242,880
bytes of base64, 8000 px a side). This unit serves all 1,161 as a new published revision: the
two tall pictures are shrunk at Case Preparation until each fits both limits (a Named Deviation),
row 283 is sealed unchanged, and the other 1,158 Cases stay byte-identical.

## Planned changes

- `src/screamingface_engine_inspect/shrunk_pictures.py` — the shrink also fits the per-picture
  byte limit (`MAX_PICTURE_BASE64_BYTES`): after the 8000 px resize, a picture still over 5 MiB of
  base64 is scaled again (aspect kept) until it fits. A picture that already fits after the side
  resize is encoded exactly as before, so HLE's Case 250 / HLE Diamond's Case 35 do not move.
- `src/screamingface_engine_inspect/prepare.py` — drop `ENIGMAEVAL_HELD_OUT_OVER_CASE_CAP`; add
  `ENIGMAEVAL_OVERSIZED_PICTURE_SAMPLE_IDS` (rows 257, 258); the `enigmaeval` row: no exclusions,
  `shrunk_picture_sample_ids`, `case_count=1161`, re-sealed digests (linux/amd64), licence counts.
- `src/screamingface_engine_inspect/benchmarks.py` — the row's description and the bumped
  `published_revision`.
- `local_tasks/enigmaeval/README.md`, `docs/benchmarks-fidelity/enigmaeval.md` (D3 rewritten),
  `CHANGELOG.md`.
- Tests: new `tests/unit/inspect/test_enigmaeval_served_puzzles.py`; new tests appended to
  `test_shrunk_pictures.py`; literal moves in `test_benchmark_fingerprints.py` and
  `test_published_revisions.py`, recorded in `.claude/test-change-approvals/OME-1978.json`.

## Test plan

- RED first (against the PR 9 base): a listed PNG under 8000 px but over 5,242,880 bytes of
  base64 is shrunk to fit; a tall strip over both limits comes out within both, aspect kept, and
  not over-shrunk (it keeps most of the byte budget); bytes deterministic; a picture that fits
  bytes after the side resize is a single LANCZOS resize (the HLE path); the `enigmaeval` row
  serves 1,161 with no exclusions, shrinks exactly rows 257/258 and never row 283; its pins carry
  the shrunk ids and no excluded ids; a Potluck-shaped Sample built by the real
  `record_to_sample` passes the seal after the shrink.
- Literal moves: fingerprint and published revision of `enigmaeval` only.

## Acceptance

- Re-sealed on linux/amd64: 1,161 Cases; the 1,158 Cases other than the three have case-set
  digest `58b8cd38…` (unchanged); both shrunk pictures ≤ 5,242,880 bytes of base64 and ≤ 8000 px.
- Full-set load memory measured after the re-seal, under the 2,560 Mi run limit.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned. `shrunk_pictures.py` (Stage 2b, the byte limit), `prepare.py`
  (`ENIGMAEVAL_HELD_OUT_OVER_CASE_CAP` replaced by `ENIGMAEVAL_OVERSIZED_PICTURE_SAMPLE_IDS`, the
  row), `benchmarks.py` (description, `published_revision`), `enigmaeval.py` (docstring step 3
  only), the Task README, the Fidelity Record (D3 rewritten, banner "updated after this audit,
  not re-audited"), `CHANGELOG.md`, new `test_enigmaeval_served_puzzles.py`, tests appended to
  `test_shrunk_pictures.py`, the two literal moves and `.claude/test-change-approvals/OME-1978.json`.
  No OME-2036 deviations section exists on main yet, so none was edited.
- **Commits:** `e83471f23` ledger + mirror · `67d39df8d` tests (RED) · `e8bd9438a` the byte-limit
  shrink · `44d968a7e` the row, re-seal, revision and docs · `236435b0f` close · `6ff623d80` the two
  owner-approved test edits · `7e001ca98` merge of OME-1970 PR 9's tip (`493200b1c`) · this update.
- **Seal (linux/amd64, Engine Dockerfile `runtime` stage built `--platform linux/amd64`, plus
  `uv sync --frozen --no-dev --extra inspect --extra benchmarks`, Pillow 13.0.0, `x86_64` under
  emulation; the worktree's `src/` mounted read-only; `HF_TOKEN` for the gated download only):**
  1,161 Cases, Case Digest `eb9bc559bf58c36a2614b5964bf9cad6e21c17c5b9472a450bf56436502850c1`,
  case-set digest `430b153a…`. The 1,158 Cases other than the three: case-set digest `58b8cd38…`,
  equal to the old row's (unchanged). The build path in the same image
  (`python -m screamingface_engine.benchmarks.prepare --bundle enigmaeval`) reproduced 1,161 Cases
  and `eb9bc559…` (`yielded 1161, excluded 0, kept 1161`, 102 s).
- **The three Cases:** row 257 1548×9124 → 1054×6215 px RGBA PNG, 5,239,936 bytes of base64;
  row 258 1486×10352 → 946×6589 px, 5,241,188 bytes; row 283 unchanged, 7 scans (largest
  4,238,280 bytes), Case 20,549,694 bytes. Catalogue facts: 1,049 picture Cases, 1,336 pictures,
  categories PuzzledPint 827 / Puzzle Potluck 33 (licence counts updated: 876 non-commercial).
- **Claude's resize (read 2026-12-02,
  https://platform.claude.com/docs/en/build-with-claude/vision):** max 8000×8000 px; 5 MB
  base64 per picture on Bedrock; images over the tier's limit are downscaled before processing,
  2,576 px long edge / 4,784 visual tokens for Claude 4.7 and later, 1,568 px for other models.
- **Full-set load memory (same image, `--memory 2560m`, fresh process, `IndexedBoard.head(all)`
  then url4 `parse_collection`):** 1,161 Cases (`cases.json` 411 MiB) peak RSS **1,720 MiB**,
  completes under the 2,560 Mi limit; the 1,158-Case bundle built from the PR 9 base with the
  same harness peaks at 1,603 MiB (+117 MiB). (OME-1961's ledger reports 840 MiB for its harness;
  this harness is not the same, so compare these two numbers only with each other.)
- **Gates:** relevant tests only, the same 17 files as before (the new and changed test files,
  `test_local_task_enigmaeval.py`, the fingerprint and published-revision pins, and the row-sweeping
  files that assemble, describe or replay every row: answer formats, draft-feedback page, imported
  benchmarks, task-replay rows/assembly/benchmarks, provenance assembly, capture, picture cases,
  fidelity catalogue, declaration, failure policy), after the merge of PR 9's tip: **1,637 passed,
  1 failed** — `test_draft_feedback_on_page.py[enigmaeval]`, which fails on the PR 9 base too.
  Both previously red tests (`test_local_task_enigmaeval.py`, `test_both_hle_rows_name_the_one_
  oversized_hub_row`) pass. New tests: 7 of 8 fail on the PR 9 base, 8 of 8 pass here (the 8th is
  a guard that HLE's single-resize path is unchanged, green on both by design). Manual mutants on
  `shrunk_pictures.py` (no mutmut set up): early-return without the byte check, a linear instead of
  square-root ratio, the byte loop removed — all three killed. ruff check/format clean; pyright
  clean extra-less (CI's lane). Append-only check vs `493200b1c`: green, four approved
  transitions (`approved_python_test_change` returns OME-1978 for each).
- **Deviations:**
  - **Two pre-existing tests edited, owner-approved 2026-12-02** (recorded in
    `.claude/test-change-approvals/OME-1978.json`): `test_local_task_enigmaeval.py` pinned the
    three held-out ids and imported the removed constant, and now pins the two shrunk ids, no
    exclusions and 1,161 Cases; `test_shrunk_pictures.py::test_both_hle_rows_name_the_one_
    oversized_hub_row` now exempts enigmaeval, which declares its own shrink.
  - `test_draft_feedback_on_page.py[enigmaeval]` fails on the PR 9 base already (the description's
    "No mid-run check surface." sentence); left alone.
  - The shrink keeps the most pixels the floor allows (about 6,200–6,600 px tall), not a cut to
    Claude's 2,576 px as the OME-1874 prototype did: other models read more pixels (owner
    approved 2026-12-02).
  - HLE/HLE Diamond were not re-sealed: their picture fits the bytes after the 8000 px resize, and
    a test pins that path to the old single resize; their fingerprints are unchanged.
- **Review follow-up (2026-12-04, review of head `45b58b64b`):** merged `main` (OME-1970 PR 9 and the
  revision-notes rule of OME-2001 had landed). The row now lists `previous_revisions=("863b8c98762520a2",)`
  and a note on `d2772452f1a9076a`, which `test_previous_revisions_match_board.py` requires (it failed on
  the merge without them). One appended test, `test_the_shrunk_picture_is_one_resize_of_the_authors_picture`,
  pins that the byte rounds resize the original: it fails on a mutant that resizes the 8000 px copy and on
  `main`'s shrink, and passes here. The Fidelity Record's dataset row now states the two shrinks and their
  method (still not re-audited). `test_draft_feedback_on_page.py[enigmaeval]` passes since the merge.
- **Owner-verify:** push the branch (the PR targets `main`; OME-1970 PR 9 is merged); CI's image build as the deployment proof of the Linux seal; whether old entries
  under `863b8c98762520a2` exist (they need fresh runs: three Cases are new, so no re-grade);
  Case 283 (20.5 MB) needs blob references on any deployment that uses the inline path; a paid
  smoke on Cases 257, 258 and 283 through OpenRouter.
