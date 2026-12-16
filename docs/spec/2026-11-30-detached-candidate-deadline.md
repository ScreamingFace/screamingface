---
status: approved   # owner, 2026-12-03: "yeah, it`s approved"
issue: OME-2085
parent: OME-1837   # E5 P2 · a detached Run
builds_on: docs/spec/2026-11-04-e5-p2-detached-run.md
date: 2026-11-30
base: origin/main f05b5d14e   # written at 376f7e156; line numbers refreshed 2026-12-03
plan: docs/plan/2026-12-03-detached-candidate-deadline.md
---

# A detached Run's Candidates end at the Run's deadline, not at 16 h

## 1. Purpose

A detached Run accepts a deadline of up to 7 days. Each of its Candidates still ends 16 h after it
starts. An owner who sends `sf.evaluate(..., detach=True, deadline=timedelta(days=7))` with a
Candidate that needs 20 h gets that Candidate `timed_out`, and nothing says why the 7 days did not
apply.

After this change, a Candidate of a detached Run ends at the Run's deadline. The 16 h job deadline
stays for every other run: an attached Run's Candidates, the sync route, chat and mounts.

The E5 P2 spec kept 16 h per Candidate on purpose, as the bound on spend until the spend cap
(`OME-695`) exists (D11, §8). The owner reopened that decision on 2026-11-30 (§9).

## 2. As-is (verified at 376f7e156; line numbers refreshed at f05b5d14e)

Engine paths are relative to `apps/screamingface-engine/src/screamingface_engine/`.

**How a Candidate gets its limit**

- The driver starts every Candidate with the setting `job_deadline_s`, 57600 s
  (`runs/driver.py:416`, `config.py:287`). The Run's `deadline_at` is not sent.
- `schedule_run` (`scheduling.py:66`) passes it to `JobRunner.schedule`. The queue adapter writes it
  into the message body as `URL4_CLOUD_JOB_DEADLINE_S` (`runner_queue.py:252`, `job_env.py:43`).
  The publish stamps the enqueue time in the header `Url4-Enqueued-At`.
- The worker reads the value from the message only. It never compares it with a setting. It uses it
  three times:
  1. **Start window.** A message older than the value, counted from its enqueue stamp, is not run.
     The worker publishes `failed / queue_expired` (`worker/supervisor.py:1049-1074`).
  2. **Child timer.** The child gets the message's mapping as its environment
     (`worker/supervisor.py:1087-1094`). `runner/main.py:297-320` reads it, and url4 runs the
     expression inside `asyncio.timeout(deadline_s)` (`packages/url4/.../lifecycle.py:303`). When it
     fires, the child publishes `timed_out`.
  3. **Hard wall.** The worker stops a child that is still alive at the value plus 90 s, and reports
     `timed_out / deadline_exceeded` (`worker/supervisor.py:1123-1147`, `:1236-1248`).

**What the Run's deadline does today**

- `deadline_at = created_at + deadline` for a detached Run; the default is 48 h and the limit is
  `run_detached_deadline_max_s`, 7 days (`rest/runs.py:102-119`, `runs/store.py:104-147`).
- The driver's tick (15 s) stops a Run that is past it, with the reason `deadline`
  (`runs/driver.py:274-292`). The stop settles each `pending` Candidate as `stopped` and sends a
  stop to each Candidate in flight (`runs/registry.py:134-137`, `runs/stopping.py:17-40`). The Run
  reads `interrupted`.
- The driver starts Candidates in waves: at most the per-caller cap (24) of one owner's Candidates
  are in flight (`runs/store_driver.py:142-154`). A Candidate can start days after its Run.
- One Candidate `timed_out` beside succeeded ones gives a `partial` Run (`runs/state.py:47-63`).

**What else assumes that no run lives longer than 16 h**

| # | Place | The assumption |
|---|---|---|
| A1 | `run_lost_after_s`, 48 h (`config.py:399`, `runs/store.py:332-341`) | Reconcile marks a sent Candidate `lost` 48 h after its bind. It reads only that time. |
| A2 | `url4-runq` retention, 24 h (`runner_queue.py:78`) | The broker deletes a message at 24 h, also one a worker holds. A Candidate whose worker dies after that is never delivered again, so nothing reports its end. |
| A3 | Tombstone guard (`config.py:696-709`) | `events_max_age_s` (24 h) must exceed `job_deadline_s`, or a canceled run can start after its tombstone expired. |
| A4 | `url4-claims` retention (`adapters/topic_claims_jetstream.py:54-62`) | A claim lives as long as the event stream keeps frames, 24 h. A running worker does not renew it. |
| A5 | The queue runner's schedule record (`adapters/queue_runner.py:1141-1166`) | It forgets a run, and frees its slot in the per-caller count, `capability_lifetime_s` (58 800 s, which is 16 h 20 min) after the schedule. |
| A6 | Runner drain (`deploy/helm/templates/deployment-runner.yaml:75-76`, `worker/loop.py:626-688`, E5 P2 §8, §9) | A draining worker waits `drainGraceS` for its children, then stops them as `stopped / worker_draining`. They are not started again. Prod sets the grace to cover 16 h. |
| A7 | aigateway `blob_scope_ttl_seconds`, 58 800 s (`apps/aigateway/src/aigateway/config.py:232`) | A run's uploaded files stay usable 16 h 20 min after its first upload. The code comment there says "16 h + 1 h", which is a wrong sum. **Corrected 2026-12-14 (`OME-2130`):** this is not a limit on a long Candidate. At the expiry the Engine uploads the file again and the gateway starts a new lifetime. |
| A8 | aigateway `frozen_copy_open_idle_seconds`, 24 h (`apps/aigateway/src/aigateway/config.py:285`) | An open copy with no new entry for 24 h is abandoned. This one counts idle time, not run time. |
| A9 | `_RUN_DURATION_BUCKETS` (`worker/metrics.py:33`) | The largest bucket is 4 h. |

**What does not assume it**

- The capability token (`capability_lifetime_s`). Only the topic routes and the sync route verify
  it. The Run routes check the owner (`rest/runs.py:239`, `rest/runs_events.py:358`), and the worker
  and the child never read a token.
- The outcome stream's retention. An outcome is published when a Candidate ends, so the length of
  the Candidate does not matter to it.
- The edge timeouts in `deploy/helm/templates/httproute.yaml:60-61`. They bound the sync route.

**Three more facts**

- A worker that dies leaves its message unacked, and the broker delivers it again (at most 2
  deliveries, `runner_queue.py:79-80`). The second run starts from zero. The enqueue stamp is the
  first publish's, so the start window (item 1 above) refuses a second delivery that comes more than
  16 h after the enqueue.
- `RunQueue.ensure_stream` does not apply a changed `max_age` to a queue stream that exists
  (`runner_queue.py:576-600`). `run_queue_max_age_s` has no chart value.
- A draining worker with no run in flight leaves at once: the drain waits only while a supervisor
  task is active (`worker/loop.py:655-656`). So a long `drainGraceS` keeps only the pods that hold
  a run.

## 3. Decisions

| # | Decision | Why |
|---|---|---|
| C1 | **A Candidate of a detached Run ends at the Run's `deadline_at`.** It is a time of day, the same for every Candidate of the Run, and it never changes (E5 P2 D11). Every other Candidate keeps `job_deadline_s`. | A Candidate can start days after its Run (§2), so a duration would let it run past the Run's deadline. The Run row already holds the value, so the registry needs no new column. |
| C2 | **No new setting** (owner, §9 Q4). The longest life of a Candidate is the existing `run_detached_deadline_max_s` (7 days), and every guard below names it. | The Candidate's limit is the Run's, with no second number to keep in step. |
| C3 | **The message carries the deadline as a new field,** `URL4_CLOUD_JOB_DEADLINE_AT` (UTC, ISO 8601). `URL4_CLOUD_JOB_DEADLINE_S` stays and stays `job_deadline_s`. | An older worker ignores the new field and runs the Candidate for 16 h, which is today's behaviour. No version of the App and the runner pool together gives a Candidate less time than today. |
| C4 | **The worker resolves the limit in one place.** With the new field, the time left is `deadline_at - now`; without it, `JOB_DEADLINE_S`. The worker writes the time left into the child's `JOB_DEADLINE_S`, and the hard wall reads the same number. The child and `packages/url4` do not change. | One rule for the two timers. No url4 release. A second delivery gets the time that is left, not a new full limit. |
| C5 | **The start window does not change:** a message may start only within `JOB_DEADLINE_S` (16 h) of its enqueue. A message whose `deadline_at` has passed is refused the same way. | It keeps the tombstone guard (A3) true with the event stream at 24 h. Raising that stream to 7 days would keep every run's frames 7 times longer. It also decides worker loss: see C8. |
| C6 | **Reconcile marks a detached Run's Candidate `lost` only `run_lost_after_s` after the Run's `deadline_at`.** Any other Candidate keeps today's rule, 48 h after its bind. | Fixes A1. At the deadline the driver stops the Run, and the stop settles its Candidates, so `lost` stays the last resort it is today. |
| C7 | **The run queue keeps a message longer than the longest Candidate:** `run_queue_max_age_s` must exceed `run_detached_deadline_max_s` by 1 h or more, and its default becomes 8 days. The runner pool raises a shorter `max_age` on the stream that exists, at its startup. It never lowers one. | Fixes A2. The stream holds a message only until its ack, so the extra retention keeps only the runs that are still alive. A dead worker's Candidate is delivered again for its whole life, which is how the Engine learns of the death today. |
| C8 | **A Candidate that loses its worker after its first 16 h ends `failed`** (owner, §9 Q2). The second delivery is outside the start window (C5), so the worker refuses it. It reports the new error code `worker_lost` when the message was delivered before (owner, §9 Q5), and `queue_expired` when it was not. Inside the first 16 h a second delivery starts from zero, as today. The code is for every kind of run: the check is one place for all of them. | A restart from zero on day 3 spends the first 3 days again and may not finish. `queue_expired` on a run that worked for days would mislead its owner. |
| C9 | **The claims bucket has its own retention:** the larger of the event stream's and `run_detached_deadline_max_s` plus 1 h. | Fixes A4. A claim is a few bytes. A finished claim that outlives its terminal frame only refuses a copy for longer, which is the safe direction. |
| C10 | **The queue runner keeps each run's record until that run can no longer be alive:** the later of today's time (schedule + `capability_lifetime_s`) and the Candidate's deadline + 1 h. | Fixes A5. Without it the per-caller count forgets a Candidate at 16 h 20 min, and the same owner's other runs pass the cap. |
| C11 | **The worker's limit is a backstop, later than the Run's deadline** by `run_driver_lease_s + 4 * run_driver_tick_s` (120 s with the defaults). The driver adds it to the value it sends. | The driver's stop must come first, so the Run records `stopped_by = "deadline"` and reads `interrupted` (E5 P2 D12). The sum covers a driver that another App takes over (the lease) and the ticks after it. Derived from two settings that exist, so C2 holds. The worker's limit acts only when the App cannot stop the Run. |
| C12 | **A deploy keeps an old runner pod until its runs end, for up to a week** (owner, §9 Q3). `drainGraceS` must cover the longest Candidate: 7 days plus the backstop and the teardown. A pod with no run in flight still leaves at once (§2). | A Candidate that needs days must not be interrupted by each release. The cost is old pods, and old code, alive for up to 7 days; only the pods that hold a run stay. |
| C13 | **The gateway's file lifetime (A7) is a separate issue under `OME-1837`, on aigateway.** Until it lands, a Candidate that uploads files can use them for 16 h 20 min after its first upload, and the SDK text says so. **Corrected 2026-12-14 (`OME-2130`):** the sentence before this one is wrong. A longer Candidate keeps its files: after 16 h 20 min the gateway answers `blob_unknown` one time, the Engine uploads the file again, and a new lifetime starts. The lifetime stays 58 800 s and the SDK text is corrected (`docs/spec/2026-12-14-run-file-lifetime-detached-candidate.md`). | One issue per app (CLAUDE.md rule 8). The gateway knows no run deadline, so the fix is a gateway design choice. A8 needs no change: it counts idle time. |

## 4. Design

### 4.1 Registry

- `StartPlan` gains `detached` and `deadline_at`. `pending_starts` already loads the Run row
  (`runs/store_driver.py:135`), so it costs no query.
- `reconcile` (C6): a sent Candidate is `lost` when `bound_at < now - lost_after` and its Run is not
  detached, or when its Run is detached and `run.deadline_at < now - lost_after`. The plan picks the
  query form (the update filters across the Run relation).
- No migration.

### 4.2 Port and message

- `JobRunner.schedule` and `schedule_run` gain `deadline_at: datetime | None = None`. For a detached
  Run the driver passes `plan.deadline_at` plus the backstop (C11), and still passes
  `job_deadline_s` as `deadline_s`. For an attached Run it passes none. No other caller changes.
- `runner_queue._env_mapping` writes `job_env.JOB_DEADLINE_AT` when the value is given. The
  in-process adapter (`adapters/inprocess.py:288-309`) writes the same key, so local mode follows
  the same rule.

### 4.3 Worker

- `job_env.deadline_left_s(env, now)` is the one reader (C4): the time left to the new field. A
  message without the field keeps the `JOB_DEADLINE_S` it carries. An unreadable new field reads as
  absent, as the other fields do. `job_env.child_deadline_s` is the one rule for the child's limit:
  whole seconds, rounded up, never below 1 s.
- **Start check** (`_capability_expired`): refuse when the enqueue age is at least `JOB_DEADLINE_S`
  (as today) or when `deadline_left_s` is 0 or less. The error code follows C8. The error text
  names the limit that ended the run: the start window or the Run's deadline.
- **Child environment** (`_run_env`): for a message with the new field, `JOB_DEADLINE_S` becomes
  `deadline_left_s`.
- **Hard wall** (`_hard_wall_s`): reads the child's `JOB_DEADLINE_S`, as today.
- The in-process adapter applies the same reader before it starts its task. A local run whose
  deadline has passed does not start: it ends `failed` / `queue_expired` and builds no executor,
  as the worker's refusal does.
- The worker reads no setting for any of this. The backstop is in the value the driver sent.

### 4.4 Settings and guards

No setting is added. Two defaults and two guards change.

| Setting or guard | Change |
|---|---|
| `run_queue_max_age_s` | Default 8 days. New guard: it must be at least `run_detached_deadline_max_s` plus 1 h. The margin covers the end of a Candidate: the driver's backstop, the worker's teardown and one `ack_wait`. |
| `_lost_after_outlasts_retention` | Compares `run_lost_after_s` with `candidate_outcomes_max_age_s` and `2 * job_deadline_s` plus 1 h (the start window, one full run and the same margin), not with the queue's retention. A `job_deadline_s` of 84 600 s (23.5 h) or more now needs a longer `run_lost_after_s`, which the chart does not expose. The queue's retention no longer bounds when a run can start; the start window does. |
| `_tombstone_outlasts_a_runnable_message` | No change. Its text names the start window (C5). |
| `capability_lifetime_s` | No change (§2). |

### 4.5 Queue stream and claims bucket

- `RunQueue.ensure_stream` gains `update: bool = False`. With it, a live stream whose `max_age` is
  shorter gets the new value. A longer one, or one with no limit, stays: a smaller `max_age`
  deletes at once each message older than it, also a held one. A declaration that fails (not a
  refusal) keeps the update as owed, and the next declaration, also a plain one from the claim
  loop, applies it. The update starts from the live config, as the subject widening does
  (`runner_queue.py:589-599`). The runner pool calls it with `update=True` at its startup, beside the
  claims bucket (`worker/loop.py:788-793`); the outcome stream and the claims bucket use the same
  pattern. The App declares the queue only on its first publish, without `update`.
- `TopicClaimsBucketConfig.for_events` also takes `run_detached_deadline_max_s` and applies C9. The
  bucket's declare path already applies a changed `max_age` (`ensure_bucket(update=True)`,
  `tests/unit/test_topic_claims_contract.py:272`).

### 4.6 Queue runner

`_scheduled_at` keeps, per topic, the time until which the record is valid (C10). `_capability_valid`
and `_prune` read that time.

### 4.7 Chart and drain (C12)

- No worker code changes: the drain already waits only for pods that hold a run.
- The chart's guard for autoscaling compares `drainGraceS` with the longest run. Today that is
  `config.jobDeadlineS`. It becomes the larger of `config.jobDeadlineS` and 7 days plus 5 minutes
  (605 100 s). The chart cannot read the Engine's settings, so it restates the Engine's default, as
  it restates `KILL_GRACE_S` (`deployment-runner.yaml:33-35`); a test keeps the two in step.
- The existing guard on `terminationGracePeriodSeconds` (`drainGraceS` + 25 s) then requires
  605 125 s or more.
- The chart defaults (`drainGraceS: 30`, autoscaling off) do not change. Staging and prod set the
  two values (§10).
- Helm `README.md:104,274,338` and `values.yaml:790` describe the new relation.

### 4.8 Metrics and text

- `_RUN_DURATION_BUCKETS` gains 16 h, 2 days and 7 days (A9).
- SDK: `README.md:2353-2355`, `scripts/build_notebooks.py:699-707` (it generates
  `examples/21_runs.ipynb`) and `CHANGELOG.md` say that a detached Run's Candidates run until the
  Run's deadline, what `worker_lost` means, and the file limit of C13.
- The Client needs no error mapping: it passes the Engine's code through
  (`_engine/run_record.py:84-107`). One test pins that `worker_lost` reaches the owner unchanged.
- The comments that say "16 h" about a detached Candidate.

## 5. What changes in the E5 P2 spec

On approval, the same PR as the code edits these passages of
`docs/spec/2026-11-04-e5-p2-detached-run.md`:

- **D11:** adds that a detached Run's Candidates end at the Run's deadline (C1), and that the
  owner accepted the spend until `OME-695` (§9 Q1).
- **R1:** a start of a detached Run's Candidate carries `job_deadline_s` and the Run's deadline.
- **R8:** the 16 h limit counts for a Candidate of an attached Run; the start window is 16 h for
  every run; `lost` follows C6.
- **§4.4 `TopicClaims`:** the bucket's retention (C9).
- **§6:** "a Candidate that waited for a slot keeps its full 16 h" applies to attached Runs.
- **§8:** the pool-roll risk and "A detached Run spends until its deadline" name the new bounds
  (§8 below).
- **§9:** the `drainGraceS` owner action names 7 days (§10 below).

## 6. Tests (written first)

- **Registry:** `StartPlan` carries the Run's `detached` and `deadline_at`. Reconcile leaves a
  detached Run's Candidate that is 49 h past its bind and before the Run's deadline, and marks it
  `lost` 48 h after that deadline; an attached Run's Candidate is `lost` 48 h after its bind, as
  today.
- **Driver:** a detached start carries `deadline_s == job_deadline_s` and the Run's `deadline_at`
  plus the backstop; an attached start carries no `deadline_at`.
  `tests/unit/test_run_driver_starts.py:99` stays true.
- **Codec:** the message has the new key only when a deadline is given; the in-process adapter
  writes the same key.
- **Worker:** the child's `JOB_DEADLINE_S` and the hard wall follow `deadline_at - now`; a message
  with no new field behaves as today; a message whose deadline has passed is refused; a first
  delivery older than 16 h is `queue_expired`; a second delivery older than 16 h is `worker_lost`;
  a second delivery inside 16 h runs with the time left.
- **Guards:** each changed guard refuses a setting that breaks it, and the defaults pass.
- **Queue runner:** a run's record, and its place in the per-caller count, outlive
  `capability_lifetime_s` when its deadline is later.
- **Streams:** a queue stream declared with 24 h gets 8 days at the next start, with its other
  config unchanged; the same for the claims bucket.
- **Chart:** with autoscaling on, a `drainGraceS` below 605 100 s fails the render; the chart's
  number equals the Engine's default plus the margin.
- **Client:** `worker_lost` reaches the owner as the Engine sent it.
- **On the kind cluster, before the code PR is approved:** (1) a worker holds a message past the
  stream's `max_age` (set short for the test), which confirms A2 and C7 against a real broker;
  (2) a deploy with a run in flight keeps that pod and removes the idle ones.

## 7. Out of scope

- The spend cap (`OME-695`).
- Starting a Candidate again after `worker_lost`, or after a node is lost. E5 P2 §8 already names
  it as a follow-up. It gets its own issue.
- A longer limit for an attached Run's Candidates, the sync route, chat or mounts.
- A change to `capability_lifetime_s` or to the edge timeouts.
- Liveness of a worker by any means other than the broker's second delivery.

## 8. Risks

- **Spend** (accepted, §9 Q1). An owner's worst case today is 24 Candidates for 16 h each at a
  time. It becomes 24 Candidates for up to 7 days each. Nothing bounds the money until `OME-695`.
- **Old pods and old code stay for up to 7 days after a deploy.** A fix to the runner does not
  reach a Candidate that is in flight. The namespace quota must hold the new pool plus every old
  pod that holds a run; each release can leave its own set.
- **The cluster may not wait as long as the pod asks.** A node-pool upgrade, a cluster-autoscaler
  scale-down of a node and an eviction each have their own time limits, which are shorter than
  7 days on most platforms. This spec did not read the platform's values. Such an event still
  interrupts the Candidate (`worker_lost` after 16 h, a restart from zero before).
- **A wrong roll order gives 16 h, not a failure.** An old worker ignores the new field (C3).
- **Clocks.** `deadline_at` compares the App's clock with the worker's. The start window does the
  same today with the enqueue stamp. The backstop (120 s) absorbs a skew of seconds.
- **The queue stream's `max_age` change on a live stream** is new code on a path that has refused
  config changes before (`runner_queue.py:579-599`). If the broker refuses it, the runner pool must
  start and say so, not fail: the old retention gives today's A2, not a new fault.
- **A rollback of the runner pool to code from before this change** sets the claims bucket back to
  24 h at the old pod's startup (`ensure_bucket(update=True)` is old code). After PR 2 that removes
  the claim of a Candidate that started more than 24 h ago, so a second copy could start. Do not
  roll the pool back below PR 1 while such a Candidate runs. The queue stream is safe: old code
  never writes its `max_age`.
- **An outcome can arrive after `lost`.** The queue keeps an unclaimed message for 8 days, and
  reconcile settles `lost` at 48 h. A worker that pulls the message later refuses it and sends a
  `failed` outcome. The registry ignores it: the first terminal state wins (P1 spec R3). A test
  pins this.
- **A queued message now lives up to 8 days** if no worker takes it. The start window still refuses
  it after 16 h when a worker does take it, and the depth count shows it until then.

## 9. Owner decisions (answered 2026-11-30)

| # | Question | Answer |
|---|---|---|
| Q1 | Spend: does prod take 7 days before `OME-695`? | Yes, accepted for now. |
| Q2 | A Candidate that loses its worker after its first 16 h. | End it as `failed`. |
| Q3 | Deploys and long Candidates. | Keep an old pod for up to a week while a run is on it. |
| Q4 | A ceiling setting for a Candidate's life. | No new settings. |
| Q5 | The error code `worker_lost`. | Add it. |

## 10. Units of work and owner actions

One sub-issue per app, each filed when its PR opens, with the owner's confirmation:

1. **Engine** (`OME-2085`): §4.1 to §4.8 except the SDK lines, in two PRs. PR 1 makes the Engine
   safe for a long Candidate and gives no Candidate a longer limit: guards, queue stream and claims
   retention, `worker_lost`, metrics, chart. PR 2 turns the longer limit on: registry, port,
   message, worker, queue runner record, driver. The order matters: the other order lets a Candidate
   run 7 days while the queue still deletes its message at 24 h.
2. **Client SDK** (new issue): the text of §4.8 and one test row.
3. **aigateway** (new issue): the file lifetime (C13).

Owner actions, on staging and prod, before PR 1 is deployed (its chart refuses the old values on a
cluster with runner autoscaling on):

- Set the runner pool's `drainGraceS` to 605 100 s and its `terminationGracePeriodSeconds` to
  605 125 s or more.
- Size the namespace quota for the old pods a deploy keeps (§8).
- Read the platform's limits for node upgrades, node scale-down and evictions, and decide whether
  the runner pool needs its own node pool or a `do-not-evict` rule (§8).
- Roll the runner pool before the App (E5 P2 R15). C3 makes the other order safe.
