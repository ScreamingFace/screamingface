---
ticket: unfiled   # slug-named ledger; set to OME-N when the issue is filed at PR-open
stack: scoreboard
status: in_progress
started: 2026-12-23
finished:
---

# e30-u1-registry-core — E30 registry core and schema (U1)

## Intent

First unit of E30 ([OME-2195](https://linear.app/openmined/issue/OME-2195)), per
`docs/plan/2026-12-23-e30-model-registry.md` (branch `e30-model-registry`). It adds the pure
registry rules the rest of E30 builds on: splitting a route into provider and model, the
composition and setup fingerprints computed from the executed url4, and the naming rules. Then it
adds the registry tables, the new `scores` columns and the accepted-but-ignored submit fields.
Nothing reads them yet, so prod behaviour does not change.

Two iterations:
1. Pure modules (no database): `registry/routes.py`, `registry/names.py`, `registry/fingerprint.py`.
2. Schema: Tortoise models, migration `0031_model_registry` (after PR #2381's `0030` merges), and
   the `ScoreSubmission` fields. Uses the `tortoise-dev` companion skill.

## Planned changes

Iteration 1:
- `apps/scoreboard/src/scoreboard/registry/__init__.py`
- `apps/scoreboard/src/scoreboard/registry/routes.py`
- `apps/scoreboard/src/scoreboard/registry/names.py`
- `apps/scoreboard/src/scoreboard/registry/fingerprint.py`
- `apps/scoreboard/tests/unit/registry/{__init__,test_routes,test_names,test_fingerprint}.py`
- `apps/scoreboard/tests/fixtures/registry/*.json` (public prod url4s for golden cases)

Iteration 2 (after #2381):
- `apps/scoreboard/src/scoreboard/scores/models/{model,model_name,model_metadata_event}.py`,
  `models/__init__.py`, `models/score.py`
- `apps/scoreboard/src/scoreboard/scores/migrations/0031_model_registry.py`
- `apps/scoreboard/src/scoreboard/scores/schemas.py`
- `apps/scoreboard/tests/unit/test_migration_0031_model_registry.py`,
  `tests/unit/scores/test_submission_registry_fields.py`

## Test plan

- Routes: OpenRouter route, direct route, a fine-tune publisher (`acme/gpt-6-astra`), a hosted
  router, a Bedrock-style ID; lowercasing; alias dict rules (no chains, cycles, self-maps);
  canonical vs owned provider.
- Names: `name_key` folds case and treats `_`, `-`, space as equal and collapses runs; the rules
  reject 41 characters, `_` (with the hint), `+`, `>`; accept `Avengers 7B`, `open-trio`, `v1.2`.
- Fingerprints (golden, from public prod runs): member order does not matter; a one-stage pipeline
  equals the plain model; a pipeline wrapping a gate equals the gate; vote vs pick differs; 3 vs 2
  calls differs; a prompt or parameter change keeps the composition and changes the setup; names
  and the `_sf_recipe` source change neither; the fingerprint is the same with or without the
  recipe JSON; kind solo vs fusion agrees with `recipe_shape`.
- Migration (iteration 2): applies on SQLite and PostgreSQL; existing rows untouched; the unique
  index rejects a second `legacy_seq` 0 name with the same key and accepts `legacy_seq` 1.
- Submission fields (iteration 2): accepted; a submit without them is unchanged.

## Acceptance

- `run_gates.py scoreboard` green.
- No behaviour change on any existing route.
- Fingerprints reproduce the recount grouping on the fixture runs.

## Outcome (fill at the end — required before COMMIT)

### Iteration 1 — pure modules (2026-12-23)

- **Actual files:** `registry/{__init__,model_aliases,routes,names,references,walk,composition,setup,fingerprint}.py`;
  `classification/recipe_shape.py` (three public readers added at the end, no behaviour change);
  `tests/unit/registry/{__init__,test_routes,test_names,test_references,test_fingerprint}.py`.
- **Commits:** `feat(scoreboard): add the E30 registry core (routes, names, fingerprints)`.
- **Gates:** `run_gates.py scoreboard` ALL GATES GREEN. 92 registry tests; registry coverage 96%.
- **Prod parity (out of repo, `tmp/recount/parity.py`):** all 1,092 public runs read, none
  unreadable. Composition groups 314 = prototype 314, setup groups 484 = 484, no split or merge
  either way. A 991, B 1,079, C 1,070, 20 names with more than one composition: the spec numbers.
  3 runs are one model call inside a vote combine: kind `solo` (OME-1991 call count), which the
  recipe JSON called fusion. U3 must attach those to the solo model by model key.
- **Deviations:**
  - `MODEL_ALIASES` and `CANONICAL_PROVIDERS` live in `registry/model_aliases.py`, as the spec says
    (the plan said `routes.py`); a separate file lets CODEOWNERS guard it alone. CODEOWNERS entry
    not added yet: the owner is a decision.
  - Fixtures are hand-written programs in the Client's shape, not copied prod url4s, so no
    researcher prompt enters the repo. The prod comparison runs out of repo (above).
  - The fingerprint module is split in four (`walk`, `composition`, `setup`, `fingerprint`) to
    stay under 450 lines.
  - `references.py` reuses url4's own private `_ENV_VAR_RE` to rename `$name` references in the
    setup walk. url4 1.4.1 has no public lookup-based scan, and 2.0 is not on PyPI. Filip
    approved keeping it on 2026-12-24, as an explicit exception to his regex rule.
  - A gateway selector (`~batch`, decoded to `:batch`) stays part of the model key.
  - `model_keys` holds distinct keys; the call count lives in the composition.
  - Names inside an operator's JSON instruction (`"members": ["member_1", ...]`) stay in the
    setup text. The Client's names are positional, so this splits nothing on prod.

### Iteration 2 — schema (waiting)

Waits on PR #2381 (open, conflicting with main, no review on 2026-12-23).
