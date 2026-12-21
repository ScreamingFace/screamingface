---
id: OME-2183
linear_url: https://linear.app/openmined/issue/OME-2183/add-embedding-based-voting-for-model-response-agreement
status: In Review   # the state that the PR-open automation sets; not read back from Linear
type: feature
priority: medium
labels: []
parent: OME-1290
created: 2026-12-10
closed:
---

# Add embedding-based voting for model response agreement

`sf.Vote` counts only answers that are the same text, so a cascade of three models cannot see that the models
agree when they give the same answer in different words. The ticket asks for a vote that measures agreement
by embedding similarity (`sf.SimilarityVote`), for Steven Kolawole's experiments.

Unit 1 (this mirror's first unit) is the spec: a new SDK step, and a new Engine route and pure operator. The
Engine calls an OpenAI-compatible embedding server directly; there is no new component (owner decision of
2026-12-15). The build followed: the Engine part (units 1 to 4) and the Client SDK part (units 5 to 8). Since
2026-12-21 the whole feature is in one pull request, #2389 (owner decision Q31). Sub-issues for the Engine
and the Client SDK are not filed; that is an open point for the owner.

Spec: docs/spec/2026-12-14-similarity-vote/00-overview.md

Ledger: docs/work/2026-12-14-similarity-vote.md

Branch: `OME-2183-similarity-vote-spec`
