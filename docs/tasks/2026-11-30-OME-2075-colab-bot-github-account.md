---
id: OME-2075
linear_url: https://linear.app/openmined/issue/OME-2075/create-a-dedicated-github-bot-account-and-fine-grained-pat-for-colab
status: Backlog
type: task
priority: medium
labels: [repo-dev-processes, human]
parent: OME-1915
created: 2026-11-30
closed:
---

# Create a dedicated GitHub bot account and fine-grained PAT for Colab-notebook generation

Prerequisite for the "Open in Colab" leaderboard button raised by trask in #scream-dev
2026-11-27 ("Getting like 15 clicks down to 1?"). A per-row Colab button needs a
per-submission notebook, generated as a GitHub Gist so `colab.research.google.com/gist/<id>`
opens it pre-filled. Gist creation is user-scoped, not available to a GitHub App, so this
needs a real account: a new dedicated bot account (not `FilipBolt`, not the Martian account),
recovery email a shared alias, no org membership needed, and a fine-grained PAT scoped to
`Gists: write`. Manual step, not agent-executable. Blocks OME-2076.
