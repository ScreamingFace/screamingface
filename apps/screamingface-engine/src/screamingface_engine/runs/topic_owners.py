"""One execution kind per root topic: the claim both root GET kinds take (C14, Unit 6).

FEATURE: Unit 6 prepared Router inputs. A root topic starts an ordinary run or a prepared one,
never both. Two Apps can each see an empty queue tail for one topic, so the kind is decided here,
in `public.c14_topic_owners` (migration 0007): the first committed claim fixes it for good.
STORY: as a caller who reuses one capability for the other kind of run, on any App, I am refused
before anything of mine is held, queued or charged, and the first run is unchanged.

INVARIANT: a claim inserts the topic's owner when it has none, else locks and reads the owner
with a separate `SELECT ... FOR UPDATE`: under READ COMMITTED a conflict can be invisible to the
INSERT's snapshot (PostgreSQL 16, 13.2.1), and each later statement takes a new one. Both claims
state READ COMMITTED first, so the database's default isolation cannot change this.
INVARIANT: an owner removed between the insert and the lock is unknown (`OwnerLost`), never a win:
the claim fails and nothing is published.
INVARIANT: no statement here changes a kind or shortens a retention; every owner is kept for good
until a retention bound is proved.
INVARIANT (lock order): a prepared admission takes the topic's decision, then its owner
(`runs.prepared_admission`); the ordinary claim takes the owner alone; a stop takes the decision
alone. No path takes the owner, then the decision.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum, StrEnum
from typing import Final

from tortoise.backends.base.client import BaseDBAsyncClient

from screamingface_engine.runs.prepared_input_rows import db_now
from screamingface_engine.runs.prepared_inputs import PreparedInputStore

OWNERS: Final = "public.c14_topic_owners"
# INVARIANT: the first statement of a claim's transaction, before any query takes a snapshot.
READ_COMMITTED: Final = "SET TRANSACTION ISOLATION LEVEL READ COMMITTED"
# WHY 3 s for the ordinary claim: it waits only behind a claim of the same topic, and an ordinary
# GET that cannot learn its topic's kind soon fails closed with the retryable 503 rather than
# holding its request; the store's own transaction deadline bounds everything else.
LOCK_TIMEOUT: Final = "SET LOCAL lock_timeout = '3000ms'"


class Kind(StrEnum):
    """The two kinds of run a root topic can start."""

    ORDINARY = "ordinary"
    PREPARED = "prepared"


class OwnerLost(Exception):
    """The topic's owner was removed between the claim's insert and its lock: unknown."""


@dataclass(frozen=True, slots=True)
class Owner:
    """The topic's owner after a claim; ``new`` when this claim inserted it."""

    kind: Kind
    new: bool


async def claim_kind(conn: BaseDBAsyncClient, topic: str, kind: Kind) -> Owner:
    """Claim ``topic`` for ``kind`` inside the caller's READ COMMITTED transaction.

    Answers the owner, ``kind`` or the other one; locks the owner row until the transaction ends.

    Raises:
        OwnerLost: the owner the insert found was removed before the lock read it.
    """
    inserted = await conn.execute_query_dict(
        f"INSERT INTO {OWNERS} (topic, kind, retain_until) VALUES ($1, $2, 'infinity') "
        "ON CONFLICT (topic) DO NOTHING RETURNING kind",
        [topic, kind.value],
    )
    if inserted:
        return Owner(kind, new=True)
    locked = await conn.execute_query_dict(
        f"SELECT kind FROM {OWNERS} WHERE topic = $1 FOR UPDATE", [topic]
    )
    if not locked:
        raise OwnerLost()
    return Owner(Kind(locked[0]["kind"]), new=False)


class OrdinaryClaim(Enum):
    """An ordinary root GET's claim: go on, refuse with the conflict, or refuse its capability."""

    OWNED = "owned"
    PREPARED = "prepared"
    EXPIRED = "expired"


class _Expired(Exception):
    """Rolls back a new ordinary owner whose capability expired before the claim made it."""


class TopicOwners:
    """The ordinary root GET's claim, on the settlement store's PostgreSQL pool."""

    def __init__(self, store: PreparedInputStore) -> None:
        self._store = store

    async def claim_ordinary(self, topic: str, expires_at: datetime | None) -> OrdinaryClaim:
        """Claim ``topic`` for an ordinary run, in its own short transaction.

        ``expires_at``: the capability's signed ``exp``, None when it has none.
        INVARIANT: an ordinary owner is never refused here: the existing ordinary checks decide
        a repeat. A new owner is kept only if the capability is still unexpired on the database
        clock under the lock: a request paused after its authentication reserves nothing.

        Raises:
            OwnerLost: the owner was removed under the claim.
            TimeoutError: the store did not answer in time (whatever `transact` raises), or any
                database error, a lock wait past `LOCK_TIMEOUT` included.
        """

        async def work(conn: BaseDBAsyncClient) -> OrdinaryClaim:
            await conn.execute_script(READ_COMMITTED)
            await conn.execute_script(LOCK_TIMEOUT)
            owner = await claim_kind(conn, topic, Kind.ORDINARY)
            if owner.kind is Kind.PREPARED:
                return OrdinaryClaim.PREPARED
            if owner.new and expires_at is not None and await db_now(conn) >= expires_at:
                raise _Expired()
            return OrdinaryClaim.OWNED

        try:
            return await self._store.transact(work)
        except _Expired:
            return OrdinaryClaim.EXPIRED


__all__ = [
    "LOCK_TIMEOUT",
    "OWNERS",
    "READ_COMMITTED",
    "Kind",
    "OrdinaryClaim",
    "Owner",
    "OwnerLost",
    "TopicOwners",
    "claim_kind",
]
