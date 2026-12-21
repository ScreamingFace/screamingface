---
ticket: OME-2183   # the feature ticket; the build is in pull request #2389 (owner decision Q31, 2026-12-21)
stack: screamingface
status: in_review   # planned | in_progress | in_review | done | blocked
started: 2026-12-17
finished:
---

# similarity-vote-sdk — the SDK part of the similarity vote (first plan: PR B; now a part of PR #2389)

## Intent

The Engine part of the similarity vote (OME-2183) is built (`docs/work/2026-12-17-similarity-vote-engine.md`,
units 1 to 4). This unit builds the SDK part: the step `sf.SimilarityVote`, its compile to url4 (the
similarity source before the combine source), the rebuild from url4, the evidence record and the Case view,
and the documentation. The spec is `docs/spec/2026-12-14-similarity-vote/` and the plan is
`docs/plan/2026-12-15-similarity-vote.md` (units 5 to 8). The two documents are on pull request #2389 and are
not on `main` yet. The owner approved the plan on 2026-12-17 ("yeah, let`s do it").

Owner decision Q30 (2026-12-17): "ok, let`s go with B now and the Router PR after". Version 1 refuses the step
as the synthesizer of a Router (ST-S18, ST-21). The Router support is follow-up F6, a separate pull request.

## Planned changes

The plan §4 has the full list of files for each unit. In short:

- Unit 5, similarity-step: `_surface/steps.py` (`SimilarityVote`), `reducer.py` (`SimilarityVoteNode`),
  `_surface/lowering.py`, `_surface/gate.py` (one definition of the vote steps), `_surface/router.py` (the
  refusal of Q30), `__init__.py`, the public surface snapshot.
- Unit 6, similarity-compile: `_evaluation/candidate.py`, `_evaluation/combine_spec.py`,
  `_evaluation/topology.py`, `_evaluation/url4.py`, `_surface/rebuild.py`,
  `_evaluation/capability_requirements.py`, `_evaluation/model.py`, `_results/codec.py`, `accounting.py`.
- Unit 7, similarity-display: `combine_evidence.py`, `_evaluation/combine_evidence.py`,
  `_ui/combine_view.py`, `_case_views.py`.
- Unit 8, documentation: the SDK README section and its test, the Engine README (the three environment
  names), the CHANGELOG line. The stub embedding server for the kind cluster and the two walkthroughs
  (ST-19, SC-25) come after the build.

This work is in the worktree of the Engine part, on top of units 1 to 4, because PR B builds on PR A. The two
parts get separate commits and separate branches.

## Test plan

- The TDD rows of the spec, in the order of each PRD §7 table: ST-1 to ST-21 (`prd/similarity-vote-step.md`)
  and RD-1 to RD-11 (`prd/report-display.md`). ST-19 and SC-25 are walkthroughs on the kind cluster.
- RED first for each row. A test uses no network and no paid call.
- Existing tests are append-only. The pinned files of the plan §7 (the public surface snapshot) need the
  owner's approval before a push.

## Acceptance

- The exit criteria of the plan §8 for units 5 to 8.
- `uv run .claude/scripts/run_gates.py screamingface`, `screamingface-engine` and `repo` are green.

## Outcome (fill at the end — required before COMMIT)

State on 2026-12-18: units 5, 6 and 7 and the documentation part of unit 8 are BUILT, reviewed and committed on
the branch `similarity-vote-sdk`, which is on top of the Engine branch `similarity-vote-engine`. The kind cluster items of unit 8 (the stub embedding server, the walkthroughs ST-19 and SC-25) are
not done.

### Files (diff base: the working tree after unit 4)

- Changed source (27 files under `packages/screamingface/src/screamingface/`): `__init__.py`, `_case_views.py`,
  `accounting.py`, `combine_evidence.py`, `fusion.py`, `reducer.py`, `report.py`, `url4.py`,
  `_evaluation/` (`branch.py`, `candidate.py`, `capability_requirements.py`, `combine_evidence.py`,
  `combine_spec.py`, `compilation.py`, `model.py`, `runner.py`, `topology.py`, `url4.py`),
  `_inference/calls.py` (a docstring only), `_results/codec.py`, `_surface/` (`gate.py`, `lowering.py`,
  `rebuild.py`, `render.py`, `router.py`, `steps.py`), `_ui/combine_view.py`.
- Documentation: `packages/screamingface/README.md` (section "Similarity vote"),
  `packages/screamingface/CHANGELOG.md` (one line), `apps/screamingface-engine/README.md` (section
  "Similarity vote — /ensemble/similarity/v1").
- New tests (14 files under `packages/screamingface/tests/`): `_similarity_fixtures.py` (support),
  `test_similarity_case_pane.py`, `test_similarity_case_trace.py`, `test_similarity_evidence.py`,
  `test_similarity_evidence_contract.py`, `test_similarity_vote_chat_capability.py`,
  `test_similarity_vote_compile.py`, `test_similarity_vote_gate.py`, `test_similarity_vote_readme.py`,
  `test_similarity_vote_rebuild.py`, `test_similarity_vote_round_trip.py`,
  `test_similarity_vote_run_plan.py`, `test_similarity_vote_step.py`,
  `unit/test_similarity_wire_conformance.py`. 192 tests, all pass.
- No Router file changed other than `_surface/router.py` (the refusal of Q30). No Engine source file changed.

### Edits of existing pinned test files (the owner approved them on 2026-12-18: "approved, commit and push it")

1. `packages/screamingface/tests/public_surface_snapshot.json`: generated again. The diff adds only
   `SimilarityVote`, `CombineSimilarity` and the `similarity` field and parameter of `CombineEvidence`.
2. `packages/screamingface/tests/test_e4c_gate_public.py`, `test_agreement_gate_needs_a_vote`: the expected
   message now names both vote steps (plan P11), with one comment line.

### Gates (my own runs, 2026-12-17, after the last file change)

- `run_gates.py screamingface --skip-append-only`: ALL GATES GREEN.
- `run_gates.py screamingface` (no skip): only the append-only check is red, and it lists the two files above.
- `uv sync --dev --locked` in the Engine, then `run_gates.py screamingface-engine --skip-append-only`: ALL
  GATES GREEN. Without the skip, the check lists the three pinned files of units 3 and 4.
- `run_gates.py repo`: ALL GATES GREEN.

### Review

Design review (spec as rubric): ACCEPT-WITH-FIXES, 15 findings, none structural. Fixed: F1 (a chat call now
asks for `similarity-vote-v1`; before the fix it failed late on an Engine without the capability), F2 (one
test feeds the compiled spec texts and contexts to the Engine parsers), F3 to F6, F8, F10 to F12, F15. Not
changed, with the reason: F7 (the `**unsupported` keyword trap in the signature of the step: the spec says the
step has no `weights=` and no `verify=` parameter, and a test pins the message), F9 (the trace test must use
the model of the Engine fixture), F13 and F14 (see Deviations).

### Deviations from the plan

- `sf.SimilarityVote` is not in `_CHOOSING_STEPS`. The Engine refuses a `chosen` gate on this reducer
  (plan C4). The plan text of unit 5 is corrected.
- The context of the similarity source has only the input, the outputs or the panel, the selection and the
  floor (contracts C1). The plan text of unit 6 ("the same context") is corrected.
- The rebuilt step has the operator pins (`over='whole@1'`, `normalize='text@1'`), as a rebuilt `sf.Vote`.
  The url4 bytes are the same. Spec ST-S11 now says this.
- The chat path asks for the capability (review F1). The spec (ST-1, the chat bullet) now says this.
- Size: all new files have 450 lines or fewer. Four existing source files went past 450 lines:
  `_surface/steps.py` (410 to 483), `_evaluation/combine_evidence.py` (415 to 465), `_evaluation/model.py`
  (444 to 453), `fusion.py` (450 to 451). I did not split them: no gate checks this, 44 SDK source files are
  larger on `main`, and a split would move reviewed code. This is an open point for the owner.
- One open low point of a fix task: `_similarity_call` matches a URL that starts with the route text, as the
  Router check does. A route named `/ensemble/similarity/v10` would also match; no such route exists.

### Kind walkthroughs (2026-12-21, on the owner's word: "yeah, do the kind walkthroughs")

**Setup.** Cluster `sf-prod` (kind, `~/sf-kind`). The Engine images are a thin overlay: the Engine source and
the url4 package of commit `41bc87ee2` on top of the images `local-f786e0997e01` that were on the cluster (tag
`local-41bc87ee289f-ovl`). aigateway, its console and the databases did not change. The chart is the chart of
this branch, with `config.embeddingsBaseUrl: http://embeddings-stub:8080`, no key and no price. The App
advertises `similarity-vote-v1`. The embedding server is the new stub
`apps/screamingface-engine/deploy/kind/embeddings-stub` (not committed): the model name selects how a text
becomes a vector. The scripts and the report dumps are in `~/sf-kind/ome-2183/` (outside the repository).

**Recipe.** The cascade of the step PRD §1: three small models (`gpt-4o-mini`, `gpt-4.1-nano`,
`mistral-small-3.2-24b-instruct`, web search off) into `sf.SimilarityVote(threshold=0.85)`, then
`sf.escalate_if(sf.agreement() < 1.0)`, then `gpt-4.1-mini`. Benchmark `inspect-gsm8k`, the first 3 Cases.
The owner approved real chat calls of less than $0.02; the runs cost about $0.0034.

| Check | Run | Result |
|---|---|---|
| ST-19, keep | model `stub-last-number` (equal last numbers give equal vectors) | 3 of 3 Cases: each pair 1.0, one group, agreement 1.0, the Gate took `then`, the large model did not run. 3 embedding requests. |
| ST-19, escalate | model `stub-text-hash` (each different text gets a different vector) | 3 of 3 Cases: pairs from -0.20 to 0.18, three groups of one, agreement 0.333, the Gate took `otherwise`, `model_4` ran. |
| SC-25, capture | the keep recipe with `capture=True` | `capture_status: complete`; the aigateway stored 3 tool results. |
| SC-25, replay | `sf.evaluate(pinned_cache=..., url4=...)` | For each of the 3 Cases the output, the grade, the three model outputs, the similarity result and the combine evidence are equal to the capture. The stub request count stayed at 10. The aigateway log shows 9 replayed chat calls and 3 tool-result lookups. Cost 0. The similarity operation shows a cache hit and 0 provider attempts. |
| Failure code | model `no-such-model` (the stub answers 404) | The Case fails with `embedding_model_unknown`. |
| Cost rule (ans:Q24) | no price, then `config.embeddingsPriceUsdPerMillionTokens: "0.02"` | No price: the similarity operation has its tokens and the cost `0`. With the price: 263, 202 and 350 tokens give 0.00000526, 0.00000404 and 0.000007; the run total is 0.0000163. The price was removed after the check. |

**Findings.**

1. The SDK replay of a capture that was never submitted asks the Scoreboard for the pinned cache first; HTTP
   404 means "not submitted". The kind cluster has no Scoreboard, so the script starts a local stand-in that
   answers 404. This is existing behavior, not a part of this feature.
2. An Engine build refuses to start with a capability id that it does not know. `~/sf-kind/up.sh` had set
   `syfthub-source-v1` by hand on the App, so the first Helm upgrade stopped until the list was changed.
   `deploy.sh` and `restore.sh` now set the list before they wait.

**Not covered on the cluster.** A key (a Secret and an HTTPS server), a real embedding model, a network policy
on the runner egress (the Engine chart has none; this is a part of the infrastructure handoff), and a clean
image build (the benchmark data of the image is from the older build).

**Cluster state after the walkthroughs.** The similarity build stays on the cluster (Helm release `sf`,
revision 22). `~/sf-kind/ome-2183/restore.sh` goes back to revision 18 (the SyftHub build); it was not run.

### One pull request and the rebase (2026-12-21)

Owner decision Q31: "the whole feature must be in a single PR (the one that currently holds on the specs). we must have everything together there." The Engine commits, the SDK commit and the walkthrough commit are now on the branch
`OME-2183-similarity-vote-spec` (pull request #2389), after the spec commits. The branch is rebased on
`origin/main` 25a5df4b7 (19 commits after the old base 26566b555).

`main` got the SyftHub route and the prepared Router input in that time. Each conflict had the same form: the
two sides added a different item at the same place, and the result keeps the two items.

- Engine: `config.py` (the capability ids `syfthub-source-v1` and `similarity-vote-v1`), the runner ConfigMap
  template, `world/factory.py` and `world/gateway_endpoints.py` (imports and one docstring), and the pinned
  test `test_deploy_time_chart_contract.py` (the SyftHub entries of `main` and the three embeddings entries).
- SDK: `_evaluation/capability_requirements.py` (`capabilities_for` now has `source=`, `prepared=` and
  `operation_kinds=`; a chat call asks for the ids of the three features), `_evaluation/runner.py`,
  `_evaluation/url4.py`, `_evaluation/topology.py` (the roles `query` and `similarity`; `_has_similarity` is
  now next to `_has_gate`, where `main` moved the helpers), `url4.py`, `_surface/router.py`,
  `_inference/calls.py` (a docstring) and `CHANGELOG.md`.
- One change that is not a conflict: `_CandidateCompiler.__init__` went past the statement limit of the lint
  rule, because `main` added two lines to it. The similarity state is now one cached property
  (`_similarities`), and the binding number is the size of that dict. The compiled url4 is the same.
- One test double of this work (`tests/test_similarity_vote_run_plan.py`) got the new `source_auth` parameter
  of the run port.

Gates after the rebase (my own runs): `run_gates.py screamingface --skip-append-only` ALL GATES GREEN;
`uv sync --dev --locked` in the Engine, then `run_gates.py screamingface-engine --skip-append-only` ALL GATES
GREEN. The append-only check lists the same 11 pinned files; the approval record
`.claude/test-change-approvals/OME-2183.json` now names this branch and the new blobs. The kind walkthroughs
ran on the code before the rebase (commit `41bc87ee2`); they were not run again after it.
