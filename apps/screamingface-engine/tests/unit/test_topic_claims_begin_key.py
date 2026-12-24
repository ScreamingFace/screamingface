"""A confirmed claim carries its holder's begin key, and the App can read a claim without writing.

FEATURE: Unit 6 prepared Router inputs (C14). The worker that confirms a claim writes the public
half of that claim's begin key with the confirming compare-and-set; the App reads the claim back
to check a begin against it.
INVARIANT: an ordinary claim's stored value is byte-for-byte what it was, so a worker of either
version reads the other's claims.
INVARIANT: a read never writes: a missing claim stays missing.
"""

from __future__ import annotations

import pytest
from test_topic_claims_contract import claims

from screamingface_engine.topic_claims import (
    Claim,
    TopicClaims,
    TopicClaimsUnavailable,
    decode_claim,
    encode_claim,
)

__all__ = ["claims"]

TOPIC = "url4-cloud.9e3b7d"
KEY = "k" * 43


@pytest.mark.asyncio
async def test_a_confirming_takeover_writes_the_begin_key(claims: TopicClaims) -> None:
    won = await claims.claim(TOPIC, "w1")

    confirmed = await claims.take_over(TOPIC, "w1", won.revision, begin_key=KEY)

    assert confirmed is not None
    assert confirmed == Claim("w1", confirmed.revision, False, KEY)
    assert await claims.read(TOPIC) == confirmed


@pytest.mark.asyncio
async def test_claims_without_a_key_read_without_one(claims: TopicClaims) -> None:
    won = await claims.claim(TOPIC, "w1")
    moved = await claims.take_over(TOPIC, "w2", won.revision)

    assert moved is not None
    assert await claims.read(TOPIC) == Claim("w2", moved.revision, False, None)


@pytest.mark.asyncio
async def test_a_finished_claim_drops_its_begin_key(claims: TopicClaims) -> None:
    won = await claims.claim(TOPIC, "w1")
    assert await claims.take_over(TOPIC, "w1", won.revision, begin_key=KEY) is not None

    await claims.finish(TOPIC, "w1")

    read = await claims.read(TOPIC)
    assert read is not None
    assert (read.holder, read.finished, read.begin_key) == ("w1", True, None)


@pytest.mark.asyncio
async def test_a_takeover_by_another_worker_drops_the_begin_key(claims: TopicClaims) -> None:
    won = await claims.claim(TOPIC, "w1")
    confirmed = await claims.take_over(TOPIC, "w1", won.revision, begin_key=KEY)
    assert confirmed is not None

    taken = await claims.take_over(TOPIC, "w2", confirmed.revision)

    assert taken is not None
    assert await claims.read(TOPIC) == Claim("w2", taken.revision, False, None)


@pytest.mark.asyncio
async def test_reading_a_missing_claim_writes_nothing(claims: TopicClaims) -> None:
    assert await claims.read(TOPIC) is None
    assert await claims.read(TOPIC) is None

    first = await claims.claim(TOPIC, "w1")
    assert first.holder == "w1"


def test_an_ordinary_claim_encodes_as_before() -> None:
    assert encode_claim("w1", finished=False) == b'{"holder":"w1","finished":false}'
    assert encode_claim("w1", finished=True) == b'{"holder":"w1","finished":true}'


def test_a_keyed_claim_round_trips() -> None:
    value = encode_claim("w1", finished=False, begin_key=KEY)

    assert decode_claim(value, 9) == Claim("w1", 9, False, KEY)


@pytest.mark.parametrize(
    "value",
    [
        b'{"holder":"w1","finished":false,"begin_key":7}',
        b'{"holder":"w1","finished":false,"begin_key":""}',
        b'{"holder":"w1","finished":false,"begin_key":null}',
    ],
)
def test_a_begin_key_that_is_not_a_nonempty_string_is_unreadable(value: bytes) -> None:
    with pytest.raises(TopicClaimsUnavailable):
        decode_claim(value, 3)
