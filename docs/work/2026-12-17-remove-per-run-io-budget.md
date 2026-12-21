---
ticket: OME-2219
stack: screamingface-engine
status: in_progress   # planned | in_progress | done | blocked
started: 2026-12-17
finished:
---

# remove-per-run-io-budget — a deployed run is no longer limited to 1–4 open model calls

## Intent

On a deployed Engine, the worker gives each run a budget of open model calls: 4 divided by the
number of runs on the pod, thus 1 to 4. The value 4 was the gateway limit per provider in August
2026. The gateway limit for OpenRouter is now 50, and the owner decided on 2026-12-17 to remove
the Engine budget and to scale the gateway in a later task. After this unit, a deployed run uses
the url4 default of 32 open calls. Spec: `docs/spec/2026-12-17-remove-per-run-io-budget.md` (draft).

## Planned changes

- See section 5 of the spec and the plan `docs/plan/2026-12-17-remove-per-run-io-budget.md` (draft, units U1 to U7).

## Test plan

- See section 6 of the spec.

## Acceptance

- See section 7 of the spec.

## Outcome (fill at the end — required before COMMIT)

State on 2026-12-21: units U1 to U5 and the test changes of U7 are built and committed. U6 (the
check on kind) is done and all four points pass, A4 (the merge condition) included. The issue is
filed (`OME-2219`) and the PR-open steps are done (see "PR-open" below). Open: the merge on green
on the owner's word, then the close steps.

- **Actual files:** as planned (spec section 5, plan U1 to U5 and U7): 12 source files, 3 chart
  files, 40 test files, 5 texts. Also removed, not named in the plan: `RunSupervisor._spawning`
  and the `promoted` flag in `_run_child`, which existed only for the budget.
- **Commits:**
  - c61588bda — docs: spec, plan and ledger for the per-run I/O budget removal
  - e38fa81c1 — feat(engine): the App writes no I/O budget into the queue message
  - fab48d2bc — feat(engine): the worker gives a child no I/O budget
  - 33119dacf — feat(engine): the run spec has no I/O budget
  - 2f7f74332 — feat(engine): a deployed run uses the url4 default concurrency
  - 232ec3639 — chore(engine): remove runnerIoConcurrency from the chart and the texts
- **Gates:** on Python 3.13: ruff check and ruff format clean; pyright 0 errors; layering OK;
  pytest 15279 passed, 770 skipped, coverage 96.76%; the inspect lane 4281 passed;
  `verify_chart_wiring.py` 165/165; `helm lint` clean. The append-only step was skipped: the
  approval record is written at PR-open. With the local default Python 3.14, two tests that this
  unit does not touch fail on the base too
  (`test_nothing_holds_the_record_or_the_parsed_request_after_the_schedule`,
  `test_a_malformed_value_is_refused_by_name[nested too deep]`); CI runs 3.12 and 3.13.
- **Deviations:**
  - The commits of U2 and U3 are green only together: the launcher protocol changes in U2 and
    the pool that implements it changes in U3.
  - The warm path removes the retired key in the child, when it reads the RUN_SPEC, not in the
    worker. The spec (D3) now says so.
  - The design review (Opus, spec as rubric) found no blocker. Its three stale-text findings
    (`runner/main.py`, `local.py`, README operator notes) are fixed. Not done:
    `docs/plans/uniform-executor/implementation-notes.md:102,129` still names the budget; the
    plan does not list this file.

### U6 · Check on kind (2026-12-17)

**Setup.** Kind cluster `sf-prod`. A second Engine release (`u6`) in its own namespace
(`sf-u6`), built from this branch at `b9cebcb93`: one runner pod with the chart defaults
(4 slots, 2 warm children, run limit 2,560 MiB resident), its own NATS and Garage, and a stub
gateway that holds each answer and makes no real model call. The stub counts the open calls,
for all runs and for each run (by trace id). The SyftHub release in the namespace
`screamingface` was not changed. After the check, the release, the namespace and the images
were removed.

| Step | What ran | Result | Pass |
|---|---|---|---|
| 1 (A2) | One run, a map of 40 rows (2 model calls for each row, 80 calls), map default | Highest number of open calls: 8 | Yes (more than 4, not more than 32) |
| 1 (A2) | The same run with `;iteration.concurrency=40` | Highest number of open calls: 32 | Yes |
| 2 (A3) | Four such runs at the same time on the one pod | 32 open calls for each run, 128 together; all four succeeded | Yes |
| 3 (A1) | `/proc/<child>/environ` of each run child (key names only) | No `URL4_CLOUD_IO_CONCURRENCY`; no key with CONCURRENCY, IO_CAPACITY or IO_BUDGET | Yes |
| 3 (D3) | `URL4_CLOUD_IO_CONCURRENCY=1` set on the runner pod (a stale operator value) | The worker has the key, the child does not; the run reaches 32 open calls | Yes |
| 4 (A4) | One chat turn, Fusion of 40 members, a picture of 4.99 MB, picture by reference (the deployed default) | 32 open calls; one upload; request bodies below 1 KB; child peak 404 MiB | Yes (16% of the limit) |
| 4 (A4) | The same, picture inline in each request (a gateway with no upload route) | 32 open calls; 40 bodies of 6.66 MB; child peak 455 MiB; no `memory_budget_exceeded` | Yes (18% of the limit) |
| 4 | Reference point: 4 members (the old budget), picture inline | 4 open calls; child peak 223 MiB | — |
| 4 | Four such chat turns at the same time, picture inline | 128 open calls; each child peak 455 to 457 MiB; children together 1,822 MiB (pod limit 10,496 Mi); all succeeded | Yes |

The child peak is `VmHWM` of the child process. The child's own log line agrees
(`process memory point=run_end peak_rss_mib=454.1`). An idle warm child is at 164 MiB.
From 4 to 32 open calls the peak grows by about 8.3 MiB for each more open call with a
6.66 MB body.

**Deviations from the plan.**

- The plan replaced the Helm release `sf`. A second release in its own namespace gave the same
  check with no change to the SyftHub build and no rollback.
- The runner image has the benchmark assets of the SyftHub image (`local-f786e0997e01`), copied
  over the Engine image of this branch. A new preparation of the 104 data sets was not necessary
  for this check.
- Step 4 used the chat route (`POST /v1/chat/completions` with a Fusion URL4 as `model`). A
  plain url4 run cannot read an uploaded picture on the deployed runner: the upload
  (`PUT /blob/sha256/…`) answers 201, and the run then fails with `source_not_found`. In the
  code, `blob_reader_from_env` and `bound_blob_reader` have no caller. These files are the same
  as on `origin/main` `26566b555`; this unit does not change them. Not checked on a build of main.
- The largest file in this test is 4.99 MB. The largest Case file of the catalogue (the GDP PDF,
  13.76 MB) is not in the local image. From the measured growth, 32 open calls with that file
  inline are about 1 GiB (an estimate, not a measurement).

**Findings.**

- A deployed worker starts each child through the warm protocol, also with `warmChildren: 0`
  (`worker/loop.py:243`). The cold launcher (`DirectLauncher`) is not used on a deployed pod.
  Thus `/proc/<child>/environ` shows the environment at the start of the child. The values of
  the run come later in the RUN_SPEC; tests T2 and T3 cover them.
- The map default of url4 is 8 rows. A run reaches 32 open calls only when the expression asks
  for a wider map, or when a Fusion has that many members.

### PR-open (2026-12-21)

- **Owner's word:** "let`s open now" (2026-12-21). The Linear connector was not signed in; on the
  owner's instruction ("use the /linear-cli to achieve that") the issue was filed with the Linear
  CLI.
- **Issue:** `OME-2219`, a sub-issue of `OME-2189` (owner decision of 2026-12-17), labels
  `screamingface-engine`, `agentic`, `autonomous`, priority High, self-assigned, state In Progress.
  `OME-2189` is a leaf issue, not an epic; the parent is the owner's decision.
- **Rebase:** on `origin/main` `25a5df4b7` (19 new commits, the SyftHub route included). One
  conflict, in `job_env.py`: main added `SYFTHUB_URL` and `SYFTHUB_SPACE_URL` adjacent to the
  removed `IO_CONCURRENCY` block. The two keys stay and the block is removed. The branch still
  changes the same 40 existing test files.
- **Gates after the rebase (Python 3.13):** `run_gates.py screamingface-engine` all green
  (ruff check, ruff format, pyright, layering, full pytest with coverage); inspect lane 4,281
  passed (18 min 44 s), then `uv sync --dev --locked`; `helm lint` clean; chart wiring 165 of 165.
- **Approval record:** `.claude/test-change-approvals/OME-2219.json`, 40 files, blobs against the
  merge-base `25a5df4b7`. Approver: the owner, 2026-12-17 ("plan approved! also the changing in
  the existing tests").
- **Branch:** renamed to `OME-2219-remove-per-run-io-budget`.
- **Mirror:** `docs/tasks/2026-12-21-OME-2219-remove-per-run-io-budget.md`.
- **Push and PR:** the pre-push hook ran `run_gates.py screamingface-engine` without
  `--skip-append-only` on Python 3.13: all green. PR #2448
  (`https://github.com/ScreamingFace/screamingface/pull/2448`), `Refs: OME-2219`.
