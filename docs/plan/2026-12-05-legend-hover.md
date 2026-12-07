# OME-2122 — Legend hover implementation

1. Append integration-style tests through the real chart renderer for unpinned and pinned hover across repeated redraws. Confirm both fail before changing production code.
2. Replace closure-local preview state with a container attribute; pointer entry writes it, pointer leave removes it, and every synchronization reads it.
3. Run focused tests and scoreboard gates. Trace affected callers with CodeGraph and inspect the actual diff.
4. Verify real mouse hover/redraw/leave in desktop and mobile layouts, light and dark themes. Keep evidence local and prepare a draft PR.
