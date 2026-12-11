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
from collections.abc import Iterator, Mapping
from datetime import datetime

from screamingface_engine.job_env import RunShape
from url4.streaming.interfaces import JobRunner
from url4.streaming.protocol import CachePolicy, OutboundFrame


class QueueReadError(RuntimeError):
    """The stream tail could not be read — a TRANSIENT broker failure, not an answer.

    Distinct from "no frame" (which `last_frame` returns as `None`): this says the read
    itself failed — a `nats.errors.Error` that is not a JetStream `APIError` (a request
    timeout, a closed connection, a reconnect in flight). Callers that must not mistake
    "unreadable" for "empty" — the worker's claim-time dedupe gate — catch this and skip
    the claim, leaving the message for redelivery, instead of either acting on a phantom
    `None` or letting the error escape into a shared task group.
    """


class StoppedBeforeSchedule(Exception):
    """`schedule()` found its topic already stopped by a bound stop (E5 P1 spec D12): nothing
    runs. WHY an error and not a normal return: the start must answer as canceled, and must not
    log or trace the run as scheduled."""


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
