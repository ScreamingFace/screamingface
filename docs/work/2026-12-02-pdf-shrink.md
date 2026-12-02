---
ticket: OME-1875
stack: screamingface-engine
status: in_progress   # planned | in_progress | done | blocked
started: 2026-12-02
finished:
---

# pdf-shrink — shrink a PDF's pictures until it fits the per-PDF floor (OME-1875, PR 2 of 5)

## Intent

GDP.pdf has 8 PDFs over the per-PDF floor PR 1 enforces (20,000,000 bytes of base64, which is
15,000,000 bytes of file). The team decided on 24–25 Nov to shrink just those 8, starting at
high resolution and stepping down, and the owner chose pypdf over PyMuPDF on 2 Dec (Decision 9:
pypdf alone fits all 8). This unit adds that shrink as a library function the gdp_pdf loader
(PR 4) calls at import: a PDF that already fits comes back unchanged, and an oversized one has
only its pictures resampled and re-encoded, at the highest dpi and JPEG quality that fits. Text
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

- **Actual files:**
- **Commits:**
- **Gates:**
- **Deviations:**
