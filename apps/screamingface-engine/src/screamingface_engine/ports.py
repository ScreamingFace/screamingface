"""screamingface-engine's local widening of the ports it does not own.

`url4.streaming.interfaces.JobRunner` is the abstract substrate port, and it lives
in the engine distribution: it describes scheduling a run in terms every substrate
shares. Carrying the CALLER's verified identity to aigateway is not one of those
terms — it is this app's deployment concern (see
:data:`screamingface_engine.job_env.IDENTITY_HEADER_ENV`), and aigateway is not
part of the url4 language.

So the parameter is declared HERE rather than on the engine's port. Adding an
optional keyword-only argument in an override widens the contract — every caller
written against the base port still type-checks — which is what lets the two
adapters accept identity without `packages/url4` gaining a concept that only this
app has.

A shared leaf by construction: it imports nothing from `screamingface_engine` beyond
the abstract port, so both the control plane and the run mode may import it
(`.claude/scripts/check_layering.py`).
"""

from __future__ import annotations

import contextlib
from abc import abstractmethod
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Mapping
from datetime import datetime
from enum import Enum
from typing import Literal, Protocol, runtime_checkable
from uuid import UUID

from screamingface_engine.job_env import RunShape
from url4.streaming.interfaces import JobRunner
from url4.streaming.protocol import CachePolicy, ErrorInfo, OutboundFrame

type TerminalStatus = Literal["succeeded", "failed", "stopped", "timed_out"]
"""A run's terminal status, as its `terminated` frame carries it."""


class QueueReadError(RuntimeError):
    """The stream tail could not be read — a TRANSIENT broker failure, not an answer.

    Distinct from "no frame" (which `last_frame` returns as `None`): this says the read
    itself failed — a `nats.errors.Error` that is not a JetStream `APIError` (a request
    timeout, a closed connection, a reconnect in flight). Callers that must not mistake
    "unreadable" for "empty" — the worker's claim-time dedupe gate — catch this and skip
    the claim, leaving the message for redelivery, instead of either acting on a phantom
    `None` or letting the error escape into a shared task group.
    """


class AppendOutcome(Enum):
    """What one conditional append of a frame after the subject's last one found (Unit 6, C14).

    INVARIANT: only WRITTEN and TERMINAL_PRESENT end a writer's step; after either other answer a
    later writer appends the frame, so neither may be read as "nothing to do".
    """

    WRITTEN = "written"
    """This append stored the frame."""
    TERMINAL_PRESENT = "terminal_present"
    """The subject already ends with a terminal frame; nothing was written."""
    CONFLICT_EXHAUSTED = "conflict_exhausted"
    """Every try lost to another writer's frame; nothing of this writer's was stored."""
    UNREADABLE = "unreadable"
    """The subject could not be read, or the write's answer was lost: it may have been stored."""


class StoppedBeforeSchedule(Exception):
    """`schedule()` found its topic already stopped by a bound stop (E5 P1 spec D12): nothing
    runs. WHY an error and not a normal return: the start must answer as canceled, and must not
    log or trace the run as scheduled."""


class PreparedStartUnsupported(Exception):
    """This substrate cannot start a run that reads prepared Router inputs (Unit 6, C14): it
    called no ``admit`` and scheduled nothing."""


type Reserve = Callable[[], Awaitable[None]]
"""A prepared start's capacity check (Unit 6, C14): it reserves the run's capacity, or raises what
`schedule`'s capacity check raises."""

type PreparedAdmit = Callable[[Reserve], Awaitable[UUID]]
"""A prepared start's admission (Unit 6, C14): it decides, calls ``reserve`` once, after its own
refusals and before its commit, then commits and returns the admission id."""

type PreparedStopped = Callable[[UUID], Awaitable[bool]]
"""Whether a stop of the admission ``PreparedAdmit`` returned has committed (Unit 6, C14), read
from the decision whichever App committed it. Raises when it cannot tell."""

type PreparedFailure = Callable[[str, str, str], Awaitable[bool | None]]
"""Runs' decision of a failure the queue's own writers make (Unit 6, C14): ``(topic, code,
message)`` commits ``failed`` for the prepared root GET that holds ``topic`` and appends the kind
that stands, this failure's frame when it won. None when no prepared GET holds the topic: the
writer writes as for any run. Raises when the decision could not be read: the writer writes
nothing."""


@runtime_checkable
class PreparedReplay(Protocol):
    """A stream binding with the prepared reader rule (Unit 6, C14).

    WHY a rule of its own: a prepared GET's terminal is appended again once the frames above it
    were evicted, at a producer sequence that starts over below a resuming reader's cursor. The
    ordinary read skips it, and that reader would wait for frames that never come.
    """

    def subscribe_ending_below(
        self, topic: str, from_sequence: int, ends: Callable[[], Awaitable[bool]]
    ) -> AsyncIterator[OutboundFrame]:
        """Read as `EventConsumer.subscribe` from ``from_sequence``. At a terminal frame below it,
        await ``ends``: True ends the read with `StreamNotFoundError`, False skips the terminal as
        `subscribe` does, and what it raises ends the read."""
        ...


class IdentityAwareJobRunner(JobRunner):
    """A :class:`JobRunner` whose ``schedule`` also carries the caller's verified
    identity and the run's cache policy.

    ``identity`` is canonical header name → value, exactly as
    :func:`screamingface_engine.job_env.identity_from_headers` produces it. An
    adapter serializes it onto the run's environment with
    :func:`screamingface_engine.job_env.identity_to_env`; the Runner reads it back
    and renders it onto its outgoing aigateway request.

    WHY it is not simply forwarded as headers: the App that receives them and the
    Runner Pod that calls aigateway are different processes, and the outgoing
    request does not exist yet when the headers arrive. Identity has to be captured,
    serialized, and re-rendered.

    ``cache`` takes that same path for the same reason, and is declared HERE rather
    than on the engine's port for the same one again: whether a run participates in
    some GATEWAY's response cache is this app's deployment concern, not a term of
    the url4 language. It is the run's RESOLVED policy — both carriers have already
    been reconciled (:mod:`screamingface_engine.rest.cache_policy`) — or ``None``
    when the caller of this port stated nothing at all, which stays distinguishable
    from an explicit opt-out all the way down.

    INVARIANT: per RUN. It must never be folded into world configuration shared by every run in a
    process — in local mode those runs share one event loop, so a policy parked there is one
    caller's directive that another caller's run reads.

    ``capture`` and ``replay_frozen_copy`` (OME-1307) are the run's frozen-copy mode: capture a new
    copy, or replay the copy with that id. Both default to a normal run, are never both set, and
    are per RUN for the same reason; they ride the same path as ``answer_seed``.

    ``enqueued_at`` (E5 P1 spec D12) is when the run's deadline starts; ``None`` means when it is
    queued. A bound start passes its bind moment, which precedes any cancel of it, so the cancel's
    tombstone outlives every moment the run could still start. A substrate that starts the run at
    once has no queue wait and ignores it.

    ``result_prefix`` and ``exclusive`` (E5 P2 spec D7, D9a) are set by the Engine's driver on
    every start it sends, and by nothing else: the runner writes the result under the prefix in
    the run-results store, and a worker claims the topic before it runs an exclusive start.

    ``deadline_at`` (OME-2085 spec C1, C3) is the moment, in UTC, at which a detached Run's
    Candidate must end. Only the Engine's driver sets it, and only for a detached Run. The run
    keeps ``deadline_s`` as its start window, and a worker gives the run the time that is left
    to ``deadline_at``. It is None for every other run, and the message then has no new key, so
    an old worker reads today's message.

    ``source_credentials`` (SyftHub route, spec D6.5, plan PD9) is the caller's `URL4-Auth-Token`
    credential, host -> token, or None. It goes on the same path as ``identity``: an adapter writes
    it with `source_credentials.source_credentials_to_env`, and the run reads it back into
    `RequestScope.source_credentials`. INVARIANT (owner decision N5): plain text, per RUN; never
    logged, never forwarded to aigateway.
    """

    @abstractmethod
    async def schedule(
        self,
        topic: str,
        url4: str,
        deadline_s: int,
        *,
        traceparent: str | None = None,
        credential: str | None = None,
        identity: Mapping[str, str] | None = None,
        cache: CachePolicy | None = None,
        answer_seed: int | None = None,
        client_version: str | None = None,
        shape: RunShape = "expression",
        chat_input: str | None = None,
        capture: bool = False,
        replay_frozen_copy: str | None = None,
        enqueued_at: datetime | None = None,
        result_prefix: str | None = None,
        exclusive: bool = False,
        deadline_at: datetime | None = None,
        source_credentials: Mapping[str, str] | None = None,
    ) -> str:
        """`chat_input` is the CHAT_INPUT blob ref of a `chat` run (chat-run erd §2.2); other
        shapes pass None."""
        ...

    async def schedule_prepared(
        self,
        topic: str,
        url4: str,
        deadline_s: int,
        *,
        admit: PreparedAdmit,
        stopped: PreparedStopped | None = None,
        traceparent: str | None = None,
        identity: Mapping[str, str] | None = None,
        cache: CachePolicy | None = None,
        answer_seed: int | None = None,
        client_version: str | None = None,
        capture: bool = False,
        replay_frozen_copy: str | None = None,
        source_credentials: Mapping[str, str] | None = None,
        result_prefix: str | None = None,
        exclusive: bool = False,
        deadline_at: datetime | None = None,
    ) -> str:
        """Start the run of a prepared start (Unit 6, C14), as `schedule` does: an admitted root
        GET, or a Run's marked Candidate, for which the driver sets ``result_prefix``,
        ``exclusive`` and ``deadline_at`` as it does on `schedule`.

        INVARIANT: after the publish, a start given ``stopped`` keeps no record of its run and
        frees its capacity once ``stopped`` reads a committed stop of its admission: no schedule
        outlives a stop that committed before the record was read back. A ``stopped`` that cannot
        tell frees nothing.

        INVARIANT (order): ``admit`` decides first and calls the substrate's capacity check as
        its ``reserve``, after its own refusals and before its commit; the run, marked with the
        admission id ``admit`` returned, follows the commit. So a full substrate never masks a
        refusal, a capacity refusal commits nothing, and nothing runs unless ``admit`` returned
        after it reserved. A start that ran nothing frees its capacity, whatever ``admit`` did.
        WHY a default that refuses: a substrate that cannot run a prepared input must fail
        closed, never run the start as an ordinary run.

        Raises:
            PreparedStartUnsupported: this substrate runs no prepared input; ``admit`` never ran.
            StoppedBeforeSchedule: a bound stop of the topic landed before the run was queued,
                before ``admit``, at its ``reserve`` or after it; or ``stopped`` read a committed
                stop of the admission after the publish.
            RuntimeError: ``admit`` returned without calling ``reserve``; nothing runs.
            Whatever ``admit`` raises, and what `schedule` raises.
        """
        raise PreparedStartUnsupported(topic)

    @contextlib.contextmanager
    def start_attempt(self, topic: str) -> Iterator[None]:
        """Wrap one start of `topic`, from before its bind until it has scheduled or failed.

        WHY: a substrate that keeps a stop for a topic not yet scheduled (`stop_bound`) needs
        it only while a start that bound before the cancel can still reach `schedule()`. A
        start that binds after the cancel is refused at the bind (E5 P1 spec R2). The queue
        keeps its stop as a tombstone instead, so the default records nothing.
        """
        yield

    async def last_frame(self, topic: str) -> OutboundFrame | None:
        """The topic's newest frame, or None when it has none (E5 P2 spec R7).

        FEATURE: a detached Run (OME-1837). The driver settles a Candidate whose run ended but
        whose outcome never arrived from that frame. A substrate that keeps no frames answers
        None, and such a Candidate waits for reconcile instead.

        Raises:
            QueueReadError: the stream could not be read: not an answer.
        """
        return None

    async def stop_bound(self, topic: str) -> None:
        """Stop a topic a Run bound (E5 P1 spec D12): one this App queued, or is about to.

        WHY its own method: the Run registry is the durable record that the topic was meant to
        run, so a substrate that otherwise skips a topic it has no record of scheduling (the
        queue after an App restart, or before its publish lands) must still keep it from
        starting. Any other substrate stops it as usual.
        """
        await self.stop(topic)

    async def stop_landed(self, topic: str) -> bool:
        """Whether a stop of ``topic`` has landed, so the Run need no longer owe it (E5 P2 spec
        R9). True here: a substrate where nothing else can run the topic once it is stopped.

        Raises:
            QueueReadError: the stream could not be read: not an answer.
        """
        return True

    async def append_prepared_terminal(
        self, topic: str, status: TerminalStatus, error: ErrorInfo | None
    ) -> AppendOutcome:
        """Append a prepared root GET's committed terminal as its run's own (root) frame, after the
        subject's last frame and only while no terminal is there (Unit 6, C14).

        WHY a default that refuses: a substrate that runs no prepared input has no prepared
        subject, and must never write a terminal a prepared GET did not commit.

        Raises:
            PreparedStartUnsupported: this substrate runs no prepared input.
        """
        raise PreparedStartUnsupported(topic)

    def observe_prepared_terminals(
        self, observe: Callable[[TerminalStatus, TerminalStatus], None]
    ) -> None:
        """Have each `append_prepared_terminal` that finds a terminal already ending the subject
        report ``observe(appended, found)``, from the read it already made (Unit 6, C14).

        WHY a default that does nothing: a substrate that appends no prepared terminal finds none.
        """
        del observe

    async def stop_prepared(self, topic: str) -> None:
        """The bound stop of a prepared root GET (Unit 6, C14): ask whichever worker holds the
        topic to stop it, whatever the subject's tail shows. Returns once the ask was sent,
        answered or not. Writes no frame, no tombstone and no stop record.

        Raises:
            PreparedStartUnsupported: this substrate runs no prepared input.
            Whatever the transport raises when the ask could not be sent.
        """
        raise PreparedStartUnsupported(topic)

    async def settle_prepared_stop(self, topic: str, admission_id: UUID) -> None:
        """A committed stop of ``admission_id`` that its own GET confirmed after the start's
        ``stopped`` could not tell (Unit 6, C14): free what that read would have freed, the
        record and the capacity of that start, and nothing of any other start of ``topic``.

        WHY a default that does nothing: a substrate that keeps no record of a prepared start
        has nothing to free.
        """
