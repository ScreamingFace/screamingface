---
id: OME-2164
linear_url: https://linear.app/openmined/issue/OME-2164/add-the-openai-provider-logo-to-the-connection-panel
status: Done
type: task
priority: high
labels: [client-sf, agentic, autonomous]
parent: OME-2163
created: 2026-12-09
closed: 2026-12-14
---

# Add the OpenAI provider logo to the connection panel

`provider_icon_html("openai")` returned `None`, so `sf.connect()` drew a letter tile for OpenAI
while every other supported provider with a mark in `screamingface-brand` had its real logo.

The change vendors the OpenAI mark (`icon.svg` for light, `icon-dark.svg` for dark) verbatim from
`screamingface-brand/assets/model-logos/openai/`, registers it in `_ICON_FILES`, and records it in
`assets/provider_icons/NOTICE.md`. `codex` and `antigravity` stay on the letter tile: the brand
repo has no mark for them, and `NOTICE.md` forbids substituting another provider's mark.

Checked in JupyterLab, light and dark, against a local engine. `run_gates.py screamingface` is
green and both SVGs are inside the built wheel.

Ledger: `docs/work/2026-12-14-openai-provider-logo.md`.
Spec: `docs/spec/2026-12-14-openai-provider-logo.md`. Plan: `docs/plan/2026-12-14-openai-provider-logo.md`.
Branch: `callis/ome-2164-add-the-openai-provider-logo-to-the`.
