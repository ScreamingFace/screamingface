# OME-2122 — Preserve legend hover

A reader hovering Fusion must retain that preview when the chart redraws without moving the mouse. On pointer leave, restore Single model if pinned, otherwise clear highlighting. The issue's acceptance criteria and the user's request authorize this bounded bug fix.

Store the transient preview on the existing persistent chart container, alongside its pinned selection. Existing listeners and redraw synchronization then read the same state. Keep SVG replacement, tooltip behavior, mouse-only preview, and click-to-pin behavior unchanged. No layout or API changes.
