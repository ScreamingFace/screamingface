---
ticket: OME-2164   # under epic OME-2163
stack: python
status: done
started: 2026-12-14
finished: 2026-12-14
---

# openai-provider-logo — show the real OpenAI mark in the `sf.connect()` panel

## Intent

`provider_icon_html("openai")` returns `None`, so the connection panel draws a letter monogram for
OpenAI. Vendor the OpenAI mark (light + dark) from `screamingface-brand` and register it, as the
other providers are.

## Planned changes

- `packages/screamingface/src/screamingface/_ui/assets/provider_icons/openai/icon.svg`, `icon-dark.svg` (verbatim copies)
- `packages/screamingface/src/screamingface/_ui/provider_icons.py` — one `_ICON_FILES` entry
- `packages/screamingface/src/screamingface/_ui/assets/provider_icons/NOTICE.md` — one table row; the "Known gaps" text keeps `codex` on the monogram
- one test file for the icon registry

## Test plan

- `provider_icon_html("openai")` is not `None`, holds the light and the dark SVG, and uses the `sf-icon-light` / `sf-icon-dark` spans.
- The vendored files are byte-identical to the brand repo files.
- `provider_icon_html("codex")` is still `None` (no substituted mark).

## Acceptance

- `sf.connect()` shows the OpenAI row with the real mark on a light and a dark background.
- Gates for `packages/screamingface` pass.

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned, plus the spec and plan under `docs/`
- **Commits:** `fix(screamingface): show the OpenAI mark in the connection panel`
- **Gates:** `run_gates.py screamingface` — ALL GATES GREEN (ruff, format, pyright, pytest ≥95% coverage, node tests, notebooks, `uv build`, `check_distribution`); both SVGs confirmed inside the wheel
- **Deviations:** none. Visual check in JupyterLab, light and dark, against a local engine: the OpenAI row shows the real mark; codex and antigravity keep their monogram tiles
