---
id: OME-2078
linear_url: https://linear.app/openmined/issue/OME-2078/add-a-copy-prompt-for-claude-code-codex-button-to-leaderboard-rows
status: Backlog
type: task
priority: medium
labels: [scoreboard, agentic, autonomous]
parent: OME-1915
created: 2026-11-30
closed:
---

# Add a "Copy prompt for Claude Code / Codex" button to leaderboard rows

Second button trask proposed in #scream-dev, alongside Open in Colab (OME-2075/2076/2077) —
a different destination, not a replacement. His point: Colab is a zero-friction gateway but a
mediocre destination; many visitors' real destination is an agentic coding tool they already
have open.

Reference for the UI shape: `contexturl.ai` (Copy + a row of per-destination variants).

Add a control next to Copy that copies one pasteable block: an install step
(`pip install screamingface` + connect/auth note), the row's url4 recipe (the same expression
`Copy` uses), and a short instruction for the agent to install, run, and show the result. No
Gist, no GitHub account, no Colab API — reuses `createCopyButton` and the same escaping
discipline as `reproduceSnippet()` (`apps/scoreboard/portal/leaderboard-logic.js:362`).

Independent of OME-2075/2076/2077 — no shared infra, no blocking relation.
