---
id: OME-2157
linear_url: https://linear.app/openmined/issue/OME-2157/support-authored-defaults-for-standalone-router-model-subsets-in-the
status: in_review
type: feature
priority: high
labels: [client-sf, agentic, autonomous]
parent: OME-1306
created: 2026-12-08
closed:
---

# Support authored defaults for standalone Router Model subsets in the SDK

A standalone Router with `select="all"`, Model synthesis without parameters, and `quorum="all"` can declare a default Model. A selected panel can finish without invoking the default.

On replay, the declared model list matches the compiler: candidates in author order, then the default and synthesizer, with stable deduplication. Numeric quorum without a default is unchanged. Numeric quorum with an authored default and Vote synthesis remain unsupported in this slice.
