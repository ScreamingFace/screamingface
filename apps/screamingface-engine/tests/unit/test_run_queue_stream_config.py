"""The run queue's stream declaration and publish path (OME-1088).

The queue is a SINGLETON stream (`url4-runq`) with `retention=WorkQueue`, file storage and a
single-node-safe default replica count — the durable substrate OME-1086's worker pool pulls
from. Publishing sets
`Nats-Msg-Id` to the run's topic so the broker deduplicates a retried submission within
`duplicate_window`: the queue's `JobAlreadyExists` equivalent, with no lookup table.
"""

import logging
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import nats.errors
import pytest
from nats.js.api import RetentionPolicy, StorageType, StreamConfig
from nats.js.errors import BadRequestError
from pydantic import ValidationError

from screamingface_engine.config import Settings
from screamingface_engine.runner_queue import PublishOutcomeUnknown, RunQueue, encode_message
from screamingface_engine.subjects import (
    RUN_QUEUE_STREAM,
    RUN_QUEUE_SUBJECT,
    RUN_QUEUE_SUBJECT_PREFIX,
)

pytestmark = pytest.mark.asyncio


class _RaisingFetchSub:
    """A pull subscription whose `fetch` behaves like the real broker's: it RAISES on an
    empty window instead of returning an empty list (nats-py's `_fetch_one`/
    `FetchTimeoutError`). A fake that returns `[]` masks an uncaught-timeout crash."""

    async def fetch(self, batch: int, timeout: float | None = None) -> list[Any]:
        raise TimeoutError("nats: timeout")

    async def unsubscribe(self) -> None:
        pass


class _FakeJetStream:
    """The slice of `JetStreamContext` the queue uses, recording every call."""

    def __init__(self) -> None:
        self.added: list[dict[str, Any]] = []
        self.updates: list[Any] = []
        self.legacy: Any = None  # set to a StreamConfig to simulate a pre-1091 stream
        self.published: list[tuple[str, bytes, dict[str, str]]] = []
        self.pull_sub: Any = _RaisingFetchSub()

    async def pull_subscribe(self, *args: Any, **kwargs: Any) -> Any:
        return self.pull_sub

    async def add_stream(self, **kwargs: Any) -> object:
        if self.legacy is not None:
            # The real server's answer to re-declaring an existing stream: a 400 whose
            # JetStream err_code is the name-in-use code (see STREAM_NAME_IN_USE).
            raise BadRequestError(
                code=400, err_code=10_058, description="stream name already in use"
            )
        self.added.append(kwargs)
        return object()

    async def stream_info(self, name: str) -> Any:
        return SimpleNamespace(config=self.legacy)

    async def update_stream(self, config: Any = None, **params: Any) -> object:
        # The REAL client's contract: a FRESH config evolved from the given kwargs —
        # anything not passed resets to its default. That reset is what the widening
        # must not trigger.
        fresh = config if config is not None else StreamConfig()
        for key, value in params.items():
            setattr(fresh, key, value)
        self.updates.append(fresh)
        return object()

    async def publish(
        self, subject: str, payload: bytes = b"", headers: dict[str, str] | None = None, **_: Any
    ) -> object:
        self.published.append((subject, payload, headers or {}))
        return SimpleNamespace(stream=RUN_QUEUE_STREAM, seq=len(self.published))


def _queue(fake: _FakeJetStream, **kwargs: Any) -> RunQueue:
    queue = RunQueue("nats://unused:4222", **kwargs)

    async def _fake_jetstream() -> _FakeJetStream:
        return fake

    queue._jetstream = _fake_jetstream  # type: ignore[assignment,method-assign]
    return queue


async def test_the_queue_stream_is_declared_with_the_spec_properties() -> None:
    """The spec table, pinned: WorkQueue retention, file storage, the default replica count, and
    a name OUTSIDE the per-run `url4-cloud_` prefix (Trap 1 — the sweep deletes anything
    `owns_stream` accepts).

    AIDEV-NOTE: the replica assertion was 3 until 2026-09-03. It is 1 now (owner-approved edit
    to a prior test — see `docs/work/2026-09-03-OME-1088-run-queue-replicas-knob.md`): a
    single-node broker refuses `replicas > 1`, and single-node is what the chart's bundled NATS
    subchart ships. The count is configuration now (`Settings.run_queue_replicas`), pinned end
    to end by `test_run_queue_replicas_setting.py`.
    """
    fake = _FakeJetStream()
    await _queue(fake).ensure_stream()

    added = fake.added[0]
    assert added["name"] == RUN_QUEUE_STREAM
    assert not added["name"].startswith("url4-cloud_")
    # The stream is declared with the wildcard over every per-caller bucket subject
    # (OME-1091), so one stream holds every caller's runs.
    assert added["subjects"] == [f"{RUN_QUEUE_SUBJECT_PREFIX}.>"]
    assert added["retention"] is RetentionPolicy.WORK_QUEUE
    assert added["storage"] is StorageType.FILE
    assert added["num_replicas"] == 1
    # The dedupe window is what makes a retried submission a no-op rather than a second run.
    assert added["duplicate_window"] == 120.0
    # max_age is a storage backstop only — never a correctness mechanism.
    assert added["max_age"] == 8 * 86_400.0


async def test_duplicate_publish_carries_the_same_dedupe_key() -> None:
    """A retried submission of one topic must reach the broker with the SAME `Nats-Msg-Id`, so
    the broker's dedupe window collapses it into the original message — exactly one run."""
    fake = _FakeJetStream()
    queue = _queue(fake)
    message = encode_message("topic-a", "'hi'!'go'", 60)

    await queue.publish(message)
    await queue.publish(message)

    assert [headers["Nats-Msg-Id"] for _, _, headers in fake.published] == ["topic-a", "topic-a"]
    # An identity-less run lands in the anonymous caller's bucket — the same bucket both times,
    # so the dedupe key still collapses the retry.
    subjects = [subject for subject, _, _ in fake.published]
    assert subjects == [subjects[0], subjects[0]]
    assert subjects[0].startswith(f"{RUN_QUEUE_SUBJECT_PREFIX}.")


async def test_publish_awaits_the_broker_acknowledgement() -> None:
    """The caller must know the run was durably accepted before it tells the client so — an
    accepted run may not be lost."""
    fake = _FakeJetStream()
    await _queue(fake).publish(encode_message("topic-a", "'hi'", 60))
    assert len(fake.published) == 1


async def test_an_idle_poll_returns_no_messages_rather_than_raising() -> None:
    """The real broker RAISES from `fetch` when nothing arrives — nats-py never returns an
    empty list. A `pull` that propagates that kills the worker's claim loop on its first
    poll of an idle queue, so the timeout must read as "nothing to claim"."""
    fake = _FakeJetStream()
    assert fake.pull_sub.__class__ is _RaisingFetchSub  # the honest fake, not a [] one

    assert await _queue(fake).pull(batch=1, timeout_s=0.01) == []


# --- the BadRequestError the queue must NOT swallow (review follow-up) ----------------------


class _ConflictingStreamJS(_FakeJetStream):
    """A broker whose `add_stream` answers a REAL config conflict — a 400 carrying a
    different JetStream err_code (here: 10052, a generic bad-request), the shape an
    operator-edited or version-skewed stream produces."""

    def __init__(self, err_code: int) -> None:
        super().__init__()
        self._err_code = err_code
        # The benign path (10058) continues into the widening check — an already-wide
        # stream answers "no widening needed".
        self.legacy = StreamConfig(
            name=RUN_QUEUE_STREAM,
            subjects=[f"{RUN_QUEUE_SUBJECT_PREFIX}.>"],
        )

    async def add_stream(self, **kwargs: Any) -> object:
        raise BadRequestError(
            code=400,
            err_code=self._err_code,
            description="retention policy mismatch",
        )


async def test_a_config_conflict_under_bad_request_error_is_raised_not_swallowed() -> None:
    """`ensure_stream` tolerates "stream name already in use" (err_code 10058) — but the
    TYPE alone cannot say that: a genuine configuration conflict answers with the same
    `BadRequestError`. Treating every 400 as "already declared" ran the queue on settings
    nobody agreed to, silently. Only 10058 is benign; everything else surfaces."""
    from nats.js.errors import BadRequestError  # noqa: F811 — local to the conflicting shape

    fake = _ConflictingStreamJS(err_code=10_052)
    with pytest.raises(BadRequestError, match="retention policy mismatch"):
        await _queue(fake).ensure_stream()
    assert fake.added == []  # nothing was declared; nothing was marked ensured


async def test_the_name_in_use_error_code_remains_benign() -> None:
    """The one tolerated 400: err_code 10058, "stream name already in use" — declared by
    another replica or an earlier connection. `ensure_stream` returns normally."""
    fake = _ConflictingStreamJS(err_code=10_058)
    await _queue(fake).ensure_stream()


@pytest.mark.asyncio
async def test_publish_stamps_the_enqueue_moment() -> None:
    """The publish-time stamp (review follow-up): JetStream's message metadata records the
    DELIVERY moment, not the enqueue moment — a run that sits backlogged past its deadline
    and is only then pulled reads as age ~0, and the claim-time expiry drop never fires for
    exactly the runs it exists to catch. The publisher stamps the acceptance wall-clock;
    the worker reads it back at claim time."""
    from screamingface_engine.subjects import ENQUEUED_AT_HEADER

    fake = _FakeJetStream()

    await _queue(fake).publish(encode_message(topic="topic-stamped", url4="gpt()", deadline_s=600))

    headers = fake.published[0][2]
    assert ENQUEUED_AT_HEADER in headers
    stamped = datetime.fromisoformat(headers[ENQUEUED_AT_HEADER])
    assert stamped.tzinfo is not None
    assert (datetime.now(UTC) - stamped).total_seconds() < 60


@pytest.mark.asyncio
async def test_publish_stamps_a_given_enqueue_moment() -> None:
    """E5 P1 spec D12: a bound start's deadline counts from its bind, not from this publish."""
    from screamingface_engine.subjects import ENQUEUED_AT_HEADER

    bound_at = datetime(2026, 1, 1, tzinfo=UTC)
    fake = _FakeJetStream()

    await _queue(fake).publish(
        encode_message(topic="topic-bound", url4="gpt()", deadline_s=600), enqueued_at=bound_at
    )

    assert datetime.fromisoformat(fake.published[0][2][ENQUEUED_AT_HEADER]) == bound_at


def test_the_fleet_ack_pending_default_is_not_replica_derived() -> None:
    """`max_ack_pending` is a WHOLE-CONSUMER bound shared by every puller in the fleet, not
    a per-worker limit; deriving it from the stream's replica count capped the entire fleet
    at 12 in-flight runs. This pins the decoupling so the conflation is not reintroduced."""
    from screamingface_engine import runner_queue

    assert runner_queue.DEFAULT_MAX_ACK_PENDING != (
        runner_queue.QUEUE_REPLICAS * runner_queue.DEFAULT_WORKER_SLOTS
    )
    assert runner_queue.DEFAULT_MAX_ACK_PENDING >= 64


def test_settings_rejects_a_sweepable_run_queue_stream_name() -> None:
    """V-8: the `url4-cloud_` naming rule was an unenforced comment at the field. The
    orphan sweep deletes any stream `owns_stream()` accepts, and the queue is the one
    stream an accepted run may not be lost from — so a queue named under the per-run
    prefix is a data-loss config, and it must be a STARTUP error, not a latent one
    waiting on every composition root remembering the exclusion."""
    with pytest.raises(ValidationError, match="url4-cloud_"):
        Settings(run_queue_stream="url4-cloud_prod-runq")
    # The default and an ordinary rename stay legal.
    assert Settings().run_queue_stream == RUN_QUEUE_STREAM
    assert Settings(run_queue_stream="prod-runq").run_queue_stream == "prod-runq"


async def test_widening_a_legacy_stream_preserves_its_own_config() -> None:
    """A stream declared before per-caller buckets holds the single work subject;
    widening it must change ONLY the subjects. nats-py's `update_stream` evolves a
    FRESH config from the given kwargs, so a kwargs-only update resets retention,
    replicas, max_age and the dedupe window to defaults — the server rejects the
    retention change outright (every publish then fails), and were it accepted the
    dedupe window would be silently gone. The update must carry the LIVE config."""
    fake = _FakeJetStream()
    fake.legacy = StreamConfig(
        name=RUN_QUEUE_STREAM,
        subjects=[RUN_QUEUE_SUBJECT],
        retention=RetentionPolicy.WORK_QUEUE,
        storage=StorageType.FILE,
        num_replicas=3,
        max_age=86_400.0,
        duplicate_window=120.0,
    )
    await _queue(fake).ensure_stream()

    assert len(fake.updates) == 1, "the narrow subject must trigger exactly one widening"
    config = fake.updates[0]
    assert config.subjects == [f"{RUN_QUEUE_SUBJECT_PREFIX}.>"], "widened to the bucket wildcard"
    # Everything the DECLARING replica set survives the update:
    assert config.retention is RetentionPolicy.WORK_QUEUE
    assert config.storage is StorageType.FILE
    assert config.num_replicas == 3
    assert config.duplicate_window == 120.0
    assert config.max_age == 86_400.0


# --- the wake-up subject (OME-1091 F6) ------------------------------------------------------


def _subject_matches(subject: str, filter_subject: str) -> bool:
    """Minimal NATS subject-matching — only the trailing `>` wildcard this file needs.
    `filter_subject` must end in `.>`; a subject matches only at a full TOKEN boundary
    (a string prefix is not enough: `url4-runq-wake` must not match `url4-runq.>` just
    because it starts with the same characters)."""
    assert filter_subject.endswith(".>")
    prefix = filter_subject[: -len(".>")]
    return subject == prefix or subject.startswith(prefix + ".")


def test_the_wake_subject_is_outside_the_stream_subject_filter() -> None:
    """The wake subject is a CORE-NATS nudge, not a queued run — were it inside the
    stream's wildcard filter, JetStream would durably store every wake-up as a queue
    message, and the worker's pull would try to claim it as a run. `url4-runq-wake`
    fails the match at the character right after the prefix: `-` where the filter
    needs a `.`."""
    queue = RunQueue("nats://unused:4222")

    assert queue._wake_subject == "url4-runq-wake"  # noqa: SLF001
    assert not _subject_matches(queue._wake_subject, queue._stream_subject)  # noqa: SLF001
    # Belt-and-braces: the matcher itself must accept an ordinary bucket subject, or the
    # assertion above would be vacuous.
    assert _subject_matches("url4-runq.0a", queue._stream_subject)  # noqa: SLF001


class _RaisingCoreClient:
    """A core-NATS connection whose `publish` — the wake-up `publish()` sends after the
    JetStream publish succeeds — always fails the way a real broker error would."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, bytes]] = []

    async def publish(self, subject: str, payload: bytes = b"") -> None:
        self.calls.append((subject, payload))
        raise nats.errors.Error("wake publish failed")


async def test_a_wake_up_failure_never_fails_the_publish() -> None:
    """The wake-up is best-effort: the run is already durably queued by the JetStream
    publish that precedes it, so a broker hiccup on the CORE-NATS nudge must cost only a
    missed nudge — the old rotation-based latency — never the publish itself."""
    fake = _FakeJetStream()
    queue = _queue(fake)
    core = _RaisingCoreClient()
    queue._nc = core  # type: ignore[assignment]  # noqa: SLF001

    await queue.publish(encode_message("topic-wake", "'hi'", 60))

    assert len(fake.published) == 1
    assert len(core.calls) == 1, "the wake-up must still be attempted"


# --- OME-1859: only the run's own send is an unknown outcome -------------------------------


class _SendTimesOut(_FakeJetStream):
    async def publish(self, *args: Any, **kwargs: Any) -> object:
        raise nats.errors.TimeoutError


class _DeclareTimesOut(_FakeJetStream):
    async def add_stream(self, **kwargs: Any) -> object:
        raise nats.errors.TimeoutError


async def test_an_unanswered_send_is_an_unknown_outcome() -> None:
    """The broker may have stored the run, so the runner holds the caller's slot on this type."""
    with pytest.raises(PublishOutcomeUnknown) as caught:
        await _queue(_SendTimesOut()).publish(encode_message("t1", "'hi'", 60))

    assert isinstance(caught.value.__cause__, nats.errors.TimeoutError)


async def test_a_timeout_before_the_send_is_not_an_unknown_outcome() -> None:
    """Nothing was sent, so it stays a plain timeout and the slot is released."""
    with pytest.raises(nats.errors.TimeoutError) as caught:
        await _queue(_DeclareTimesOut()).publish(encode_message("t1", "'hi'", 60))

    assert not isinstance(caught.value, PublishOutcomeUnknown)


_DAY_S = 86_400.0


def _live_stream(max_age: float, subjects: list[str] | None = None) -> StreamConfig:
    return StreamConfig(
        name=RUN_QUEUE_STREAM,
        subjects=subjects or [f"{RUN_QUEUE_SUBJECT_PREFIX}.>"],
        retention=RetentionPolicy.WORK_QUEUE,
        storage=StorageType.FILE,
        num_replicas=3,
        max_age=max_age,
        duplicate_window=120.0,
    )


async def test_a_runner_start_gives_a_live_stream_the_queue_max_age() -> None:
    """OME-2085 C7: a stream declared with 24 h gets 8 days; the rest of its config stays."""
    fake = _FakeJetStream()
    fake.legacy = _live_stream(_DAY_S)

    await _queue(fake, max_age_s=8 * _DAY_S).ensure_stream(update=True)

    assert len(fake.updates) == 1
    config = fake.updates[0]
    assert config.max_age == 8 * _DAY_S
    assert config.subjects == [f"{RUN_QUEUE_SUBJECT_PREFIX}.>"]
    assert config.retention is RetentionPolicy.WORK_QUEUE
    assert config.storage is StorageType.FILE
    assert config.num_replicas == 3
    assert config.duplicate_window == 120.0


async def test_an_app_declaration_leaves_the_live_max_age() -> None:
    fake = _FakeJetStream()
    fake.legacy = _live_stream(_DAY_S)

    await _queue(fake, max_age_s=8 * _DAY_S).ensure_stream()

    assert fake.updates == []


async def test_an_equal_max_age_is_not_written() -> None:
    fake = _FakeJetStream()
    fake.legacy = _live_stream(8 * _DAY_S)

    await _queue(fake, max_age_s=8 * _DAY_S).ensure_stream(update=True)

    assert fake.updates == []


async def test_a_new_stream_needs_no_update() -> None:
    fake = _FakeJetStream()

    await _queue(fake).ensure_stream(update=True)

    assert fake.added[0]["max_age"] == 8 * _DAY_S
    assert fake.updates == []


class _RefusingUpdateJS(_FakeJetStream):
    async def update_stream(self, config: Any = None, **params: Any) -> object:
        raise BadRequestError(code=400, err_code=10_052, description="max age change refused")


async def test_a_refused_max_age_update_is_logged_not_raised(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Spec section 8: the old retention gives the behaviour before OME-2085, so the pool starts."""
    caplog.set_level(logging.WARNING, logger="screamingface_engine.runner_queue")
    fake = _RefusingUpdateJS()
    fake.legacy = _live_stream(_DAY_S)

    await _queue(fake, max_age_s=8 * _DAY_S).ensure_stream(update=True)

    assert "max_age" in caplog.text
    assert "max age change refused" in caplog.text


async def test_a_legacy_stream_is_widened_and_given_the_new_max_age() -> None:
    fake = _FakeJetStream()
    fake.legacy = _live_stream(_DAY_S, subjects=[RUN_QUEUE_SUBJECT])

    await _queue(fake, max_age_s=8 * _DAY_S).ensure_stream(update=True)

    config = fake.updates[-1]
    assert config.subjects == [f"{RUN_QUEUE_SUBJECT_PREFIX}.>"]
    assert config.max_age == 8 * _DAY_S
    assert config.retention is RetentionPolicy.WORK_QUEUE
    assert config.num_replicas == 3
    assert config.duplicate_window == 120.0


class _InfoFailsOnceJS(_FakeJetStream):
    """The broker does not answer the first `stream_info`; it answers the next one."""

    def __init__(self) -> None:
        super().__init__()
        self.info_calls = 0

    async def stream_info(self, name: str) -> Any:
        self.info_calls += 1
        if self.info_calls == 1:
            raise nats.errors.TimeoutError
        return await super().stream_info(name)


async def test_a_failed_runner_declaration_is_finished_by_the_next_one() -> None:
    """INVARIANT (OME-2085 C7): the pool owes the stream its `max_age` until one declaration
    lands. A broker that fails one time at startup must not leave the 24 h retention for the
    life of the pod: the claim loop's plain declaration applies it."""
    fake = _InfoFailsOnceJS()
    fake.legacy = _live_stream(_DAY_S)
    queue = _queue(fake, max_age_s=8 * _DAY_S)

    with pytest.raises(nats.errors.TimeoutError):
        await queue.ensure_stream(update=True)
    assert fake.updates == []

    await queue.ensure_stream()

    assert [config.max_age for config in fake.updates] == [8 * _DAY_S]

    await queue.ensure_stream()

    assert len(fake.updates) == 1
    assert fake.info_calls == 2


class _CountingRefusalJS(_FakeJetStream):
    def __init__(self) -> None:
        super().__init__()
        self.refusals = 0

    async def update_stream(self, config: Any = None, **params: Any) -> object:
        self.refusals += 1
        raise BadRequestError(code=400, err_code=10_052, description="max age change refused")


async def test_a_refused_max_age_update_is_not_tried_again() -> None:
    """A refusal is the broker's answer, not a failure of the call: the pool runs on the old
    retention and does not ask again on each pull (spec section 8)."""
    fake = _CountingRefusalJS()
    fake.legacy = _live_stream(_DAY_S)
    queue = _queue(fake, max_age_s=8 * _DAY_S)

    await queue.ensure_stream(update=True)
    await queue.ensure_stream()

    assert fake.refusals == 1


@pytest.mark.parametrize("live_max_age", [30 * _DAY_S, 0.0, None])
async def test_a_runner_start_never_shortens_a_live_stream(
    live_max_age: float | None, caplog: pytest.LogCaptureFixture
) -> None:
    """INVARIANT: the pool only raises the retention. A smaller `max_age` deletes at once every
    message older than it, also a message that a worker holds for a live run. 0 and None are
    the broker's "no limit". An operator who wants less retention sets it on the broker."""
    caplog.set_level(logging.INFO, logger="screamingface_engine.runner_queue")
    fake = _FakeJetStream()
    fake.legacy = _live_stream(_DAY_S)
    fake.legacy.max_age = live_max_age

    await _queue(fake, max_age_s=8 * _DAY_S).ensure_stream(update=True)

    assert fake.updates == []
    assert ("keeps" in caplog.text) == bool(live_max_age)


class _UpdateTimesOutOnceJS(_FakeJetStream):
    def __init__(self) -> None:
        super().__init__()
        self.attempts = 0

    async def update_stream(self, config: Any = None, **params: Any) -> object:
        self.attempts += 1
        if self.attempts == 1:
            raise nats.errors.TimeoutError
        return await super().update_stream(config, **params)


async def test_an_unanswered_max_age_update_is_tried_again() -> None:
    """A timeout is not the broker's refusal. The debt stays, and the next declaration pays it."""
    fake = _UpdateTimesOutOnceJS()
    fake.legacy = _live_stream(_DAY_S)
    queue = _queue(fake, max_age_s=8 * _DAY_S)

    with pytest.raises(nats.errors.TimeoutError):
        await queue.ensure_stream(update=True)

    await queue.ensure_stream()

    assert [config.max_age for config in fake.updates] == [8 * _DAY_S]
