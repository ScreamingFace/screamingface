# OME-1821 — Translate a dataset's own question ids into Case ids, with parity hashes

**Status: decisions recorded (owner, 2026-12-08: Q1-A, Q2-A, Q3-A). Awaiting owner approval
of the plan; no code before approval** (`docs/plan/2026-12-08-ome-1821-dataset-case-ids.md`).
Ticket: OME-1821 (parent OME-1294), related OME-1739. Owner ask, 2026-12-08: "Unpark, spec and
plan, then build". The ticket body holds the design (written 2026-11-04). This spec checks it
against `origin/main` at `cc3c5bcc7` (2026-12-08). Library facts were read from an installed
`inspect-ai==0.3.263` / `inspect-evals==0.20.0` (the Engine's pinned `inspect` extra).

## Problem (unchanged from the ticket)

A researcher freezes a split in dataset ids (LAB-Bench: `1355683c-…`). Our runs take Case
ids (positions 1..N, `sf.evaluate(..., cases=[...])`, OME-1739). Case Preparation drops the
dataset id, so every split costs an owner about an hour of hand mapping, and the mapping
silently goes stale after a re-import. Goal: the researcher maps their own ids in one call,
and gets two hashes per Case to check parity themselves.

## Verified against code

Case Preparation and the seal:

- `captured_case_records(task, spec, *, answered_pass=False)` —
  `apps/screamingface-engine/src/screamingface_engine_inspect/capture.py:274`. It drops the
  excluded Samples (`:307`), shrinks pictures (`:315`), then numbers the kept Samples from 1
  (`:320-332`). The Sample (with its `id`) is in scope there and nowhere later.
- `_sample_state` already reads `sample.id` (`capture.py:372`), only for the TaskState.
- `prepare_replayed_cases(spec, out, *, benchmark_key=None)` —
  `screamingface_engine_inspect/task_replay.py:276`. Order: refuse a used dir (`:316`),
  replay in a child, count check, `case_digest` check (`:327-333`), nltk data, then
  `write_provenance(out, provenance)` (`:341`) and `_write_cases(prepared, out)` (`:342`).
- The replay child writes `{"prepared": [...], "provenance": {...}}` to `result.json`
  (`task_replay.py:445-448`); the parent checks that exact shape (`:263-268`).
  `TaskReplay` is a NamedTuple `(cases, provenance)` (`:100-104`).
- `case_digest(prepared)` — `screamingface_engine_inspect/prepare.py:175`. It hashes the
  canonical JSON of the whole `PreparedCase` list, both `case` and `grading_material`
  (`:197-199`). `PreparedCase = dict[str, dict[str, Any]]` (`prepare.py:78`).
- `_write_cases(prepared, out)` — `prepare.py:2784`. Writes `targets/<id>.json`, then
  `board.json`, `cases.offsets`, and `cases.json` last as the completion marker (`:2798-2800`).
  `_refuse_used_bundle` (`:2771`) refuses an `out` that already has `cases.json` or targets.
- `prepared_case` (`prepare.py:2489`) builds `{"case": {"id", "case_id", "input"},
  "grading_material": {"target", "choices"?, "metadata"?, …}}`. `input` is always a `str`
  (`capture.py:512` `_input_text -> str`).
- Every imported Benchmark goes through Task replay: `BENCHMARKS` rows each resolve to a
  `TASK_REPLAY_CASES` entry (`screamingface_engine_inspect/benchmarks.py:9068`, `:9767-9770`).
  101 `BenchmarkSpec` rows; 317,902 Cases in all (largest: worldsense 87,048; bbq 58,492).
  LAB-Bench SeqQA: key `lab_bench_seqqa`, 600 Cases, Case Digest `b11b60d2…`
  (`prepare.py:1272-1284`).

Sidecars, and how they are written and read:

- `provenance.json`: `PROVENANCE_FILE` (`screamingface_engine/benchmarks/bundle_provenance.py:46`).
  Written by `write_provenance(out, block)` (`:165-178`), indented JSON + newline, BEFORE
  `cases.json` so an interrupted bundle never looks finished. Read back by `read_provenance`
  (`:181-185`) only in the preparer's summary. Nothing at serve time reads it.
- `board.json` and `cases.offsets`: names in `benchmarks/board_record.py:22-23`. Written by
  `_write_cases` from `encode_board`. Read at serve time by `open_board(root, read_legacy)`
  (`benchmarks/board_store.py:398`): a missing or v1 `board.json` falls back to a logged full
  read, never a refusal (owner, OME-1790 Q4). `BoardStore` (`board_store.py:119`) reads
  `cases.json` rows only; it never reads `targets/`.
- The Cases route that uses `BoardStore` is a url4 node endpoint, not a REST route:
  `install_board_cases(node, routes["cases"], _board(root), serve=…)`
  (`screamingface_engine_inspect/single_shot.py:825-830`), root = `assets / benchmark_id`
  (`:817`).

What a sidecar does not move (how I checked):

- Case Digest: computed in memory from `prepared` only (`prepare.py:197-199`), before any file
  is written. A new file in `out` cannot reach it. The dataset id must NOT go inside
  `PreparedCase`: any new key there changes the digest of all 96 sealed rows.
- Published revisions and fingerprints: the fingerprint hashes package pins, `revision_pins`
  and protocol constants (`single_shot.py:637-686`). For Task replay the pins are
  `task`, `task_args`, `case_digest`, plus optional declared fields (`benchmarks.py:9773-9807`).
  No bundle file is read. 100 of 101 rows publish a hand-set `published_revision`
  (`single_shot.py:692`). A new `TaskReplayCasesSpec` field would not move them either (fields
  join only when named in `_task_replay_pins`), but this design adds none.
  `PREPARER_REVISION = "inspect-single-shot-v1"` (`revision_inputs.py:15`) is hashed into
  every fingerprint, so it must not be bumped.
- The benchmark image: there is no content fingerprint of the image. `Dockerfile.benchmark`
  runs `python -m screamingface_engine.benchmarks.prepare --root /opt/benchmarks` (`:105`) and
  copies the whole `/opt/benchmarks` (`:115`), so a new file ships with no Dockerfile change.
  The image is rebuilt on any `src/` change (layer cache only). The images install the
  project editable from the copied `src/` tree (`Dockerfile:48-56`), so any file under `src/`
  is in both images. The wheel config lists whole package dirs
  (`pyproject.toml:145-146`, hatch `packages = [...]`); non-`.py` package data already ships
  this way and is read with `importlib.resources`
  (`local_tasks/ifeval/vendor/data/input_data.jsonl`, read at `local_tasks/ifeval/ifeval.py:120`).
- Where a build runs Case Preparation in strict mode: the PR job "Build the deployable images"
  (`.github/workflows/screamingface-engine-tests.yml`, job `image`, runs when the Engine
  changed) builds the benchmark image with
  `SCREAMINGFACE_FAIL_BENCHMARK_BUILD_ON_UNCONFIRMED_CASES=1` and
  `SCREAMINGFACE_SKIP_BENCHMARKS_NEEDING_HF_TOKEN=1` (`:404-421`, strict flag at `:417`). The token skip applies only
  to rows with `needs_hf_token=True` (`task_replay.py:307-313`, `prepare.py:2549-2587`; 8 rows:
  xstest, labbench2 picture rows, zerobench, enigmaeval…). LAB-Bench SeqQA is a public dataset
  with no `needs_hf_token` (`prepare.py:1272-1284`), so the PR build replays it in full. Strict
  mode is read in `benchmarks/prepare.py:171-197`. The dev and release workflows do not set
  the strict flag (grep: no hits), so there an unconfirmed Benchmark is skipped and the rest
  ship.
- Bundle-file tests: no test asserts the exact set of files in a bundle (searched
  `tests/` for `iterdir` / file-set asserts on bundles).

Hosted topology (the finding that changes the design, see D1):

- The control plane, which serves every `/v1/benchmarks…` REST route, runs the BASE image
  (`deploy/helm/values.yaml:23-28`): "private grading assets therefore never reach the
  client-facing process". Its pod mounts only `/tmp` and world config
  (`deploy/helm/templates/deployment.yaml:184-194`).
- `/opt/benchmarks` exists only in the `-benchmark` image the runner pool runs
  (`values.yaml:915-924`, `templates/_helpers.tpl:79-83`).
- No control-plane module reads a bundle today (`rest/`, `catalog`, `app.py`: no
  `cases.json` / `open_board` use).
- Local mode (`screamingface-engine serve --local`) runs both halves in one process with the assets
  root from `URL4_BENCHMARK_ASSETS` (`benchmarks/registry.py:15-23`, `local.py:170-183`).

Engine REST and layering:

- `rest/benchmarks.py` has `GET /v1/benchmarks`, `GET /v1/benchmarks/{id}`, and
  `POST /v1/benchmarks/{id}/selection` (`:99-141`, OME-1739). Errors are `ProblemException`
  (404 "Unknown benchmark", 422 "Invalid benchmark selection").
- `MAX_SELECTED_CASE_IDS = 1000` — `screamingface_engine/benchmarks/selection.py:31`.
- Core `Benchmark` (`benchmarks/definition.py:264`) already carries a callable port field,
  `install: BenchmarkInstaller = _no_routes` (`:282`), set by the plugin.
- Plugins load through the entry point `screamingface_engine.benchmark_deployments`
  (`apps/screamingface-engine/pyproject.toml:136-139`); core never names a plugin. No module
  under `src/screamingface_engine/` imports `screamingface_engine_inspect` (grep, 0 hits).
- `.claude/scripts/check_layering.py`: `rest` is control plane (`CONTROL_PLANE`, `:78`);
  `benchmarks` is a shared leaf (`registry.py:74` says so). So `rest` → `benchmarks.*` is
  allowed; `benchmarks` → `rest`/`world` is not.

SDK:

- `sf.benchmarks` module: `list()`, `get()` only — `packages/screamingface/src/screamingface/benchmarks.py`.
- `Benchmarks` / `AsyncBenchmarks` — `src/screamingface/_engine/catalog.py:74`, `:139`. Built
  with a GET callable only: `client.py:144` and `:1027`. The clients also have
  `_http_request(method, path, *, json)` (`client.py:902`, async `:1536`).
- The OME-1739 POST lives in `_engine/benchmark.py` (`BenchmarkResources.load`, `:24-58`).
  A plain 404 from an Engine without the route becomes `EngineCapabilityError`
  `engine_cannot_select_cases` (`:140-160`); `_unknown_benchmark(response)` (`:182`) tells it
  apart from "not installed".
- SDK cap: `MAX_SELECTED_CASES = 1_000` — `src/screamingface/_evaluation/case_selection.py:32`.
  The cap conformance test is `packages/screamingface/tests/unit/test_case_selection_cap_conformance.py`.
  It parses the Engine's `selection.py` with `ast` (never imports the app) and skips only when
  the Engine app is absent.
- `cases=` runs: `selected_cases(cases, limit)` (`case_selection.py:35`), used at
  `_evaluation/runner.py:181`.
- Result dataclasses live in `src/screamingface/discovery.py` (`Benchmark` at `:367`).

Dataset ids in inspect:

- `Sample.id` is `int | str | None`. `auto_id=True` numbers Samples 1..N in load order
  (`inspect_ai/dataset/_util.py:107-118`); `hf_dataset` keeps those ids across its shuffle
  (`_sources/hf.py:236-276`).
- LAB-Bench sets `id=record["id"]` (`inspect_evals/lab_bench/record_to_sample_helpers.py:23`).
- The importer already refuses two Samples with one non-None id
  (`import_replay.py:650-656`, R4) and already sends `sample_ids` back from its child
  (`:464-468`). The image-side child does not.

## Differs from the ticket

1. **The hosted lookup cannot read a bundle file.** The ticket's route reads `case_ids.json`
   "beside the sealed questions" in "the benchmark image of the current deploy". REST runs on
   the control plane, which has no `/opt/benchmarks`. As written, the route works only in local
   mode. Resolved by D1.
2. **The prompt hash cannot be computed at lookup time on the hosted Engine** (no `cases.json`
   there either). The hashes must be computed at Case Preparation and stored with the ids.
3. **Choice order is not read through `BoardStore`.** `choices` live in the private
   `targets/<id>.json` (`grading_material`), not in `cases.json`. At Case Preparation the
   choices are in memory (`record["grading_material"].get("choices")`, `capture.py:324`), so
   the hash is taken there. No serve-time read of `targets/`.
4. **`captured_case_records` keeps its signature.** It has two callers (`task_replay.py:441`,
   `import_replay.py:459`). The plan adds a sibling that returns the ids beside the records, and
   keeps `captured_case_records` as a thin wrapper.
5. **The dataset ids travel from the child in a new `result.json` key** (`sample_ids`, the same
   name the import child uses), not inside `PreparedCase` (digest, see above).
6. **Hand-built Benchmarks: only MedXpertQA is left.** contracteval, draco, gdpval-text,
   healthbench-*, ifeval are now Task-replay rows (local Tasks, OME-1513); `spine` and
   `ensemble` are not Benchmark ids today ("spine" is the hand-built serving module
   `benchmarks/shared_grading/serving.py`; `benchmarks/ensemble/` is a policy package). `medxpert/definition.py` is the one hand-built definition; it is refused by name.
7. **Benchmark ids carry the `inspect-` prefix.** The SDK call takes the Engine id:
   `sf.benchmarks.case_ids("inspect-lab_bench_seqqa", dataset_ids=[...])`
   (`single_shot.py:388-394`). The ticket's `"lab_bench_seqqa"` is the row key.
8. **The "seal" the route compares is not on core `Benchmark`.** Core knows `revision` and
   `case_count`, not `case_digest`. The plugin binds the seal into the lookup port (plan).
9. **Duplicate ids are already refused at import** (R4), so "ids that repeat" can only reach a
   row sealed before R4. The check stays as a backstop.
10. **The local re-prepare command** in the ticket's "Known limitations" is right
    (`benchmarks/prepare.py:41-58`, `--root`, `--bundle`). With the committed table (D1) it is no
    longer needed for the lookup.
11. **The table the route reads is committed in the package, not read from the bundle** (D1).
    Case Preparation still writes the bundle copy at every build, to compare against.

## Design (decisions D1-D3 applied)

One file format, owned by core, written by the plugin:

- New core module `screamingface_engine/benchmarks/case_ids.py` (shared leaf): the schema
  `screamingface.case-ids.v1`, the two hash functions, the codec, and the refusal reasons.
  File body:
  `{"schema", "benchmark_key", "case_digest", "case_count", "id_kind", "parity", "rows"}`;
  each row `{"case_id", "dataset_id", "prompt_sha256", "choice_order_sha256"}`.
  `id_kind` is `dataset`, `positional` or `repeated`; `rows` is empty unless `dataset`.
  `parity` is `screamingface.case-parity.v1`, the name of the hash definition.
- Hashes (one definition, bound to the SDK by a conformance test):
  - `prompt_sha256` = sha256 of the UTF-8 bytes of the Case's `input` string as sealed in
    `cases.json` (D3). On a row with `candidate_input_envelope`, the Cases route serves that
    input wrapped in a JSON message envelope, so the served bytes differ from what is hashed.
    The route docs and the SDK docstring say so.
  - `choice_order_sha256` = sha256 of `json.dumps(choices, ensure_ascii=False,
    separators=(",", ":"))` UTF-8; `null` when the Case has no choices.
  - The answer key is never hashed by the Engine.
- Case Preparation (plugin): capture returns `str(sample.id)` per kept Case beside the
  records. The child adds `sample_ids` to `result.json`. After the digest check passes,
  `write_case_ids(prepared, sample_ids, out, spec, key)` writes `case_ids.json` before
  `cases.json` (as `provenance.json` is). A skipped Benchmark writes none.
- `id_kind` rule (D2): `positional` when any id is `None`, or when every raw id is an `int`
  and the set is exactly `1..yielded` (inspect's `auto_id`); `repeated` when two kept ids are
  equal; else `dataset`.
- Lookup port: optional field on core `Benchmark`, `case_ids: CaseIdSource | None = None`
  (a `Protocol` in `case_ids.py`), like `install`. Unset (MedXpertQA) → 409 by name.
- Committed table (D1): `src/screamingface_engine_inspect/case_ids/<key>.json`, one per
  Benchmark, added when a researcher asks (SeqQA first). The plugin's source reads it with
  `importlib.resources`; the control plane and local mode read the same file. A Task-replay
  Benchmark with no committed file → 409 "no dataset-id table for <id> yet".
- Stale guards: offline, a unit test checks each committed file's `case_digest` and
  `case_count` against its row. At build, Case Preparation compares the table it just built
  with the committed one; a mismatch adds `CASE_IDS_MISMATCH_KEY` to the summary, and every
  build (PR, dev, release) fails naming the Benchmark (D4). The bundle's Cases are still
  written; unconfirmed Cases stay strict-only. At serve time, an Engine that holds the
  Benchmark's prepared bundle answers the lookup only when the bundle's own `case_ids.json`
  equals the committed table (compared parsed, not as bytes), else 409 (D4).
- Route: `POST /v1/benchmarks/{id}/case-ids`, body `{"dataset_ids": [str, …]}`, 1..1,000
  distinct non-empty strings (cap reuses `MAX_SELECTED_CASE_IDS`). Answer, in request order:
  `{"object": "list", "benchmark": id, "revision", "case_digest", "parity", "data": [rows]}`.
  Refusals: 404 unknown Benchmark; 422 bad body, or unknown ids (all named; an id the row's
  `excluded_sample_ids` dropped is named as excluded); 409 no table, `positional`,
  `repeated`, a table whose `case_digest` differs from the row's, or (on an Engine holding the
  bundle) a committed table the bundle's own table disagrees with. No ETag; a POST answer.
- Owner tool `apps/screamingface-engine/scripts/map_dataset_ids.py`: reads a prepared local
  bundle, maps ids, checks the table, prints the answer-key hash. Never an API.
- SDK (PR 2): `sf.benchmarks.case_ids(benchmark, dataset_ids=[...])` and
  `Client/AsyncClient.benchmarks.case_ids`, returning `tuple[CaseIdMapping, ...]`.
  Door check before sending (non-empty `str`, distinct, ≤ 1,000). 404 without problem body →
  `EngineCapabilityError` `engine_cannot_map_dataset_ids`; 409/422 → `PlanningError` with the
  Engine's detail. Refuses an unknown `parity` value.

Out of scope: the 1,000-id cap and `cases=` runs (unchanged; the mapping feeds them),
MedXpertQA, the answer-key hash as an API, backfilling every Benchmark (PR 1 commits SeqQA only).

## Decisions (owner, 2026-12-08)

Answered in the orchestrating session's quiz.

- **D1 (Q1 = A) — commit the table in the package.** One JSON per Benchmark under the inspect
  plugin's package data, added when a researcher asks, SeqQA first. A unit test checks the
  seal offline. The image build fails by name on a mismatch (strict mode, the PR image job).
  Not taken: an init container copying bundle files into the control plane (B); local-only (C).
- **D2 (Q2 = A) — detect positional ids.** Any missing id, or ids that are exactly the integers
  1..N, mark the Benchmark positional; it is refused by name. Not taken: a per-row field (B),
  or both (C).
- **D3 (Q3 = A) — `prompt_sha256` hashes the Case input as sealed in `cases.json`.** It can
  differ from the served bytes on rows with a message envelope (`candidate_input_envelope`);
  the docs say so. Not taken: hashing the served bytes (B).

## Decision (owner, 2026-12-09)

- **D4 — a dataset-id table mismatch fails every build, and the lookup refuses it.** Chosen:
  "Fail all builds + refuse in lookup". Trigger: PR #2327 review finding 2 — the Case Digest
  does not cover dataset ids, so in a same-digest id swap the build saw the drift but only a
  strict build failed, and the lookup still served the old Case id. Now an id-table mismatch
  fails dev and release builds too (unconfirmed Cases stay strict-only), and any Engine that
  holds a bundle answers 409 when the bundle's table differs from the committed one; Cases
  keep serving. This reverses D1's "dev/release log it" for the id table only. The order
  of image pushes is D5.
- **D5 — a deployable control-plane tag exists only after its benchmark image built.** Chosen:
  "Gate it in the workflows". Trigger: PR #2327 review 2 — the hosted control plane holds no
  bundle, so it answers from the committed table and cannot run D4's bundle check; the
  benchmark build is the only place a stale table is caught. The dev and release workflows now
  push the control-plane image under a staging tag (`build-…`, GHCR only), build the benchmark
  image from it, and add `main-<sha>` / the version / `latest` in a `promote` job that needs
  the benchmark build. Cost: the control-plane tag appears later by the length of the
  benchmark build. Assumed, not checked: the deployment automation does not select `build-*`.

## Known limitations

- Only Task-replay Benchmarks with real, unique ids can be mapped. MedXpertQA and positional
  rows are refused by name.
- A Benchmark is mappable only after its table is committed (D1).
- The answer-key hash stays an owner command.
