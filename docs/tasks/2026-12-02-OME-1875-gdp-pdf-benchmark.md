---
id: OME-1875
linear_url: https://linear.app/openmined/issue/OME-1875/add-gdppdf-as-the-first-benchmark-that-sends-a-pdf-to-the-candidate
status: in_progress
type: feature
priority: low
labels: [screamingface-engine, agentic, deferred]
parent: OME-1828
created: 2026-11-11
closed:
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
  Scores included (owner chose `mean` over `pass_at_1`, 7 Dec); the stack grows to 7 PRs.
- 2026-12-07: the Fidelity Record and the docs tables fold into the rows PR, so the stack is back
  to 6 PRs; the GDP.pdf row ships unlisted (runnable by id, off the listing and leaderboard)
  until a later PR lists it, once it is tested on main (owner, 7 Dec).
