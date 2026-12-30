"""The ordinary root ``GET /?q=``'s topic claim: one execution kind per root topic (C14, Unit 6).

FEATURE: Unit 6 prepared Router inputs. Where the fleet switch publishes the claim
(`runs.prepared_wiring`), an ordinary root GET claims its topic's kind before it claims the topic,
reads the queue, holds an audience or schedules; a prepared GET owns its kind through its own
admission (`runs.prepared_admission`).
STORY: as a caller who reuses a prepared GET's capability for an ordinary one, I get the existing
code-less 409 and nothing of mine runs; the prepared run is unchanged.

INVARIANT: every answer is one the ordinary root GET already gives: the conflict 409 (no code, no
retry hint), the retryable 503 when the owner cannot be read, the capability 401 when a new
reservation finds the token expired on the database clock. No new success, header or code.
INVARIANT: an owner that cannot be read fails the start closed, before any effect: never the
legacy path, never a conflict.
INVARIANT: with no claim published (the switch off, a local App, Runs off) nothing is looked up.
WHY no claim after the App's shutdown hooks is not an open gap: the server stops serving requests
and ends or cancels every one in flight before those hooks withdraw the claim.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Final

from fastapi import Request

from screamingface_engine.auth import ProblemException
from screamingface_engine.rest.runs_boundary import signed_expiry
from screamingface_engine.rest.stopping import QUEUE_UNAVAILABLE_RETRY_AFTER_S
from screamingface_engine.runs.topic_owners import OrdinaryClaim, TopicOwners

_logger = logging.getLogger(__name__)

# WHY one detail that names no storage: the caller retries the same GET either way.
_UNKNOWN: Final = "the run could not be started; retry"


async def claim_ordinary_topic(request: Request, claims: Mapping[str, object]) -> None:
    """Claim the verified topic for an ordinary run, or raise the answer that refuses it.

    Raises:
        ProblemException: 409 when a prepared GET owns the topic; 503 (``Retry-After``) when
            its owner cannot be read; 401 when a new reservation finds the capability expired.
    """
    owners: TopicOwners | None = getattr(request.app.state, "topic_owners", None)
    if owners is None:
        return
    topic = str(claims["sub"])
    try:
        claim = await owners.claim_ordinary(topic, signed_expiry(claims))
    except Exception as exc:
        # INVARIANT: the type only; a driver's text is not this log's to keep.
        _logger.warning("ordinary topic not claimed topic=%s (%s)", topic, type(exc).__name__)
        raise ProblemException(
            status=503,
            title="Service Unavailable",
            detail=_UNKNOWN,
            headers={"Retry-After": str(QUEUE_UNAVAILABLE_RETRY_AFTER_S)},
        ) from None
    if claim is OrdinaryClaim.PREPARED:
        raise ProblemException(status=409, title="Conflict", detail="a run already exists")
    if claim is OrdinaryClaim.EXPIRED:
        raise ProblemException(
            status=401,
            title="Unauthorized",
            detail="missing, invalid, or expired capability token",
        )


__all__ = ["claim_ordinary_topic"]
