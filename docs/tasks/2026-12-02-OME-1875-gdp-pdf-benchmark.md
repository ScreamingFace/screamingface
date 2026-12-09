---
id: OME-1875
linear_url: https://linear.app/openmined/issue/OME-1875/add-gdppdf-as-the-first-benchmark-that-sends-a-pdf-to-the-candidate
status: done
type: feature
priority: low
labels: [screamingface-engine, agentic, deferred]
parent: OME-1828
created: 2026-11-11
closed: 2026-12-08
---

# Add GDP.pdf as the first Benchmark that sends a PDF to the Candidate

GDP.pdf is Surge AI's benchmark: 100 expert tasks, each a PDF of about 46 pages plus a question,
graded by a Gemini 3.5 Flash judge one criterion at a time (1,275 criteria; a task passes only
if every criterion passes). The Candidate gets the PDF and the question exactly as Surge's
harness sends them; the 8 PDFs over the hosts' per-PDF floor (about 15 MB on disk) are shrunk,
each a declared deviation (team decision, 24–25 Nov). Blocked by OME-1970 (Case cap) and
OME-1971. Planned as a stack of PRs.

- 2026-12-02: PR 1 teaches the importer to seal a PDF part as a file part and to refuse a PDF
  over 20,000,000 bytes of base64 at seal time.
- 2026-12-02: PR 2 adds the shrink for the 8 oversized PDFs: only pictures of a known kind are
  resampled, at the highest dpi and JPEG quality that fits, and a result whose rendered pages
  look different from the original's is refused (review round, 7 Dec).
- 2026-12-07: a new PR before the rows lets a row fold its Attempts by inspect's `mean`, Named
  Scores included (owner chose `mean` over `pass_at_1`, 7 Dec); the stack stays at 6 PRs (the
  Fidelity Record and docs tables went into the rows PR). The GDP.pdf row ships unlisted
  (runnable by id, off the listing and leaderboard) until a later PR lists it, once it is tested
  on main (owner, 7 Dec).
- 2026-12-08: review round on PRs 5 and 6 (owner). PR 5 declares the mean fold's three gaps
  from inspect in D18. PR 6: the importer writes a dict Score's columns as Named Scores, the
  loader refuses a stale shrink entry, both rows carry the non-commercial licence of the
  dataset card, and benchmark bundles are built on amd64 for both images, because one PDF's
  JPEG 2000 pictures decode differently on arm64. The seal on linux/amd64 gives Case Digest
  `9389a7ca…`; all 100 Cases read through the Cases route peak at 1,168 MiB under the
  2,560 MiB limit. Fidelity Record: not-comparable (the 8 shrunk PDFs alone bound 0.08).
- 2026-12-08: PR 7 lists GDP.pdf: the row drops `unlisted`, so the catalogue and the
  leaderboard show it. Tested on main first, on a local stack: 10 Cases, 50 of 50 replies
  graded with no failure codes. The revision does not move.
