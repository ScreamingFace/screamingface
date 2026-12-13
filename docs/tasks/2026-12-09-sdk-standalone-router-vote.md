---
id: OME-2162
linear_url: https://linear.app/openmined/issue/OME-2162/support-numeric-quorum-vote-for-standalone-routers-in-the-sdk
status: in_review
type: feature
priority: high
labels: [client-sf, agentic, autonomous]
parent: OME-1306
created: 2026-12-09
closed:
---

# Support numeric-quorum Vote for standalone Routers in the SDK

A standalone Router with `select="all"` and an integer quorum can use `sf.Vote()` as its synthesizer. This supports the `last_line` extractor and `text` normalizer without arguments. Inline Vote and Vote with a default are outside this scope.

Stored Candidates replay with the same pinned operator versions. Vote synthesis is attributed as a combine operation.
