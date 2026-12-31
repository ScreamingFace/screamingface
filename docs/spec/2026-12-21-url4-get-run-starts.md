---
status: approved   # owner approved 2026-12-21 (§10)
issue: OME-2220    # this docs PR; one sub-issue per later PR (the Case id list: OME-2221)
related: OME-2214  # large cases= lists exceed the request URL size limit
amends: docs/spec/2026-11-04-e5-p2-detached-run.md   # D1, D8, D16, §4.1
date: 2026-12-21
base: origin/main 25a5df4b7
---

# url4 recipes go through GET: Run-bound starts

## 1. Purpose

**Rule (owner, 2026-12-21): every url4 expression is sent through `GET /?q=`.** A url4 expression
in a request body is not permitted, with or without a size check.

Today one route breaks the rule: `POST /runs` carries each Candidate's url4 in its JSON body
(E5 P2). This spec moves the url4 back to `GET /?q=`, one GET for each Candidate, and keeps
everything else of E5 P2: the Engine still starts the Candidates, and detach works as today.

A GET has a URL limit of 16,384 bytes. So this spec also makes the Case id list of a `cases=`
run smaller in the recipe: it is written one time, not three times (`OME-2214`).

## 2. As-is (verified at 01201f50d; no change to these files up to 25a5df4b7)

Engine paths are relative to `apps/screamingface-engine/src/screamingface_engine/`. Client paths
start with `packages/screamingface/src/screamingface/`, shortened to `sf/`.

**The url4 specification**

- GET is the transport. Spec-A principle 5: "HTTP GET first-class — the expression lives inside a
  `q=` query parameter." Spec-B §3.2 defines the HTTP GET transport.
  (`OpenMined/screamingface-design`, `kevin-mcdonough/docs/adrs/URL4-Spec-{A,B}.md`.)
- The Engine README says the same: "`url4` is GET-only, so there is no POST variant."

**How a run starts today**

- **The Client sends every recipe in a body.** `POST /runs` carries
  `candidates: [{name, url4, answer_seed, capture, use_cache, replay_frozen_copy}]`
  (`sf/_engine/runs.py:98`, `rest/runs_wire.py:37-99`). A url4 can be 512 KiB
  (`runs/records.py:53`). A raw url4 evaluation and a replay use the same request
  (`sf/_evaluation/url4.py`).
- **This is the only body that carries a url4 expression.** The other POST and PUT routes carry
  Case ids (`/v1/benchmarks/{id}/selection`), a Router definition or question
  (`/v1/router-inputs/...`), files (`/blob/sha256/...`) or an OpenAI chat body.
- **The Engine keeps each start and starts it later.** `register` writes the start on the
  Candidate row (`runs/store.py`); the driver sends each `pending` Candidate that has a start when
  one of the owner's slots is free (`runs/driver.py`, `runs/store_driver.py`).
- **The storage already accepts a Candidate with no start.** `RunSpec.starts` can be empty, and
  the Candidate's `start` column is then NULL. A sweep stops such a Candidate after 1,800 s
  (`P1_PENDING_GRACE`, `runs/records.py:281`; `settle_startless`, `runs/store_driver.py`).
- **The raw start route is not changed by P2.** `GET /?q=` (`rest/routes.py`, `start_run`) needs a
  capability token and, for an async start, an attached WebSocket (428). It refuses a target above
  16,384 bytes with 414 (`MAX_ROOT_TARGET_BYTES`, `OME-2196`). It reads the flags from headers:
  `X-Answer-Seed`, `X-Capture`, `X-Replay-Frozen-Copy` and `Cache-Control`.
- **P1 bound a GET start to a Run with two headers,** `X-SF-Run` and `X-SF-Run-Candidate`
  (`rest/runs_start.py`). P2 removed that binding in commit `718c8b3fb`.

**History**

| Client version | How a Candidate starts |
|---|---|
| up to v0.1.15 | `GET /?q=<recipe>`, sent by the Client, one for each Candidate |
| v0.1.16 to v0.1.22 | `POST /runs` with the recipe in the body (E5 P2) |

**The Case id list (`OME-2214`)**

- The Client posts the list to `/v1/benchmarks/{id}/selection`; the Engine writes it into the
  recipe three times: the Cases step, the aggregate and the early-result route
  (`benchmarks/protocol.py:319`, `:338`, `:376`).
- Measured on the rendered recipe: 21 URL bytes for each four-digit id, 24 for each five-digit id.
  A list of 1,000 ids (the cap, `benchmarks/selection.py:31`) needs 21.6 KB to 24.6 KB. The URL
  limit is 16,384 bytes.
- The MedXpert recipe with no id list is 2,353 URL bytes.
- The comments at `benchmarks/selection.py:27` and `sf/_evaluation/case_selection.py:24` describe
  the path of v0.1.15 and name an edge limit of 32 KiB. The Engine README names 16 KB.

## 3. Decisions

| # | Decision | Reason |
|---|---|---|
| G1 | **A url4 expression travels only as `q=` on a GET.** No route accepts a url4 expression in a body. | The owner's rule. The url4 specification defines GET as the transport. |
| G2 | **`POST /runs` registers the Run and carries no url4.** Its `candidates` field is a list of names, as in P1. It keeps `client_key`, `benchmark`, `case_count`, `client_version`, `context`, `detach` and `deadline_s`. | A Run is a record of the product, not a url4 expression. The context is data that the Engine does not read. |
| G3 | **Each Candidate's recipe arrives on `GET /?q=<url4>` with `X-SF-Run` and `X-SF-Run-Candidate`** (a Run-bound start). The flags travel in the headers that the raw route already reads. | This is the P1 binding. One route receives every recipe. |
| G4 | **A Run-bound start stores the start and answers 202. It runs nothing.** The P2 driver starts the Candidate later. | The queue refuses when the owner's 24 slots are full (P2 §2), so the Engine must hold the start. P2 D3 to D15 do not change. |
| G5 | **The driver starts no Candidate until every Candidate of the Run has its start.** A Run that is not complete 120 s after its registration is stopped with the reason `incomplete`. | A Client that stops between the starts leaves no Run that spends for a part of the evaluation. The owner sees all Candidates or none. |
| G6 | **A Run-bound start is safe to repeat.** The same start for the same Run and index answers 202 again. A different start answers 409. | A proxy or the Client can send a GET two times. |
| G7 | **Hard cut (owner, 2026-12-21).** The Engine refuses a `POST /runs` whose Candidates carry a url4, from the first deploy, with a message that tells the user to upgrade. No period with both shapes. | The owner's decision. Client v0.1.22 shows the Engine's `detail` text to the user (`sf/_engine/runs.py`, `_refused`). |
| G8 | **The URL limit applies to every recipe: 16,384 bytes, no exception.** The Client checks each Candidate before it registers the Run. | The owner accepted the limit with the rule. A check before the registration spends nothing and leaves no Run. |
| G9 | **A Case id list is written one time in the recipe,** as a named source that the three steps refer to. A `limit=N` recipe keeps the same bytes as today. | It cuts the cost from 21 to 7 bytes for each four-digit id. The 1,000-id cap then fits the URL with the usual recipe. The handlers get the same text as today. |
| G10 | **The raw start route with no Run headers does not change.** | Other url4 clients, the inline Router call and Client versions up to v0.1.15 use it. |

## 4. Contract

### 4.1 Engine HTTP

| Route | Request | Answer |
|---|---|---|
| `POST /runs` | `{client_key, benchmark, case_count, candidates: [name, …], client_version, context, detach, deadline_s}` | 201 or 200 with the Run, as today. **422 `url4_in_body`** when an item of `candidates` is not a name (the P2 shape); the `detail` says: upgrade the `screamingface` package to version X or later. All other answers of P2 §4.1 stay, but the 512 KiB url4 rule goes. A repeated `client_key` compares the benchmark, the Case count, the names, `detach` and the deadline. |
| `GET /?q=<url4>` with `X-SF-Run: <run id>` and `X-SF-Run-Candidate: <index>` | Flags: `X-Answer-Seed`, `X-Capture`, `X-Replay-Frozen-Copy`, `Cache-Control: no-cache` (no cache). No capability token. No WebSocket. | **202** `{run_id, index, state: "pending"}`. 400 `malformed_header` (one header without the other, a header two times, an index that is not a Candidate of the Run). 401 `identity_required`. 404 `run_not_found` (also for a Run of another owner). 409 `run_stopped`. 409 `candidate_start_conflict`. 414 `uri_too_long`. 400 for an empty or invalid `q`, as on the raw route. 404 `runs_off` with Runs off. |
| `GET /?q=` with no Run headers | as today | not changed |
| `GET /v1/capabilities` | | The answer always contains the capability for Run-bound starts. The Engine build sets it, not the operator. The plan gives its id. |

### 4.2 Rules

- **R1. Identity.** A Run-bound start needs the same verified identity as `POST /runs`. The Engine
  accepts it only from the owner of the Run. Local mode uses the same owner rule as `POST /runs`.
- **R2. Order of checks.** Identity; the profile selector; the two headers; the 414 check; `q`;
  the flags; the Run and the Candidate; then the write. A refusal writes nothing.
- **R3. The same checks as the raw route.** The 414 check, the `q` check and the flag rules are
  the functions of the raw route, not copies. The stored start is a `CandidateStart`, with its
  checks (no NUL, no lone surrogate).
- **R4. The write.** One guarded write stores the start on a Candidate that is `pending` and has
  no start. It then wakes the driver. An equal start already stored is a success (G6).
- **R5. Complete Run.** A Run is complete when each of its Candidates has a start. The driver
  gives no pending start for a Run that is not complete (G5).
- **R6. Incomplete Run.** The driver tick stops a Run that is not complete
  `run_start_collect_s` (120 s) after its creation. The stop reason is `incomplete`; the Run reads
  `interrupted`; its Candidates settle as `stopped`. This replaces the 1,800 s sweep for a Run
  registered by this route.
- **R7. Deadline.** Every Run gets its deadline at registration, as a P2 Run with starts gets it
  today: an attached Run 120 s (`orphan_grace_s`) that a follower moves, a detached Run its fixed
  deadline (P2 D10, D11).
- **R8. A stopped Run takes no start.** A Run with a stop reason, or a Run that ended, answers 409
  `run_stopped`.
- **R9. No url4 in a body.** The `POST /runs` body model has no url4 field. The Engine reads the
  old shape only to answer 422 `url4_in_body`.
- **R10. Logs.** The Run-bound start logs the Run id, the index and the size of the target. It
  does not log the recipe. The access-log rule of the raw route applies to it.

### 4.3 The Case id list in the recipe

- **R11. One copy.** For a list of Case ids, the recipe binds the text one time as a named source
  and the three steps refer to it:

      (case_selection:0.0:'[3,17,42]', …/cases()!'$case_selection' … !'$index:$case_selection' … !'aggregate:$case_selection')

  Checked on a url4 node on 2026-12-21: the three handlers receive `[3,17,42]`, `0:[3,17,42]` and
  `aggregate:[3,17,42]`, the same text as today. The plan names every builder that writes the
  selection, the imported Benchmarks included.
- **R12. No change for `limit=N`.** A selection of Cases 1 to N is written as the count `N`, in
  the three places, with no binding. Those recipes keep their bytes.
- **R13. The parsers do not change.** `CaseSelection.parse` and the handlers read the same text. A
  stored recipe that has the list three times still runs.
- **R14. The cap stays 1,000** in the Engine and the Client. The comments that describe the cap
  are corrected: one copy, 7 or 8 URL bytes for each id, the URL limit of 16,384 bytes.

### 4.4 Client

- **C1. Order of an evaluation.** Compile; **check the size of each Candidate's GET target**;
  read the capabilities; preflight; `POST /runs`; **send the N starts**; then follow the Run, or
  return it for `detach=True`.
- **C2. The size check.** It uses the function that the inline Router call uses
  (`sf/_engine/root_get.py`, `root_path`). Above the limit it raises `PlanningError`
  `uri_too_long` with the Candidate's name, the size and the limit, and never the recipe. For a
  `cases=` run the message also says that a shorter list fits.
- **C3. The starts.** One `GET /?q=` for each Candidate, some at the same time, each with the two
  Run headers and its flags. A start is sent again after a transport error, because it is safe to
  repeat (G6).
- **C4. A start that fails.** When a start is refused, or does not arrive after the retries, the
  Client cancels the Run (`DELETE /runs/{id}`) and raises. `detach=True` returns the Run only
  after the Engine accepted every start.
- **C5. An older Engine.** An Engine with no capability for Run-bound starts gives
  `EngineCapabilityError` with the upgrade to make, before `POST /runs`.
- **C6. Raw url4 and replay** use the same path: `POST /runs` with one name, then one start.
  A stored recipe above the limit is refused by the size check (C2).
- **C7. No change** to the follow, the results, the Report, `sf.runs`, `Run.wait()` and reattach.

## 5. Landings

Each PR gets its own sub-issue, worktree and ledger. The plan sets the commits.

1. **Docs:** this spec and its plan.
2. **Engine, the Case id list (R11 to R14).** It does not depend on the other PRs. It also helps
   Client versions up to v0.1.15.
3. **Engine, Run-bound starts (§4.1, R1 to R10).** The hard cut is in this PR.
4. **Client (§4.4).** Built on PR 3. It merges after PR 3 is on the dev Engine.

**Release order.** PR 3 breaks Client v0.1.16 to v0.1.22 on each Engine where it is deployed.
The new Client does not work on an Engine without PR 3. So the promotion of the Engine to prod
and the release of the new Client happen on the same day: the Engine first, then the Client.

## 6. Tests (written first)

**Engine, the Case id list**
- A recipe for `[3,17,42]` has the list one time; its three steps read the same text as today.
- A `limit=N` recipe has the same bytes as before the change.
- A recipe with the list three times (the old shape) still parses and runs.
- 1,000 five-digit ids on the MedXpert recipe give a GET target below 16,384 bytes.

**Engine, Run-bound starts**
- `POST /runs` with names registers a Run; its Candidates are `pending` with no start.
- `POST /runs` with the P2 body answers 422 `url4_in_body` with the upgrade text, and writes nothing.
- A Run-bound start stores the url4 and each flag, answers 202 and wakes the driver.
- The driver starts nothing while one Candidate has no start, and starts when the last one arrives.
- The same start two times: 202 two times, one stored start, one execution. A different start: 409.
- Each refusal of §4.1, and each one writes nothing: one header only, a bad index, another
  owner's Run, a stopped Run, a target of 16,385 bytes, an empty `q`, Runs off.
- A Run that is not complete after 120 s stops with `incomplete`; a later start answers 409.
- A start with no Run headers behaves as before, with its token, its 428 and its 414.
- The body model of `POST /runs` has no url4 field.

**Client**
- An evaluation sends `POST /runs` with names only, then one GET for each Candidate with the two
  headers and the right flags. No request body contains a recipe.
- A Candidate above the limit raises `uri_too_long` before any request that registers or spends.
- A refused start cancels the Run and raises. `detach=True` returns after the last 202.
- A start is sent again after a transport error; the fake Engine sees one stored start.
- An Engine with no capability gives the upgrade error.
- Raw url4 and replay use the same two steps.

**Hosted check (kind, then dev)**
- A `cases=` run with 1,000 five-digit ids through the edge. A detached Run with 30 Candidates,
  the Client stopped after the last 202, and the Report read from another machine.

## 7. Out of scope

- A way to send a recipe above 16,384 bytes (digest references for parts of a recipe).
- A higher URL limit at the Engine or the edge.
- A range or offset option for `cases=`, and a cap above 1,000.
- The url4 `delivery=async` parameter of Spec-C §11.3 on the raw route.
- A change to the driver, the deadlines, the result store, the follow or the Report (P2).
- The chat route and the inline Router call.

## 8. Risks

- **Every Client from v0.1.16 to v0.1.22 stops working on the day of the cut** (G7). The message
  tells the user to upgrade. Client versions up to v0.1.15 still work, with no Run record.
- **A recipe above the limit that works today is refused.** Recipes stored since 2026-11-23 can
  be up to 512 KiB. Their sizes in prod are not measured (owner action 2).
- **The edge.** Cloudflare documents a URL limit of 16 KB; it can count in a different way from the
  Engine. The edge firewall has not been tested with recipe text in the URL since v0.1.15.
- **Recipe text in access logs.** A recipe in a URL can appear in the logs of the edge and the
  proxy. This was true up to v0.1.15 and is true for the raw route today.
- **More requests.** An evaluation of N Candidates sends N+1 requests, not 1. N is at most 256.
- **The Client test suite.** 28 test files use the fake Engine (`tests/_run_engine.py`), which
  serves the P2 body. Changes to tests that exist need the owner's approval record.

## 9. Owner actions

1. Approve this spec, then the plan.
2. Allow one read of the prod Runs database: the sizes of the stored recipes since 2026-11-23.
3. Set the day of the cut, and tell the users before it.
4. Confirm the edge with one long URL (16,000 bytes of recipe text) before the cut.

## 10. Owner decisions

| # | Date | Decision |
|---|---|---|
| A1 | 2026-12-21 | Every url4 expression goes through the GET endpoint. A check of the syntax or the length on a recipe in a body is not sufficient. |
| A2 | 2026-12-21 | Hard cut: the Engine refuses the url4 in the `POST /runs` body at once. Users upgrade. |
| A3 | 2026-12-21 | The spec is approved, with Q1 to Q3 as proposed: a Run starts nothing until it is complete and stops as `incomplete` after 120 s; the Engine goes out first and the Client on the same day; the sub-issues go under `OME-1294` and `OME-2214` closes with the Case id list PR. |

**Questions closed by A3**

- **Q1.** G5 and R6: is "start nothing until the Run is complete, stop it as `incomplete` after
  120 s" correct? The other option starts each Candidate when its start arrives.
- **Q2.** The release order of §5: the Engine first, then the Client, on the same day?
- **Q3.** Tickets: new sub-issues under the E5 epic `OME-1294`, and `OME-2214` closes with PR 2?
