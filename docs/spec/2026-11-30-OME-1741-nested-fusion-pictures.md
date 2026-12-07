---
ticket: OME-1741
status: approved-scope
date: 2026-11-30
extends: OME-1679 (docs/work/2026-10-23-fusion-synthesizer-pictures.md)
---

# OME-1741 — the picture reaches a Fusion used as another Fusion's synthesizer

## Problem

`sf.Fusion([a], synthesizer=sf.Fusion([b], synthesizer=sf.Model(s)))` is a supported recipe.
Since OME-1679 the engine reads a synthesizer's `{"input": <Case>, "outputs": …}` text and sends
the Case's pictures as image parts. In the nested recipe the last synthesizer `s` does not get
them: the SDK hands Fusion B's synthesizer Fusion A's context as quoted **url4** text, so its
`input` is not JSON and the picture stays base64 in `s`'s text.

Evidence (2026-11-30, `origin/main` 7cf0c3cc5). The SDK compiles the recipe to:

```
synthesis_2:0.0:/openai/s({input: '{input: \'$input\', outputs: {member_1: \'$model_1\'}}', outputs: {member_1: '$model_2'}})
```

Run through the engine with a one-PNG Case, the three gateway calls were:

```
a: parts=[text, image_url]   base64 in text: no
b: parts=[image_url, text]   base64 in text: no
s: one string                base64 in text: YES
   {"input": "{input: '{\"schema\":\"screamingface.candidate-input.v2\",…\"url\":\"data:image/png;base64,iVBORw0K…
```

## Owner decision (2026-11-30)

"May those bytes change?" — **Yes, all nested Fusions.** The SDK compiles a Fusion-as-synthesizer's
input as JSON text for every nested Fusion, text-only ones included; existing nested recipes get
a new expression hash. Single-level Fusions and every non-nested recipe keep their bytes.

"What should happen past the bound?" — **Send text as written.** Past 8 layers the Engine stops
unwrapping and sends the text unchanged, as before this change. No Case is refused by it; the
SDK still refuses to compile recipes nested deeper than 8.

## The wire shape (what the SDK must emit, PR 2)

Each nested layer's `input` is the layer below rendered as **JSON text in a JSON string**, never
url4 text and never a nested object. For the recipe above, `s` receives at run time:

```json
{"input": "{\"input\": \"What is 6 times 7?\", \"outputs\": {\"member_1\": \"42\"}}", "outputs": {"member_1": "42"}}
```

Unpacked, layer by layer:

```
layer 1 (s's context):  {"input": <layer 2 as a string>, "outputs": {"member_1": <b's answer>}}
layer 2 (A's context):  {"input": <the Case input as written>, "outputs": {"member_1": <a's answer>}}
```

Each layer is the text url4 renders for a struct (`StructNode.resolve` = `json.dumps` with its
defaults). One url4 form that produces it, checked through the engine: bind A's context as its
own struct source and reference it as a quoted string,
`context_1:0.0:{input: '$input', outputs: {member_1: '$model_1'}}` then
`/s({input: '$context_1', outputs: {member_1: '$model_2'}})`. The SDK PR owns the exact form;
only the run-time text above is the contract.

Today, for the same text-only Case, `s` receives
`{"input": "{input: 'What is 6 times 7?', outputs: {member_1: '42'}}", "outputs": {"member_1": "42"}}`.

## The combine parser's "input is text" rule

`parse_context` (`combine/spec.py`) requires `input` to be a string. The new shape keeps that:
every layer's `input` is a string, so the rule is unchanged and a reducer used inside a nested
Fusion reads the layer below as its opaque question text, as it reads url4 text today. A nested
**object** under `input` would break that rule and is not the shape; the engine reader treats it
as "not a Fusion layer" (today's behaviour, pinned by `input an object`).

## The engine reader (PR 1)

Extends OME-1679's `world/fusion_context.py`; no second mechanism.

1. **Layer test.** A text is a Fusion layer when `_fusion_object` accepts it: the combine
   parser's shape (`input` text, exactly one of `outputs`/`panel`, only known keys, no repeated
   key). Unchanged.
2. **Unwrap.** Starting at the context, while the current layer's `input` is itself a Fusion
   layer, step into it. The last layer's `input` is the Case, read by the members' rules
   (`parse_candidate_input`) exactly as today.
3. **Depth bound.** At most `MAX_FUSION_LAYERS = 8` layers are read. If layer 8's `input` is
   still a Fusion layer, nothing is unwrapped at any layer: the whole text is **sent as
   written**, byte for byte as before this change, on a model call and a grading call alike. A
   picture down there stays base64 in the text; that is accepted, since only a recipe the SDK
   refuses to compile builds such a context.
4. **Picture Case.** The Case's picture/file parts go first (Case order, numbered from 1, as
   OME-1679), then one text part: every layer rebuilt with `json.dumps` defaults, the deepest
   `input` replaced by the shown Case (placeholders, no digest). Member outputs are untouched.
5. **Anything else is today's path** (`None` → text sent as written):
   - a Case with no pictures at any depth (text-only nested Fusions keep their bytes);
   - an inner `input` that is not JSON, not a Fusion layer, or not an envelope — including
     today's quoted-url4 nested text and malformed inner JSON;
   - a broken envelope at the bottom is refused by name, as at depth 1.
6. **Grading.** A nested context holding a picture Case reaches the existing D6 refusal
   ("judges read text only"), as a single-level one does. Past the bound it is sent as written
   (step 3).

## What stays byte-identical

- Every single-level Fusion and reducer context, picture or not (same code path, same text).
- Every non-Fusion text, and every nested context whose Case has no pictures.
- Today's quoted-url4 nested shape: still sent as written (no crash), so an engine with PR 1
  serves an SDK without PR 2 exactly as today.
- Every context nesting more than 8 Fusion layers, picture or not, model or grading call.

## Delivery order

1. **PR 1 — Engine only.** Accepts today's shapes unchanged and the new nested JSON shape. Safe
   to deploy first.
2. **PR 2 — SDK only.** Emits the shape above for every nested Fusion. Merged only after PR 1 is
   deployed; otherwise a deployed engine would send the new nested text as written (base64 in
   `s`'s text, as today — no crash, no regression). PR 2 should also refuse at compile time a
   recipe nesting more than 8 Fusions, so a context past the engine's bound is never built.

## Limitations

- A Case or stage text that is itself Fusion-shaped JSON, within the bound, is read as Fusion
  layers: its pictures are lifted out and its deepest `input` shown with placeholders.
