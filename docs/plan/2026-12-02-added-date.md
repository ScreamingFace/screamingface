# OME-2084 — Plan

1. Record the approved hover behavior and create the work ledger.
2. Trace the formatter, both row renderers, date sorting and detail callers.
3. Add the date-only formatting option, apply it to Added cells, prevent wrapping and preserve full hover timestamps.
4. Run existing gates and CodeGraph review. Inspect desktop/mobile in both themes with mixed local fixture data; verify sorting and detail timestamps.
5. Commit and open a draft PR linked to OME-2084.

6. Review follow-up: replace native titles with a shared date tooltip, then repeat browser interaction checks and gates before updating the draft PR.

7. Use one timestamp-with-offset formatter for both tooltip types and verify timezone/date boundaries before updating the draft.

8. Fix focus-triggered scroll dismissal by sharing positioning logic, verify the reproduced keyboard flow and dismissal behavior, then run gates and update the draft PR.
