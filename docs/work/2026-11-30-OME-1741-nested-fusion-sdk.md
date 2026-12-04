---
ticket: OME-1741
stack: screamingface
status: done
started: 2026-11-30
finished: 2026-12-03
---

# OME-1741-nested-fusion-sdk — the SDK compiles a nested Fusion's input as JSON text

## Intent

PR 2 of OME-1741 (PR 1, the engine reader, is #2139). A Fusion used as another Fusion's
synthesizer today receives the outer Fusion's context as quoted url4 text, so its synthesizer's
`input` is not JSON and the Case's pictures stay base64 in its text. Owner decision
(2026-11-30, "Yes, all nested Fusions"): the SDK binds the outer context as its own struct
source and the nested Fusion reads it by reference, so each layer's `input` is JSON text in a
JSON string. Single-level Fusions and every other recipe keep their bytes. Spec:
`docs/spec/2026-11-30-OME-1741-nested-fusion-pictures.md` (on the engine branch).

## Planned changes

- `packages/screamingface/src/screamingface/_evaluation/candidate.py` — bind a Fusion context
  that reaches another Fusion as `context_N`, track layer depth, refuse more than 8 layers.
- `packages/screamingface/src/screamingface/_evaluation/fusion_layers.py` (new).
- `packages/screamingface/tests/test_nested_fusion_context.py` (new).
- `packages/screamingface/CHANGELOG.md`.

## Test plan

- Depth 2 and 3: compiled url4 pinned; the run-time text (url4 resolver) equals the spec's shape.
- Solo, Fusion, Vote, Median, Rank-then-writer, chains: compiled url4 byte-identical to
  `origin/main` (pinned strings).
- Expression hash changes only for nested Fusions.
- A recipe nesting 9 Fusions is refused at compile time; 8 compiles.

## Acceptance

- Gates green: `uv run .claude/scripts/run_gates.py screamingface`.
- PR opened, "Merge only after #2139 is deployed."

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** `_evaluation/fusion_layers.py` (new: `FusionLayers`, `MAX_FUSION_LAYERS`,
  `context_references`), `_evaluation/candidate.py` (bind in `_compile_fusion`, record in
  `_fusion`), `url4.py` (decoder: `context_N` is a reference expanded to what it reads, so
  `to_python` still round-trips), `CHANGELOG.md`; tests `test_nested_fusion_context.py`,
  `_ome1741_shapes.py`, `data/ome1741_compiled_before.json` (pinned from `origin/main` 7cf0c3cc5
  before any change).
- **Commits:** [PR #2140](https://github.com/ScreamingFace/screamingface/pull/2140), squash-merged on 2026-12-03 as `caeb0e84f`; every CI check on head `508db14db` passed or was skipped.
- **Gates:** `run_gates.py screamingface` ALL GREEN; `run_gates.py repo` ALL GREEN. Notebooks
  unchanged.
- **Deviations:** the decoder (`url4.py`) needed the change too, or `Url4.to_python` refused a
  nested recipe. A Fusion opening a Pipeline synthesizer is nested as well (it reads the same
  context), so it gets the new shape too. The compile-time refusal past 8 layers comes from the
  spec (PR 2 "should"). End-to-end through the engine reader was checked in a scratch
  checkout of #2139 (depth 1-3: every call got the image part, no base64), not committed: the
  SDK's venv cannot import the engine. No `docs/tasks` mirror here: #2139 adds it.
