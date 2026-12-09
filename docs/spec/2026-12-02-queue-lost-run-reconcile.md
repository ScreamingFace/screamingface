# queue-lost-run-reconcile — find an accepted run the queue will never start

Status: decisions recorded 2026-12-07 (section 5). No implementation starts before the owner
approves the plan (`docs/plan/2026-12-07-queue-lost-run-reconcile.md`).
Source: GitHub issue #2107 (Linear OME-2058). Explainer with diagrams:
https://claude.ai/artifact/EJAGQM6foV3akzbfSKS3FM

## 1. Problem

On 2026-11-28 two production runs were accepted by the App and never started. Their clients
saw only the notice "the runner service is at capacity; your run is queued and has not started
yet". One sat for about 13 hours.

The cause is not confirmed. The issue lists five places where a queue message can stop being
offered to workers, and all five exist on `origin/main` at `3f8adde64`. The broker state from
that day has most likely aged out (`DEFAULT_QUEUE_MAX_AGE_S` is 24 h).

This spec does not depend on the cause. It covers the gap that makes every cause invisible:

- The App accepts a run and keeps only the accept time (`QueueJobRunner._scheduled_at`).
- `status()` reads the run's event stream. No frame and an unexpired capability reads
  `scheduled` for the whole capability lifetime (about 16 h 20 min).
- Nothing ever asks the broker whether it still holds the run's queue message, or whether it
  will deliver it again.
- The only signal that the queue gave up on a run is a core NATS subscription
  (`MaxDeliveriesAdvisor._serve`). A message published while the App is disconnected or
  restarting is not delivered later. `_handle` writes no log line.
- That signal also decodes nothing on a real broker (section 6, finding F1): the advisory has
  no message body, so `topic_of_advisory` returns None and no run is failed.

So "waiting for a slot" and "will never start" look the same to the client, the logs and the
metrics.

## 2. Goal

For every run this App replica accepted that still reads `scheduled` past a grace, the Engine
gives one of three answers, and logs and counts the third:

| Answer | Meaning |
|---|---|
| waiting | The broker holds the message and will deliver it. |
| unknown | A broker read failed. Nothing is decided; the next sweep asks again. |
| lost | The broker will not deliver the message again, and the run has no frame. |

A lost run is then failed by name (section 5, Q1). It never stays `scheduled`.

## 3. Out of scope

- Why the autoscaler counted 2 running runs while 8 slots were busy. That is a separate
  finding in #2107 and needs its own investigation.
- Closing the loss points themselves (subscription expiry without give-back, NAK of surplus
  fetches against `max_deliver = 2`, duplicate ack of a live run). They follow as separate
  units; this check is what shows whether they still happen.
- Failing a run that is only waiting. The owner decided on 2026-09-28 that an unclaimed run
  keeps the 16 h bound and the warning stays advisory
  (`docs/spec/2026-09-28-engine-unclaimed-run-warning.md`, section 5). This spec keeps that.
- Any change to `ack_wait`, `max_deliver` or the stream's replica count.

## 4. Design

### D1 — Keep the queue sequence of each accepted run

`RunQueue.publish` discards the publish acknowledgement. It will return the acknowledgement's
stream sequence, and `QueueJobRunner` will keep it beside the accept time. A deduplicated
publish (`Nats-Msg-Id` is the topic) returns the first message's sequence, which is the right
one.

### D2 — Three broker reads decide one run

For a run past the grace whose event stream has no frame:

1. `get_msg(stream, seq)`. Not found means the message left the stream. WorkQueue retention
   removes a message only on an ack, on `max_age`, or on a purge. With no frame on the run's
   event stream, each of these means the run will not start: **lost**.
2. Found, and `seq` is above the bucket consumer's `delivered.stream_seq`: not delivered yet.
   **waiting**.
3. Found, and `seq` is at or below `delivered.stream_seq`: delivered at least once and not
   started. This is waiting (NAK'd, or inside `ack_wait`) unless the broker gave up on it.
   One signal makes it **lost**; otherwise it is **waiting**:
   - the bucket consumer reports `num_ack_pending = 0`. The broker then holds nothing as
     delivered, so it has nothing to redeliver, and this message is behind its delivered
     sequence (`consumer_forgot`). OME-2058 names this as the reading that still fits the
     2026-11-28 logs: the consumer's record stopped matching the stream. Measured: an
     exhausted message reads exactly like this, and a NAK'd message that waits for
     redelivery still counts as pending, so it is not misread as lost (section 6).
   The sweep does not read the D3 give-up record: an exhausted message reads
   `consumer_forgot` on its own, so there is no separate `deliveries_exhausted` reason. A busy
   bucket defers it: `num_ack_pending` is per bucket, so while any unrelated delivery on the
   bucket is pending, a forgotten message reads waiting.

Any read error is **unknown**. It never becomes waiting or lost.

Added while building PR 2 (owner-accepted, section 5, and PR #2302 review):

- "No frame" is read on the RAW subject: any message, whether or not this App build can decode
  it. A newer worker's frame (a new event type or status) reads as no frame through
  `last_frame`, and a finished run would then be failed.
- Before a **lost** verdict is acted on, the ownership probe (`url4.runown.<topic>`) is asked; a
  worker that answers holds the run, so it is **waiting**. A probe made while the App's own
  control connection is down is **unknown**, never "not held".
- After the probe, the message and its bucket consumer are read again, fresh, and the failure is
  written only when the verdict is still **lost** for the same reason; otherwise, or on a read
  error, nothing is decided (PR #2302 review 2: a consumer recreated during the probe delivers
  the message again). Accepted limit (owner, 2026-12-09): a consumer recreated in the few
  broker round trips between that re-read and the write is not seen, because JetStream has no
  write conditional on a consumer's state.
- The failure frame is written only onto an EMPTY subject (`Nats-Expected-Last-Subject-Sequence:
  0`), so the broker refuses it when any frame landed after the last read: a frame stands.

### D3 — A durable record of "the queue gave up"

The max-deliveries advisory moves from a core subscription to a JetStream stream that captures
`$JS.EVENT.ADVISORY.CONSUMER.MAX_DELIVERIES.<queue stream>.*`, read by a durable consumer.
An advisory published while the App is down is then read after it returns.

The advisory carries `stream_seq` and `deliveries`, and no message body. The handler reads the
queue message with `get_msg(stream, stream_seq)` and takes the topic from it; the exhausted
message stays in the stream, so the read succeeds. It logs one line per advisory with the
topic and the sequence. A message that is already gone is logged with the sequence alone.
The intended behaviour stays: publish `Terminated(failed)` unless the run already ended.

### D4 — The sweep

A policy module beside `unclaimed.py`, with the loop in `app.py`, on the same cadence rule
(`tick_for_grace`). Each sweep takes `accepted_ages()`, skips runs under the grace, and
decides the rest with D2. A run is decided lost at most once. Unlike the unclaimed-run
warner, the sweep does not need an attached client: a lost run is lost whether or not
anyone is watching.

Cost: per sweep, one raw tail read and one `get_msg` for each undecided run past the grace,
and each bucket consumer read at most once (memoised inside one sweep). A waiting run is
never decided, so at a full backlog every waiting run past the grace costs those two reads on
every tick (`tick_for_grace`, 37.5 s at a 300 s grace), serially. Runs past the grace are rare
on a healthy pool; the saturated pool of 2026-11-28 is where this cost is paid.

### D5 — What the operator sees

- Log, once per lost run: topic, wait in seconds, and the reason (`message_gone` or
  `consumer_forgot`, the two labels the sweep emits).
- Counter `screamingface_engine_queue_lost_runs_total{reason}`.
- No queue internals in any client-facing text, as in `unclaimed.py`.

## 5. Decisions (owner, 2026-12-07)

- **Q1. A lost run is failed by name.** The sweep publishes `Terminated(failed)` with the code
  `queue_lost`, unless the run already has a terminal frame. The client stops waiting and can
  resubmit. No requeue: a run that did start and lost its `StartedEvent` could execute twice.
- **Q2. The grace is the unclaimed-run grace** (300 s today). No second setting. It is above
  the 120 s the broker needs to give up (`max_deliver × ack_wait`).
- **Q3. An App restart forgets `_scheduled_at`, and that is accepted for this version.** Runs
  accepted before a restart are not checked by the sweep. An exhausted one is still failed
  through the advisory path (fixed in #2251, made durable by D3).

- **Ownership probe before a failure (owner, 2026-12-07; added while building PR 2).** A
  worker whose start outlasts `ack_wait` gets its message redelivered, and another pod acks
  that copy as a duplicate. The message is then gone while the first worker is still starting
  the run, with no frame yet. So before it fails a run, the sweep asks the ownership subject
  `url4.runown.<topic>`, whose handler has no side effects. A worker that answers holds the
  run: waiting. Accepted limit: a worker that cannot answer (an old build, or one cut off
  from the broker) reads as holding nothing. The start time behind this window was read from
  the worker code, not measured.

## 6. Broker behaviour, measured

Measured on 2026-12-03 against `nats:2.10-alpine` (server 2.10.29, the image the CI
conformance job uses) with nats-py 2.16.0, using the queue's own consumer config
(`max_deliver = 2`). The production server version was not checked. These were throwaway
scripts; section 7 repeats each as an integration test.

| Assumption | Result |
|---|---|
| The publish ack carries the sequence; a duplicate returns the first one | Holds. The duplicate returned the same `seq` with `duplicate = true`. |
| A message that reached `max_deliver` stays in the stream and is not redelivered | Holds. The consumer then reads delivered 1, ack floor 0, `num_ack_pending = 0`. |
| The advisory payload carries `stream_seq` | Holds. Keys: `type`, `id`, `timestamp`, `stream`, `consumer`, `stream_seq`, `deliveries`. |
| `get_msg` answers not-found for an acked message and for one removed by `max_age` | Holds. Both return error 10037. |
| A stream may capture the advisory subject | Holds. A durable consumer read the captured advisory later. |
| A NAK'd message that waits for redelivery is not counted as forgotten | Holds. `num_ack_pending` stays 1, for a plain NAK and for a delayed one. |

Two findings change the design:

- **F1. The existing give-up handler never failed a run on this broker (fixed in #2251,
  `d0242fa55`).** The real advisory
  has no `message` key. `topic_of_advisory` reads `advisory["message"]["data"]`, so it
  returned None for the real payload, and `_handle` then returns without a frame, a log line
  or a count. The unit tests pass because they build the payload by hand with a `message`
  key. An exhausted run therefore stays `scheduled` until its capability expires. This
  matches what the two 2026-11-28 runs showed; it is not proof that they were exhausted.
- **F2. A deleted and recreated consumer does not forget.** The new consumer starts before
  the stream's first message and delivers it again as delivery 1. `consumer_forgot` was
  observed only as the state an exhausted message leaves behind. It stays in D2 as the
  check that works without the D3 record (for example after the record aged out).

## 7. Tests (written first)

- Sweep policy, no broker: waiting, unknown and lost for each of the three reads; a read
  error decides nothing; a lost run is decided once; a run with any frame is skipped.
- Integration: publish, ack without running, sweep reports `message_gone`.
- Integration: exhaust the deliveries, sweep reports `consumer_forgot`.
- Integration: a NAK'd message that waits for redelivery is reported waiting.
- Integration: a real max-deliveries advisory fails the run it names (F1).
- Integration: an advisory published while the App is disconnected is handled after reconnect.
- A saturated pool with a healthy queue yields no lost run (the 2026-09-28 decision holds).

## 8. Acceptance

- A run in the state of `IJHoWY` or `liSYEh` on 2026-11-28 is reported lost within one grace
  plus one sweep, with a log line and a counter increment, and gets the Q1 action.
- No run that is only waiting for a slot is failed or requeued by this check.
