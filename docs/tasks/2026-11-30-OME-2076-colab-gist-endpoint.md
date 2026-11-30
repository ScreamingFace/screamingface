---
id: OME-2076
linear_url: https://linear.app/openmined/issue/OME-2076/build-the-colab-gist-notebook-endpoint-store-the-bot-token-and
status: Backlog
type: task
priority: medium
labels: [scoreboard, agentic, autonomous, blocked]
parent: OME-1915
created: 2026-11-30
closed:
---

# Build the Colab-gist notebook endpoint: store the bot token and generate a cached per-submission Gist link

Backend half of the "Open in Colab" leaderboard button (OME-1915, raised by trask in
#scream-dev 2026-11-27). Blocked by OME-2075 (bot account + PAT).

Store the Colab-bot fine-grained PAT in the scoreboard's secret store, same pattern as
AIGateway's `credential_blobs`/`SecretStoreMixin`. Build a minimal `.ipynb` JSON (kernelspec +
1-2 cells: `pip install screamingface`, then `sf.evaluate(pinned_cache=...)` or
`sf.evaluate(url4=...)`), reusing the JSON-escaping `reproduceSnippet()` already does in
`apps/scoreboard/portal/leaderboard-logic.js:362`. Add a route that creates the Gist via
`POST api.github.com/gists` (`public: false`) for a given score/submission id and caches the
returned gist id against that row so repeat requests reuse it. Decide eager vs lazy
generation. Blocks OME-2077.
