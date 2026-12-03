---
ticket: OME-2085
stack: screamingface-engine
status: in_progress   # planned | in_progress | done | blocked
started: 2026-11-30
finished:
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

- **Actual files:**
- **Commits:**
- **Gates:**
- **Deviations:**
