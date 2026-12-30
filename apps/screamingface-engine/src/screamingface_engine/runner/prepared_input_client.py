"""A run's client for its prepared Router inputs, over the App's read channel (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. A run whose worker's begin was granted holds that grant.
It authorizes every source it names, then reads each generation once, one request each on
`subjects.PREPARED_INPUT_READ_SUBJECT` (`prepared_input_wire`); the App rechecks the grant and the
whole group at every read.

INVARIANT: a refusal is the input's, never the run's to retry: `PreparedInputUnavailable` from an
authorize, None from a read. The App's ``invalid`` answer, held bytes that are not whole, is
`PreparedInputInvalid` from either. No answer in time, no responder, a broken connection and the
App's own ``outage`` answer are outages (`PreparedInputOutage`). An answer the client cannot parse
is a refusal, never bytes.
INVARIANT (cutoff): read bytes are handed on only strictly before their budget, counted from before
the ask and capped by the request's timeout, runs out; an ``ok`` read with no valid budget is a
refusal. Bytes discarded here did cross the network: only the App's own check sends none.
INVARIANT: the grant stays in this process. It arrives on the worker's private launch pipe
(`child_protocol.RunSpec.grant`), rides each request to the App, and is never logged, shown or
put in the environment.
"""

from __future__ import annotations

import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Mapping
from contextlib import asynccontextmanager
from typing import Final, Protocol
from uuid import UUID

import nats
from nats.errors import Error as NatsError

from screamingface_engine import prepared_input_wire as wire
from screamingface_engine.subjects import PREPARED_INPUT_READ_SUBJECT
from screamingface_engine.world.router_prepared_input import (
    BoundSource,
    PreparedInputAuthority,
    PreparedInputContext,
    PreparedInputInvalid,
    PreparedInputOutage,
    PreparedInputUnavailable,
    SourceBinding,
)

logger = logging.getLogger(__name__)

REQUEST_TIMEOUT_S: Final = 10.0
"""How long a run waits for one answer: the App answers or refuses well inside it."""
READ_DISCARDED: Final = "prepared input read discarded"
"""The event an ``ok`` read the run does not hand on logs: no valid budget, or past it."""

# WHY these and no wider: a programming error must surface, not read as an App that is down.
_OUTAGES: Final = (NatsError, TimeoutError)


class _Reply(Protocol):
    @property
    def data(self) -> bytes: ...

    @property
    def headers(self) -> Mapping[str, str] | None: ...


class _Requests(Protocol):
    async def request(self, subject: str, payload: bytes = b"", timeout: float = 0.5) -> _Reply: ...


class _Connection(_Requests, Protocol):
    async def close(self) -> None: ...


Connect = Callable[[str], Awaitable[_Connection]]


class PreparedInputClient:
    """One run's authority over its prepared inputs (`PreparedInputAuthority`), asked of the App."""

    def __init__(
        self,
        nc: _Requests,
        grant: str,
        *,
        timeout_s: float = REQUEST_TIMEOUT_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._nc = nc
        self._grant = grant
        self._timeout_s = timeout_s
        self._clock = clock

    async def authorize(self, refs: tuple[SourceBinding, ...]) -> tuple[BoundSource, ...]:
        """One generation for each of ``refs``, in order, as the App granted them."""
        if not refs:
            return ()
        status, body, _ = await self._ask(wire.encode_authorize(self._grant, _wire_refs(refs)))
        generations = wire.decode_generations(body, len(refs)) if status == wire.OK else None
        if generations is None:
            raise PreparedInputUnavailable()
        return tuple(
            BoundSource(source, str(generation), generation)
            for source, generation in zip(refs, generations, strict=True)
        )

    async def read_verified(self, group: tuple[BoundSource, ...]) -> bytes | None:
        """The bytes of the one generation every grant in ``group`` names, else None."""
        generation = _one_generation(group)
        if generation is None:
            return None
        refs = _wire_refs(bound.source for bound in group)
        # The hand-off cutoff: the budget counts from before the ask, so transit and this run's own
        # scheduling after the answer arrived both spend it.
        started = self._clock()
        status, body, headers = await self._ask(wire.encode_read(self._grant, generation, refs))
        return body if status == wire.OK and self._in_time(started, headers) else None

    def _in_time(self, started: float, headers: Mapping[str, str] | None) -> bool:
        """Whether an ``ok`` read asked at ``started`` may be handed on now: strictly before its
        budget, capped by this request's own timeout, runs out.

        INVARIANT: this is the hand-off: nothing awaits between this read of the clock and the
        caller taking the bytes (`router_prepared_input.resolve_authorized_definitions`).
        """
        budget = wire.budget_of(headers)
        if budget is None:
            logger.warning("%s reason=no_budget", READ_DISCARDED)
            return False
        if self._clock() < started + min(budget / 1000, self._timeout_s):
            return True
        logger.warning("%s reason=late", READ_DISCARDED)
        return False

    async def _ask(self, payload: bytes) -> tuple[str | None, bytes, Mapping[str, str] | None]:
        try:
            reply = await self._nc.request(
                PREPARED_INPUT_READ_SUBJECT, payload, timeout=self._timeout_s
            )
        except _OUTAGES:
            raise PreparedInputOutage() from None
        status = wire.status_of(reply.headers)
        if status == "outage":
            raise PreparedInputOutage()
        # WHY raised here, not returned as a refusal: corrupt held bytes are a permanent
        # `router_input_invalid`, never the `router_input_unavailable` a None read becomes.
        if status == "invalid":
            raise PreparedInputInvalid()
        return status, reply.data, reply.headers


def prepared_input_opener(
    nats_url: str,
    grant: str,
    *,
    connect: Connect = nats.connect,
    timeout_s: float = REQUEST_TIMEOUT_S,
) -> PreparedInputContext:
    """Opens the run's authority on a connection of its own, closed when the run leaves it.

    INVARIANT: close, never drain: every request awaits its answer, so nothing is left to drain,
    and a drain raises while the client reconnects.
    """

    @asynccontextmanager
    async def opened() -> AsyncIterator[PreparedInputAuthority]:
        try:
            nc = await connect(nats_url)
        except (*_OUTAGES, OSError):
            raise PreparedInputOutage() from None
        try:
            yield PreparedInputClient(nc, grant, timeout_s=timeout_s)
        finally:
            try:
                await nc.close()
            except (NatsError, OSError):
                logger.warning("the prepared input connection did not close cleanly", exc_info=True)

    return opened


def _one_generation(group: tuple[BoundSource, ...]) -> UUID | None:
    """The generation every grant of ``group`` names, if they name one this client gave."""
    first = group[0].proof if group else None
    if not isinstance(first, UUID):
        return None
    same = all(bound.proof == first and bound.generation == str(first) for bound in group)
    return first if same else None


def _wire_refs(sources: Iterable[SourceBinding]) -> tuple[wire.Ref, ...]:
    return tuple((source.binding, source.kind, source.sha256) for source in sources)


__all__ = ["REQUEST_TIMEOUT_S", "Connect", "PreparedInputClient", "prepared_input_opener"]
