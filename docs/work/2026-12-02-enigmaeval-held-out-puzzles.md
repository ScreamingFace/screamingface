---
ticket: OME-1978
stack: screamingface-engine
status: in_progress   # planned | in_progress | done | blocked
started: 2026-12-02
finished:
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

- **Actual files:**
- **Commits:**
- **Gates:**
- **Deviations:**
