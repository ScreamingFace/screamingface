"""NATS subject and JetStream stream naming, built from one prefix so subject
strings aren't hand-formatted at each call site.

A SHARED LEAF: both `screamingface-engine serve` (which subscribes) and
`screamingface-engine run` (which publishes) import this, and the layering gate
names it as one of the three modules allowed to sit on that line. It used to be
duplicated across two distributions with a contract test pinning the copies
together; one module means there is nothing left to drift.
"""

from __future__ import annotations

PREFIX = "url4-cloud"

# The run's ROOT node (OME-1607): the node every run's `lifecycle.run` publishes its root frames
# under, so the root CloudEvents `source` is `/trace/<topic>/node/<RUN_ROOT_NODE>`. A client ends a
# run only on a `Terminated` from that source. The child passes it to `lifecycle.run` explicitly,
# and the worker writes its own terminal frames (crash, OOM, wall, drain, cancel) under it, so the
# two can never name different roots — before OME-1607 the worker used the transport source and
# every client waited for ever on a run whose child had died.
RUN_ROOT_NODE = "root"

# The durable run queue (OME-1088): ONE stream for every run, unlike the per-run event streams,
# so it is named OUTSIDE the per-run `url4-cloud_` prefix — see `owns_stream` for why that is
# load-bearing. Per-caller subjects (`url4-runq.<bucket>`, a stable hash of the caller's identity
# value) are the fairness seam (OME-1091): the stream is declared with the wildcard `url4-runq.>`
# and the worker pulls round-robin across buckets. `RUN_QUEUE_SUBJECT` is the legacy single
# subject, kept for backward compatibility.
RUN_QUEUE_STREAM = "url4-runq"
RUN_QUEUE_SUBJECT_PREFIX = "url4-runq"
RUN_QUEUE_SUBJECT = f"{RUN_QUEUE_SUBJECT_PREFIX}.work"

# The publish-time stamp on every queued run (OME-1088): the wall-clock moment the
# submission was accepted onto the queue. JetStream's own message metadata records only
# the DELIVERY timestamp — the moment a worker pulled it — so "how long has this run
# waited?" (the deadline-expiry drop at claim time) is unanswerable from the metadata.
# The publisher stamps this header; the worker reads it back. A message without the
# header (published before the stamp existed) falls back to the delivery timestamp —
# the pre-stamp semantics, never worse.
ENQUEUED_AT_HEADER = "Url4-Enqueued-At"

# The run-control channel (OME-1090): a core NATS request/reply subject per run, on which
# the App asks "is this run running here?" and the owning worker answers by SIGTERMing its
# child. Every worker subscribes to the wildcard; only the owner replies.
CONTROL_SUBJECT_PREFIX = "url4.runctl"

# The cross-pod ownership channel (OME-1089): a core NATS request/reply subject per run, on
# which a worker about to claim a REDELIVERED message asks the fleet "is this run executing
# on another pod right now?" Every worker subscribes to the wildcard; only a worker that owns
# the run replies, and a non-owner stays SILENT (the prober's request times out rather than
# receiving a negative answer, so an old worker that never subscribes reads the same as a
# fleet where nobody owns the run).
#
# WHY A SEPARATE SUBJECT and not a new payload on `url4.runctl` (the run-control channel):
# `url4.runctl.*`'s handler has a SIDE EFFECT — it SIGTERMs the child that owns the topic
# (`worker.loop._handle_control`), and the App sends `b""` today. A probe smuggled in as a
# distinguishing payload on that subject would be understood only by workers running the new
# code; an OLD worker, mid rolling deploy, would read it as the cancel it has always been and
# KILL a healthy run. A new subject is inert to an old worker: it does not subscribe, does not
# reply, and the prober fails open — exactly today's behavior.
OWNERSHIP_SUBJECT_PREFIX = "url4.runown"


# The claim holder's channel (E5 P2 spec R3): a worker that finds another worker's claim on an
# `exclusive` start asks that worker, by id, whether it still has the run. The payload is the
# holder's id, and only the worker with that id answers, and only for a topic whose claim it holds.
# WHY not `url4.runown`: there every worker that owns the topic answers whatever the payload, and a
# worker that has pulled a copy but not yet claimed it counts as owning it.
CLAIM_SUBJECT_PREFIX = "url4.runclaim"


# The runner slot reports (OME-2133 spec D1): each runner process publishes its busy slot count on
# its own subject, and the App subscribes to the wildcard. A plain broadcast, with no reply.
# WHY a subject per runner: the id is then in the subject and not in the payload, so the two cannot
# disagree. A runner from before this subject publishes nothing, and the App reads no report.
SLOT_REPORT_SUBJECT_PREFIX = "url4.runslots"


# The prepared Router input channel (C14, Unit 6): core NATS request/reply on which a runner that
# won a run's claim asks the App to bind it (`begin`), then reads the inputs its grant covers
# (`read`). The App replicas answer as one queue group, so each request is answered once.
# INVARIANT: outside every stream's filter. A stored begin or read could be delivered again, and
# its answer carries a grant or input bytes.
PREPARED_INPUT_SUBJECT_PREFIX = "url4.runinput"
PREPARED_INPUT_BEGIN_SUBJECT = f"{PREPARED_INPUT_SUBJECT_PREFIX}.begin"
PREPARED_INPUT_READ_SUBJECT = f"{PREPARED_INPUT_SUBJECT_PREFIX}.read"


def slot_report_subject_for(runner_id: str) -> str:
    return f"{SLOT_REPORT_SUBJECT_PREFIX}.{runner_id}"


def claim_subject_for(topic: str) -> str:
    return f"{CLAIM_SUBJECT_PREFIX}.{topic}"


def control_subject_for(topic: str) -> str:
    return f"{CONTROL_SUBJECT_PREFIX}.{topic}"


def ownership_subject_for(topic: str) -> str:
    return f"{OWNERSHIP_SUBJECT_PREFIX}.{topic}"


EVENTS_STREAM = "url4-events"
"""The ONE JetStream stream every run's frames live in, on subject `url4-cloud.<topic>`
(uniform executor, PRD 01). It replaces the former stream-per-run layout."""


def subject_for(topic: str) -> str:
    return f"{PREFIX}.{topic}"


def owns_stream(stream_name: str, *, run_queue_stream: str = RUN_QUEUE_STREAM) -> bool:
    """Whether a stream on the broker is a per-run stream of the FORMER layout
    (`url4-cloud_<topic>`), which `admin purge-legacy-streams` deletes.

    INVARIANT: the NATS store may be shared with other workloads. The purge enumerates every
    stream the broker holds, so this is what keeps it from deleting a stranger's data — and the
    shared events stream (`url4-events` does not start with `url4-cloud_`).

    INVARIANT (OME-1088): the run queue is OURS but must never be deleted — it is the durable
    substrate an accepted run may not be lost from. It is named outside the per-run prefix
    (`url4-runq` does not start with `url4-cloud_`), and it is ALSO excluded explicitly here, so
    a future rename of either side cannot silently arm the purge against it.

    The exclusion follows the CONFIGURED queue stream, not the default constant: the name is
    a Settings field (`run_queue_stream`), and an operator who renames the queue must not have
    the purge armed against the renamed stream by a stale constant.
    """
    if stream_name == run_queue_stream:
        return False
    return stream_name.startswith(f"{PREFIX}_")


__all__ = [
    "CONTROL_SUBJECT_PREFIX",
    "EVENTS_STREAM",
    "ENQUEUED_AT_HEADER",
    "OWNERSHIP_SUBJECT_PREFIX",
    "PREPARED_INPUT_BEGIN_SUBJECT",
    "PREPARED_INPUT_READ_SUBJECT",
    "PREPARED_INPUT_SUBJECT_PREFIX",
    "RUN_QUEUE_STREAM",
    "RUN_QUEUE_SUBJECT",
    "RUN_QUEUE_SUBJECT_PREFIX",
    "SLOT_REPORT_SUBJECT_PREFIX",
    "control_subject_for",
    "ownership_subject_for",
    "claim_subject_for",
    "CLAIM_SUBJECT_PREFIX",
    "owns_stream",
    "slot_report_subject_for",
    "subject_for",
]
