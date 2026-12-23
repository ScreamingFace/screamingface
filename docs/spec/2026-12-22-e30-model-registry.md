# E30: Model registry (engineering design)

Epic: [OME-2195](https://linear.app/openmined/issue/OME-2195), "Make a fusion model a first-class object".
Blocks: [OME-2020](https://linear.app/openmined/issue/OME-2020) (E21, model and submission pages).
Status: draft for review, 2026-12-22.

The PRD defines what a model is. This document defines how the scoreboard and the Client SDK store,
match, own and show it. It follows Irina's answers on OME-2195 (2026-12-21) and the design decisions
taken with Filip on 2026-12-22. Where this design differs from the PRD text, the section
[Differences from the PRD](#differences-from-the-prd) lists it.

## 1. Summary

- A **model** is a new scoreboard object. Every public run points to exactly one model.
- A model is **solo** (one model call) or a **fusion** (more than one model call, a self-fusion
  included). This is the existing rule in `classification/recipe_shape.py` (OME-1991).
- A run joins a model by **name**. A run that would create a new fusion model joins an existing
  model instead when its **composition** already exists. So no new duplicate models appear.
- Composition and setup are **fingerprints computed by the scoreboard from the executed url4
  program**. The Client's `_sf_recipe` label is not used for identity.
- Solo models from canonical providers are **owned by the system**. A fusion model, and a single
  model from any other provider (a hosted router, for example), is **owned by its first submitter**.
- Fusion credit (authors, paper, description) lives **on the model**. Solo credit stays **on each
  run**.
- The board shows one row per **(model, setup)** on each board. This is option B: 991 rows today
  become 1,079, on 19 of 102 public boards.
- Two landings change: `app/scoreboard` and `pkg/client-sf`. `packages/url4` does not change.

## 2. Terms

| Term | Meaning here |
|---|---|
| Run | One row of `scores`. Unchanged. |
| Model | A row of the new `models` table. Solo or fusion. |
| Model key | The identity of one called model: its publisher and model ID, with the serving provider removed, lowercased, after the alias table. `openrouter/anthropic/claude-opus-5.5` → `anthropic/claude-opus-5.5`. |
| Provider | Who served a call (`openrouter`, `anthropic`, …). Recorded per run. Never part of identity. |
| Composition | Which models are called, how often, how their answers are combined, and how the calls nest. Decides the model. |
| Setup | Everything else in the program: prompts, parameters, thresholds. Decides the board row within a model. |
| Owner | The email allowed to edit a fusion model's metadata. Never shown in full. |
| Visible run | A run on a board that is public now, and not withdrawn. |

## 3. Identity

### 3.1 Model key

- A route is split into two fields: the **provider** (who served the call) and the **model**
  (publisher and model ID). `split_route(route) -> (provider, model)` works on path segments, never
  on text patterns:
  - If the first segment is in `ROUTING_PROVIDERS` (providers that serve other publishers' models,
    `{"openrouter"}` today), it is the provider, and the rest is the model:
    `openrouter/anthropic/claude-opus-5.5` → (`openrouter`, `anthropic/claude-opus-5.5`).
  - Otherwise the first segment is both the provider and the publisher, and the whole route is the
    model: `anthropic/claude-opus-5.5` → (`anthropic`, `anthropic/claude-opus-5.5`).
- `model_key(route)` is the model part, lowercased, then passed through `MODEL_ALIASES`. Only the model
  goes into fingerprints. The provider is recorded per run (it already is, in `ran_with_providers`)
  and never affects identity. So the same model through OpenRouter or direct is the same fusion, and a
  fine-tune `acme/gpt-6-astra` stays separate from `openai/gpt-6-astra`.
- `MODEL_ALIASES` is a reviewed dict in code (`scoreboard/registry/model_aliases.py`), **empty at
  launch**. An entry says two model IDs are the same model, for example a Bedrock ID and an
  Anthropic ID for the same weights.
- Structural tests on the dict: no alias points to another alias, no cycles, no key maps to itself.
- A model ID that is not in the table is its own key. **An unknown model ID never blocks a
  submit.** A missing alias only means two models exist where one should. They can be merged later
  (section 9.3).
- Prod evidence, 2026-12-23: all 78 distinct routes on public boards have the shape
  `openrouter/<publisher>/<model>` and give 78 distinct model keys. The split changes no grouping
  on today's data.
- Rejected: the last segment only (it drops the publisher, so `acme/gpt-6-astra` would equal OpenAI's
  model); the full route (providers would split one model); a gateway catalogue ID (identity would
  depend on another service's data at submit time; it may feed `MODEL_ALIASES` later); an ID declared
  by the SDK (an untrusted client label, see section 3.3).

### 3.2 Composition and setup

| Part of the program | Composition | Setup |
|---|---|---|
| Model calls, by model key. Judge, selector and checker models count. | yes | yes |
| How many times each model is called | yes | yes |
| Combine kind (the `reducer` field of the `/ensemble/combine/v1` instruction: vote, pick, judge, rank) | yes | yes |
| Nesting: which call consumes which | yes | yes |
| Order of stages in a pipeline | yes | yes |
| Order of members in a fan-out or panel | no (sorted) | no (sorted) |
| Prompts, model parameters (temperature, reasoning effort), `quorum`, `max_rounds` | no | yes |
| Names, bindings, `/benchmarks/...` grading calls, `/blob/...` file fetches, the `_sf_recipe` source | no | no |

Examples, from the start fusion "GPT and Claude answer, Gemini picks the best":

| Change | Result |
|---|---|
| Other benchmark, other prompt, other temperature, more retries | same model, maybe another setup |
| Claude and GPT instead of GPT and Claude | same model, same setup |
| Claude swapped for Llama; Opus picks instead of Gemini; Gemini merges instead of picks; GPT asked 3 times instead of 2 | new model |

### 3.3 How fingerprints are computed

- One pure module, `scoreboard/registry/fingerprint.py`:
  `fingerprints(url4_expression) -> Fingerprints(kind, model_keys, composition, setup, version)`.
- It parses with the url4 grammar only, in the style of `recipe_shape.py`. No text search over the
  url4.
- The composition is a dataflow tree built from the candidate's output. A call's children are the
  calls whose output it consumes. Children of a fan-out are a sorted multiset. A later pipeline
  stage consumes the earlier one, so stage order is kept.
- `composition` and `setup` are sha256 hex digests of a canonical JSON form. `version` is a
  constant `FINGERPRINT_VERSION`. Changing the rule bumps it, and the backfill recomputes every
  run (section 9).
- **Why not the `_sf_recipe` label:** it is attached by the Client and nothing ties it to what the
  run executes. The #2074 review rejected it for solo/fusion classification for that reason. Here it
  would decide ownership: a run could claim someone else's composition while executing another one.
- A url4 written by hand or by another tool is fingerprinted the same way. It needs no recipe JSON.
- The prototype is `e30_rawcomp.py` (2026-12-22). On the 1,092 public runs it reproduces the
  counts sent to Irina: B = 1,079 rows, C = 1,070 rows with 9 merge groups, 20 names covering more
  than one composition. Compared with the recipe JSON it merges 103 runs into 7 groups (member
  order, one-stage pipeline vs plain model, pipeline wrapping a gate). It never splits a group.
  Its cases become golden tests.

### 3.4 Kind

- **Solo**: exactly one model call. Fusion: more than one, self-fusion included
  (`recipe_shape.recipe_shape`, `classification/recipe_shape.py:244`).
- **Canonical or owned.** A solo model is system-owned only when its provider is canonical:
  `CANONICAL_PROVIDERS` in `scoreboard/registry/model_aliases.py`, a reviewed set compared with the
  provider from `split_route` (`openrouter`, `huggingface`, `openai`, `anthropic`, …). A single call to
  any other provider, for example a router someone hosts and we add to the gateway
  (`third-party-provider/their-router`), is an **owned solo model**. It follows the fusion rules for
  owner, name and credit (rows 3–8 of section 6.2), and its kind stays `solo` for display. Irina,
  2026-12-21. Prod has no such run today: all 78 routes are `openrouter/`.
- A single call with a custom prompt is a **setup of the solo model**, not a model of its own. On
  prod about 54 names (63 runs, 13 submitters) are such runs, for example `gemini-4-argon-max` and
  `ocs-arc-opus55-science-v1`. Their old name becomes the run's `variant_note` (section 9.2).

## 4. Data model

All changes are additive. No existing column changes type or nullability. Altering an existing column makes
Tortoise rebuild the table on SQLite, which breaks the foreign keys that point at it (`scores/models/score.py:223-225`),
so new columns stay nullable and the store enforces them.

### 4.1 `models`

| Column | Type | Notes |
|---|---|---|
| `id` | UUID | Stable. Links and citations use it. |
| `kind` | `solo` / `fusion` | |
| `composition_fingerprint` | varchar 64, index, **not unique** | Legacy duplicates share a value (section 5.2). |
| `fingerprint_version` | int | |
| `model_keys` | JSON list | Members by model key, for search and display. |
| `owner` | varchar 255, null | Email. Null for solo models and `no_author` models. |
| `authors`, `authors_metadata`, `paper_url`, `paper_metadata` | as on `scores` | Fusion only. Null on solo models. |
| `description` | text, null | Fusion only. |
| `default_setup_run` | FK `scores`, SET_NULL | The setup "run by name" uses. |
| `created_from_run` | FK `scores`, SET_NULL | |
| `created_at` | datetime | |

### 4.2 `model_names`

Holds current names and old names (aliases) of every model.

| Column | Type | Notes |
|---|---|---|
| `id` | UUID | |
| `model` | FK `models`, RESTRICT | |
| `name` | varchar 255 | Shown exactly as typed. |
| `name_key` | varchar 255, index | Trimmed, lowercased, `_` and `-` read as a space, runs of spaces collapsed to one. Used for uniqueness and lookup. |
| `namespace` | `solo` / `model` | Solo model keys live in `solo`. |
| `legacy_seq` | int, default 0 | 0 for every chosen name. 1, 2, … for repeats kept from before E30 and for `unchosen` names from the rollout gap. |
| `is_current` | bool | One current name per model. |
| `source` | `chosen` / `legacy` / `unchosen` / `system` | `unchosen` = a made-up SDK name kept during the rollout gap (section 10). |
| `created_at`, `created_by` | | |

Unique together: `(namespace, name_key, legacy_seq)`. The database itself rejects a second
new name with the same key. Repeats are possible only for names kept from before E30.

### 4.3 `model_metadata_events`

One row per change to a model: rename, credit edit, default setup change, owner-flagged update on
submit, migration, operator merge. Columns: `model`, `edited_by`, `edited_at`, `source`
(`patch` / `submit` / `migration` / `operator`), and old and new values for each changed field.
The existing `score_metadata_events` table stays and stays readable.

### 4.4 New columns on `scores`

| Column | Type | Notes |
|---|---|---|
| `model` | FK `models`, null, RESTRICT | Null only for private-board runs and before the backfill. |
| `composition_fingerprint` | varchar 64, null | Kept per run so a rule change or merge is a recompute. |
| `setup_fingerprint` | varchar 64, null | The board row key within a model. |
| `fingerprint_version` | int, null | |
| `variant_note` | varchar 160, null | From PR #2381 (OME-1728). If #2381 has not merged, E30's schema PR adds it. |

`spec_id` and `content_hash` do not change, and no existing run is rewritten. `content_hash`
includes `spec_id` (`store.py:688-744`), so the run's identity stays as it is.

## 5. Names

### 5.1 Naming rules

- They apply to **new models and renames only**. Names that exist before E30 are kept as they are.
- At most 40 characters. Letters, digits, spaces, `-` and `.`. No `_`: a name is a display and
  citation label, not a code identifier. The error suggests the fix: "Use `-` or a space instead of
  `_`: `open-trio`." 46 existing fusion names fail only because of `_`. They are kept (legacy).
- Unique ignoring case and separators: the new `name_key` must not equal the key of any current
  name, old name or solo model key. In the key, `_`, `-` and space count as the same character, so
  a new `open-trio` or `Open Trio` collides with a legacy `open_trio`.
- The citation builder escapes `_` in BibTeX, because legacy names can contain it.
- Profanity and the wider reserved list: an operator renames by hand in v1. There is no word list
  in code.

### 5.2 Names before E30

- Migration makes one fusion model per **(name, composition)**. On prod 20 of 358 names cover more
  than one composition, and 14 of those come from more than one submitter (`gate`: 10 compositions,
  7 people). Each piece becomes its own model. Repeats get `legacy_seq` 1, 2, ….
- Different names with the same composition stay separate models (9 groups on prod). Merging them is
  the later "C" step (section 9.3).
- Lookup by a name that matches several models returns **ambiguous**, with the list. The board and
  pages show the owner next to a repeated name.

### 5.3 Renames

- The owner renames through the model edit call. The old name stays on the model as an alias for
  good. Links and lookups for it reach the model, and nobody else can take it.
- Every rename is a `model_metadata_events` row.
- Sending a different chosen name with a run of an existing model is rejected (section 6.2, row 5).
  It never renames the model. Renames go through the model edit call. Irina, 2026-12-21: "if someone
  new submits the same model and tries to pass a new name, they shouldn't be allowed."

### 5.4 Solo namespace

- A solo model's name is the model ID without the publisher (`claude-opus-5.5`), as boards show
  today, in namespace `solo`. If another solo model already holds that short name, the full model key
  is the name (`acme/gpt-6-astra`). Both the short name and the full key count as taken.
- A bare-name lookup prefers the solo model. A fusion with the same name is reached by its id, or by
  name with `kind="fusion"`. It is shown as "nova-2 (fusion, by …)". This covers a provider releasing
  a model whose ID equals an existing fusion name. Nobody is renamed.

## 6. Submitting a run

### 6.1 Request changes (`POST /v1/scores`, `ScoreSubmission`)

| Field | Type | Meaning |
|---|---|---|
| `model_name` | str, optional | The name the user chose. The SDK sends it only when the user set one. Never a made-up name. |
| `update_model_metadata` | bool, default false | The owner allows this submit to change the model's metadata. |
| `no_author` | bool, default false | After launch (P1). Creates a model with no owner. |

`ScoreSubmission` forbids unknown fields (`extra="forbid"`, `schemas.py:598`). So the server must
accept these fields **before** an SDK that sends them is released (section 10).

The response gains `model_id`, `model_name` and `notices`: a list of `{code, message}`, for example
`attached_to_existing_model`.

### 6.2 Decision table

Rows are checked in order, and the first one that matches decides. Every row has its own test.
"Name" is `model_name` if sent, otherwise `spec_id`. A rejection writes nothing.

| # | Condition | Result |
|---|---|---|
| 1 | The board is private | No model. Run stored as today (section 8). |
| 2 | Kind is solo and the provider is canonical | Attach to the solo model for the model key, creating it (system-owned) if missing. If the name differs from the key, it goes into the run's `variant_note` when none was sent. Credit fields stay on the run. An owned solo model (other provider) skips this row and follows rows 3–8. |
| 3 | Name matches a fusion model (current or old name) with the same composition | Attach. If several legacy models match, the oldest. |
| 4 | `model_name` was sent and matches a fusion model, but none with this composition | Reject 409 `name_taken`: "This name belongs to a different fusion. Choose another name." This applies to the owner too: a changed composition is a new fusion and needs a new name. A `spec_id` without `model_name` is a made-up name and never triggers this row: it falls through to rows 5 and 6. |
| 5 | Composition matches a visible fusion model | If `model_name` was sent and is not one of that model's names: reject 409 `model_exists_under_other_name`: "This fusion already exists as X. Submit with the name X, or without a name. Only the owner can rename it, with the model edit call." Otherwise (no `model_name`, so a made-up name): attach to the oldest such model, with notice `attached_to_existing_model`: "This fusion already exists as X. Your run was added to it." |
| 6 | No `model_name` was sent | Before enforcement: create the model with `spec_id` as an `unchosen` name, for cleanup later. An `unchosen` name may repeat, so it takes the next `legacy_seq`. After enforcement: reject 422 `model_name_required`: "This fusion is new and needs a name. Pass name= to the recipe, or upgrade the SDK." |
| 7 | `model_name` breaks the naming rules or is taken | Reject 422 `invalid_model_name` or 409 `name_taken`, with the reason. |
| 8 | Otherwise | Create the fusion model. Owner = submitter. Name = `model_name` (`chosen`). Credit from the submit. Default setup = this run. |

Then, for rows 3 and 5 when the submit carries fusion credit (authors, paper, author details):

| Condition | Result |
|---|---|
| Equal to the model's current values (structured comparison) | No-op, from anyone. |
| Submitter is not the owner | Reject 403 `not_model_owner`: "You are not the owner of this model, so you can't set its credit. Submit without authors or paper." |
| Owner, without `update_model_metadata` | Reject 409 `model_has_metadata`: "This model already has credit. Pass update_model_metadata=True, or use the model edit call." |
| Owner, with `update_model_metadata` | Update the model. One event row. |

The run's own credit columns still store what was submitted, as a record. For fusion runs nothing
reads them for display.

### 6.3 Duplicates and replay

- Idempotency key and `content_hash` dedup do not change.
- Same-owner replay (`_replay_updates`, `store.py:1640-1660`) no longer rewrites credit on fusion
  runs. Credit on solo runs is replayed as today.

## 7. Credit and editing

| | System-owned solo model | Fusion model, or owned solo model |
|---|---|---|
| Where credit lives | On each run ("run by …") | On the model |
| Who edits | The run's owner, `PATCH /v1/scores/{id}` as today | The model's owner, model edit call |
| `PATCH /v1/scores/{id}` with authors or paper | Works as today | Rejected 409 `credit_on_model`: "Credit for this fusion lives on the model. Use the model edit call." |
| Log | `score_metadata_events` | `model_metadata_events` |

- The owner is an email (`submitted_by`). There are no accounts. The ownership check compares the
  verified identity with `models.owner`, as `routes/scores.py:648` does for runs.
- Public responses show the owner with the same masking as `submitted_by` today (the
  `SubmittedBy` type, `schemas.py:1326`). A full email never appears in a public response.

## 8. Visibility, withdrawal and deletion

- **Private boards.** Their runs stay outside the registry: no model, no reserved name, absent from
  every public lookup and from the duplicate check.
- **A board becomes public.** The migration routine (section 9.2) runs for that board's runs. It
  never blocks publishing.
- **A board becomes private, or a run is withdrawn.** Every model read checks the board's visibility
  and the run's withdrawn state **when it reads**: standings, run lists, resolve, the duplicate check
  in row 5, the default setup and the reference run. A model whose runs are all hidden still exists
  and keeps its names. It has no board rows.
- **Default setup and reference run** may only point at visible runs. If the target is hidden, the
  next earliest visible run is used, or none.
- **Deleting never erases.** An owner withdraws a run (PR #2381, `DELETE /v1/scores/{id}`): the row is
  kept and hidden. There is no model delete in v1. Hard deletes stay an operator action
  (`delete_scores.py`).

## 9. Migration

### 9.1 Backfill command

`uv run python -m scoreboard.registry.backfill (--dry-run | --apply --expect <N>)`

- It is re-runnable. It assigns only runs whose `model` is null, and it reuses models that already
  exist.
- `--dry-run` prints counts and writes a CSV of the models it would create. Filip reviews it before
  prod. The expected B board is 1,079 rows on today's data.
- `--apply` requires `--expect` (the dry-run's model count), like `delete_scores.py`.

### 9.2 Rules

1. Original runs only, in `submitted_at` order. A regrade copy (`regraded_from` set) then takes
   its original's model. Ownership and setup numbering follow the original, never a copy.
2. Solo runs go to the solo model for their model key. A run whose `spec_id` differs from the key
   gets the `spec_id` as `variant_note` if it has none.
3. Fusion runs: one model per (name key, composition). Owner = the earliest original run's
   submitter. Names before E30 are kept, with `legacy_seq` for repeats.
4. Fusion credit = the owner's most recent run with authors set. If there is none, authors =
   [owner]. On prod 5 fusion names have runs that disagree. Irina's rule: we fix ours by hand, and
   others are flagged to her.
5. Default setup = the earliest visible run.
6. Private-board runs are skipped.

### 9.3 Merge command (the later "C" step)

`uv run python -m scoreboard.registry.merge --into <model_id> --from <model_id> (--dry-run | --apply)`

- Moves the runs, keeps the source model's names as aliases of the target, and writes one event.
- Used for our own duplicate names now (Irina: "merge ours"), and for others' after the outreach
  replies. Prod has 9 groups covering 18 names. 3 of the groups span different submitters.
- Changing `MODEL_ALIASES` or `FINGERPRINT_VERSION` is followed by a backfill recompute, which
  reports the new duplicate groups for this command.

### 9.4 What the migration leaves

Every public run gets a model. Name and code cleanup is left for later on purpose. Counts are for runs
on registered revisions (2026-12-22). Runs on older revisions are not measured yet. The dry-run reports
them.

| Leftover | Size | Cleared by |
|---|---|---|
| Same composition under different names | 9 groups, 18 names | Merge command: ours now, others after outreach |
| One name over several compositions | 20 names, split into several models each | Owners renaming (outreach) |
| Fusion names that break the naming rules | 140 of 249: 72 SDK-made (`+`, `->`), 46 only `_`, 18 only too long, 4 other | Owners renaming. Kept until then. |
| Fusion credit that disagrees across runs | 5 names | By hand: ours by us, others flagged to Irina |
| Made-up names from the rollout gap (`unchosen`) | Unknown until PR 3b | Same cleanup list |
| Old `spec_id` board query and `SCOREBOARD_BOARD_BY_MODEL` | | Removed once the new board is permanent |
| `SCOREBOARD_REQUIRE_MODEL_NAME` | | Removed once always on |
| Credit columns on fusion runs | | Kept as a record. Nothing reads them. |

`spec_id` stays inside `content_hash` permanently, by design.

## 10. Rollout

Each step is its own PR.

| PR | Content | Visible change |
|---|---|---|
| 1 | Schema: `models`, `model_names`, `model_metadata_events`, the new `scores` columns. `ScoreSubmission` accepts `model_name`, `update_model_metadata` and `no_author`, and ignores them. The fingerprint module and its golden tests. | None |
| 2 | Backfill command | None until it is applied |
| 3 | Submit path: section 6, with row 6 in "before enforcement" mode. Credit rules (section 7). | Errors for conflicting credit. Notices. |
| SDK | Release with `model_name`, `update_model_metadata`, the early warning and `client.leaderboards.models` | |
| 3b | Turn on enforcement (`SCOREBOARD_REQUIRE_MODEL_NAME=true`) after that SDK is on PyPI | Older SDKs get `model_name_required` for new fusions only |
| 4 | Reads: board by (model, setup), labels, models API. The board change sits behind `SCOREBOARD_BOARD_BY_MODEL`. | The new board, when the flag is on |
| 5 | Guard: a store check and a test that no visible run lacks a model | None |

Made-up names created between PR 3 and PR 3b are `unchosen` and go to the cleanup list.

## 11. Reads

### 11.1 Board

- With the flag on, the board query partitions by `(model, setup_fingerprint, benchmark_revision)`
  instead of `(spec_id, benchmark_revision)` (`_build_leaderboard_query`, `store.py:1037`). The same
  applies to the Pareto inputs (`store.py:1155`). The best run per row is still chosen by score, then
  time.
- Row label: the model's current name. When a model has more than one setup on the board, add
  ` · <variant_note>` of the row's best run, else ` · setup N`. N counts the model's setups on that
  board in first-submission order, withdrawn runs included, so labels never shift.
- A repeated legacy name shows the masked owner. A fusion that clashes with a solo name shows
  "(fusion, by …)".
- The history endpoint accepts `model_id` and `setup`. `spec_id` keeps working for old links.

### 11.2 Models API

Reads are public and show visible runs only. Writes need a verified identity.

| Method and path | What it does |
|---|---|
| `GET /v1/models?kind=&member=&owner=&benchmark=&cursor=&limit=` | List |
| `GET /v1/models/{id}` | One model: names, kind, members, masked owner, credit, default setup, standings |
| `GET /v1/models/by-name/{name}?kind=` | Lookup. 409 `ambiguous_name` with the candidates when several match. |
| `POST /v1/models/resolve` with `{url4_expression}` | Fingerprints and the matching visible models. Used by the SDK's early warning. |
| `GET /v1/models/{id}/runs?benchmark=&submitter=` | Visible runs with their setups |
| `PATCH /v1/models/{id}` | Owner only. `name` (rename), `authors`, `authors_metadata`, `paper_url`, `paper_metadata`, `description`, `default_setup_run` (P1). Logged. |
| `GET /v1/models/{id}/metadata-events` | Owner only, like the per-run log today |

**Standing** per board: the best visible run (Irina: the reference run is the best run on a board),
with the latest score, the run count and the min–max range beside it. A fully aggregated standing
with uncertainty stays out of scope. The owner pinning another reference run is P1.

## 12. Client SDK (`pkg/client-sf`)

- `client.leaderboards.models` is the registry surface: `list`, `get` (by id, or by name with
  `kind`), `resolve(url4 or candidate)`, `runs`, `edit`, `metadata_events`. Each has sync and
  async forms. `client.models` stays the Engine catalogue (`_engine/catalog.py:44-73`).
- `submit` sends `model_name` only when the recipe's name was chosen by the user. Model, Pipeline and
  DataSource carry a flag already. For Fusion, CorrectiveLoop and SelfCorrective the SDK compares
  the name with the one it would make up (`_kept_name`, `packages/screamingface/src/screamingface/recipe.py:88`). Gate and Router names are made up unless
  set.
- New `submit(..., name=None, update_model_metadata=False)`. `name=` sets `model_name` (and `spec_id`)
  when the recipe has no chosen name, or overrides it. The submit value wins over the recipe, as for
  credit. Irina's error text: "A name is required for submitting to the leaderboard. Update your
  recipe or pass `name=...` in the submission call." `no_author` comes after launch.
- **Early warning:** before a run starts, if the name was made up, the SDK calls
  `POST /v1/models/resolve`. If no model matches, it warns that the submit will need a name. Nothing
  is spent before the user knows.
- Errors from section 6.2 surface as typed exceptions with the server's message.
- `client.evaluate(model, benchmark=...)` (run by name, FR-8) is P1. It uses the model's default
  setup.

## 13. Privacy checks (tests)

1. No public response contains a full owner email (L1).
2. A withdrawn run's url4 is never reachable through a model, its default setup, a reference run or
   resolve (L2).
3. After a board becomes private, its runs disappear from every model read (L3).
4. A private-board run reserves no name. Another user can create a model with that name (L4).

## 14. Differences from the PRD

### 14.1 Already Irina's answers (the PRD text is out of date)

| PRD text | This design | Source |
|---|---|---|
| Name fixed, not renamable | The owner can rename. Old names stay as aliases. | Irina, 2026-12-21 |
| Owner deletes a model with its runs | No model delete. Runs are withdrawn, never erased. | Irina; PR #2381 |
| Standing = latest run plus interval | Standing = best visible run, with latest score, count and range beside it | Irina; existing board rule |
| A third party's name is ignored | A different chosen name for an existing model is rejected | Irina, 2026-12-21 |
| Solo models: no owner | Only canonical-provider solo models are system-owned. Other providers' single models are owned. | Irina, 2026-12-21 |
| Name on the recipe | Also `submit(name=...)` | Irina, 2026-12-21 |
| A fusion is "more than one model" | More than one model **call** | OME-1991 rule, agreed |

### 14.2 To confirm with Irina (rows marked FYI only inform)

| PRD text | This design | Source |
|---|---|---|
| A third party's authorship is ignored | Different credit from a non-owner is rejected. Identical credit is a no-op. | Q13, G1 |
| Kind error when the model already has metadata | Only when the submitted metadata differs from the model's | G1 |
| Metadata on the model, not the run | Except on system-owned solo models: they carry no authors, and each run keeps "run by". | Q11 |
| `client.models` | `client.leaderboards.models` (`client.models` is taken). FYI: the PRD leaves the shape to engineering. | Q18 |
| Prompts are parameters | Also for single-call runs: a custom-prompt single call is a setup of the solo model | Q24 |
| Naming policy | Applies to new names only. Names before E30 are kept. Uniqueness ignores case and treats `_`, `-` and space as equal. | Q6, Q21, Q26 |
| Provider-agnostic identity | Provider and model are separate fields. Identity = publisher/model; the provider is recorded per run. Different ID formats for the same weights need an alias entry. FYI. | Q3 |

## 15. Out of scope for v1

Claiming or transferring ownership. Model versioning and lineage. Model deletion. Name disputes beyond
uniqueness. Co-author editing. A profanity word list. Merging other people's duplicates before their
outreach replies arrive. The model and submission pages (E21).

## 16. Open items

- PR #2381 merge order: the `variant_note` column (section 4.4).
- The HubSpot sync reads run credit. The plan checks whether fusion credit should now come from the
  model.
- Irina's review of section 14.
- Who runs `backfill --apply` and `merge --apply` on prod. It needs prod database access, which is an
  operator action, probably Stephen. Filip reviews the dry-runs.
- Linear: rescope OME-2145 and OME-2121 under OME-2195, cancel OME-2140, and file one sub-issue per
  landing (`app/scoreboard`, `pkg/client-sf`).

## 17. Evidence

- Prod data: public read API, fetched 2026-12-21 (102 public boards, 1,092 runs on registered
  revisions).
- Board option counts and the outreach CSV: posted on OME-2195, 2026-12-21.
- Recount from the executed url4: `e30_rawcomp.py`, 2026-12-22.
- Code survey of `origin/main` at `18868bcdb`.
