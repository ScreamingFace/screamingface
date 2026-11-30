---
ticket: OME-1521
stack: screamingface-engine
status: in_progress
started: 2026-11-29
finished:
---

# ome-1521-stays-hand-built — record "multi-turn stays hand-built" in the docs and the capture refusal

## Intent

Owner decision on OME-1521: MedXpertQA stays hand-built for now. Acceptance item 3 only: one sentence in the manual-benchmark guide saying why the hand-built lane stays for multi-turn, and the capture refusal for a second `generate()` names the ticket.

## Planned changes

- `apps/screamingface-engine/src/screamingface_engine_inspect/capture.py`: refusal text only (same error type).
- `apps/screamingface-engine/docs/adding-a-benchmark-manually.md`: one sentence in the lane-rule block.
- `apps/screamingface-engine/tests/unit/inspect/test_capture.py`: new test; one existing match string updated (approval manifest `.claude/test-change-approvals/OME-1521.json`).

## Test plan

- RED: refusal for a solver that calls generate twice contains "multi-turn solver: not supported on the import lane, see OME-1521".

## Acceptance

- Refusal text and docs sentence as above; no design or capture-mode change.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned, plus this ledger, the docs/tasks mirror and the approval manifest.
- **Commits:** see PR.
- **Gates:** see PR.
- **Deviations:** the refusal keeps its "case N:" prefix.
