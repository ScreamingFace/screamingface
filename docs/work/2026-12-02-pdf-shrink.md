---
ticket: OME-1875
stack: screamingface-engine
status: done
started: 2026-12-02
finished: 2026-12-07
---

# pdf-shrink — shrink a PDF's pictures until it fits the per-PDF floor (OME-1875, PR 2 of 6)

## Intent

GDP.pdf has 8 PDFs over the per-PDF floor PR 1 enforces (20,000,000 bytes of base64, which is
15,000,000 bytes of file). The team decided on 24–25 Nov to shrink just those 8, starting at
high resolution and stepping down, and the owner chose pypdf over PyMuPDF on 2 Dec (Decision 9:
pypdf alone fits all 8). This unit adds that shrink as a library function the gdp_pdf loader calls at
import (wired in by a later PR of the stack): a PDF that already fits comes back unchanged, and
an oversized one has only its pictures resampled and re-encoded, at the highest dpi and JPEG quality that fits. Text
and vector content are never rasterized.

## Planned changes

- `apps/screamingface-engine/src/screamingface_engine_inspect/pdf_shrink.py` (new):
  `shrink_pdf_to_floor(data, *, max_base64_bytes=MAX_PDF_BASE64_BYTES) -> ShrunkPdf`,
  `ShrunkPdf` (frozen: data, dpi, quality, mode, original_bytes), `PdfShrinkError`.
- `apps/screamingface-engine/src/screamingface_engine_inspect/pdf_placement.py` (new): each
  picture's placed size from the page content streams (CTM tracking), used for its dpi.
- `apps/screamingface-engine/tests/unit/inspect/test_pdf_shrink.py` (new).
- `.github/workflows/screamingface-engine-tests.yml`: the inspect lane installs the `benchmarks`
  extra (a superset of `inspect`), because pypdf is only in `benchmarks` and the lane's
  "could not import" guard would otherwise fail on the new test file.

## Test plan

- A PDF that already fits is returned byte-identical, mode `unchanged`.
- A PDF over a lowered limit shrinks and fits; text extract unchanged on every page; the SMask
  is still attached; the returned dpi/quality name the ladder step that fit.
- Never-grow: a flat Indexed (palette) picture that would grow as JPEG keeps its original bytes.
- Determinism: two calls on the same input give identical bytes.
- Nothing fits (limit below the vector-only size) → `PdfShrinkError`.
- Placement: a picture drawn at 2 × 1 inch with 600 × 300 px is measured at 300 dpi.

## Acceptance

- New tests fail on the base branch (module missing) and pass on this branch.
- The 8 real GDP.pdf PDFs fit when run through the function on macOS and in the Engine's
  linux/amd64 image, and the two platforms' sha256 are compared per PDF.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned, plus
  `apps/screamingface-engine/src/screamingface_engine_inspect/pdf_picture_streams.py` (new): the
  per-stream decode/encode/rewrite and the two lossless steps, split out of `pdf_shrink.py` to
  keep every file under 450 lines.
- **Commits:** `f88d8c74d` tests (RED) · `9ac956a56` the shrink · `de814adc9` CI inspect lane on
  the `benchmarks` extra · `e3af8d5d4` JBIG2 test (RED) · `3a4218610` never decode JBIG2, measure
  placements once · `66515d026` split the picture-stream helpers · this ledger + docstring update.
- **Gates (targeted, per the stack rules):** `tests/unit/inspect/test_pdf_shrink.py` 9 passed
  (with and without `jbig2dec` on PATH); on the base commit the file fails at collection
  (`ModuleNotFoundError`), and the JBIG2 test failed against the pre-fix module
  (`PdfStreamError` from `jbig2dec`). Extra-less lane: the file skips (pypdf absent).
  `tests/unit/test_engine_ci_path_filters.py` + `tests/unit/test_inspect_suite_location.py`
  18 passed; `.claude/scripts/tests/test_workflow_triggers.py` OK; `check_layering.py` OK; ruff
  check + format clean; pyright 0 errors both extra-less (as CI) and with the extras. Manual
  mutants (never-grow removed, SMask resample removed, error text changed): all 3 caught.
- **Real PDFs (pypdf 6.21.4, Pillow 13.0.0; the function itself, one process per PDF):** all 8
  fit on macOS arm64 and in the Engine's linux/amd64 seal image (`sf-engine-seal:ome1978-amd64`,
  same `uv.lock`, worktree `src/` mounted read-only, no `jbig2dec` in the image). Steps and bytes
  equal the 2 Dec measurement (OME-1875 Decision 9). Text identical on all 294 pages; page counts
  equal. sha256 macOS vs linux/amd64: 7 of 8 identical; `cbbbf202` differs (5,283,690 vs
  5,283,525 bytes), because OpenJPEG 2.5.4 decodes its JPEG 2000 scans to different pixels on
  arm64 and x86_64 (pixel hashes `b63f75a1…` vs `364cd827…`). Linux/amd64 time and peak memory:
  `3f1222b4` 785 s and 2.7 GB (54 ladder steps under emulation), the rest 1–72 s, 0.5–2.1 GB.
- **Deviations:** (1) the CI inspect lane now installs the `benchmarks` extra (pypdf lives only
  there); (2) pypdf's duplicate merge decoded JBIG2 with the external `jbig2dec` binary, absent
  from the Engine image (`cbbbf202` failed there): JBIG2 streams are now hashed by their encoded
  bytes and `jbig2dec` is switched off for the shrink; (3) placements are measured once per call
  (they were re-parsed every ladder step, 34 s a step on `3f1222b4`); (4) the module split above.
- **Owner-verify:** whether `cbbbf202`'s platform-dependent bytes are acceptable given the row is
  sealed on linux/amd64 (the team's 24–25 Nov decision), and the CI inspect lane change. Neither
  blocks this PR's code.

## Review round (7 Dec)

The stack review found one blocker and nine smaller items on this PR; the owner's notes came back
on 7 Dec and all ten are done here.

- **Pictures that came out looking different (blocker).** Three changes, as the owner asked:
  1. *Allowlist.* `is_known_picture_kind` (`pdf_picture_streams.py`) replaces the skip list. A
     picture is re-encoded only when its filter chain is none, Flate, DCT, JPX or Flate+DCT; its
     colour space is DeviceGray/RGB/CMYK, ICCBased with 1, 3 or 4 components, or Indexed over
     one of those with the default `/Decode`; it has at most 8 bits per component, no colour-key
     `/Mask` array and no `/SMaskInData`. Every other kind keeps its bytes. A picture that
     decodes to a Pillow mode the shrink cannot write back (16-bit JPEG 2000) stops the import.
  2. *The JPEG-inside-Flate path applies `/Decode`.* `_decoded_jpeg` maps each sample through
     the picture's `/Decode` pairs, swapped for CMYK because Pillow reads a CMYK JPEG inverted.
     CMYK JPEG inside Flate with no `/Decode` had the same cause, so it stays on the allowlist.
  3. *Rendered check as a gate.* New `pdf_render_check.py`: PDFium renders every page of the
     original and of the result at 72 dpi, each render is averaged over 1/3-inch cells, and a
     page whose largest cell gap is over 30 of 255 raises `PdfShrinkError`.
     `shrink_pdf_to_floor` runs it on everything it returns. Measured 7 Dec on macOS arm64: the
     8 real shrinks reach 2, 13, 6, 14, 2, 4, 8 and 7; the pictures the shrink once got wrong
     reach 39 to 255. `pypdfium2==5.13.0` is now named in the `benchmarks` extra; pdfplumber
     already locked that release, so `uv.lock` gains two lines and no new download.
- **Ladder order, recode, ICC profile, lossless return** are each pinned by a test, and one test
  pins the stand-in PDF's shrunk sha256 (the same on macOS arm64 / Python 3.12 and in the
  `sf-engine-seal:ome1978-amd64` image / Python 3.13).
- **CI.** The inspect step is back on `--extra inspect`, the one extra the deployed image
  installs, and leaves out `test_pdf_shrink*.py`; a second step runs those with `--extra
  benchmarks`. `tests/unit/test_inspect_ci_lane_extras.py` pins both.
- **A form that draws itself** is entered once (`pdf_placement.py`); the walk no longer hangs.
- **Unreadable input** (pypdf, Pillow, zlib errors) is re-raised as `PdfShrinkError`.
- **Bounded inflate.** `inflate` refuses output over 600,000,000 bytes; the lossless step
  remembers each stream's recompression for the whole shrink.
- **A soft mask shared by two pictures** is resampled once, from the mask as the PDF has it, to
  the largest of its pictures' sizes. None of the 8 real PDFs shares a mask.
- **Stack.** PR 1's branch (`6997a3f6f`) is merged in; the ticket mirror has its PR 2 line.

**Gates (targeted).** `test_pdf_shrink.py`, `test_pdf_shrink_picture_kinds.py`,
`test_pdf_shrink_malformed.py`: 34 passed. `test_inspect_ci_lane_extras.py` and the four
`test_engine_ci_*` files plus `test_inspect_suite_location.py`: 102 passed. ruff and pyright
clean on the 9 touched Python files. 26 hand mutants (one per fix and per pinned behaviour, run on
a scratch copy of `src/`): 26 killed. Against the pre-fix source: `test_pdf_shrink_picture_kinds.py`
cannot be imported (no `pdf_render_check`), 4 of 5 `test_pdf_shrink_malformed.py` tests fail and
the self-drawing form test does not finish in 30 s; the five new tests in `test_pdf_shrink.py`
pass there, as intended (they pin behaviour that was right and untested).

**Real PDFs after the round (macOS arm64, one process per PDF).** All 8 come out byte-identical
to the 2 Dec results (same sha256, same steps), and all 8 pass the rendered check. `3f1222b4`
takes 534 s, down from 651 s (8 processes at once); peak memory moves by −349 to +234 MiB per
PDF (PDFium and the remembered streams).

**Deviations.** (1) The CI inspect lane is two steps again, reversing deviation (1) above.
(2) `PdfShrinkError` now lives in `pdf_picture_streams.py` and is re-exported by `pdf_shrink.py`,
because the stream helpers raise it. (3) The stand-in builders moved to
`tests/unit/inspect/pdf_shrink_helpers.py`, shared by the three test files; no existing
assertion changed.

**Rendered check on linux/amd64.** Run inside `sf-engine-seal:ome1978-amd64` (no network) on the
8 PDFs as shrunk in that image on 2 Dec: all 8 pass, with the same largest cell gaps as on macOS
arm64 (2, 13, 6, 14, 2, 4, 8, 7). The full shrink was not re-run in the image after this round;
on macOS arm64 its bytes did not change.
