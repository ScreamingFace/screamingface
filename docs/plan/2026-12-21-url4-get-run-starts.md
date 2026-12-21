# Plan: url4 recipes go through GET (Run-bound starts)

Status: APPROVED. The owner approved it on 2026-12-21.

Spec (approved 2026-12-21): `docs/spec/2026-12-21-url4-get-run-starts.md`. Issue: `OME-2220` (this docs PR; PR 2 is `OME-2221`); the
sub-issues are filed under the E5 epic `OME-1294` when each PR opens. `OME-2214` closes with PR 2.

## Shape

One docs PR, then three code PRs. Each code PR has atomic commits, and each commit passes its tests.

| PR | Landing | Units | Depends on |
|---|---|---|---|
| 1 | docs | the spec and this plan | — |
| 2 | `screamingface-engine` | S1: the Case id list, one copy | — |
| 3 | `screamingface-engine` | E1 to E4: Run-bound starts and the hard cut | — |
| 4 | `screamingface` (Client) | C1 to C3 | PR 3 on the dev Engine |

- **Order.** PR 2 can merge and deploy at any time. PR 3 and PR 4 go out on the same day, the
  Engine first (spec §5).
- **Per PR:** its own worktree from `origin/main`, its own ledger in `docs/work/`, RED first, the
  gates with `UV_PYTHON=3.13`, a self-review, the ledger's outcome before the PR opens.
- **Tests that exist and must change** need the owner's approval record
  (`.claude/test-change-approvals/OME-N.json`) before the push. Each unit below lists the files.

Engine paths are under `apps/screamingface-engine/src/screamingface_engine/`; Engine tests under
`apps/screamingface-engine/tests/unit/`. Client paths are under
`packages/screamingface/src/screamingface/`; Client tests under `packages/screamingface/tests/`.

## PR 2: the Case id list, one copy (S1)

Spec R11 to R14. The handlers and the parser do not change.

- `benchmarks/protocol.py`:
  - New constant `CASE_SELECTION_BINDING = "case_selection"`.
  - New `selection_text(selection: CaseSelection) -> str`: the count for Cases 1 to N
    (`selection.is_prefix`), else `"$case_selection"`.
  - The three writers use it: the Cases step (`:319`), the aggregate intent (`:338`) and
    `early_result` (`:376`).
  - `build_evaluation_protocol`: for an id list, the outer `expr` (the one that holds
    `case_evaluations` and `result`) gets a first source
    `src(text(str(selection)), name=CASE_SELECTION_BINDING, weight=0.0)`. For a count it gets
    nothing, so a `limit=N` recipe keeps its bytes.
- `benchmarks/selection.py`: correct the comment at `:27-30` (one copy; 7 or 8 URL bytes for each
  id; the limit of 16,384 bytes). No code change.
- The two builders that call these functions need no change: `screamingface_engine_inspect/
  single_shot.py:922` and `benchmarks/medxpert/definition.py:243` pass the selection through.

Tests, new file `test_case_selection_single_copy.py`:
- The recipe for `[3,17,42]` holds the text `[3,17,42]` one time, for the single-shot builder and
  for MedXpert.
- Through the in-process runner, the Cases route, the early-result route and the aggregate route
  receive `[3,17,42]`, `<position>:[3,17,42]` and `aggregate:[3,17,42]`.
- A `limit=N` recipe is equal, byte for byte, to the one built at the base commit (a stored copy).
- A recipe with the list three times (the shape of today, a stored copy) runs and grades the same
  Cases.
- 1,000 five-digit ids on a single-shot recipe, and 1,000 four-digit ids on MedXpert, give a
  `GET /?q=` target below 16,384 bytes with a Candidate of 3,000 bytes.

Tests that exist and pin the three copies (approval needed if they change):
`test_case_selection_ids.py`, `test_selected_case_routes.py`, `test_benchmark_selection_route.py`.

## PR 3: Run-bound starts (Engine)

### E1. Storage and driver

Nothing reaches the new code yet. `POST /runs` still sends starts, so today's path is unchanged.

- `runs/records.py`:
  - `StopReason` and `STOP_REASONS` gain `"incomplete"` (10 characters; the column holds 16, so
    no migration).
  - `RunSpec._check_starts`: remove the rule "detach needs every Candidate's start".
  - New errors beside `ClientKeyConflict`: `StartConflict`, `RunStopped`, `CandidateUnknown`.
- `runs/registry.py` (the port) and `runs/store.py`: new
  `store_start(owner, run_id, candidate: int, start: CandidateStart) -> bool`.
  - One transaction. The write is guarded on: the Run is the owner's, has no stop reason and is
    live; the Candidate is `pending` and has no start.
  - It returns `True` when it stored, `False` when an equal start was there (spec G6).
  - It raises `RunNotFound`, `CandidateUnknown`, `RunStopped` or `StartConflict`.
  - It moves `last_activity_at`.
- `runs/store.py`:
  - `_deadline`: a Run with no starts gets the same deadline as one with starts (spec R7).
  - `_by_client_key`: compare the benchmark, the Case count, the names, `detached` and the
    deadline. Starts are no longer part of the comparison.
- `runs/store_driver.py`:
  - `_due`: a Run is driven only when no Candidate has a NULL start (spec R5).
  - `pending_starts`: the same guard, after the Run is read. An incomplete Run gives no start.
  - `due_runs`: `DueRun` gains `incomplete: bool`, true when a Candidate has no start and the Run
    is older than the collect time.
- `runs/driver.py` `_stop_due`: an incomplete Run is stopped with `"incomplete"`, before the
  deadline rule. `stop` already settles an unbound `pending` Candidate as `stopped`.
- `config.py`: `run_start_collect_s: float = 120.0`; `runs/wiring.py` passes it to the store.
- `runs/state.py`: no change. A stop that is not `canceled` reads `interrupted`.
- `settle_startless` and its 1,800 s sweep stay as they are, for rows that exist.

Tests, on SQLite and Postgres through `run_registry_support.py`, new file
`test_run_registry_store_start.py`:
- `store_start` stores the url4 and each flag; the same start again returns `False` and writes
  nothing; a different start raises `StartConflict`.
- Another owner's Run and an unknown Run raise `RunNotFound`; a bad index raises
  `CandidateUnknown`; a stopped Run raises `RunStopped`.
- Two `store_start` calls at the same time for one Candidate: one stores, and the other gets
  `False` or `StartConflict` by its content.
- A names-only Run, attached or detached, gets its deadline at registration.
- `pending_starts` gives nothing while one start is missing, and the full plan after the last one.
- A Run with a missing start after 120 s is `incomplete` in `due_runs`; the tick stops it; it
  reads `interrupted`; its Candidates are `stopped`; a later `store_start` raises `RunStopped`.
- A repeated `client_key` with the same names returns the first Run; other names give the conflict.

### E2. The Run-bound start on `GET /`

- New `rest/runs_start.py` (the P1 file of this name was removed in `718c8b3fb`):
  - `RUN_HEADER = "X-SF-Run"`, `CANDIDATE_HEADER = "X-SF-Run-Candidate"`.
  - `run_binding(headers) -> tuple[str, int] | None`: `None` with no Run header; 400
    `malformed_header` for one header only, a header two times, or an index that is not a number.
  - `async accept_run_start(request, q, x_answer_seed, x_capture, x_replay_frozen_copy,
    cache_control) -> Response`: the checks of spec R2 in that order, then `store_start`, then
    `run_drivers.wake()`, then 202 `{run_id, index, state: "pending"}` with the private headers.
  - The refusals of spec §4.1, from the errors of E1.
  - One log line: the Run id, the index, the target's size, stored or repeated. Never the recipe.
- `auth/dependencies.py`: new dependency `StartClaims`. It returns `None` when a Run header is
  present, else the result of `verified_claims`. So a Run-bound start needs no capability token.
- `rest/routes.py`:
  - `start_run` takes `claims: StartClaims`. With `None` it returns
    `await accept_run_start(...)` as its first step. The rest of the function does not change.
  - `_refuse_oversized_target`, `_require_q`, `_parse_answer_seed`, `_parse_frozen_copy_mode` and
    the `Cache-Control` reader are used by `runs_start.py`. They are not copied (spec R3).
  - The OpenAPI text of `GET /` names the two headers and the 202, 404 and 409 answers.
- Identity and Runs off come from `rest/runs_boundary.py` (`request_owner`, `request_registry`).

Tests, new file `test_runs_start_route.py`:
- A start stores the url4, the seed, capture, the cache flag and the frozen copy id; answers 202;
  wakes the driver.
- Each refusal of spec §4.1 with its status and code, and each one writes nothing.
- A target of 16,384 bytes is accepted; 16,385 bytes answers 414.
- No capability token is needed with the Run headers; without them the route needs its token, and
  answers 428 and 414 as before (the tests that exist for the raw route stay green, unchanged).
- The same start two times gives 202 two times and one execution, end to end with the driver.
- The driver starts nothing after 2 of 3 starts, and starts 3 Candidates after the third.

### E3. `POST /runs` with names, and the hard cut

- `rest/runs_wire.py`: `RunCreate.candidates: list[str]`. `StartBody` leaves the request model; it
  stays only where an answer uses `StartBody.of`.
- `rest/runs_boundary.py`: the body gate answers 422 `url4_in_body` when an item of `candidates`
  is not a string, before the model is read. The `detail` is: "This SF Engine takes a recipe only
  on GET /?q=. Upgrade the screamingface package to version <X> or later." `<X>` is one constant,
  set when PR 4's version is known.
- `rest/runs.py` `_spec`: no starts; `detach` and `deadline_s` as today.
- The route's text and its OpenAPI body drop the url4 fields and the 512 KiB rule.

Tests, in a new file `test_runs_create_names.py`:
- A names-only body registers a Run; its Candidates are `pending` with no start; `detach` works.
- The P2 body answers 422 `url4_in_body` with the upgrade text, as `application/problem+json`,
  and writes no Run and no context.
- The request model has no field named `url4`.

Tests that exist and send the P2 body (approval needed): `test_runs_create_p2.py`,
`test_runs_routes.py`, `test_run_spec_starts.py`, `test_runs_context_and_results.py`,
`test_run_attachment_admission.py`, `test_run_driver_starts.py`, `test_run_queue_driver_start.py`,
and the helpers `run_registry_support.py` and `run_driver_support.py`. The implementer lists the
exact tests in the approval request.

### E4. Capability and texts

- `config.py`: `RUN_GET_START_CAPABILITY_ID = "run-get-start-v1"`, in a new tuple of built-in ids.
  The operator's list refuses it, so it cannot appear two times.
- `rest/capabilities.py`: the answer is the operator's ids plus the built-in ids, sorted.
- `README.md` and `deploy/helm/DEPLOYMENT.md` of the Engine: the start path, the new setting, the
  hard cut. The chart gets the setting only if the other `run_*` settings are in the chart.

Tests: the capabilities answer holds the id with an empty operator list; an operator list that
names it is refused at startup.

## PR 4: the Client

### C1. The wire

- `_core/ports.py` `StartRequest`: remove `body()`; add `headers() -> dict[str, str]`:
  `X-Answer-Seed` when set, `X-Capture: true`, `X-Replay-Frozen-Copy`, and
  `Cache-Control: no-cache` when `use_cache` is false. These are the headers of Client v0.1.15.
- `_engine/runs.py`:
  - `RunRequest.candidates` becomes the names; `body()` sends them as a list of strings.
  - `RUN_HEADER`, `CANDIDATE_HEADER`.
  - New `start_sync(request, engine_url, run_id, index, start)` and `start_async`: the path from
    `root_get.root_path(engine_url, start.url4, label=start.name)`, the two Run headers, the flag
    headers, and `extensions={_REPLAY_SAFE: True}` (spec G6 makes the retry safe).
  - `_start_refused`: 409 `run_stopped` and `candidate_start_conflict`, 414, 404, 401 and 403.
  - `_STOP_REASONS` gains `incomplete`; the text at `runs.py:82` (public module) names it.
- `_engine/run_client.py` `RunClient.register`: `POST /runs`, then the N starts, 8 at a time (a
  thread pool for the sync client, a semaphore for the async one). When one start fails, it stops
  sending, cancels the Run with `DELETE /runs/{id}`, and raises (spec C4).
- `_engine/run_request.py`: `run_request` gives names to `RunRequest` and keeps the starts beside it.

Tests, new file `test_run_get_starts.py`, on the fake Engine:
- An evaluation of 3 Candidates sends one `POST /runs` whose body has no `url4` key, then 3 GETs
  with the right `q`, the two headers and the flags of each Candidate.
- A start that the Engine refuses cancels the Run and raises; no further start is sent.
- A start that fails one time in transport is sent again; the Engine holds one start.
- `detach=True` returns the Run id only after the third 202.
- A capture Candidate, a no-cache Candidate, a seeded one and a replay each send their header.

### C2. The flow

- New `_evaluation/target_size.py`: `check_targets(engine_url, candidates) -> None`. For each
  Candidate it calls `root_get.root_path`; above the limit it raises `PlanningError`
  `uri_too_long` with the Candidate's name, the size and the limit. For a `cases=` evaluation the
  text adds that a shorter list fits. The recipe is never in the message.
- `_evaluation/runner.py`: call it after `compile_evaluation` (`:205` sync, `:392` async), before
  the capability read, the preflight and `POST /runs`.
- `_evaluation/url4.py`: the same call before each of its four `register_run` calls (spec C6).
- `_evaluation/capability_requirements.py`: every evaluation requires `run-get-start-v1`. An
  Engine without it gives the `EngineCapabilityError` that names the upgrade (spec C5).
- `_replay.py` `_recipe`: put the value of a `case_selection` source back into the three
  intents before the trees are compared. A recipe stored with three copies and the recipe of
  today then compare as equal.
- `_evaluation/case_selection.py`: correct the comment at `:24-31`. The cap stays 1,000.

Tests, new file `test_target_size_check.py`, and additions to the replay tests:
- A Candidate one byte above the limit raises before any request; the fake Engine saw none.
- The message has the name, the size and the limit, and not the recipe.
- An Engine with no capability gives the upgrade error, and no `POST /runs` is sent.
- Raw url4 and replay send the two steps.
- A stored `cases=` recipe with three copies replays as the same recipe.

### C3. The fake Engine, the tests that exist, the texts

- `tests/_run_engine.py`: `do_POST` takes names; a new `do_GET` branch stores a Run-bound start on
  `RunEngineState` and can refuse one; the follow uses the stored starts.
- 28 test files import the fake Engine. The ones that read `url4` from the `POST /runs` body
  change. The implementer lists them in the approval request before the push.
- `README.md:1761`, `public-docs/src/pages/sf-client/api/ClientsPage.vue:346` and
  `RecipesPage.vue:398`: the start is two steps; the source token stays on `POST /runs`. A short
  "URL limit" text for `cases=` on `EvaluationPage.vue`.
- The release note names the hard cut and the Engine version it needs.

## Checks before the cut

1. Kind (`~/sf-kind`), with a stub gateway, no model spend: a `cases=` run of 1,000 ids; a
   detached Run of 30 Candidates that the Client leaves after the last 202, with its Report read
   from a second environment; a Client v0.1.22 call that shows the upgrade text.
2. Dev, through the edge: one start with a 16,000-byte target.
3. The owner's read of the recipe sizes in the prod Runs database (spec §9, action 2).

## Decisions made in this plan

| # | Decision |
|---|---|
| P1 | The capability id is `run-get-start-v1`, set by the build. |
| P2 | The Client sends 8 starts at a time. |
| P3 | A Run-bound start needs no capability token: a dependency makes the token optional when a Run header is present. |
| P4 | The 1,800 s startless sweep stays for rows that exist. New Runs stop as `incomplete` at 120 s. |
| P5 | The Client makes a stored three-copy recipe and a one-copy recipe compare as equal in a replay. |
| P6 | The upgrade text names one minimum Client version, a constant set at the release. |
