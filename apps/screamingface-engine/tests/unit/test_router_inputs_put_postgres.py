"""``PUT /v1/router-inputs`` over the real prepared input store on PostgreSQL (C14).

FEATURE: Unit 6 prepared Router inputs, explicit preparation.
STORY: as an SDK caller, I upload a Router input once and get the receipt of the row the Engine
committed; a refused or abandoned upload leaves nothing behind.
WHY this module beside the stand-in one: only here do the route's answers meet the authority's
rows, so the receipt is the committed row's and a refusal's release is the store's own.
INVARIANT: the route hands the store the owner key, never the email (`owner_key`).
INVARIANT: a body that is refused, stalls or is abandoned leaves no row and no staged
charge, for its owner or globally.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from prepared_input_support import POSTGRES, World, digest, world
from router_inputs_support import (
    ALICE,
    HEX,
    JSON,
    QUESTION,
    Upload,
    assert_closing_503,
    engine,
    head,
    is_private,
    leave_mid_body,
    path,
    put,
)
from router_support import fixed_definition
from run_registry_support import postgres_server

from screamingface_engine.rest import router_inputs
from screamingface_engine.router_definition import canonical
from screamingface_engine.runs.prepared_input_quota import Ceiling, QuotaLimits
from screamingface_engine.runs.records import owner_key

pytestmark = POSTGRES
__all__ = ["postgres_server", "world"]

OWNER = owner_key(ALICE)
W = timedelta(hours=24)


async def assert_nothing_left(world: World) -> None:
    """No row, and no staged charge for the owner or the node."""
    assert await world.generations() == []
    for scope, subject in (("principal", OWNER), ("global", "*")):
        usage = await world.usage(scope, subject)
        assert (usage["staged_objects"], usage["staged_bytes"]) == (0, 0)


async def test_a_put_answers_the_receipt_of_the_row_it_commits_and_a_repeat_the_same(
    world: World,
) -> None:
    app = engine(world.store())

    first = await put(app, path(), head())

    assert first.status_code == 200 and is_private(first)
    (row,) = await world.generations()
    assert (row["state"], bytes(row["payload"])) == ("committed", QUESTION)
    assert row["principal_key"] == OWNER and ALICE not in str(dict(row))
    # The receipt's expiry is the row's, floored to the whole second in UTC (C14).
    expiry = row["base_expiry"].astimezone(UTC)
    assert first.json() == {
        "contract": "router-input-ref-v1",
        "kind": "question",
        "sha256": "sha256:" + HEX,
        "size_bytes": len(QUESTION),
        "expires_at": expiry.replace(microsecond=0, tzinfo=None).isoformat() + "Z",
    }

    again = await put(app, path(), head(), Upload(QUESTION))

    # A repeat while valid reads no body and answers the same bytes from the same row.
    assert again.status_code == 200 and again.content == first.content
    assert len(await world.generations()) == 1
    assert (await world.usage("principal", OWNER))["committed_objects"] == 1


async def test_a_definition_is_stored_only_when_it_is_one(world: World) -> None:
    app = engine(world.store())
    valid = canonical(fixed_definition())

    stored = await put(app, path("definition", digest(valid)), head(JSON), valid)

    assert stored.status_code == 200
    assert (stored.json()["kind"], stored.json()["size_bytes"]) == ("definition", len(valid))

    other = canonical({"policy": "none"})
    refused = await put(app, path("definition", digest(other)), head(JSON), other)

    assert (refused.status_code, refused.json()["code"]) == (422, "invalid_request")
    assert is_private(refused)
    assert len(await world.generations()) == 1


async def test_a_definition_whose_policy_is_a_profile_policy_is_a_422_and_leaves_nothing(
    world: World,
) -> None:
    # WHY: a named profile's `unique-argmax-v1` parses as `D` but is never a prepared Router (C2).
    data = canonical(fixed_definition(policy={"type": "unique-argmax-v1"}))

    response = await put(engine(world.store()), path("definition", digest(data)), head(JSON), data)

    assert (response.status_code, response.json()["code"]) == (422, "invalid_request")
    assert is_private(response)
    await assert_nothing_left(world)


async def test_the_callers_own_ceiling_is_a_429_and_a_retry_at_it_is_still_answered(
    world: World,
) -> None:
    app = engine(world.store(QuotaLimits(principal=Ceiling(1, 134_217_728))))
    first = await put(app, path(), head())
    assert first.status_code == 200

    # The retry with no Content-Length at the ceiling is answered, and reads no body byte.
    retry = Upload(QUESTION)
    again = await put(app, path(), head(), retry)
    assert again.content == first.content and retry.pulled == 0

    other = b"Which other branch answers this?"
    refused = await put(app, path(hexdigest=digest(other)), head(), other)

    assert refused.status_code == 429 and "code" not in refused.json()
    assert int(refused.headers["retry-after"]) >= 1 and is_private(refused)
    assert len(await world.generations()) == 1


async def test_a_body_streamed_past_the_cap_is_413_and_leaves_nothing(world: World) -> None:
    # An undeclared length reserves the kind cap; the chunk that crosses it releases it.
    upload = Upload(b"x" * 20_000, b"never pulled")

    response = await put(engine(world.store()), path(), head(), upload)

    assert (response.status_code, response.json()["code"]) == (413, "request_too_large")
    assert upload.pulled == 1
    await assert_nothing_left(world)


async def test_a_body_that_pauses_past_the_idle_bound_leaves_nothing(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The closing 503 answers only after the store rolled its staged row back.
    monkeypatch.setattr(router_inputs, "IDLE_S", 0.2)
    upload = Upload(QUESTION[:5], QUESTION[5:], pause=5.0)

    response = await asyncio.wait_for(put(engine(world.store()), path(), head(), upload), 10)

    assert_closing_503(response)
    assert upload.pulled == 1
    await assert_nothing_left(world)


async def test_a_client_that_leaves_mid_body_leaves_nothing(world: World) -> None:
    sent, unread = await leave_mid_body(engine(world.store()))

    assert sent[0]["status"] == 503 and unread == []
    await assert_nothing_left(world)


async def test_a_receipt_names_an_expiry_inside_the_window_it_was_committed_in(
    world: World,
) -> None:
    before = await world.db_now()

    response = await put(engine(world.store()), path(), head())

    after = await world.db_now()
    expires = datetime.strptime(response.json()["expires_at"], "%Y-%m-%dT%H:%M:%SZ")
    # Floored to the second, so it may sit up to one second before the commit's + 24 h.
    floor = (before + W).replace(microsecond=0)
    assert floor <= expires.replace(tzinfo=UTC) <= after + W
