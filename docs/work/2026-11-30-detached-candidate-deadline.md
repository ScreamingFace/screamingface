---
ticket: OME-2085
stack: screamingface-engine
status: done   # planned | in_progress | done | blocked
started: 2026-11-30
finished: 2026-12-07
---

# detached-candidate-deadline — a detached Run's Candidates end at the Run's deadline, not at 16 h

## Intent

A detached Run accepts a deadline of up to 7 days, but each of its Candidates still ends 16 h after
it starts (`job_deadline_s`). An owner who asks for 7 days and has one long Candidate gets it
`timed_out` with no reason given. This unit gives a detached Run's Candidate the Run's deadline and
makes every part of the Engine that assumes a 16 h run correct for the longer life.

The owner approved the spec and the plan on 2026-12-03. This ledger covers the Engine work of
`OME-2085`: PR 1 (the Engine is safe for a long Candidate) and PR 2 (the longer limit is on).

## Planned changes

- `docs/spec/2026-11-30-detached-candidate-deadline.md` (new): the spec, status `approved`.
- `docs/tasks/2026-11-30-OME-2085-detached-candidate-deadline.md` (new): the issue's mirror.
- `docs/plan/2026-12-03-detached-candidate-deadline.md` (new): the plan, units U1 to U12.
- PR 1 (U1 to U6): `config.py`, `runner_queue.py`, `worker/loop.py`,
  `adapters/topic_claims_jetstream.py`, `adapters/factory.py`, `worker/supervisor.py`,
  `error_text.py`, `worker/metrics.py`, the Helm chart and its README, and their tests.
- PR 2 (U7 to U12): `runs/records.py`, `runs/store_driver.py`, `runs/store.py`, `job_env.py`,
  `ports.py`, `scheduling.py`, `adapters/queue_runner.py`, `adapters/inprocess.py`,
  `runs/driver.py`, their tests, and the edits to `docs/spec/2026-11-04-e5-p2-detached-run.md`
  that spec §5 lists.
- No schema change, so no migration (S1 does not apply).
- `.claude/test-change-approvals/OME-2085.json`: the record for the old tests the plan lists.

## Test plan

- Spec §6 lists the failing tests to write first: registry, driver, codec, worker, guards, queue
  runner, streams, and one check on the kind cluster. The plan names the test file for each unit.
- Step 0.4 of the plan: a real-broker test that a WorkQueue message a consumer holds is deleted at
  `max_age`.

## Acceptance

- The owner answered spec §9 on 2026-11-30: accept the spend for now; end a Candidate that loses
  its worker after 16 h as `failed`; keep an old pod for up to a week while a run is on it; no new
  settings; add the error code `worker_lost`. The spec holds these answers.
- The owner approved the spec on 2026-12-03 ("yeah, it`s approved") and the plan on the same day
  (plan mode). The approval of the plan covers the old tests the plan lists.
- Then, per the spec: a detached Run with deadline D lets a Candidate run until the Run's
  `deadline_at`; attached Runs, the sync route and chat keep 16 h; each assumption A1 to A9 of spec
  §2 is fixed, split to its own issue, or documented as a limit.

## Decisions log

- 2026-11-30: first draft proposed a ceiling setting (`run_candidate_deadline_max_s`), a backstop
  setting and a stored deadline per Candidate. The owner wants no new settings, so the Candidate's
  deadline is the Run's `deadline_at` (no column, no migration), the guards name
  `run_detached_deadline_max_s`, and the backstop derives from the driver's lease and tick.
- 2026-11-30: first draft kept `drainGraceS` at 16 h. The owner chose to keep old pods for up to a
  week, so the chart guard and the owner actions name 7 days.

- 2026-12-03, plan decisions P1 to P7. The ones that change the spec: the PR order is reversed, so
  the first PR gives no Candidate a longer limit (P1); the runner pool, not the App, applies the
  queue's new `max_age` at startup (P3); `worker_lost` is for every kind of run (P4); the Client
  SDK needs no error mapping (P5). The spec's §4.5, §4.8 and §10 now say this.
- 2026-12-03: the owner ordered the `tiered-build` workflow for the code.

## Evidence (read on main at 33937bf1c, checked again at 376f7e156: no file below changed)

- The driver passes `job_deadline_s` for every Candidate: `runs/driver.py:416`.
- The worker uses the message's value for the start window, the child timer and the hard wall, and
  never compares it with a setting: `worker/supervisor.py:1049-1094`, `:1123-1147`.
- `lost` reads only the time since the bind: `runs/store.py:332-341`.
- The queue stream's retention is 24 h and a changed `max_age` is not applied to a live stream:
  `runner_queue.py:78`, `:576-600`.
- The Run routes check the owner, not a capability token: `rest/runs.py:239`,
  `rest/runs_events.py:358`.
- Proven on 2026-12-03 against a real broker (NATS 2.10.29, the CI's `nats:2.10` line):
  `tests/integration/test_run_queue_held_past_max_age_nats.py`, 3 passed. The broker deletes a
  WorkQueue message at `max_age` while a live consumer holds and heartbeats it; after that no
  second delivery comes; with a longer `max_age` the second delivery does come. So A2 is true and
  C7 is needed. This is spec §6 kind check (1). The CI `conformance` job runs the file.

## Outcome (fill at the end — required before COMMIT)

### PR 1 — the Engine is safe for a long Candidate (built 2026-12-03; merged 2026-12-05 as #2256, `b39bff7bf`)

- **Actual files:** as planned for U1 to U6, plus: `worker/loop.py` gained
  `apply_queue_retention` (see Deviations); `rest/routes.py` (one docstring);
  `docs/request-workflow.md:93`; new tests `tests/unit/test_worker_queue_retention_startup.py`,
  `tests/unit/test_chart_render_runner_detached_drain.py`,
  `tests/integration/test_run_queue_held_past_max_age_nats.py`,
  `tests/integration/test_run_queue_max_age_update_nats.py` (both in the CI `conformance` list);
  `.claude/test-change-approvals/OME-2085.json` (8 old test files, each only at the lines the plan
  lists).
- **Commits:** one for each unit, in this order: docs; the broker fact test; U1 + U2 (queue
  retention, 8 days, applied to the live stream); U3 (claims bucket); U4 (`worker_lost`); U5
  (metrics buckets); U6 (chart and drain); the ledger outcome; the code review fixes. The branch
  was rebased on `origin/main` (`2c162cd49`) before the push, so see `git log` for the ids.
- **Gates:** `uv run .claude/scripts/run_gates.py screamingface-engine` green on 2026-12-03:
  approved test transitions (8), append-only check, ruff check, ruff format, pyright, layering,
  pytest with coverage. The gate ran with the broker unreachable, as on a machine with no NATS.
  The real-broker files of the CI `conformance` list ran against NATS 2.10.29: 104 passed,
  0 skipped (`test_warm_child_process.py` left out: macOS refuses its memory limit).
- **Build:** the `tiered-build` workflow (Opus waves, Haiku implementers), then an Opus design
  review against the spec: accept with fixes, no structural finding. Fixes applied: the startup
  call is tolerant; two comments no longer state that a second delivery always means a started
  run; the chart test checks that the 300 s margin covers the backstop, the stream grace, the
  hard-wall margin and the kill grace; `docs/request-workflow.md:93` names `worker_lost`.
- **Deviations:**
  - U1 and U2 are one commit: both change `runner_queue.py` and its test file.
  - The pool's startup call is `apply_queue_retention(queue)`, which logs any failure and does not
    raise. A bare `ensure_stream(update=True)` at startup would turn a queue that cannot be
    declared from a logged retry in the claim loop into a pod that cannot start.
  - The chart's refusal text still names `runnerPool.drainGraceS (30)` and
    `config.jobDeadlineS (57600)`, so the old refusal test did not need a change. That is less
    than the plan approved.
  - `docs/request-workflow.md:93` moved from U12 (PR 2) to PR 1, because `worker_lost` ships here.
- **Rollout note for PR 1:** during the rollout an old runner pod that starts sets the claims
  bucket back to 24 h, and the next new pod sets 7 days + 1 h again. This is harmless here: no run
  is longer than 16 h in PR 1, and it ends when the old ReplicaSet is gone. The queue stream cannot
  switch back: old code and the App never write its `max_age`.
- **Not from this change, seen only because a local broker made them run:**
  `tests/integration/test_sync_without_ws.py` (its fake lacks `start_attempt`, which
  `rest/routes.py:341` calls on main) and two tests of `tests/integration/test_worker_spine.py`
  (macOS refuses `RLIMIT_AS`). They skip with no broker, and CI's real-broker job does not list
  them. Not fixed here; not filed.
- **Left as it is, from the review:** two old test names are now loose
  (`test_a_drain_equal_to_the_run_deadline_is_accepted`,
  `test_the_pool_builds_the_bucket_from_its_event_stream_settings`); a rename is an old-test
  change the plan does not list. Nothing tests the call site of `apply_queue_retention` in
  `run_worker`, as nothing tests the claims call beside it.
- **Code review round (2026-12-03, three reviewers, one for each branch; owner: "yeah, do it"):**
  - A failed queue declaration at startup lost the `max_age` update for the life of the pod: the
    later plain declaration marked the queue as declared. Now the queue keeps the update as owed
    (`RunQueue._retention_owed`) and the next declaration applies it. A broker refusal
    (`BadRequestError`) still ends it with a warning.
  - The pool only raises the queue's `max_age`. It never lowers one (owner decision).
  - Both settings guards have a 1 h margin for the end of a Candidate (owner decision):
    `run_queue_max_age_s >= run_detached_deadline_max_s + 3600` and
    `run_lost_after_s > 2 * job_deadline_s + 3600`. A `jobDeadlineS` of 84 600 s or more now
    refuses to start; `values.yaml` says so (owner decision: accepted).
  - "17 h" was false in the spec and the plan. The gateway keeps files for 58 800 s, which is
    16 h 20 min. The comments in the gateway's and the Engine's `config.py` have the same wrong
    sum ("16 h + 1 h"); the Engine comment is corrected here, the gateway comment belongs to
    the aigateway follow-up issue.
  - An outcome that arrives after `lost` is ignored (traced; new test
    `test_an_outcome_that_arrives_after_lost_changes_nothing`). The comment on
    `run_lost_after_s` says so now.
  - The metrics comment says that a Candidate that used all 7 days counts only in `+Inf`.
  - New risk in spec section 8: a rollback of the pool below PR 1 sets the claims bucket back to
    24 h.
  - Left as it is: `worker_lost` for a message that was given back and never started (spec C8),
    and the chart's fixed 605100 (documented in the template).

### PR 2 — the detached Candidate gets the Run's deadline (built 2026-12-03; merged 2026-12-06 as #2283, `e96a0a2d4`)

Branch `OME-2085-detached-candidate-enable`, worktree
`.claude/worktrees/OME-2085-detached-candidate-enable`, stacked on the PR 1 branch at `ce55e0f7c`.
The plan said "after PR 1 merges"; it was built stacked so that it did not wait, and it is rebased
on main when PR 1 merges.

- **Actual files:** as planned for U7 to U12, plus: `job_env.child_deadline_s` and
  `job_env.deadline_at_to_env` / `deadline_at_from_env` (see Deviations); `unclaimed.py` (one
  comment); new tests `tests/unit/test_job_env_deadline_at.py`,
  `tests/unit/test_inprocess_deadline_at.py`; `.claude/test-change-approvals/OME-2085.json` gained
  the six test fakes (one parameter line each) and now names this branch.
- **Commits:** `51dd18f08` U7 (registry and the `lost` rule); `1144594f5` U8 + U10 (message field,
  port, queue runner record, local mode); `a939d7e4f` U9 (worker); `485f9db6a` U11 (driver);
  `ec84eb71c` U12 (text).
- **Gates:** `uv run .claude/scripts/run_gates.py screamingface-engine` green on 2026-12-03, with
  the broker unreachable: approved test transitions (6), append-only check, ruff check, ruff
  format, pyright, layering, pytest with coverage. Real-broker files against NATS 2.10.29:
  104 passed, 0 skipped before the review fixes, and 70 passed, 0 skipped on the queue and claims
  files after them.
- **Build:** the `tiered-build` workflow built U7 to U11; it stopped on a check of its own that
  named a test file that does not exist (`tests/unit/test_run_driver_stops.py`), with every real
  check green. U12 (text) and the approval record were done in the main loop. Then an Opus design
  review against the spec: accept with fixes, no correctness defect, no structural finding.
- **Deviations:**
  - `deadline_left_s` returns None for a message without the new field; the run keeps the
    `JOB_DEADLINE_S` of its message. The spec said "the new field first, else `JOB_DEADLINE_S`",
    but no caller used that fallback. One rule, `job_env.child_deadline_s`, gives the child's
    limit in the worker and in local mode (whole seconds, rounded up, never below 1 s). Spec §4.3
    and the plan's U9 say this now.
  - `deadline_at_to_env` refuses a naive time, so a programming error fails before the publish and
    not later in a comparison of an aware time with a naive one.
  - The hold of an uncertain publish does not change (the plan's U10 asked for a later end time):
    a hold ends at the reservation lease of 1 h, so the change had no effect. The plan says so now.
  - The `lost` rule uses `NOT IN` the detached Runs that have a deadline, so the subquery holds the
    few detached Runs and not almost every Run.
  - U8 and U10 are one commit: both change `adapters/queue_runner.py`.
- **Code review round (2026-12-03; owner: "yeah, do it"):** no important finding; three small.
  - The refusal text names the limit that ended the run. A message refused for a passed
    `deadline_at` reads "the Run's deadline passed before the run started" (`queue_expired`) or
    "the run lost its worker and the Run's deadline has passed" (`worker_lost`). The codes do not
    change. Before, a Run with a 2 h deadline read "after its start window".
  - Local mode refuses a run whose deadline has passed, as the worker does (owner decision): it
    ends `failed` / `queue_expired` and builds no executor. The earlier test that pinned a 1 s
    run for this case is replaced; it was new on this branch.
  - Left as it is: local mode keeps `JOB_DEADLINE_S` = `deadline_s` in the environment mapping
    while the executor gets the time left. Nothing reads that key in local mode.
  - The branch is stacked again on PR 1 after its review fixes.
  - 2026-12-05: PR 1 merged as #2256. The branch is rebased on main at `b39bff7bf` with no
    conflict, and the Engine gates are green against main.
- **Checks before PR 2 is opened (2026-12-04, branch head `0f392575d`, all passed):**
  - **Postgres.** `URL4_CLOUD_TEST_PG=1 uv run pytest -m needs_postgres` (testcontainers,
    `postgres:16`): 347 passed. The 22 reconcile and deadline tests ran with the `[postgres]`
    parameter, the new `lost` rule tests for a detached Run included.
  - **Real broker.** The 15 files of the CI `conformance` list against `nats:2.10-alpine -js`:
    111 passed, 0 skipped.
  - **Kind cluster `sf-uniform`** (`deploy/kind/up.sh` images of this branch; 2 runner pods × 2
    slots; bundled NATS; stub gateway). The images were loaded on the worker node only, because
    the Docker VM had too little disk for two nodes; the control-plane node runs no pod.
    - K7 and K9: `uv run pytest tests/kind -m kind -q -k "k7 or k9"` → 2 passed.
    - **Manual rollout check (spec §6 kind check 2)**, with `runnerPool.drainGraceS=600` and
      `terminationGracePeriodSeconds=625`. One run with a 120 s model call was in a slot, then
      `kubectl rollout restart` of the runner deployment. Result: the two new pods were Ready in
      1 s; the idle old pod was gone 7 s after the restart; the old pod that held the run stayed
      `Terminating` until the run ended at 121 s, and was gone 2 s later. The run has one terminal
      frame, `succeeded`, and no gap in its frames.
    - **A real detached Run (not in the plan)**, with Runs on (a throwaway Postgres), and
      `config.jobDeadlineS=45`. Each Run has one Candidate with a model call of 100 s.

      | Run | `deadline_s` | Candidate | Ended after | Limit that the child got |
      |---|---|---|---|---|
      | detached | 300 | `succeeded` | 101 s | 420 s (deadline + 120 s backstop) |
      | attached | none | `timed_out` | 45 s | 45 s (`jobDeadlineS`) |
      | detached, 200 s call | 75 | `stopped` / `cancelled`, Run `interrupted` | 75.1 s (0.1 s after `deadline_at`) | 195 s |

      The App log and the runner logs show no error and no pod restarted. The broker shows
      `url4-runq` with `max_age` 691 200 s (8 days) and no message left, and `KV_url4-claims`
      with 608 400 s (7 days + 1 h).
    - Seen, not from this change: the attached Candidate that ends `timed_out` shows
      `error_code: internal_error`. This branch does not change that path.
  - **Not checked:** a 7-day run, a Helm render with autoscaling on (the chart unit tests cover
    it), and a rollback below PR 1 against a broker (spec §8).
- **Left as it is, from the review:** local mode keeps `JOB_DEADLINE_S = job_deadline_s` in the
  executor's environment while the real limit is the time left (nothing reads it there for a
  Candidate); a finished detached Candidate keeps its queue runner record until the Run's deadline
  + 1 h (memory only; its slot is released at its terminal frame).

### Close (2026-12-07)

- **Merged:** PR 1 as #2256 (`b39bff7bf`, 2026-12-05); PR 2 as #2283 (`e96a0a2d4`, 2026-12-06).
- **Found after the merge:** the chart guard of PR 1 (autoscaling on → `runnerPool.drainGraceS`
  at least 605 100) also runs in the Kargo `pin-dev` render. Dev and production had autoscaling
  on with 57 600, so no Engine pin was made after 2026-12-04, and all three environments stayed on
  `main-a513de1e0`. Fix: OpenMined/infrastructure#2692 (`drainGraceS` 605100,
  `terminationGracePeriodSeconds` 605130 on dev, staging and production). Lesson: before a chart
  guard merges, render the chart with the infrastructure values files.
- **Not deployed yet:** both PRs reach the clusters after infrastructure#2692 merges and the pins
  move again.
- **Follow-ups:** `OME-2129` (Client SDK text; PR after the deploy), `OME-2130` (run-file lifetime
  of 16 h 20 min; owner decision), `OME-2141` (open frozen copy idle time 24 h → 8 days;
  PR open). Related: ScreamingFace/screamingface#2287 (the autoscaler counts too few running
  runs; a busy pod that it scales away can now drain for up to 7 days).
