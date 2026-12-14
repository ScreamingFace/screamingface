---
status: approved
ticket: OME-2164
parent: OME-2163
---

# Spec: the OpenAI provider mark in the connection panel (OME-2164)

## Problem

`_ICON_FILES` in `_ui/provider_icons.py` has no `openai` entry. `provider_icon_html("openai")`
returns `None` and `sf.connect()` shows a letter monogram for OpenAI.

## Behaviour

1. `provider_icon_html("openai")` returns the `sf-tile-icon--logo` span with a light and a dark SVG, like `anthropic`.
2. The two SVGs are copied unmodified from `screamingface-brand/assets/model-logos/openai/` (`icon.svg`, `icon-dark.svg`), the source of the other marks. SFDS forbids redrawing or recolouring.
3. `NOTICE.md` records the source folder and files in the existing table.
4. `codex` and `antigravity` stay on the monogram. The OpenAI mark is not used for `codex`.

## Out of scope

The hosted-engine mark (OME-2165); `codex` and `antigravity` marks.
