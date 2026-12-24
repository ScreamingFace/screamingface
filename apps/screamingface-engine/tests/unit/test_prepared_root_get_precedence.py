"""A full or unreadable queue never masks a prepared root GET's refusal (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. The caller's capacity is reserved inside the admission's
transaction, after every refusal and before its commit.
STORY: as an SDK caller whose GET repeats an admitted one, was stopped, expired or names an input I
cannot hold, I get that answer even while my queue is full, not an outage I would retry.

INVARIANT (order): the topic's decision (``409``, ``409 run_canceled``), the token's expiry on the
DB clock (``401``), the authority, the inputs (``400``), and only then the capacity
(``503 internal_error``).
INVARIANT: a refusal at full capacity, and the capacity refusal itself, leave no admission row,
hold or queued run of the GET.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import nats.errors
import pytest
from orm_cache_support import orm_cache_cleared
from prepared_claim_support import KEY, open_authority
from prepared_input_support import POSTGRES, SCHEMA, World, world
from run_registry_support import postgres_server
from test_prepared_root_get_start import (
    ALICE,
    INTERNAL,
    TOPIC,
    _admission,
    _answer,
    _get,
    _holds,
    _Node,
    _node,
    _nothing_admitted,
    _ready,
    _rows,
)

from screamingface_engine.rest.prepared_get import PREPARED_INPUT_UNAVAILABLE

pytestmark = POSTGRES
__all__ = ["orm_cache_cleared", "postgres_server", "world"]


async def _full(node: _Node) -> None:
    """The caller's one slot (cap 1) taken by another run."""
    await node.runner.schedule("t0", "'hi'", 60, identity={"X-User-Email": ALICE})


def _unreadable(node: _Node, monkeypatch: pytest.MonkeyPatch) -> None:
    """The queue's depth, which the capacity check reads, fails as a broker timeout."""

    async def depth() -> int:
        raise nats.errors.TimeoutError

    monkeypatch.setattr(node.queue, "depth", depth)


async def test_a_repeated_get_at_full_capacity_is_still_the_code_less_409(world: World) -> None:
    # The first run holds the caller's one slot: the repeat finds the queue full.
    node = _node(world.store(), cap=1)
    await _ready(world, node)
    assert (await _get(node)).status_code == 202

    body = _answer(await _get(node), 409, None)

    assert body["detail"] == "a run already exists"
    assert len(node.queue.published) == 1
    assert (await _rows(world.conn))["admission_decisions"] == 1


async def test_a_stop_marker_at_full_capacity_is_still_409_run_canceled(world: World) -> None:
    node = _node(world.store(), cap=1)
    await _ready(world, node)
    await _full(node)
    await world.conn.execute(
        f"INSERT INTO {SCHEMA}.admission_decisions (topic, marker_token_expires_at, "
        "marker_keep_until) VALUES ($1, clock_timestamp() + interval '1 hour', "
        "clock_timestamp() + interval '2 hours')",
        TOPIC,
    )

    _answer(await _get(node), 409, "run_canceled")

    marker = await _admission(world.conn)
    assert marker is not None and marker["admission_id"] is None
    assert await _holds(world.conn) == 0
    assert len(node.queue.published) == 1


async def test_a_token_expired_on_the_database_clock_at_full_capacity_is_still_401(
    world: World,
) -> None:
    node = _node(world.store(), cap=1, at=datetime.now(UTC) - timedelta(days=2))
    await _ready(world, node)
    await _full(node)

    body = _answer(await _get(node), 401, None)

    assert body["detail"] == "missing, invalid, or expired capability token"
    await _nothing_admitted(world.conn)
    assert len(node.queue.published) == 1


async def test_an_input_the_caller_cannot_hold_at_full_capacity_is_still_400(
    world: World,
) -> None:
    node = _node(world.store(), cap=1)
    await open_authority(world.conn, key_id=KEY.key_id)
    await _full(node)

    body = _answer(await _get(node), 400, "invalid_request")

    assert body["detail"] == PREPARED_INPUT_UNAVAILABLE
    await _nothing_admitted(world.conn)
    assert len(node.queue.published) == 1


async def test_an_input_the_caller_cannot_hold_with_an_unreadable_queue_is_still_400(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    node = _node(world.store())
    await open_authority(world.conn, key_id=KEY.key_id)
    _unreadable(node, monkeypatch)

    _answer(await _get(node), 400, "invalid_request")

    await _nothing_admitted(world.conn)
    assert node.queue.calls == 0


async def test_an_unreadable_queue_after_every_check_passed_is_503_internal_error(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    node = _node(world.store())
    await _ready(world, node)
    _unreadable(node, monkeypatch)

    body = _answer(await _get(node), 503, INTERNAL[0])

    assert body["detail"] == INTERNAL[1]
    await _nothing_admitted(world.conn)
    assert node.queue.calls == 0
