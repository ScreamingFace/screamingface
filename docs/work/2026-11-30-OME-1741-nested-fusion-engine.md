---
ticket: OME-1741
stack: screamingface-engine
status: done
started: 2026-11-30
finished: 2026-12-03
---

# OME-1741-nested-fusion-engine — the engine reads nested Fusion contexts down to the Case

## Intent

A Fusion used as another Fusion's synthesizer gives its last synthesizer the picture as base64
text (OME-1741, found on #1552). The SDK will compile that input as JSON text (PR 2, owner
decision "Yes, all nested Fusions"); this unit is PR 1: the engine's Fusion reader
(OME-1679) unwraps one Fusion layer at a time, at most 8, down to the Case, so every synthesizer
gets the pictures as image parts. Today's shapes keep today's behaviour, so it deploys first.
Spec: `docs/spec/2026-11-30-OME-1741-nested-fusion-pictures.md`.

## Planned changes

- `apps/screamingface-engine/src/screamingface_engine/world/fusion_context.py`
- `apps/screamingface-engine/tests/unit/test_nested_fusion_context.py` (new)
- `docs/spec/…`, `docs/plan/…`, `docs/tasks/2026-11-30-OME-1741-nested-fusion-pictures.md`

## Test plan

- Depth 2 and 3 picture Case → image part first, placeholder in the deepest `input`, no base64.
- End to end through url4 in the new wire shape → `a`, `b`, `s` all get the picture.
- Single-level picture + text-only → exact bodies pinned.
- Today's quoted-url4 nested shape → sent as written.
- Text-only nested at depth 2/3 → sent as written.
- 8 layers read; past 8, the whole text sent as written, byte-identical to main (owner
  decision 2026-11-30), on a model, Fusion and grading call; a picture there stays text.
- Malformed inner JSON / object `input` / non-Fusion inner JSON → sent as written; broken inner
  envelope → refused by name.
- Grading call with a nested picture context → refused (within the bound).

## Acceptance

- Every synthesizer in a nested Fusion (new shape) gets the Case's pictures as image parts.
- No byte change for any single-level or text-only context, nor for today's nested shape.
- Engine + repo gates green.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned — `world/fusion_context.py` (`_fusion_layers`, `_rebuilt`,
  `MAX_FUSION_LAYERS = 8`), `tests/unit/test_nested_fusion_context.py` (20 cases), spec, plan,
  mirror. No prior test edited.
- **Commits:** [PR #2139](https://github.com/ScreamingFace/screamingface/pull/2139), squash-merged on 2026-12-03 as `f05b5d14e`; every CI check on head `95a2b5623` passed or was skipped.
- **Gates:** `run_gates.py screamingface-engine` ALL GATES GREEN (13733 passed, 577 skipped);
  `run_gates.py repo` ALL GATES GREEN.
- **Follow-up (owner decision 2026-11-30, "Send text as written"):** past the bound the
  reader no longer refuses; it returns `None`, so the text goes out as on main. The refusal
  test (added by this PR) is replaced by fall-through tests: 9 deep as a context, as a plain
  Case, inside a single-level Fusion, on a grading call, and a picture kept as text; depth 8
  now pins the exact rebuilt text. Request bodies checked byte-identical against origin/main
  code for 12 past-bound scenarios. Commit:
  `fix(engine): OME-1741 send a Fusion context nested past the bound as written`.
  Gates: `run_gates.py screamingface-engine --base origin/main` and `run_gates.py repo
  --base origin/main` ALL GATES GREEN (append-only vs `HEAD` flags only the replaced refusal
  test, which this PR added; vs `origin/main` it is green).
- **Deviations:** none. Noted cost: a single-level picture Fusion now parses the Case envelope
  once more (the layer test on the deepest `input`), a few ms on a multi-MB Case.
