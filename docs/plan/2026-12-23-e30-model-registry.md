# E30 model registry: implementation plan

Spec: `docs/spec/2026-12-22-e30-model-registry.md`. Epic: [OME-2195](https://linear.app/openmined/issue/OME-2195).
Status: draft, waiting for approval. No code before approval.

## Units

Each unit is one PR and one Linear leaf under OME-2195, filed at PR-open. Units on the same stack
run in order. WIP limit: one unit coding and one in review.

| Unit | Landing | Content | Depends on | Spec |
|---|---|---|---|---|
| U1 | app/scoreboard | Registry core and schema: route split, fingerprints, name rules, the three tables, the new `scores` columns, submit fields accepted and ignored | — | 3, 4, 5.1, 6.1 |
| U2 | app/scoreboard | Backfill command (dry-run and apply) | U1 | 9.1, 9.2, 9.4 |
| U3 | app/scoreboard | Submit path: decision table, credit rules, run-edit rejection on fusions, replay change, notices, `SCOREBOARD_REQUIRE_MODEL_NAME` (default off) | U1 | 6.2, 6.3, 7 |
| U4 | app/scoreboard | Models API: list, get, by-name, resolve, runs, owner PATCH, metadata events. Read-time visibility filter. | U1, U3 | 8, 11.2, 13 |
| U5 | pkg/client-sf | SDK: `model_name` and `submit(name=)`, `update_model_metadata`, chosen-name detection, early warning, `client.leaderboards.models`, typed errors | U3, U4 deployed | 12 |
| — | operator | Turn on `SCOREBOARD_REQUIRE_MODEL_NAME` after U5 is on PyPI | U5 released | 10 |
| U6 | app/scoreboard | Board by (model, setup) behind `SCOREBOARD_BOARD_BY_MODEL`, Pareto inputs, row labels in the portal, history by model and setup | U2 applied, U4 | 11.1 |
| U7 | app/scoreboard | Guard: store check and test that no visible run lacks a model | U2 applied, U3 | 10 |
| U8 | app/scoreboard | Merge command | U1 | 9.3 |

Later (P1, separate leaves): `no_author`, owner pin of the reference run, run by name (FR-8).

## U1 in detail

### Files

New package `apps/scoreboard/src/scoreboard/registry/`:

| File | Content |
|---|---|
| `routes.py` | `ROUTING_PROVIDERS = frozenset({"openrouter"})`, `CANONICAL_PROVIDERS`, `MODEL_ALIASES = {}`, `split_route(route) -> RouteParts(provider, model)`, `model_key(route) -> str`. Path segments only. |
| `fingerprint.py` | `FINGERPRINT_VERSION = 1`, `fingerprints(url4_expression) -> Fingerprints(kind, model_keys, composition, setup, version)`. Built on the url4 grammar, reusing `classification/recipe_shape.py` helpers where they fit. The walk follows the prototype `e30_rawcomp.py`. |
| `names.py` | `name_key(name)`, `check_new_name(name) -> NameProblem \| None` (length, allowed characters, the `_` hint). |
| `__init__.py` | Exports the above. |

Models in `apps/scoreboard/src/scoreboard/scores/models/` (Tortoise, one file each, base-class
pattern like the existing models): `model.py` (`Model`), `model_name.py` (`ModelName`),
`model_metadata_event.py` (`ModelMetadataEvent`). Registered in `models/__init__.py`.

`score.py`: nullable `model` FK, `composition_fingerprint`, `setup_fingerprint`,
`fingerprint_version`. `variant_note` comes from PR #2381 (see the open decision below).

Migration `scores/migrations/00NN_model_registry.py`: `CreateModel` for the three tables and
`AddField` for the score columns. All nullable, no backfill, safe for a rolling rollout (same
reasoning as 0029). The unique-together on `model_names (namespace, name_key, legacy_seq)` is an
index, which avoids a table rebuild.

`scores/schemas.py`: `ScoreSubmission` gains `model_name: str | None`, `update_model_metadata:
bool = False` and `no_author: bool = False`. The store ignores them in U1.

### Tests first (RED)

- `tests/unit/registry/test_routes.py`: the split table from spec 3.1 (OpenRouter, direct, the
  `acme` fine-tune, the hosted router, the Bedrock ID); lowercasing; the alias dict's structural
  rules (no chains, no cycles, no self-map); canonical vs owned provider.
- `tests/unit/registry/test_fingerprint.py`: golden cases from the recount, with the url4s copied
  from public prod runs into `tests/fixtures/registry/`:
  - panel member order does not change the composition;
  - a one-stage pipeline equals the plain model;
  - a pipeline wrapping a gate equals the gate;
  - vote vs pick (`reducer`) changes the composition;
  - 3 calls vs 2 calls changes it;
  - a prompt or temperature change keeps the composition and changes the setup;
  - names and `_sf_recipe` change neither;
  - a hand-written url4 without `_sf_recipe` gets fingerprints.
  A unit check asserts the fingerprint is the same whether or not the recipe JSON is present.
- `tests/unit/registry/test_names.py`: `name_key` folds case, `_`, `-`, spaces; `check_new_name`
  rejects 41 characters, `_` (with the hint), `+`, `>`; accepts `Avengers 7B`, `open-trio`, `v1.2`.
- `tests/unit/test_migration_00NN_model_registry.py`: same pattern as `test_migration_0029_*`:
  applies on SQLite and PostgreSQL, existing rows untouched, the unique index rejects a second
  `legacy_seq` 0 name with the same key and accepts `legacy_seq` 1.
- `tests/unit/scores/test_submission_registry_fields.py`: the three fields are accepted. A submit
  without them behaves exactly as before.

### Gates

`run_gates.py scoreboard`: ruff, ruff format, pyright, pytest with coverage of at least 80%, and the
Node portal tests. U1 touches no portal file.

## Open decision before U1

**Migration order with PR #2381 (OME-1728).** #2381 adds migration `0030` with `withdrawn_at` and
`variant_note`. E30 needs both: `variant_note` for setup labels (spec 4.4, 9.2) and `withdrawn_at`
for the visibility rules (spec 8).
- (a) Merge #2381 first. U1 becomes `0031_model_registry` and uses its columns.
- (b) U1 takes `0030`, adds `variant_note` itself, and #2381 rebases to `0031` without it.

Recommendation: (a). #2381 is already written and is the source of both columns.

## Linear

Every leaf is filed at PR-open under OME-2195, with a component label, `agentic`, and assigned to
Filip. Before U1 opens:
- Rescope [OME-2145](https://linear.app/openmined/issue/OME-2145) to U3 or U6 and
  [OME-2121](https://linear.app/openmined/issue/OME-2121) to U2, if their scope fits. Read each first.
- Cancel [OME-2140](https://linear.app/openmined/issue/OME-2140), with a comment pointing to
  Irina's answer.

Each Linear text is shown to Filip before it is saved.

## Risks

- **Fingerprint rule bugs** decide ownership. Mitigation: golden tests from real runs, and a
  backfill dry-run that must reproduce B = 1,079 rows before apply.
- **Irina's open items** (spec 14.2) can change U3 and U2. U1 does not depend on them.
- **Older revisions** were not measured. The U2 dry-run reports them before apply.
