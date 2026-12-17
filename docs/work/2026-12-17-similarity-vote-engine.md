---
ticket: unfiled   # slug-named ledger; set to OME-N when the issue is filed at PR-open
stack: screamingface-engine
status: in_progress   # planned | in_progress | done | blocked
started: 2026-12-17
finished:
---

# similarity-vote-engine — the Engine part of the similarity vote (PR A)

## Intent

`sf.Vote` counts only answers that are the same text. The similarity vote (OME-2183) puts answers with the
same meaning in one group, so that a cascade of cheap models can see agreement in different words. This unit
builds the Engine part: the pure group operator, the settings and the chart values, the similarity route, and
capture and replay. The spec is `docs/spec/2026-12-14-similarity-vote/` and the plan is
`docs/plan/2026-12-15-similarity-vote.md` (units 1 to 4). The two documents are on pull request #2389 and are
not on `main` yet. The owner approved the plan on 2026-12-17 ("yeah, let`s do it").

## Planned changes

The plan §4 has the full list of files for each unit. In short:

- Unit 1, similarity-operator: `combine/ports.py`, new `combine/similarity.py`, new plugin module
  `combine/operators/similarity.py` (registered in `combine/builtins.py`), `combine/spec.py`,
  `combine/evidence.py`, `combine/endpoint.py`, the declared failure codes (the Engine set and the SDK
  copy), new tests, one golden fixture and one contract fixture.
- Unit 2, similarity-config: `job_env.py`, new `world/embeddings_config.py`, `runner/main.py` (one new log
  line), `config.py` (the capability id), the Helm chart (values, schema, ConfigMap, Secret template), and
  their tests. The wiring in `world/factory.py` moves to unit 3 (plan §11, corrections C5 and C8).
- Unit 3, similarity-route, and unit 4, similarity-capture-replay: after one live call to the embedding
  server confirms the reply shape (plan §9, action 5).

## Test plan

- The TDD rows of the spec, in the order of each PRD §7 table: OP-1 to OP-24 (unit 1); SC-21 (the settings
  part), SC-22, SC-30 and SC-33 (unit 2); the other SC rows with units 3 and 4.
- RED first for each row. A test uses no network and no paid call.
- Existing tests are append-only. The pinned files of the plan §7 need the owner's approval before a push.

## Acceptance

- The exit criteria of the plan §8 for units 1 to 4.
- `uv run .claude/scripts/run_gates.py screamingface-engine`, `screamingface` and `repo` are green.

## Outcome (fill at the end — required before COMMIT)

State on 2026-12-17: units 1 and 2 are built and are not committed. Units 3 and 4 are not started.

- **Actual files (units 1 and 2):**
  - Engine source: `combine/ports.py`, `combine/spec.py`, `combine/similarity.py` (new),
    `combine/operators/similarity.py` (new), `combine/builtins.py`, `combine/evidence.py`,
    `combine/endpoint.py`, `benchmarks/contract.py`, `config.py`, `job_env.py`,
    `world/embeddings_config.py` (new), `runner/main.py`.
  - Chart: `deploy/helm/values.yaml`, `values.schema.json`, `README.md`, `templates/_helpers.tpl`,
    `templates/configmap-runner-env.yaml`, `templates/deployment-runner.yaml`,
    `templates/secret-embeddings.yaml` (new).
  - SDK: `packages/screamingface/src/screamingface/_report_primitives.py` (the declared code
    `similarity_mismatch`), one new test.
  - New Engine tests: `test_combine_similarity_spec.py`, `_result.py`, `_mode.py`, `_context.py`,
    `_evidence.py`, `_evidence_contract.py`, `test_similarity_mismatch_failure_code.py`,
    `test_similarity_vote_capability.py`, `test_embeddings_config.py`, `test_runner_embeddings_log.py`,
    `test_chart_render_embeddings.py`, the support modules `combine_similarity_support.py` and
    `similarity_seed_scenario.py`, the fixtures `fixtures/combine/similarity/similarity_mode@1.json` and
    `data/combine_contract/similarity_evidence_cases.json`.
- **Edits of existing tests and pinned files (additions).** The owner approved this list on 2026-12-17 in
  plain words: "it`s fine to edit the existing tests". The approval manifest
  `.claude/test-change-approvals/OME-N.json` needs the issue id and the final branch name, so it is written
  at PR-open with the final blob ids:
  - `tests/unit/test_e4b_catalog_pins.py`: the count of declared failure codes 70 → 71, one comment entry.
  - `tests/unit/test_failure_classes.py`: `similarity_mismatch` in the written set, one comment line.
  - `tests/unit/test_combine_exclusion_never_chosen.py`: one `_ARGS` row for `similarity_mode@1`.
  - `tests/unit/test_combine_evidence_contract_fixture.py`: the reducer-set assertion also reads the
    reducers of the new similarity case file (one helper, one changed line).
  - `tests/unit/test_deploy_time_chart_contract.py`: three `_CONDITIONALLY_RENDERED` entries.
  - `tests/unit/data/combine_contract/schemas/screamingface.combine-spec.v1.json` and
    `screamingface.combine-evidence.v1.json`: generated again; the diff adds the reducer, the
    `similarity` property and the `SimilarityRecord` definition.
  - `packages/screamingface/tests/_combine_flow_fixtures.py`: one operator id, the comment 40 → 41 ids.
- **Commits:** none (the owner did not ask for a commit).
- **Gates (2026-12-17, Python 3.13):** `run_gates.py screamingface-engine --skip-append-only` ALL GREEN
  (ruff, format, pyright, layering, the full test suite with coverage); `run_gates.py screamingface
  --skip-append-only` ALL GREEN; `run_gates.py repo` ALL GREEN; `verify_chart_wiring.py` 165/165. Without
  the skip option, the append-only check is the only red result, and it lists exactly the files above.
- **Design review (Opus, the spec as rubric):** accept with fixes, no structural finding. Fixed: duplicate
  JSON keys in a similarity result are refused; the evidence record always checks that each member is in
  one group; `-0.0` is read as `0.0`; the price setting is plain decimal text; the error class of a state
  that cannot occur; wrong comments; shared test builders; tests for a tie of two groups of two, for a
  result with no member, and for the reducer set of the contract fixture.
- **Deviations:**
  - The plan corrections C1 to C13 (plan §11) came from the build planner: a parse-time rule and not a
    `REDUCE_SELECT_RULES` row, a plugin module for the operator, the gate rule for `similarity_vote`, a
    separate runner log line, a new settings module, more pinned files.
  - The price setting refuses `1e3`, `1_000`, `+5`, `-0`, `.5` and `5.` (plain decimal text only).
  - Open, owner decision (C13): a Router synthesizer cannot use the step in version 1 without more work.
