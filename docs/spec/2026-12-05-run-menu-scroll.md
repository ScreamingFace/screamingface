# OME-2128 — Keep Run open through scrolling

The owner approved the local before/after demo on 5 December and authorized implementation. A small page/table scroll must keep the existing compact menu attached to its Run button. Close when the button is fully outside the viewport, covered by the fixed navigation rail, or fully clipped by a scrolling ancestor. Partly visible buttons retain the menu.

Scrolling inside the popup or preview must not dismiss it. Preserve Escape, outside click/focus, row switching, resize, rerender dismissal, copy payloads, preview state and clipboard feedback. Do not explicitly move keyboard focus when scrolling closes the popup. Cancel queued positioning when a menu closes.

Reposition at most once per animation frame and reuse existing placement/clamping. No timer, new dependency, layout change, API or model execution change.
