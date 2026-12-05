---
id: OME-2048
linear_url: https://linear.app/openmined/issue/OME-2048
status: In Progress
type: bug
priority: 0
labels: [bug, scoreboard, agentic, autonomous]
created: 2026-11-26
closed:
---

# Fix run-history links for recipe names containing slashes

Existing encoded run-history links must resolve the exact recipe name, including slashes,
spaces and parentheses. Preserve existing links and private-board access rules.

Ledger: docs/work/2026-12-05-OME-2048-history-slashes.md

Owner-requested continuation: replace the history page's old Copy button with the shared
ranked-list Run menu, including previews/copy feedback, using the newest run and offering
replay only when fully captured.

Owner-requested scrolling continuation: stack PR #2280 on PR #2279
(`OME-2128-run-menu-scroll`, frozen at `4d182d3709dee32d21916f5fa4a4df62252a1674`).
Merge #2279 first; reuse its shared visible-trigger scrolling behavior on history.
Validation and integration details remain in the existing ledger.
Local integration validation passed: full scoreboard gates, 36 shared-menu tests and
the 16-case history/ranked browser matrix. Independent combined review is pending.
