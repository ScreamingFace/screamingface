---
id: OME-2151
linear_url: https://linear.app/openmined/issue/OME-2151/support-authored-defaults-for-standalone-router-model-subsets
status: in_review
type: feature
priority: high
labels: [screamingface-engine]
parent: OME-1306
created: 2026-12-08
closed:
---

# Support authored defaults for standalone Router Model subsets

Allow a standalone Router with Model synthesis and `quorum="all"` to carry an authored default. On a selected panel, the default stays closed even if a member fails. JOIN rejects a missing or populated default slot before publishing the Router record.

The Engine preserves the ordinary default and no-selection paths. Selected subsets with numeric quorum still refuse an authored default.
