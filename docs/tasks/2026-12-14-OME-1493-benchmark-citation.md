---
id: OME-1493
linear_url: https://linear.app/openmined/issue/OME-1493
status: In Progress
priority: P2
labels: [deferred, agentic, scoreboard]
created: 2026-10-06
closed:
---

# Show each Benchmark's provenance and saturation on its Leaderboard page

This delivery covers only citation preview and copy in Sources. Current citation
metadata appears on latest and historical revisions, explicitly labelled current.
Missing citations add no controls. The broader provenance/sidebar/catalogue scope
remains open; this PR must not be treated as completing the entire issue.

Spec: docs/spec/2026-12-14-OME-1493-benchmark-citation.md

Plan: docs/plan/2026-12-14-OME-1493-benchmark-citation.md

Ledger: docs/work/2026-12-14-benchmark-citation.md


## Conditional details — 22 December

Approved: show only usable fields, omit empty sections, reuse collapsed Sources.
Board-page implementation adds source links without an overview, current licence,
credits, published reference scores, known saturation and optional content warnings.
Case count uses the selected revision. Catalogue API/UI changes remain separate.

Spec: docs/spec/2026-12-22-OME-1493-conditional-benchmark-details.md

Plan: docs/plan/2026-12-22-OME-1493-conditional-benchmark-details.md

Ledger: docs/work/2026-12-22-OME-1493-conditional-benchmark-details.md

Merged in #2469 on 24 December as `a3cde3cb07b5cd9357f28620f52fa0d57246329d`.
Full scoreboard gates, local desktop/mobile light/dark checks and applicable CI passed.

## Catalogue facts — 24 December

The remaining catalogue slice adds current case count and a current-score indicator
to the compact summary, initial HTML and interactive cards. Owner-approved update:
Near ceiling (>=90%), Below 90%, or explicit Not assessed for absent/unsupported
current scores. Historical reference scores no longer determine catalogue badges.
Missing case counts stay hidden. No extra queries, per-board requests or caching.

Spec: docs/spec/2026-12-24-OME-1493-catalog-details.md

Plan: docs/plan/2026-12-24-OME-1493-catalog-details.md

Ledger: docs/work/2026-12-24-OME-1493-catalog-details.md

Local gates, PostgreSQL checks and desktop/mobile light/dark preview checks passed.
Draft PR review, CI and merge remain pending; the issue remains In Progress.
