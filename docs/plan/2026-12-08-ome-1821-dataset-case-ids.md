# OME-1821 — Plan: dataset ids to Case ids, with parity hashes

Spec: `docs/spec/2026-12-08-ome-1821-dataset-case-ids.md`.
**Status: PR 1 (Engine) approved by the owner on 2026-12-08 and built (local branch, not pushed).**
Decisions applied (owner, 2026-12-08; spec section "Decisions"): D1 commit the table in the
package, D2 detect positional ids, D3 `prompt_sha256` hashes the input as sealed in `cases.json`.

Two PRs, in order, one ticket (as OME-1739):

1. **PR 1 — Engine** (`apps/screamingface-engine`): the table, the lookup route, the owner script.
2. **PR 2 — SDK** (`packages/screamingface`): the call, the result type, the conformance test.
   Opened only after PR 1 is merged and deployed, and the route is checked on the hosted Engine.

No stacked PRs: PR 2 branches from `origin/main` after PR 1 lands. Tests first in both.
Existing test files are append-only (`.claude/scripts/approved_test_changes.py`); this plan
adds new test files only and edits no existing test.

## PR 1 — Engine

Paths below are under `apps/screamingface-engine/`.

### Files

Core (shared leaf, no plugin import):

- `src/screamingface_engine/benchmarks/case_ids.py` (new):
  - `CASE_IDS_FILE = "case_ids.json"`, `CASE_IDS_SCHEMA = "screamingface.case-ids.v1"`,
    `CASE_PARITY = "screamingface.case-parity.v1"`.
  - `prompt_sha256(input_text: str) -> str`; `choice_order_sha256(choices: list[str] | None) -> str | None`.
  - `IdKind = Literal["dataset", "positional", "repeated"]`.
  - `CaseIdRow`, `CaseIdTable` (frozen dataclasses); `encode_case_ids(table) -> bytes`
    (indented JSON + newline, like `write_provenance`); `decode_case_ids(raw: bytes) -> CaseIdTable`
    (strict: schema, types, rows numbered 1..N in order, ids distinct when `dataset`).
  - `CaseIdSource` (`Protocol`): `def table(self) -> CaseIdTable | None` plus
    `case_digest: str` and `excluded_ids: frozenset[str]`.
  - `CaseIdRefusal(Exception)` with `status` (409/422) and a one-line reason;
    `map_dataset_ids(source, dataset_ids) -> list[CaseIdRow]` (all lookups and refusals).
- `src/screamingface_engine/benchmarks/definition.py`: add `case_ids: CaseIdSource | None = None`
  to `Benchmark` (after `install`). Not in `catalog_entry()` / `_metadata()`.
- `src/screamingface_engine/rest/benchmarks.py`: `POST /v1/benchmarks/{benchmark_id}/case-ids`,
  OpenAPI body like `_SELECTION_BODY`, cap = `MAX_SELECTED_CASE_IDS`. Answers
  `JSONResponse`, no ETag.

Plugin (`screamingface_engine_inspect`):

- `capture.py`: new `captured_cases_with_ids(task, spec, *, answered_pass=False) ->
  tuple[list[PreparedCase], list[str | None], IdKind]`. `captured_case_records` becomes a
  wrapper returning the first item, so `import_replay.py` is untouched. The `IdKind` rule
  (D2) needs the raw `Sample.id` types and `yielded = len(task.dataset)`, both here.
- `task_replay.py`: the child writes `"sample_ids"` and `"id_kind"` beside `"prepared"`;
  the parent's shape check accepts them (and a result without them, for safety);
  `TaskReplay` gains `sample_ids` and `id_kind` with defaults. In `prepare_replayed_cases`,
  after the digest check: `write_case_ids(...)` before `write_provenance` / `_write_cases`;
  then compare with the committed table (below). A mismatch adds
  `CASE_IDS_MISMATCH_KEY` to the summary with the reason.
- `prepare.py`: `write_case_ids(prepared, sample_ids, id_kind, out, *, spec, benchmark_key)`
  beside `_write_cases`; builds the rows with the two core hash functions.
  `_refuse_used_bundle` also refuses an `out` holding `case_ids.json`.
- `case_id_files.py` (new): `CommittedCaseIds(key, case_digest, excluded_ids)` implements
  `CaseIdSource`, reading `case_ids/<key>.json` with `importlib.resources` (as
  `local_tasks/ifeval/ifeval.py:120` reads its vendored `.jsonl`), cached, `None` when absent.
- `case_ids/__init__.py` (new, empty): makes the data dir a regular package for
  `importlib.resources.files("screamingface_engine_inspect.case_ids")`.
- `case_ids/lab_bench_seqqa.json` (new, data): the first committed table, 600 rows. Generated
  by the script below from a local prepare; reviewed in the PR.
- `single_shot.py`: `single_shot_benchmark(..., case_ids=None)` passes it to `Benchmark`.
- `benchmarks.py`: the row factory passes
  `CommittedCaseIds(spec.key, cases_spec.case_digest, frozenset(cases_spec.excluded_sample_ids or ()))`.
  Not added to `revision_pins`.
- `src/screamingface_engine/benchmarks/prepare.py` (the CLI): `_fail_benchmark_build_on_unconfirmed_cases`
  (`:176`) also lists every bundle whose summary has `CASE_IDS_MISMATCH_KEY` and fails, naming
  each. Strict mode is the PR image job; dev and release builds log the mismatch and still serve
  the Benchmark (its Cases are sealed by the digest either way). Superseded 2026-12-09 (spec
  D4): a mismatch fails every build, and an Engine holding the bundle refuses the lookup.

Owner tool and docs:

- `scripts/map_dataset_ids.py` (new): `--bundle <dir> --ids <file>` prints the mapping and
  both hashes; `--answer-hash` adds the answer-key hash from `targets/` (owner only);
  `--commit <key>` checks the bundle's `case_ids.json` (schema, digest equals the row's) and
  copies it into `src/screamingface_engine_inspect/case_ids/<key>.json`. Writes nothing else.
- `justfile` (Engine): recipe `map-dataset-ids`.
- `docs/adding-an-imported-benchmark.md`: a short "Dataset ids" section (how to commit a
  table, what a mismatch means, and that `prompt_sha256` hashes the input as sealed in
  `cases.json`, which differs from the served bytes on `candidate_input_envelope` rows).
- Route docstring and OpenAPI summary: the same envelope note.
- `CHANGELOG.md` (Engine): one entry.

### Tests (RED first, in this order)

Engine unit lane (extra-less; `tests/unit/`):

1. `tests/unit/test_case_ids_record.py`
   - golden vectors: `prompt_sha256("What is 2+2?")` and `choice_order_sha256(["4","5"])` equal
     pinned hex; `choice_order_sha256(None) is None`; non-ASCII input hashes its UTF-8 bytes.
   - encode/decode round trip; decode refuses a wrong schema, a row out of order, a repeated id
     under `dataset`, rows under `positional`, a non-string id.
2. `tests/unit/test_benchmark_case_ids_route.py` (a FastAPI app with a stub `CaseIdSource`):
   - 200, rows in request order, `parity`, `case_digest`, `revision`.
   - 404 unknown Benchmark; 409 no source (MedXpertQA shape); 409 `positional`; 409
     `repeated`; 409 table digest differs from the row's.
   - 422: not JSON, extra keys, empty list, 1,001 ids, a repeated id, an empty string, a
     non-string; unknown ids are all named; an excluded id is named as excluded.
   - No `ETag`; `GET /v1/benchmarks` body bytes are unchanged by the new `Benchmark` field.
3. `tests/unit/test_map_dataset_ids_script.py`: on a temp bundle, the script maps, refuses an
   unknown id, prints the answer hash only with `--answer-hash`, and `--commit` refuses a
   digest that is not the row's. Loaded with `spec_from_file_location`, as
   `tests/unit/test_parity_gate_check.py` does.

Inspect lane (`tests/unit/inspect/`, module-level `importorskip` only):

4. `tests/unit/inspect/test_case_ids_capture.py` (local stand-in Tasks, no network):
   - string ids → `dataset`, ids in Case order, after `excluded_sample_ids` are dropped;
   - a `None` id → `positional`; `auto_id=True` ints 1..N → `positional`; string ids "1".."N"
     → `dataset`; two equal ids → `repeated`;
   - `captured_case_records` returns the same records as before (wrapper).
5. `tests/unit/inspect/test_case_ids_prepare.py` (child replay faked as existing tests do):
   - `case_ids.json` is written, and before `cases.json`;
   - the summary's `case_digest`, `board.json`, `cases.json`, `targets/` and `provenance.json`
     bytes are identical with and without the new file (the seal does not move);
   - a skipped Benchmark writes no `case_ids.json`; a used `out` with only `case_ids.json` is
     refused;
   - a table that differs from the committed one sets `CASE_IDS_MISMATCH_KEY`;
   - a child result without `sample_ids` still prepares (no table, no crash).
6. `tests/unit/inspect/test_committed_case_ids.py`:
   - every file in `case_ids/` decodes, names an existing row, and its `case_digest` and
     `case_count` equal that row's (offline stale guard);
   - `inspect-lab_bench_seqqa` has a source; the route maps one known SeqQA id to its Case
     (value from the committed table, checked against the hand map of 2026-11-04, see below);
   - non-empty guard: at least one committed file.

Fingerprint and revision proof: `tests/unit/inspect/test_benchmark_fingerprints.py` and the
board-revision fixture tests run unchanged and stay green. No edit to them.

### CI lanes

- `.github/workflows/screamingface-engine-tests.yml`, job steps "Check layering", "Run unit
  tests with aggregate coverage" (files 1-3; 80% floor) and "Run the inspect suites with the
  inspect extra" (files 4-6, `-rs`, fails on "could not import" / "no tests ran").
- `tests/unit/test_inspect_suite_location.py` keeps inspect-importing tests under
  `tests/unit/inspect/`.
- "Build the deployable images" (job `image`, runs when the Engine changed) builds the
  benchmark image in strict mode (`SCREAMINGFACE_FAIL_BENCHMARK_BUILD_ON_UNCONFIRMED_CASES=1`,
  `.github/workflows/screamingface-engine-tests.yml:417`). The HF-token skip there applies only
  to the 8 `needs_hf_token=True` rows; SeqQA is public, so the PR build replays it in full and
  the committed-table comparison runs on the PR itself. A mismatch fails this job by name.

### Gates (local, before asking to merge)

- Engine stack gates in `.claude/sdlc.local.md` (ruff, format, pyright, `check_layering.py`,
  pytest with coverage) and `uv run --extra inspect pytest -q -rs tests/unit/inspect`.
- One local prepare of SeqQA: `uv run --extra benchmarks python -m
  screamingface_engine.benchmarks.prepare --root <tmp> --bundle inspect-lab_bench_seqqa`
  (public Hub download, no model calls). Then `just engine map-dataset-ids --commit
  lab_bench_seqqa`. Check 10 ids against the 2026-11-04 hand map if the owner can share it;
  otherwise against the raw dataset rows.
- `screamingface-engine serve --local` with `URL4_BENCHMARK_ASSETS` set to that root: `POST /v1/benchmarks/inspect-lab_bench_seqqa/case-ids`
  answers 200; `inspect-medxpert…` answers 409.

### Landing

- Before merge: the PR `image` job is green, and its log shows the SeqQA summary with no
  `CASE_IDS_MISMATCH_KEY`.
- After merge: call the route on the dev Engine. Then release, and call it on the hosted
  Engine. Only then open PR 2.

### Size (estimate)

- `src/`: 10 files (4 new incl. the empty `case_ids/__init__.py`, 6 changed), about 650 lines.
- `scripts/map_dataset_ids.py` + justfile: about 200 lines.
- Tests: 6 new files, about 750 lines.
- Data: `case_ids/lab_bench_seqqa.json`, 3,605 lines indented, about 169 KB (computed on 600
  synthetic rows with UUID ids; one-row-per-line would be about 144 KB).
- Docs + changelog: about 40 lines.

## PR 2 — SDK

Paths below are under `packages/screamingface/`.

### Files

- `src/screamingface/discovery.py`: `CaseIdMapping` (frozen): `dataset_id: str`,
  `case_id: int`, `prompt_sha256: str`, `choice_order_sha256: str | None`; validated in
  `__post_init__` (64 lowercase hex, `case_id >= 1`).
- `src/screamingface/_engine/case_ids.py` (new): `CASE_PARITY = "screamingface.case-parity.v1"`
  (a copy of the Engine's, bound by test), `door_check(dataset_ids) -> list[str]`, request path,
  decode (refuses another `parity`, a row count or order that does not match the request),
  error mapping: plain 404 → `EngineCapabilityError("engine_cannot_map_dataset_ids")`, problem
  404 → `PlanningError("unknown_benchmark")`, 409 → `PlanningError("dataset_ids_unavailable")`,
  422 → `PlanningError("invalid_dataset_ids")`, each with the Engine's detail.
- `src/screamingface/_engine/catalog.py`: `Benchmarks.case_ids(benchmark_id, *, dataset_ids)`
  and the async twin; the constructors also take the request callable.
- `src/screamingface/client.py`: pass `self._http_request` to `Benchmarks` / `AsyncBenchmarks`
  (`:144`, `:1027`).
- `src/screamingface/benchmarks.py`: module function `case_ids(benchmark_id, *, dataset_ids)`.
- `src/screamingface/__init__.py`: export `CaseIdMapping` beside `BenchmarkInfo` / `ModelInfo`
  (`:78-81`, `__all__` `:175`).
- Docs: the SDK's benchmarks page (one example: map a split, then `sf.evaluate(..., cases=…)`,
  and how to recompute both hashes); `CHANGELOG.md`.

### Tests (RED first)

1. `tests/unit/test_case_parity_conformance.py`: parses the Engine's
   `benchmarks/case_ids.py` with `ast`, as `test_case_selection_cap_conformance.py` does;
   asserts `CASE_PARITY` and `CASE_IDS_SCHEMA` strings match, and that the SDK docstring's
   golden vectors equal the Engine test's pinned hex (copied literals; both sides pin the same
   two values). Skips only when the Engine app is absent.
2. `tests/test_benchmark_case_ids.py` (`httpx.MockTransport`, sync and async):
   - happy path returns `CaseIdMapping` rows in request order;
   - each Engine refusal maps to its error code; a plain 404 is the capability error;
   - a response for other ids, another order, or another `parity` is refused.
3. `tests/test_benchmark_case_ids_door.py`: empty list, a non-string, an empty string, a
   repeated id, 1,001 ids, a bare string instead of a list — all refused before any request
   (transport asserts no call).

### CI lanes

- `.github/workflows/screamingface-tests.yml`, "Test and coverage" (95% floor), plus lint,
  format, typecheck. The conformance test runs there because the monorepo checkout has the
  Engine app.
- Live check after PR 2 merges: one call against the hosted Engine from a notebook.

### Size (estimate)

- `src/`: 6 files (1 new, 5 changed), about 300 lines.
- Tests: 3 new files, about 400 lines.
- Docs + changelog: about 40 lines.

## Not verified

- That production runs from `apps/screamingface-engine/deploy/helm` with the base image on the
  control plane. Only the chart was read, not the live cluster.
- That a built wheel contains `case_ids/*.json`. The images use an editable install from the
  copied `src/` (`Dockerfile:48-55`), so the images are covered; the wheel relies on hatch's
  default of including every file in the listed package dirs (`pyproject.toml:145-146`), not
  built or inspected.
- Whether the PR `image` job is a required check on `main`. Branch protection was not read.
- The real SeqQA ids, both hashes and the table size: no replay or prepare was run. The size
  is computed on synthetic rows.
- That the import child and the image-side child see the same raw `Sample.id` types for every
  row.
- How many of the 101 rows D2 marks positional (the ticket names vimgolf and livebench; not
  counted).
- The 2026-11-04 hand map was not available; the plan falls back to the raw dataset rows.
- No tests, gates or `check_layering.py` were run (docs only).

## Rollback

- PR 1: revert. No revision, digest or bundle file the runners read changes, so a revert
  touches no published score.
- PR 2: revert; nothing else depends on it.
