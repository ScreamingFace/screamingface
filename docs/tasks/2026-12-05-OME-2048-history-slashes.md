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

Owner-requested scrolling continuation: PR #2279 landed on main as
`5a8e40eea0dc869d4a95efeba016ce9a102e4c6e`. PR #2280 integrates that commit
and reuses its shared visible-trigger scrolling behavior on history.
Validation and integration details remain in the existing ledger.
Local integration validation passed: full scoreboard gates, 36 shared-menu tests and
the 16-case history/ranked browser matrix. The combined review of
`39d2aa054f4fbe76f3d012bde065f64591633f84` was clean. Fresh reviews against
the landed dependency are being prepared; application code and tests are unchanged.
