---
ticket: OME-2124
stack: screamingface
status: done
started: 2026-12-05
finished: 2026-12-09
---

# model-web-search-off — a model, Judge or field writer can turn web search off

## Intent

The chat guide says to turn default web search off with `web_search=false` on a model, but the
SDK refused every `web_search` value as an Engine-owned parameter. So a chat call built from
`sf.Model` could not opt out of the search that OpenRouter routes run by default, and paid for it.
The SDK now accepts exactly `web_search=False`. It only narrows retrieval, so it cannot widen
what a Benchmark allows.

## Planned changes

- `packages/screamingface/src/screamingface/_candidate_policy.py`: accept exactly
  `web_search=False`; every other value and every other search parameter stays reserved
- `packages/screamingface/tests/test_fusion_retrieval_scope.py`
- `packages/screamingface/CHANGELOG.md`
- `public-docs`: the `sf.Model` params row and the chat guide's web search note. Deferred out of
  this PR (review of 2026-12-09): the site would publish the example before a release accepts it,
  so both pages ship with the first SDK release that includes this change

## Test plan

- the opt-out reaches the compiled URL4 and survives the round trip to Python
- `True`, `"false"` and `0` are refused, and the error says only `False` is accepted

## Acceptance

- `sf.Model("provider/model", params={"web_search": False})` builds and compiles to
  `/provider/model?web_search=false`
- no other reserved parameter opens

## Outcome (fill at the end — required before COMMIT)

- **Actual files:** as planned, minus the `public-docs` pages, plus `_evaluation/model_parameters.py` and this ledger
- **Commits:** see the PR (#2274)
- **Gates:** `tests/test_fusion_retrieval_scope.py`: 25 passed; ruff and pyright clean on it
- **Deviations:** Benchmark preflight skips exactly `web_search=False`, because the Engine reads
  it as retrieval policy and never forwards it, and the Gateway publishes a `web_search` row only
  on OpenRouter routes

## Review follow-up (2026-12-09)

- **Scope stated:** the opt-out sits in the one check that `sf.Model`, `sf.Judge` and
  `FieldRule.model` share, so all three take it. Tests and the CHANGELOG now say so.
- **Benchmark runs:** owner review accepted the opt-out on Benchmark runs too. It narrows one
  model step of one Candidate; it never changes the Benchmark's own retrieval policy.
- **Test gap closed:** with the name test removed from the opt-out check, every reserved name
  was accepted with `False` and no test failed. A new test refuses 9 reserved names with `False`;
  against that change it fails 9 times.
- **Validation:** the 10 tests that pin new behaviour fail on the base source and pass here.
- **Not run:** a Gate or a Benchmark run end to end with the opt-out. That a Gate still finds
  such a member's records rests on reading the Engine code.
