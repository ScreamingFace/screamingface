---
id: OME-1741
linear_url: https://linear.app/openmined/issue/OME-1741/image-support-benchmark-path-send-the-picture-to-a-fusion-used-as
status: in_progress
type: feature
priority: low
labels: [client-sf, agentic, design-session]
parent: OME-1330
created: 2026-10-27
closed:
---

# IMAGE SUPPORT - BENCHMARK PATH: Send the picture to a Fusion used as another Fusion's synthesizer

In `sf.Fusion([a], synthesizer=sf.Fusion([b], synthesizer=sf.Model(s)))` the last synthesizer
`s` reads its `input` as url4 text with the Case pasted in, so the picture stays base64 there.

- PR 1 (Engine): the Fusion reader unwraps one layer at a time, at most 8, down to the Case;
  every synthesizer gets the pictures as image parts. Today's shapes are unchanged.
- PR 2 (SDK, after PR 1 is deployed): a Fusion-as-synthesizer's input is compiled as JSON text,
  for every nested Fusion (owner decision 2026-11-30); nested recipes get a new hash.

Spec: `docs/spec/2026-11-30-OME-1741-nested-fusion-pictures.md`.
Ledger: `docs/work/2026-11-30-OME-1741-nested-fusion-engine.md`.
