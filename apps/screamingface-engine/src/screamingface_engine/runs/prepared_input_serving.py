"""Serving the workers' prepared Router input begins and reads from the App (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. A worker that won a run's claim asks the App for a grant
(`runs.prepared_begin_service`), and the run's child reads its stored bytes with that grant
(`runs.prepared_read_service`). Both arrive over Core NATS request/reply
(`adapters.prepared_input_nats`).

INVARIANT: nothing is served unless the store is open (`runs.prepared_inputs`, never on this
release), the queue runner schedules the runs and the grant key is set. A worker whose begin finds
no responder reads it as an outage, and runs nothing.
INVARIANT: a set key too short to sign with fails the start, whether the store is open or not, and
the error never carries the key.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from functools import partial
from typing import Final, Protocol

from screamingface_engine.adapters.factory import build_topic_claims
from screamingface_engine.adapters.prepared_input_nats import PreparedInputResponder
from screamingface_engine.config import Settings
from screamingface_engine.runs.prepared_authority import ClaimAuthority
from screamingface_engine.runs.prepared_begin_service import BeginService, ClaimReader
from screamingface_engine.runs.prepared_grant import MIN_KEY_BYTES, GrantKey, grant_key
from screamingface_engine.runs.prepared_inputs import PreparedInputStore
from screamingface_engine.runs.prepared_read_service import ReadService

logger = logging.getLogger(__name__)

KEY_ENV: Final = "URL4_CLOUD_PREPARED_INPUT_GRANT_KEY"


class PreparedInputConfigError(RuntimeError):
    """The App was given a prepared input setting it must not start with: a grant key it must not
    sign with, or the capability advertised with the fleet switch off. Startup fails."""


class ClaimBucket(ClaimReader, Protocol):
    """The claim bucket a begin is checked against, closed by the serving that built it."""

    async def close(self) -> None: ...


class _Serves(Protocol):
    async def run(self) -> None: ...


class PreparedInputServing:
    """Answers begins and reads while it runs.

    INVARIANT: building one takes nothing. `run` builds the claim bucket, serves until cancelled,
    and closes the bucket, so a start that fails after building one leaves nothing open.
    """

    def __init__(
        self, responder: Callable[[ClaimBucket], _Serves], claims: Callable[[], ClaimBucket]
    ) -> None:
        self._responder = responder
        self._claims = claims

    async def run(self) -> None:
        bucket = self._claims()
        try:
            await self._responder(bucket).run()
        finally:
            try:
                await bucket.close()
            except Exception:
                # WHY logged, not raised: a close that fails must not replace the cancellation
                # that stops the App.
                logger.exception("the prepared input claim bucket did not close cleanly")


def prepared_input_serving(
    settings: Settings,
    store: PreparedInputStore | None,
    *,
    claims: Callable[[], ClaimBucket] | None = None,
) -> PreparedInputServing | None:
    """What serves ``store``'s begins and reads, or None when nothing may be served.

    ``claims`` builds the claim bucket the serving reads while it runs; by default the deployed
    one (`adapters.factory.build_topic_claims`).

    Raises:
        PreparedInputConfigError: a grant key is set, but too short to sign with.
    """
    key = _key(settings)
    if store is None or settings.runner != "queue":
        return None
    if key is None:
        logger.warning("prepared Router inputs are stored but not served: %s is not set", KEY_ENV)
        return None
    authority = ClaimAuthority(store, key)
    reads = ReadService(authority)

    async def read(body: bytes, room: int) -> tuple[str, bytes, float | None]:
        answer = await reads.answer(body, room)
        return answer.status, answer.body, answer.leave_by

    def responder(bucket: ClaimBucket) -> PreparedInputResponder:
        begins = BeginService(bucket, authority)
        return PreparedInputResponder(settings.nats_url, begin=begins.answer, read=read)

    return PreparedInputServing(responder, claims or partial(build_topic_claims, settings))


def _key(settings: Settings) -> GrantKey | None:
    try:
        return grant_key(settings.prepared_input_grant_key)
    except ValueError:
        raise PreparedInputConfigError(
            f"{KEY_ENV} is too short to sign grants with; it must be at least {MIN_KEY_BYTES} bytes"
        ) from None


__all__ = [
    "KEY_ENV",
    "ClaimBucket",
    "PreparedInputConfigError",
    "PreparedInputServing",
    "prepared_input_serving",
]
