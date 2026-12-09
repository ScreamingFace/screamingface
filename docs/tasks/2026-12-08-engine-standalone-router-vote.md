---
id: OME-2158
linear_url: https://linear.app/openmined/issue/OME-2158/support-numeric-quorum-vote-for-standalone-routers-in-the-engine
status: in_review
type: feature
priority: high
labels: [screamingface-engine]
parent: OME-1306
created: 2026-12-08
closed:
---

# Support numeric-quorum Vote for standalone Routers in the Engine

Allow a standalone Router with `select="all"`, a numeric quorum, and no default to use the Engine-local Vote synthesizer. Only selected candidates with usable answers enter the Vote panel. The Engine checks that the reducer matches the admitted Vote before dispatch and that the recorded evidence is from Vote before publishing a decision.

The seven existing numeric-quorum GB scenarios define the behavior. Vote with an authored default or `quorum="all"`, SDK recipe generation and replay changes, and Router placement remain outside this issue.
