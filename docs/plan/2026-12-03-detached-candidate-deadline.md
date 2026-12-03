---
ticket: OME-2085
spec: docs/spec/2026-11-30-detached-candidate-deadline.md
ledger: docs/work/2026-11-30-detached-candidate-deadline.md
status: approved   # owner, 2026-12-03, approved in plan mode
date: 2026-12-03
---

# OME-2085 — plan: a detached Run's Candidates end at the Run's deadline

Spec: `docs/spec/2026-11-30-detached-candidate-deadline.md` (approved by the owner on 2026-12-03:
"yeah, it`s approved"). Ledger: `docs/work/2026-11-30-detached-candidate-deadline.md`.
Worktree: `.claude/worktrees/OME-2085-detached-candidate-deadline`.

## Context

A detached Run accepts a deadline of up to 7 days, but each Candidate still ends 16 h after it
starts. The spec gives a detached Run's Candidate the Run's `deadline_at`, and corrects each part of
the Engine that assumes a run is never longer than 16 h. This plan puts that work in an order where
each PR is safe to deploy by itself.

Engine paths are relative to `apps/screamingface-engine/src/screamingface_engine/`. Line numbers are
from `origin/main` at `f05b5d14e`.

## Plan decisions (these differ from the spec, or the spec left them open)

| # | Decision | Why |
|---|---|---|
| P1 | **The PR order is the reverse of spec §10.** PR 1 makes the Engine safe for a long Candidate and gives no Candidate a longer limit. PR 2 turns the longer limit on. | With the spec's order, PR 1 alone lets a Candidate run 7 days while the queue still deletes its message at 24 h and the per-caller count forgets it at 16 h 20 min. |
| P2 | **`lost` rule (C6): one `UPDATE` with a subquery on `Run`**, `Q(run_id__in=Subquery(Run.filter(...).values("id")))`. The fallback, if SQLite or Postgres refuses it: read the ids, then update by `id__in` with the state filter, as `settle_startless` does (`runs/store_driver.py:291-330`). | No `.update()` in the Engine filters across `run__` today. The subquery form is used in `apps/scoreboard/src/scoreboard/hubspot_sync.py:384`. A detached Run with no `deadline_at` keeps the 48 h bind rule. |
| P3 | **The runner pool applies the queue's new `max_age` at its startup**, not the App. `RunQueue.ensure_stream` gains `update: bool = False`; the pool calls it with `update=True` beside the claims bucket (`worker/loop.py:788-793`). A broker refusal is logged and the pool starts (spec §8). | The outcome stream and the claims bucket use this `update=True` pattern (`adapters/candidate_outcomes_jetstream.py:182-214`). The App declares the queue only on its first publish and has no startup hook for it. The pool rolls with each release. |
| P4 | **`worker_lost` applies to every kind of run**, not only to a detached Candidate: a second delivery that is outside the start window. | The check is one place for all runs (`worker/supervisor.py:755-776`). Today that case reports `queue_expired` for a run that did start. Chat and mounts show it through the same path as `queue_expired` today. |
| P5 | **The Client SDK needs no error mapping.** It passes the Engine's code through (`packages/screamingface/src/screamingface/_engine/run_record.py:84-107`). The SDK unit is text plus one test row. | There is no table of Candidate codes in the SDK. |
| P6 | **The queue runner keeps one record per topic** with two times: accepted at, and valid until (C10). | `accepted_ages()` (`adapters/queue_runner.py:716`) needs the accept time, so the stored value cannot become "valid until". |
| P7 | **No change to the message version.** The new key is absent when no deadline is given. | An old worker must ignore it (C3), and `test_run_queue_driver_start.py:32` pins today's message byte for byte. |

## Step 0 — before any code

1. Rebase the worktree on `origin/main` (no commit exists; three untracked docs files).
2. Spec: set `status: approved` with the owner's words and date; correct the stale line numbers;
   change §10 (P1), §4.5 (P3) and §4.8 (P5) to match this plan.
3. Write this plan to `docs/plan/2026-12-03-detached-candidate-deadline.md` (this file); update the
   ledger.
4. **Broker fact test** (new, `tests/integration/test_run_queue_held_past_max_age_nats.py`, real
   NATS, skips with no broker): a WorkQueue stream with a 2 s `max_age`; a consumer holds one message
   with `in_progress` past 2 s. Assert that the stream holds 0 messages and that the message is not
   delivered again. This is spec §6 kind check (1).
   **Stop point:** if the broker keeps a held message, A2 is false. I stop and tell you before PR 1.

## PR 1 — the Engine is safe for a long Candidate (branch `OME-2085-detached-candidate-deadline`)

No Candidate gets a longer limit in this PR. Each unit: failing test first, then the code.

**U1 · Settings and guards (spec §4.4, C7)**
- `runner_queue.py:78`: `DEFAULT_QUEUE_MAX_AGE_S = 8 * 86_400.0`.
- `config.py`: a new validator, `run_queue_max_age_s > run_detached_deadline_max_s`.
  `_lost_after_outlasts_retention` (711-722) compares with
  `max(candidate_outcomes_max_age_s, 2 * job_deadline_s)`. These two land together: the 8-day
  default fails today's guard. Comments at 397-398 and 472-474.
- Tests: `tests/unit/test_run_settings.py` (new cases; the defaults pass).

**U2 · Queue stream applies a changed `max_age` (spec §4.5, P3)**
- `runner_queue.py:557-600`: `ensure_stream(*, update: bool = False)`. With `update`, a live stream
  whose `max_age` differs gets the new value. The update starts from the live config, in the same
  call as the subject widening. A refused update is logged, not raised.
- `worker/loop.py` (near 788): `await queue.ensure_stream(update=True)`.
- Tests: `tests/unit/test_run_queue_stream_config.py` with its `_FakeJetStream`: 24 h becomes
  8 days with the other config unchanged; without `update` the live value stays; a refusal does not
  raise.

**U3 · Claims bucket retention (C9)**
- `adapters/topic_claims_jetstream.py:58-62`: `for_events(events, *, longest_run_s)` gives
  `max(events.max_age_s, longest_run_s + 3600)`. `adapters/factory.py:107-113` passes
  `settings.run_detached_deadline_max_s`. The declare path already applies a changed age
  (`ensure_bucket(update=True)`, proven by `test_topic_claims_contract.py:272`).
- Tests: `tests/unit/test_topic_claims_contract.py`.

**U4 · `worker_lost` (C8, P4)**
- `worker/supervisor.py`: constant `WORKER_LOST`, in `__all__`; in `_settled_elsewhere_or_expired`
  (755-776) the code is `WORKER_LOST` when `_redelivered(msg)`, else `QUEUE_EXPIRED`, each with its
  own message.
- `error_text.py:115-124`: add it to `CONTROL_PLANE_TERMINAL_CODES`. Without this the sync route
  turns it into `internal_error`. Docstring at `rest/routes.py:111-112`.
- Tests: `tests/unit/test_supervisor_terminal_root_source.py`, `tests/unit/test_worker_claim.py`.

**U5 · Metrics (A9):** `worker/metrics.py:31-33` gains 57 600, 172 800 and 604 800, with a correct
comment. One test pins the largest bucket.

**U6 · Chart and drain (C12)**
- `deploy/helm/templates/deployment-runner.yaml:58-77`: with autoscaling on, `drainGraceS` must be
  at least the larger of `config.jobDeadlineS` and 605 100. The number is a named template variable
  with a comment that it restates `run_detached_deadline_max_s` + 300 s.
- Text: `values.yaml` (104-105, 723-734, 790-791), `values.schema.json` (345-354), Helm `README.md`
  (83, 104, 274-275, 285-287, 338).
- Tests: a `drainGraceS` below 605 100 fails the render; a new test reads the template's number and
  compares it with `Settings().run_detached_deadline_max_s + 300`.

**Docs in PR 1:** the spec, this plan, the ledger, the mirror.

## PR 2 — the detached Candidate gets the Run's deadline (after PR 1 merges)

**U7 · Registry (spec §4.1, C6, P2)**
- `runs/records.py:345-361`: `StartPlan` gains `detached: bool = False` and
  `deadline_at: datetime | None = None`. `runs/store_driver.py:163` fills them from the Run row.
- `runs/store.py:331-342` `reconcile`: the rule of C6 in the form of P2.
- Tests (real store, SQLite, and Postgres with `URL4_CLOUD_TEST_PG=1`):
  `tests/unit/test_run_registry_driving.py`, `tests/unit/test_run_registry_lifecycle.py`.

**U8 · Port and message (spec §4.2, P7)**
- `job_env.py`: `JOB_DEADLINE_AT = "URL4_CLOUD_JOB_DEADLINE_AT"`, in `WRITTEN_BY_APP` (759-782) and
  `__all__`.
- `deadline_at: datetime | None = None` on `ports.py:92-112` (with its docstring),
  `scheduling.py:66`, `runner_queue.py` `_env_mapping` and `encode_message` (223-329),
  `adapters/queue_runner.py:344`, `adapters/inprocess.py:358` and its `_env` (284-350, with the
  pop-then-restate reset).
- Tests: `tests/unit/test_run_queue_driver_start.py` (the key only when given; today's message byte
  for byte without it), `tests/unit/test_run_queue_codec.py`, `tests/unit/test_job_env_contract.py`.

**U9 · Worker (spec §4.3, C4, C5)**
- `job_env.deadline_left_s(env, now) -> float | None`: the time left to the new field; None for a
  message without it, which keeps its `JOB_DEADLINE_S` (changed after the design review: no caller
  used a fallback). It never raises, like `io_concurrency_from_env`; a naive time reads as UTC,
  like `_published_at`. `job_env.child_deadline_s` is the one rule for the child's limit.
- `worker/supervisor.py`: `_capability_expired` (1049-1074) also refuses when the time left is 0 or
  less. `_run_env` (1091-1100) writes the time left into `JOB_DEADLINE_S` for a message with the new
  field, never below a small positive floor (the child refuses 0). `_hard_wall_s` reads that same
  mapping, so it needs no change.
- `adapters/inprocess.py`: the deadline it gives `lifecycle_run` (449, 528) comes from the same
  reader.
- Tests: `tests/unit/test_supervisor_terminal_root_source.py` (its `_Launcher` sees the child's
  environment), `tests/unit/test_worker_claim.py`, plain tests of the reader.

**U10 · Queue runner record (C10, P6)**
- `adapters/queue_runner.py`: a small record per topic (like `_Hold`, 128); valid until the later of
  accept + `capability_lifetime_s` and `deadline_at` + 1 h. Readers: 457, 616, 684, 716, 946,
  1142-1177. The hold of an uncertain publish (`_settle_failed_publish`, 460-481) does not change
  (decided after the design review): a hold ends at the reservation lease of 1 h, so a later end
  time has no effect.
- Tests: `tests/unit/test_queue_lease_keeps_live_runs.py`, `tests/unit/test_queue_runner_status.py`;
  `tests/unit/test_queue_runner_accepted_ages.py` stays true.

**U11 · Driver turns it on (C1, C11)**
- `runs/driver.py:404-439` `_schedule`: for `plan.detached` with a `deadline_at`, pass
  `deadline_at = plan.deadline_at + timedelta(seconds=lease_s + 4 * tick_s)`; else none.
  `deadline_s` stays `job_deadline_s`.
- Tests: `tests/unit/test_run_driver_starts.py` (line 99 stays true).

**U12 · Text:** the E5 P2 spec passages of spec §5 (lines 117, 256-262, 330-331, 249-252, 486-490,
590-596, 634-635, 648-650, and 684-685), Engine `README.md:564-568`,
`docs/request-workflow.md:93,232`, and the comments that say 16 h about a detached Candidate.

## PR 3 — Client SDK text (`packages/screamingface`, new issue at PR-open, after PR 2)

`README.md` (2353), `src/screamingface/client.py` docstrings (471, 1250),
`scripts/build_notebooks.py:699-707` and the rebuilt `examples/21_runs.ipynb`, `CHANGELOG.md`
(`## Unreleased`): a detached Run's Candidates run until the Run's deadline; what `worker_lost`
means; the 16 h 20 min file limit of C13. One new row in `tests/test_run_record_outcome.py:121-136`.

## Existing tests that must change (your approval of this plan is the approval)

Each gets a record in `.claude/test-change-approvals/OME-2085.json`, as `OME-1870.json` does.

- **Chart baseline, PR 1:** `drainGraceS 57600` / `terminationGracePeriodSeconds 57625` become
  `605100` / `605125` in the autoscaling fixtures of `test_chart_render_runner_autoscaling.py`,
  `..._deletion_cost_values.py`, `..._scaleup_tolerance_and_drain.py` and
  `..._target_and_scaledown.py`.
- **Chart rule, PR 1:** in `test_chart_render_runner_scaleup_tolerance_and_drain.py`, the refusal
  text at 128-138 changes, and `test_a_shorter_run_deadline_allows_a_shorter_drain` (147-157) is
  replaced by its opposite.
- **Queue default, PR 1:** `test_run_queue_stream_config.py:96` (`max_age == 86_400.0`).
- **Claims, PR 1:** `test_topic_claims_contract.py:316,327` (the bucket takes the event stream's
  retention).
- **`worker_lost`, PR 1:** `test_supervisor_terminal_root_source.py:224` (a second delivery now
  reports `worker_lost`) and `test_terminal_error_detail.py:663-679` (the exact set of codes).
- **Port, PR 2:** six test fakes with the full `schedule` signature gain `deadline_at`:
  `tests/unit/_fakes.py:145`, `test_answer_seed_threading.py:190`,
  `test_cache_policy_threading.py:229`, `test_queue_admission.py:226`,
  `tests/integration/test_e2e_compose_flow.py:45`, `test_run_control_resilience.py:56`.
- If a gate names another old test, I stop and ask before I change it.

## How the work is done

- The code is built with the `tiered-build` workflow (owner's order, 2026-12-03): Opus plans the
  waves, Haiku implements each unit from an exact brief, the gates run, and Opus reviews the design
  against the spec. A structural finding goes back to the main loop, not to a second cheap round.
- One commit per unit on the branch, with no `Co-Authored-By` line. **A push and a PR happen only
  on the owner's word.** `OME-2085` is the Engine issue for PR 1 and PR 2 (`Refs: OME-2085`).

## Verification

- Per unit: the new tests fail first, then pass.
- Per PR, from the worktree root: `uv run .claude/scripts/run_gates.py screamingface-engine`
  (ruff, pyright, layering, pytest with 80 % coverage). For PR 3: `... screamingface`, then
  `uv sync --dev --locked` in the Engine. The two gates never run at the same time.
- Real NATS (`URL4_CLOUD_TEST_NATS_URL`): step 0.4, `test_topic_claims_contract.py`, and one test
  that a stream declared with 24 h has 8 days after `ensure_stream(update=True)`.
- Postgres (`URL4_CLOUD_TEST_PG=1`): the reconcile tests of U7.
- Kind (`uv run pytest tests/kind -m kind`, context `kind-sf-uniform`), before PR 2 is opened: K7
  (a killed pod gives one terminal frame) and K9 (a rollout drains), plus one manual check that a
  rollout keeps the pod with a run and removes the idle pods. This is spec §6 kind check (2). The
  evidence goes in the ledger.

## Stop points for you

1. After step 0.4, only if the broker fact is false.
2. Before each push and each PR.
3. At PR 3: confirm the Client SDK issue under `OME-1837`. Also confirm the aigateway follow-up
   issue (C13, no code in this plan).
4. If Tortoise refuses both query forms of P2, or a gate names a test that is not in the list above.

## Owner actions (unchanged from spec §10; now needed before PR 1 is deployed)

- On each cluster with runner autoscaling on: set `runnerPool.drainGraceS` to 605 100 and
  `runnerPool.terminationGracePeriodSeconds` to 605 125 or more. Without them the chart of PR 1
  refuses to render there.
- Size the namespace quota for the old pods; read the platform's limits for node upgrades and
  evictions.
- Roll the runner pool before the App for PR 2.
