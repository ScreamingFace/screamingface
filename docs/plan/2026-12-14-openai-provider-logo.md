---
status: approved
ticket: OME-2164
spec: docs/spec/2026-12-14-openai-provider-logo.md
---

# Plan: vendor the OpenAI mark (OME-2164)

One PR, one stack (`packages/screamingface`), branch `callis/ome-2164-add-the-openai-provider-logo-to-the` (the Linear branch name). Paths are relative to `packages/screamingface/`.

1. RED: add `tests/test_provider_icons.py` with the three tests of the ledger. The OpenAI test fails (`None`).
2. GREEN: copy the two SVGs to `src/screamingface/_ui/assets/provider_icons/openai/`; add `"openai": ("icon.svg", "icon-dark.svg")` to `_ICON_FILES`; add the `NOTICE.md` row.
3. Confirm the SVGs ship in the wheel (`uv build`, list the archive).
4. Gates: `uv run pytest`, `ruff check`, `pyright`, the card's `run_gates.py`.
5. Visual check: render `sf.connect()` on light and dark and look at the OpenAI row.
