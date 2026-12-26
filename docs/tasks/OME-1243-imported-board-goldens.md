---
id: OME-1243
linear_url: https://linear.app/openmined/issue/OME-1243
status: In Progress
type: task
priority: high
labels: []
parent: OME-1206
created: 2026-12-20
closed:
---

# Score locks for two imported Benchmarks, from one paid recording

Give the imported Benchmarks their first score locks in CI: `inspect-paws` (free text) and
`inspect-commonsense_qa` (multiple choice), 50 Cases each, one model.

- PR 1: preparation, no spend, no fixtures. The lane skips both until they are recorded.
- Owner step: the paid recording (about 100 model calls).
- PR 2: bless and commit the fixtures.

Spec: `docs/spec/2026-12-20-ome-1243-imported-board-goldens.md`.
Plan: `docs/plan/2026-12-24-ome-1243-imported-board-goldens.md`.
Ledger: `docs/work/2026-12-20-OME-1243-imported-board-goldens.md`.
