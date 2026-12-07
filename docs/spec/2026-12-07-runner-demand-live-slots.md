---
status: approved   # owner, in session, 2026-12-07 (transport changed to a NATS heartbeat the same day)
ticket: OME-2133 (GitHub ScreamingFace/screamingface#2287)
date: 2026-12-07
component: apps/screamingface-engine
---

# Runner demand counts the runs that live runners report

## 1. Problem

The KEDA autoscaler sets the runner pod count from `GET /runner-demand`.
Today `demand = running + claimable`, and `running` is the sum of
`num_ack_pending` over the 16 bucket consumers (the broker's count).

On 2026-12-07 at about 03:40 UTC, 27 runs executed (16 on 4 live pods, 11 on 7
Terminating pods). The Engine served demand 14. The broker's count left out at
least 13 runs. Result: every live slot was busy, new runs waited 18 to 32 min,
and busy pods were scaled away (F2, F3 in the issue). This is the third sighting
(OME-2058, 28 and 29 Nov).

Owner note on F3 (issue comment, 2026-12-07): after #2283 deploys, a detached
Run's Candidate can run up to 7 days. A busy pod that a low count scales away can
then stay Terminating for up to 7 days.

## 2. Rule

**Demand counts every run that executes on a live runner pod.** A live pod is a
pod that has not received the drain signal. Runs on Terminating pods stay out of
demand, on purpose: their slots take no new work.

## 3. Cause of the low broker count: status

Not confirmed. The confirmation needs the broker's per-bucket consumer state in
production (profile `prod-fusion-debug`). This change does not need the cause:
it removes the dependency on the broker's count.

One broker behaviour is confirmed by a local test (nats-server 2.10.29, 2.11.17 and
2.12.15; `max_deliver = 2`, the queue's value):

- A run executes on the LAST allowed delivery of its message, and its heartbeats
  arrive in time. Then a NAK arrives for an OLDER copy of the same message.
- The broker removes the message from the consumer's pending set and sends a
  max-deliveries advisory. `num_ack_pending` reads 0 while the run still executes.
  The message stays in the stream until the run's final ack.
- No runner logs a failed renewal or a duplicate claim. This agrees with the issue.
- The App's max-deliveries advisor (`adapters/max_deliveries.py`) acts on that
  advisory: it publishes `failed / max_deliveries` for a run that still executes.

The trigger in production is NOT confirmed. The NAK callers are `release_held`
(at drain) and the surplus NAK in `_fetch_from`. Each needs a copy that stayed in
a held subscription buffer for longer than `ack_wait`. A local simulation with the
real `RunQueue` (3 full pods, 72 runs) made no such copy and no count difference.

Cheap checks with the read-only production profile:

- Runner logs of the Terminating pods: `run-queue drain gave back N buffered message(s)`.
- App logs: max-deliveries advisor lines, and runs that ended `max_deliveries`.

The test scripts are in `.docs/ome-2133-nats-repro/` (not committed).

## 4. Design

### D1. Transport: a heartbeat on a core NATS subject

- Subject `url4.runslots.<runner_id>`. `runner_id` is a uuid hex that the runner
  process makes at start.
- Payload (JSON): `{"busy": <int>, "slots": <int>, "draining": <bool>, "gone": <bool>}`.
- No JetStream stream, no storage, no new broker object. Runners and the App
  already use core NATS subjects (`url4.runctl.*`, `url4.runown.*`).

WHY not a key-value bucket (the issue's first proposal; the owner changed it on
2026-12-07): the data is short-lived presence data. A bucket adds a stream on disk,
a declaration at runner start, a read fan-out for each sample and a clean-up at
exit. Its one advantage is full data immediately after an App restart; D3 covers
that with a warm-up rule.

### D2. Writer: the runner reports its busy slots

- New `SlotReportPublisher` in `worker/slot_report.py`, beside the
  deletion-cost publisher. It takes the same busy count from
  `Worker._report_busy`.
- It publishes at start, on each busy change (coalesced, at least 1 s apart), and
  every 15 s with no change.
- After the drain signal it publishes `draining: true` with the current busy
  count, and it keeps the 15 s refresh. At exit it publishes `gone: true` (best
  effort).
- INVARIANT (same as OME-1931 spec D3): a report never stops or delays a run.
  `notify` is synchronous, does no I/O and cannot raise. The publisher has its
  own task, outside the supervisors' TaskGroup. Only `CancelledError` leaves it.
- A failed publish logs one WARNING per failure streak, then DEBUG. The next try
  is 5 s later, or 1 s after a newer change of the count. Counter
  `screamingface_engine_worker_slot_report_writes_total{outcome}`.
- Always on. No setting.

### D3. Reader: the App keeps the reports in memory and sums the live ones

- `SlotReportListener` (`adapters/runner_slots_nats.py`) subscribes to
  `url4.runslots.*` on its own connection and records each report in a
  `SlotReportTable` (`runner_slots.py`, no I/O).
- The table drops a report 45 s after its last refresh, and at once on `gone`.
- Warm-up: for 35 s after the subscription starts (App start, reconnect), the
  table gives no counts. WHY: for up to 15 s it holds only a part of the runners,
  and a runner's first report can be lost or late. 35 s is two report intervals
  and 5 s (review F2; owner approved, 2026-12-07; the first value was 20 s).
- `running` source, for each sample:
  - the table gives no counts (warm-up, no listener, lost subscription):
    `running` = the broker's count, as today.
  - the table gives counts: `running = max(live, floor)`, where
    `live` = sum of `busy` over the live reports, and
    `floor = max(0, broker's count - sum of busy over the draining reports)`.
- `source` is `runners` when at least one live runner reports and `live` is not
  below the floor. In all other cases it is `broker`.
- WHY the floor (review F1; owner approved, 2026-12-07; the first rule was
  `running = live` with no floor): the reports can miss runs that the broker
  still counts.
  - A runner that dies with no `gone` report drops out of the table after 45 s.
    The broker holds its runs for up to 60 s and then gives them out again.
  - A runner on an image from before the reports is in the broker's count only.
  - WHY the floor subtracts the draining reports: the broker's count includes the
    runs on draining runners, and the rule (section 2) keeps those out.
- `claimable` does not change. It still comes from the broker: per bucket,
  `min(queued, max_ack_pending - broker running)`. WHY: the broker's own count
  decides if the broker hands out one more message from that bucket.
- `demand = running + claimable`.

WHY a broker fallback, not a 503: the fallback is today's behaviour. A broken
subscription then gives today's number, not a frozen pod count. A runner pool on
an older image gives today's number through the floor.

### D4. Both counts side by side

- `RunnerDemand` adds `running_broker` and `reported` (the table's counts);
  both are `None` when the table gives no counts.
- When the table gives counts, `GET /runner-demand` adds one object:
  `"runners": {"source", "running_broker", "running_reported", "running_draining",
  "reporting", "draining"}`. The other keys keep their names and meaning, so the
  KEDA trigger does not change.
- New gauges, present when the table gives counts:
  `screamingface_engine_runner_demand_running_broker`, `..._running_reported`,
  `..._running_draining`, `..._reporting_runners`.
- One INFO log line when at least one live runner reports and the live reported
  count and the broker count differ, at most one each 60 s:
  `runner demand counts differ reported=… broker=… draining=…`.

### D5. What does not change

- How runs execute, claim, renew and ack.
- The chart values and the infra values (no new setting).
- The `unclaimed run` warning reads the same `RunnerDemand`, so its `running`
  follows the rule in D3.

## 5. Known limitations

- A runner whose reports do not arrive for 45 s drops out of the reported count
  for that time. `running` is then the floor. It reads low only if the broker's
  count is also low for that runner's runs (the fault of section 3).
- For 35 s after an App start or a broker reconnect, demand uses the broker's
  count (today's number).
- During a rollout with old runner images, some pods do not report. The floor
  counts their runs as the broker counts them (today's number for those pods).
  The deploy order of the App and the runner pool does not matter.
- The floor can read high. The broker's count includes the runs of a draining
  runner that does not report (an old image, a dead process), and those of a
  draining runner before its `draining` report arrives. This is today's number
  or less; it never reads lower than the rule.
- The `draining` report goes out when the claim loop sees the drain signal: up
  to about 6 s after it (one pull window and the 1 s pace). For that time the
  runner still counts as live. This only reads high.
- The counter outcome `ok` means that the NATS client took the report. It is not
  proof of delivery.
- The App keeps the table in its process. Each App replica has its own
  subscription and its own table (the chart pins one replica).
- This fixes the autoscaler's number, not the broker's bookkeeping (§3).

## 6. Out of scope

- The cause on the broker (§3): the production checks are an owner or platform
  action.
- The max-deliveries advisor that fails a run that still executes (§3): OME-2058.
- A higher runner floor in production: an infra values change (platform).

## 7. Acceptance

- With 16 busy slots on live runners and a broker count of 4, `/runner-demand`
  answers `running: 16` and `runners.source: "runners"`,
  `runners.running_broker: 4`.
- A draining runner's busy slots show in `runners.running_draining`, not in
  `running`.
- With 12 busy slots on live runners, no draining report and a broker count of
  16, `/runner-demand` answers `running: 16` and `runners.source: "broker"`.
- With no reports, or in the warm-up, the endpoint answers today's numbers.
- A failed publish or a broken subscription never fails a run or a sample.
- Engine gates green; no existing test file changes.
