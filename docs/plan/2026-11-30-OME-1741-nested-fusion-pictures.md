---
ticket: OME-1741
spec: docs/spec/2026-11-30-OME-1741-nested-fusion-pictures.md
date: 2026-11-30
---

# OME-1741 — plan

## PR 1 — Engine (`apps/screamingface-engine`), branch `OME-1741-nested-fusion-engine`

1. RED, appended to a new `tests/unit/test_nested_fusion_context.py` (prior tests untouched):
   - depth 2 and 3 picture Case: the synthesizer gets the image part first, the text carries the
     placeholder at the deepest `input`, no `base64,` in text;
   - end to end through url4: a hand-built recipe in the spec's wire shape sends the picture to
     every member and every synthesizer (`a`, `b`, `s`);
   - single-level picture and text-only contexts: exact request bodies pinned;
   - today's quoted-url4 nested shape: sent as written, no error;
   - a text-only nested Case at depth 2 and 3: sent as written;
   - 8 layers read; past 8 the whole text is sent as written, byte-identical to main, on model
     and grading calls alike (owner decision, 2026-11-30);
   - malformed inner JSON / inner object `input` / inner non-Fusion JSON: sent as written;
     broken envelope at depth 2: refused by name;
   - grading: a nested picture context is refused ("judges read text only").
2. GREEN: `world/fusion_context.py` — `_fusion_layers` (unwrap with the bound), rebuild the
   layers around the shown Case. Update the module's AIDEV-NOTE.
3. Gates: `run_gates.py screamingface-engine` and `run_gates.py repo`.
4. PR "OME-1741 … (Engine)", `Refs: OME-1741`, SDK PR follows after deploy.

## PR 2 — SDK (`packages/screamingface`), after PR 1 is deployed

- `_recipe_synthesizer` / `_fusion_context`: give a Fusion-as-synthesizer its input as the JSON
  text of the outer context (spec wire shape); every nested Fusion's url4 changes.
- Compile-time refusal past 8 nested Fusions.
- End-to-end regression through the engine: the compiled nested recipe sends the picture to `s`.
